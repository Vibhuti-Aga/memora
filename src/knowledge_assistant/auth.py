"""Server-side account selection. Clients never supply a database namespace."""
import hashlib
import os
import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, SecretStr
from psycopg.errors import UniqueViolation

from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection

router = APIRouter(prefix="/auth")
bearer = HTTPBearer(auto_error=False)


class Credentials(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]{2,39}$")
    password: SecretStr = Field(max_length=256)


class Registration(Credentials, extra="forbid"):
    pass


def scoped_settings(base: Settings, account_id: UUID, legacy: bool, username: str | None = None,
                    display_name: str | None = None) -> Settings:
    if legacy:
        scoped = base.model_copy()
        scoped._display_name = display_name
        scoped._username = username
        return scoped
    scoped = base.model_copy(update={"postgres_schema": "u_" + account_id.hex,
                                    "checkpoint_schema": "cp_" + account_id.hex})
    scoped._username = username
    scoped._display_name = display_name
    scoped._owner = account_id.hex
    return scoped


def provision(conn, base, scoped):
    schema = scoped.postgres_schema
    conn.execute(f'CREATE SCHEMA "{schema}"')
    for table in ("documents", "chunks", "memory_items", "relation_assertions", "relation_catalog",
                  "relation_extraction_reviews", "graph_sync_jobs", "reminders"):
        conn.execute(f'CREATE TABLE "{schema}".{table} (LIKE "{base.postgres_schema}".{table} INCLUDING ALL)')
    # LIKE copies indexes and checks, but omits foreign keys.
    for table, column, parent in (("chunks", "document_id", "documents"),
                                  ("relation_assertions", "document_id", "documents"),
                                  ("relation_assertions", "evidence_chunk_id", "chunks"),
                                  ("relation_extraction_reviews", "document_id", "documents"),
                                  ("relation_extraction_reviews", "evidence_chunk_id", "chunks"),
                                  ("graph_sync_jobs", "document_id", "documents")):
        conn.execute(f'ALTER TABLE "{schema}".{table} ADD FOREIGN KEY ({column}) '
                     f'REFERENCES "{schema}".{parent}(id) ON DELETE CASCADE')


def password_digest(password, salt):
    return hashlib.scrypt(password.get_secret_value().encode(), salt=salt, n=32768,
                          r=8, p=3, maxmem=64 * 1024 * 1024)


def throttle(request, username):
    base = request.app.state.settings
    with postgres_connection(base) as conn:
        conn.execute(f"""DELETE FROM "{base.postgres_schema}".auth_attempts
                         WHERE since < now() - interval '10 minutes'""")
        for key, limit in (("ip:" + (request.client.host if request.client else "local"), 100),
                           ("name:" + username, 12)):
            count = conn.execute(f"""INSERT INTO "{base.postgres_schema}".auth_attempts AS a
                VALUES (%s, 1, now()) ON CONFLICT (bucket)
                DO UPDATE SET attempts=a.attempts+1 RETURNING attempts""", (key,)).fetchone()[0]
            if count > limit:
                raise HTTPException(429, "Too many attempts. Try again in 10 minutes.")


def issue(conn, schema, account_id, username, response):
    token = secrets.token_urlsafe(32)
    conn.execute(f'DELETE FROM "{schema}".sessions WHERE expires_at <= now()')
    conn.execute(f'INSERT INTO "{schema}".sessions(digest,account_id) VALUES (%s,%s)',
                 (hashlib.sha256(token.encode()).digest(), account_id))
    conn.execute(f'DELETE FROM "{schema}".auth_attempts WHERE bucket=%s', ("name:" + username,))
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "username": username}


@router.post("/register", status_code=201)
def register(body: Registration, request: Request, response: Response):
    if os.environ.get("MEMORA_DISABLE_REGISTRATION") == "1":
        raise HTTPException(403, "Registration is closed.")
    base = request.app.state.settings
    username = body.username.lower()
    throttle(request, username)
    if len(body.password.get_secret_value()) < 8:
        raise HTTPException(422, "Use a password of at least 8 characters.")
    salt = secrets.token_bytes(16)
    digest = password_digest(body.password, salt)
    try:
        with postgres_connection(base) as conn:
            uid = conn.execute(f"""INSERT INTO "{base.postgres_schema}".accounts
                (username,salt,password_digest) VALUES (%s,%s,%s) RETURNING id""",
                (username, salt, digest)).fetchone()[0]
            provision(conn, base, scoped_settings(base, uid, False))
            session = issue(conn, base.postgres_schema, uid, username, response)
    except UniqueViolation:
        raise HTTPException(409, "Username already taken.") from None
    return session


@router.post("/login")
def login(body: Credentials, request: Request, response: Response):
    base = request.app.state.settings
    username = body.username.lower()
    throttle(request, username)
    with postgres_connection(base) as conn:
        row = conn.execute(f'SELECT id,salt,password_digest FROM "{base.postgres_schema}".accounts WHERE username=%s',
                           (username,)).fetchone()
        digest = password_digest(body.password, row[1] if row else bytes(16))
        if not row or not secrets.compare_digest(digest, row[2]):
            raise HTTPException(401, "Invalid username or password.")
        return issue(conn, base.postgres_schema, row[0], username, response)


def account(request: Request, auth: HTTPAuthorizationCredentials | None = Depends(bearer)):
    base = request.app.state.settings
    if auth:
        digest = hashlib.sha256(auth.credentials.encode()).digest()
        with postgres_connection(base) as conn:
            row = conn.execute(f"""SELECT a.id,a.legacy,a.username,a.display_name FROM "{base.postgres_schema}".sessions s
                JOIN "{base.postgres_schema}".accounts a ON a.id=s.account_id
                WHERE s.digest=%s AND s.expires_at>now()""", (digest,)).fetchone()
        if row:
            return (*row[:3], digest, row[3])
    raise HTTPException(401, "Sign in to continue.", headers={"WWW-Authenticate": "Bearer"})


def get_settings(request: Request, user=Depends(account)) -> Settings:
    return scoped_settings(request.app.state.settings, user[0], user[1], user[2], user[4])


@router.get("/me")
def me(user=Depends(account)):
    return {"username": user[2], "display_name": user[4]}


class ProfileName(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)


@router.patch("/me")
def update_name(body: ProfileName, request: Request, user=Depends(account)):
    from knowledge_assistant.identity import valid_name

    name = " ".join(body.display_name.split())
    if not valid_name(name):
        raise HTTPException(422, "Use letters, spaces, apostrophes or hyphens for your name.")
    base = request.app.state.settings
    with postgres_connection(base) as conn:
        conn.execute(f'UPDATE "{base.postgres_schema}".accounts SET display_name=%s WHERE id=%s',
                     (name, user[0]))
    return {"username": user[2], "display_name": name}


@router.post("/logout", status_code=204)
def logout(request: Request, user=Depends(account)):
    base = request.app.state.settings
    with postgres_connection(base) as conn:
        conn.execute(f'DELETE FROM "{base.postgres_schema}".sessions WHERE digest=%s', (user[3],))
    return Response(status_code=204)
