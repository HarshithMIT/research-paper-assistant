import os
import re
from pathlib import Path


class LocalStorage:
    """Private local adapter. Keys are server-generated UUIDs, never filenames."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{32}", key):
            raise ValueError("Invalid object key")
        return self.root / key

    def put(self, key: str, content: bytes):
        with self.path(key).open("xb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())

    def delete(self, key: str):
        self.path(key).unlink(missing_ok=True)
