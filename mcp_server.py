# /// script
# requires-python = ">=3.11,<3.15"
# dependencies = [
#   "loguru>=0.7.3",
#   "platformdirs>=4",
#   "mcp>=1.0.0,<2",
#   "PySide6>=6.7.0",
# ]
# ///
"""Minimal FastMCP server forwarding speech requests to the running tonik daemon."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP
from PySide6.QtCore import QCoreApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ipc import DeliveryError, SpeechRequest, query_remote_status, try_enqueue_remote  # noqa: E402
from tonik_log import configure, event

MCP_INSTRUCTIONS = """
Use tonik to give short spoken reports and play audio files on Windows/Linux.
- `speak(text, voice, lang, speed)`: Compress your summary into 1-3 short spoken sentences (15-40 words), humanize it (outcome first, no AI staging/filler, no markdown/paths/underscores/URLs, numbers as spoken words), and use only `en`, `pl`, or `ru`.
- `play(path, volume)`: Queue any local audio file (WAV, FLAC, OGG, etc.) onto the same FIFO pill queue.
- Chaining: You can call `speak` and `play` back-to-back multiple times; tonik queues and plays them sequentially.
- `status()`: Check if the desktop daemon is `idle`/`working` or `off`. If `off`, fall back to `uv run --no-project tonik.py speak --no-ui` or a terse caveman text reply.
""".strip()

mcp = FastMCP("tonik", instructions=MCP_INSTRUCTIONS)


def _submit(req):
    event("mcp", "play" if req.audio_path else "speak", req.request_id)
    try:
        accepted = try_enqueue_remote(req)
    except DeliveryError as exc:
        return {"queued": False, "error": str(exc), "daemon": query_remote_status()}
    return {"queued": accepted, "daemon": query_remote_status(), "request_id": req.request_id}


@mcp.tool()
def speak(
    text: str,
    voice: str = "M1",
    lang: Optional[str] = None,
    speed: float = 1.05,
) -> dict:
    """Speak a short, humanized summary aloud via the running tonik desktop daemon.

    Pass 1-3 plain spoken sentences (15-40 words) with no markdown, paths, or AI filler.
    """
    req = SpeechRequest(text=text, voice=voice, lang=lang, speed=speed)
    return _submit(req)


@mcp.tool()
def play(
    path: str,
    volume: Optional[int] = None,
) -> dict:
    """Queue and play a local audio file (WAV, FLAC, OGG, etc.) on the tonik desktop daemon."""
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_file():
        event("mcp", "file_missing", level="WARNING")
        return {"queued": False, "error": "File not found"}
    req = SpeechRequest(audio_path=str(resolved), volume=None if volume is None else volume / 100.0)
    return _submit(req)


@mcp.tool()
def status() -> dict:
    """Return tonik daemon state (`off`, `idle`, `working`, or `unresponsive`) and queued item count."""
    event("mcp", "status", level="DEBUG")
    return query_remote_status()


def main() -> None:
    _qt = QCoreApplication.instance() or QCoreApplication([])
    configure("mcp")
    if not getattr(sys, "frozen", False):
        mcp.run()
        return
    # FastMCP wraps stdout.buffer. Keep the original open for PyInstaller's final flush.
    original = sys.stdout
    try:
        sys.stdout = os.fdopen(os.dup(original.fileno()), "w", encoding="utf-8")
        mcp.run()
    finally:
        sys.stdout = original


if __name__ == "__main__":
    main()
