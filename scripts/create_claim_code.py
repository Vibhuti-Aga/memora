"""Create a local one-use code for registration against the original workspace."""
import os
import secrets

from knowledge_assistant.auth import CLAIM_FILE
from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection


def main():
    settings = Settings()
    with postgres_connection(settings) as conn:
        if conn.execute(f'SELECT 1 FROM "{settings.postgres_schema}".accounts WHERE legacy').fetchone():
            raise SystemExit("The original workspace already has an owner.")
    if CLAIM_FILE.exists():
        raise SystemExit("A claim code already exists.")
    with os.fdopen(os.open(CLAIM_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as file:
        file.write(secrets.token_urlsafe(32))
    print("Use the private .legacy-claim file when creating the original owner's account.")


if __name__ == "__main__":
    main()
