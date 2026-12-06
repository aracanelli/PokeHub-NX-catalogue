"""Structured JSON logs to stderr."""
import json
import sys
from datetime import datetime, timezone


def log(event: str, level: str = "info", **kw) -> None:
    rec = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "level": level, "event": event, **kw}
    print(json.dumps(rec, ensure_ascii=False, default=str), file=sys.stderr, flush=True)
