from datetime import datetime
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from knowledge_assistant.services import reminders, calendar as calendar_sync
from knowledge_assistant.routes import reminders as reminder_routes, calendar as calendar_routes


class ReminderTests(TestCase):
    def test_requires_account(self):
        app = FastAPI()
        app.include_router(reminder_routes.router)
        app.include_router(calendar_routes.router)
        app.state.settings = Mock()
        client = TestClient(app)
        for endpoint in ("/reminders", "/calendar"):
            self.assertEqual(client.get(endpoint).status_code, 401)
        self.assertEqual(client.post("/calendar/connect").status_code, 401)

    def test_progress_keeps_deadline_and_rejects_invalid_sources(self):
        old = dict(id=uuid4(), updated=datetime.now(), due="2027-01-10")
        doc = dict(id=uuid4(), title="Day two", reference="2027-01-02")
        note = "Finally finished authentication."
        change = reminders.Change(existing_id=str(old["id"]), title="Authentication",
                                  status="completed", due=None, evidence=note)
        results = reminders.Changes(tasks=[
            change.model_copy(update={"evidence": "unrelated"}),
            change.model_copy(update={"existing_id": str(uuid4())}),
            change, change])
        conn = Mock()
        reminders.apply_changes(conn, "example", doc, note, [old], results)
        conn.execute.assert_called_once()
        sql, params = conn.execute.call_args.args
        self.assertIn('UPDATE "example".reminders', sql)
        self.assertEqual(params[:2], ("completed", old["due"]))
        self.assertEqual(params[-2:], (old["id"], old["updated"]))

    def test_schedule(self):
        start = datetime(2027, 1, 10, 23, 55, tzinfo=reminders.TZ)
        event = calendar_sync.event_body("Call Aman", start)
        self.assertEqual(event["end"]["dateTime"], "2027-01-11T00:10:00+05:30")
        self.assertEqual(event["reminders"]["overrides"][0]["minutes"], 10)
        self.assertEqual(event["visibility"], "private")
        self.assertIsNone(reminders.normalize_due(None))
        self.assertEqual(reminders.normalize_due("2027-01-10T03:30:00Z"), "2027-01-10T09:00")
