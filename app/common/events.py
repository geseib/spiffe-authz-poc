"""Structured demo events: one JSON line per step, per component.

Every component appends to $EVENTS_DIR/<component>.jsonl. The live console
and local/logs.sh merge these files by time, so one request can be followed
across the agent, token service, gateway, policy engines and database.

Event fields:
  ts     float seconds since epoch
  comp   component name (agent, idp, sts, gateway, signals, webapp, ...)
  kind   machine-readable step (e.g. "token.exchange", "cedar.decision")
  lane   identity | transport | policy | time | data  (colour in the console)
  level  ok | deny | info | warn
  title  one human sentence
  trace  correlation id shared by every step of one task (optional)
  detail free-form dict (claims, policies, fact ages...)
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

_lock = threading.Lock()
_DIR = os.environ.get("EVENTS_DIR")


def emit(comp: str, kind: str, title: str, *, level: str = "info", lane: str = "identity",
         trace: str | None = None, **detail) -> dict:
    ev = {"ts": round(time.time(), 3), "comp": comp, "kind": kind, "lane": lane,
          "level": level, "title": title}
    if trace:
        ev["trace"] = trace
    if detail:
        ev["detail"] = detail
    if _DIR:
        line = json.dumps(ev, default=str) + "\n"
        with _lock:
            path = Path(_DIR) / f"{comp}.jsonl"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
            with os.fdopen(fd, "a") as f:
                f.write(line)
    return ev


def short_id(spiffe_id: str | None) -> str:
    """spiffe://aws.poc.internal/ns/bank/sa/payments-agent -> payments-agent"""
    return (spiffe_id or "?").rstrip("/").rsplit("/", 1)[-1]
