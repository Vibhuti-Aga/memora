"""Independent Memora workers. PostgreSQL owns job state and retries."""
import argparse
import json
import logging
import time
from uuid import UUID

from knowledge_assistant.config import Settings
from knowledge_assistant.services.originals import upload_one
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.services.graph_jobs import _workspace_settings, process_one_job


def publish_one(settings, client, url):
    # Hold only the selected row through SendMessage. A lost commit can
    # duplicate delivery, so consumers must always claim the database job.
    schema = settings.postgres_schema
    with postgres_connection(settings) as conn, conn.transaction():
        row = conn.execute(f'''SELECT id FROM "{schema}".graph_sync_jobs
            WHERE ((status='pending' AND available_at <= now() AND attempts < max_attempts)
                OR (status='running' AND locked_at < now()-interval '30 minutes'))
              AND (published_at IS NULL OR published_at < now()-interval '30 minutes')
            ORDER BY published_at NULLS FIRST, created_at
            LIMIT 1 FOR UPDATE SKIP LOCKED''').fetchone()
        if not row:
            return False
        client.send_message(QueueUrl=url, MessageBody=json.dumps(
            {"workspace": schema, "job": str(row[0])}))
        conn.execute(f'UPDATE "{schema}".graph_sync_jobs SET published_at=now() WHERE id=%s',
                     (row[0],))
    return True


def consume_one(base, client, url):
    response = client.receive_message(QueueUrl=url, WaitTimeSeconds=20, MaxNumberOfMessages=1)
    for message in response.get("Messages", []):
        event = json.loads(message["Body"])
        # Only resolve registered schemas. Never interpolate message data in SQL.
        workspaces = {s.postgres_schema: s for s in _workspace_settings(base)}
        process_one_job(workspaces[event["workspace"]], UUID(event["job"]))
        # A duplicate or a durably scheduled retry is safe to acknowledge.
        client.delete_message(QueueUrl=url, ReceiptHandle=message["ReceiptHandle"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=["publish", "consume", "local", "reminders", "originals"])
    role = parser.parse_args().role
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.info("Starting %s worker", role)
    base = Settings()
    if role in ("publish", "consume"):
        from knowledge_assistant.integrations.aws_clients import client as aws_client
        client = aws_client("sqs")
        url = client.get_queue_url(QueueName="memora-graph")["QueueUrl"]
    if role == "reminders":
        from knowledge_assistant.services.reminders import scan_notes

    while True:
        try:
            if role == "consume":
                consume_one(base, client, url)
                continue
            busy = False
            for settings in _workspace_settings(base):
                if role == "publish":
                    busy |= publish_one(settings, client, url)
                elif role == "originals":
                    busy |= upload_one(settings)
                elif role == "local":
                    busy |= process_one_job(settings)
                else:
                    scan_notes(settings)
            if not busy:
                time.sleep(2)
        except Exception:
            logging.exception("%s worker failed", role)
            time.sleep(5)


if __name__ == "__main__":
    main()
