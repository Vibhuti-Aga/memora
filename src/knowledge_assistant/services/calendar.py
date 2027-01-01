"""Google Calendar OAuth and explicit, one-way publishing to the primary calendar."""

import secrets
from datetime import datetime, timedelta
from hashlib import sha256
from urllib.parse import urlencode
from uuid import UUID

import requests
from cryptography.fernet import Fernet, InvalidToken

from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.schemas.calendar import Schedule
from knowledge_assistant.services.errors import ServiceError
from knowledge_assistant.services.reminders import TZ, record

EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
SCOPE = "https://www.googleapis.com/auth/calendar.events.owned"


def configured(s):
    return bool(
        s.calendar_client_id
        and s.calendar_client_secret.get_secret_value()
        and s.calendar_token_key.get_secret_value()
    )


def digest(state):
    return sha256(state.encode()).hexdigest()


def connection(s: Settings, user):
    with postgres_connection(s) as conn:
        linked = conn.execute(
            f'SELECT calendar_token IS NOT NULL FROM "{s.postgres_schema}".accounts WHERE id=%s',
            (user[0],),
        ).fetchone()[0]
    return {"configured": configured(s), "connected": linked}


def connect(s: Settings, user):
    if not configured(s):
        raise ServiceError(503, "Calendar credentials are missing")
    state = secrets.token_urlsafe(32)
    with postgres_connection(s) as conn:
        conn.execute(
            f'''UPDATE "{s.postgres_schema}".accounts SET calendar_state=%s,
            calendar_expiry=now()+interval '10 minutes' WHERE id=%s''',
            (digest(state), user[0]),
        )
    params = dict(
        client_id=s.calendar_client_id,
        redirect_uri=s.calendar_redirect_uri,
        response_type="code",
        access_type="offline",
        prompt="consent",
        scope=SCOPE,
        state=state,
    )
    return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)}


def disconnect(s: Settings, user):
    with postgres_connection(s) as conn:
        conn.execute(
            f'''UPDATE "{s.postgres_schema}".accounts SET calendar_token=NULL,
            calendar_expiry=NULL, calendar_state=NULL WHERE id=%s''',
            (user[0],),
        )
    return {"connected": False}


def exchange(s, **params):
    try:
        response = requests.post(
            "https://oauth2.googleapis.com/token",
            timeout=12,
            data=dict(
                client_id=s.calendar_client_id,
                client_secret=s.calendar_client_secret.get_secret_value(),
                **params,
            ),
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException:
        raise ServiceError(502, "Google authorization failed. Reconnect Calendar.") from None


def callback(s: Settings, state: str, code: str):
    with postgres_connection(s) as conn:
        row = conn.execute(
            f'''UPDATE "{s.postgres_schema}".accounts SET calendar_state=NULL,
            calendar_expiry=NULL WHERE calendar_state=%s AND calendar_expiry>now() RETURNING id''',
            (digest(state),),
        ).fetchone()
        if not row or not code:
            raise ServiceError(400, "Cancelled or expired. Restart from Reminders.")
        data = exchange(
            s, code=code, grant_type="authorization_code", redirect_uri=s.calendar_redirect_uri
        )
        if not data.get("refresh_token") or SCOPE not in data.get("scope", "").split():
            raise ServiceError(400, "Calendar permission missing. Reconnect and grant access.")
        encrypted = Fernet(s.calendar_token_key.get_secret_value()).encrypt(
            data["refresh_token"].encode()
        )
        conn.execute(
            f'UPDATE "{s.postgres_schema}".accounts SET calendar_token=%s WHERE id=%s',
            (encrypted, row[0]),
        )
    return "Calendar connected. Close this tab and refresh Reminders in Memora."


def event_body(title, start):
    def point(dt):
        return {"dateTime": dt.isoformat(), "timeZone": TZ.key}

    return {
        "summary": title,
        "start": point(start),
        "end": point(start + timedelta(minutes=15)),
        "visibility": "private",
        "transparency": "transparent",
        "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 10}]},
    }


def publish(task_id: UUID, base: Settings, body: Schedule | None, settings: Settings, user):
    schema = settings.postgres_schema
    with postgres_connection(settings) as conn:
        row = conn.execute(
            f'''SELECT title,status,event_id,due FROM "{schema}".reminders
            WHERE id=%s FOR UPDATE''',
            (task_id,),
        ).fetchone()
        if not row:
            raise ServiceError(404, "Unknown reminder")
        title, status, event, due = row
        if body:
            start = body.start.astimezone(TZ) if body.start.tzinfo else body.start.replace(tzinfo=TZ)
            if start <= datetime.now(TZ) or status in ("completed", "cancelled"):
                raise ServiceError(422, "Choose a future time for an open task")
        elif not event:
            raise ServiceError(409, "No event to remove")
        token = conn.execute(
            f'SELECT calendar_token FROM "{base.postgres_schema}".accounts WHERE id=%s', (user[0],)
        ).fetchone()[0]
        if not token or not configured(base):
            raise ServiceError(409, "Connect Calendar first")
        try:
            refresh = Fernet(base.calendar_token_key.get_secret_value()).decrypt(bytes(token)).decode()
        except InvalidToken:
            raise ServiceError(409, "Reconnect Calendar") from None
        access = exchange(base, grant_type="refresh_token", refresh_token=refresh)["access_token"]
        headers = {"Authorization": "Bearer " + access}
        scheduled = None
        try:
            if body:
                payload = event_body(title, start)
                scheduled = start.isoformat()
                if event:
                    result = requests.patch(
                        EVENTS + "/" + event, headers=headers, json=payload, timeout=12
                    )
                else:
                    event = sha256(
                        f"{task_id}:{len_history(conn, schema, task_id)}".encode()
                    ).hexdigest()
                    result = requests.post(
                        EVENTS, headers=headers, json=dict(payload, id=event), timeout=12
                    )
                    if result.status_code == 409:
                        result = requests.patch(
                            EVENTS + "/" + event, headers=headers, json=payload, timeout=12
                        )
                result.raise_for_status()
            else:
                result = requests.delete(EVENTS + "/" + event, headers=headers, timeout=12)
                if result.status_code not in (404, 410):
                    result.raise_for_status()
                event = None
        except requests.RequestException:
            raise ServiceError(502, "Calendar sync failed. Check access and retry.") from None
        conn.execute(
            f'''UPDATE "{schema}".reminders SET event_id=%s, scheduled=%s,
            history=history || %s WHERE id=%s''',
            (event, scheduled, record(status, due, calendar=scheduled or "removed"), task_id),
        )
    return {"scheduled": scheduled}


def len_history(conn, schema, task_id):
    return conn.execute(
        f'SELECT jsonb_array_length(history) FROM "{schema}".reminders WHERE id=%s', (task_id,)
    ).fetchone()[0]
