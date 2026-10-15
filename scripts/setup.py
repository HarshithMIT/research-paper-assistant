"""Initialize local configuration and apply migrations without printing secrets."""
import os
import secrets
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.chdir(root)
(root / ".data").mkdir(exist_ok=True)
env = root / ".env"
if not env.exists() and not os.environ.get("RPA_AUTH_SECRET"):
    with env.open("x", encoding="utf-8") as handle:
        handle.write(f"RPA_AUTH_SECRET={secrets.token_urlsafe(48)}\n")
    print("Created private local configuration.")
subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
print("Database ready. Start with: python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000")
