"""Inspect the local-only password recovery mailbox from the terminal."""
import asyncio
import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.chdir(root)
sys.path.insert(0, str(root))

from sqlalchemy import select  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import make_database  # noqa: E402
from app.models import Mail  # noqa: E402


async def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/local_mail.py your-email@example.com")
    engine, sessions = make_database(Settings().database_url)
    async with sessions() as session:
        messages = list(await session.scalars(select(Mail).where(Mail.recipient == sys.argv[1])))
        for message in messages:
            print(f"http://127.0.0.1:8000/#reset={message.token}")
        if not messages:
            print("No recovery request for this account.")
    await engine.dispose()


asyncio.run(main())
