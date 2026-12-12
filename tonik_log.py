"""Opt-in diagnostics. Only explicitly selected fields reach disk."""

from __future__ import annotations

import atexit
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from queue import Full, Queue
from threading import Thread
from uuid import uuid4

VERSION = "0.5.0-rc.9"
_session = uuid4().hex
_writer = None
_pending = Queue(maxsize=256)
_thread = None
_file = None
_warned = False
_handler = None
_level = "OFF"
_ROTATION = "5 MB"


def _warn():
    global _warned
    if not _warned and sys.stderr:
        _warned = True
        print("Tonik: diagnostic file unavailable. Check storage and permissions.", file=sys.stderr)


def _drain():
    while True:
        item = _pending.get()
        if item is None:
            return
        try:
            _writer.log(*item)
        except Exception:
            # Keep draining on disk errors without reporting paths or raw exceptions.
            _warn()


def configure(component: str):
    global _writer, _file, _handler, _level, _thread
    level = os.getenv("TONIK_LOG_LEVEL", "").upper()
    target = os.getenv("TONIK_LOG_FILE")
    if _writer is not None or level == "OFF" or not (level or target):
        return
    try:
        from loguru import logger
        from platformdirs import user_log_path

        folder = user_log_path("tonik", appauthor=False)
        path = Path(target).expanduser() if target else folder / f"{component}-{os.getpid()}.jsonl"
        # Separate independent processes even when a detached server inherits a file option.
        if target and component == "mcp":
            path = path.with_name(f"{path.stem}-{component}-{os.getpid()}{path.suffix}")
        path.parent.mkdir(parents=True, exist_ok=True)
        logger.remove()
        _level = level or "INFO"
        _handler = logger.add(
            path,
            level=_level,
            format="{message}",
            filter=lambda record: record["extra"].get("tonik") is True,
            rotation=_ROTATION,
            retention="7 days",
            encoding="utf-8",
            diagnose=False,
            backtrace=False,
            catch=False,
        )
        _file = path
        _writer = logger.bind(tonik=True)
        # A bounded queue prevents slow storage from blocking GUI or IPC producers.
        _thread = Thread(target=_drain, daemon=True, name="tonik-log")
        _thread.start()
        # Run before Loguru removes its handlers during interpreter shutdown.
        atexit.register(finish)
        event(component, "start")
    except Exception:
        _warn()


def location():
    return f"{_level} · {_file.name}" if _file else "off"


def event(component, action, request_id=None, *, level="INFO", **fields):
    if _writer is None:
        return
    record = dict(
        time=datetime.now(timezone.utc).isoformat(),
        level=level,
        version=VERSION,
        platform=sys.platform,
        pid=os.getpid(),
        session=_session,
        component=component,
        event=action,
    )
    if (
        isinstance(request_id, str)
        and len(request_id) == 32
        and all(c in "0123456789abcdef" for c in request_id)
    ):
        record["request_id"] = request_id
    for key in ("elapsed_ms", "count", "rate", "volume", "peak", "frames", "clipped", "device"):
        value = fields.get(key)
        if type(value) in (float, int):
            record[key] = value
    for key in ("state", "backend", "lang", "voice", "error", "reason"):
        value = fields.get(key)
        if (
            isinstance(value, str)
            and value.isascii()
            and len(value) <= 48
            and value.replace("-", "").replace("_", "").isalnum()
        ):
            record[key] = value
    try:
        _pending.put_nowait((level, json.dumps(record, ensure_ascii=False, allow_nan=False)))
    except (Full, ValueError):
        _warn()


def elapsed(started):
    return round((time.monotonic() - started) * 1000)


def finish():
    atexit.unregister(finish)
    global _writer, _file
    if _writer is not None:
        try:
            _pending.put(None, timeout=1)
        except Full:
            _warn()
            return
        _thread.join(timeout=3)
        if _thread.is_alive():
            _warn()
            return
        _writer.complete()
        _writer.remove(_handler)
        _writer = _file = None
