"""Small, per-account WorkBuddy balance snapshot. No login material is cached."""

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import time

from .base import Reading

FILE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "QuotaDashboard" / "workbuddy.snapshot"
MAX_AGE = 86400


def account(root: Path) -> str | None:
    """Read just the non-secret account identity from the client's UI skeleton."""
    try:
        path = root / "storage" / "skeleton" / "account-snapshot.json"
        with path.open("rb") as f:
            info = json.loads(f.read(16 * 1024))["primary"]
        uid = info["uid"]
        if not isinstance(uid, str) or not uid.strip():
            return None
        return hashlib.sha256(uid.encode()).hexdigest()
    except (OSError, ValueError, TypeError, KeyError):
        return None


def store(owner: str | None, value: Reading):
    if not owner or value.remaining is None or value.cached:
        return
    from native import protect
    record = {"account": owner, "time": value.captured_at or time.time(),
              "remaining": value.remaining, "label": value.label}
    tmp = None
    try:
        blob = protect(json.dumps(record))
        FILE.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=FILE.parent, delete=False) as out:
            tmp = Path(out.name)
            out.write(blob.encode("ascii"))
        tmp.replace(FILE)
    except (ValueError, OSError):
        # Failing to store a snapshot must not hide a live reading.
        if tmp:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def load(owner: str | None) -> Reading | None:
    if not owner:
        return None
    from native import unprotect
    try:
        with FILE.open("rb") as src:
            data = json.loads(unprotect(src.read(16384).decode("ascii")))
        if data["account"] != owner or not 0 <= time.time() - data["time"] < MAX_AGE:
            return None
        amount = data["remaining"]
        if not math.isfinite(amount) or amount < 0:
            return None
        return Reading(None, remaining=amount, unit="积分", label=data["label"],
                       captured_at=data["time"], cached=True)
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return None
