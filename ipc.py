"""Local IPC queue server/client using Qt QLocalServer (Windows named pipes)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Callable, Optional

from PySide6.QtNetwork import QLocalServer, QLocalSocket

IPC_SERVER_NAME = "tonik-tts-queue-v1"


@dataclass(frozen=True)
class SpeechRequest:
    text: str = ""
    audio_path: Optional[str] = None
    voice: str = "M1"
    voice: str = "M1"
    lang: Optional[str] = None
    speed: float = 1.05
    steps: int = 8
    model: str = "supertonic-3"
    device: Optional[int] = None
    save: Optional[str] = None
    volume: Optional[float] = None


def _send_command(payload: dict, timeout_ms: int = 400, expect_reply: bool = False) -> Optional[dict]:
    socket = QLocalSocket()
    socket.connectToServer(IPC_SERVER_NAME)
    if not socket.waitForConnected(timeout_ms):
        return None

    socket.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
    socket.flush()
    socket.waitForBytesWritten(timeout_ms)

    reply = None
    if expect_reply and socket.waitForReadyRead(timeout_ms):
        raw = bytes(socket.readAll()).decode("utf-8", errors="replace").strip()
        if raw:
            try:
                reply = json.loads(raw.splitlines()[0])
            except Exception:
                pass
    socket.disconnectFromServer()
    return reply


def try_enqueue_remote(req: SpeechRequest, timeout_ms: int = 400) -> bool:
    """Send speech request to a running tonik instance; return True if accepted."""
    return _send_command({"op": "speak", **asdict(req)}, timeout_ms=timeout_ms, expect_reply=True) is not None


def query_remote_status(timeout_ms: int = 400) -> dict:
    """Return {'state': 'off'|'idle'|'working', 'queued': int}."""
    reply = _send_command({"op": "status"}, timeout_ms=timeout_ms, expect_reply=True)
    return reply if reply is not None else {"state": "off", "queued": 0}


def stop_remote_daemon(timeout_ms: int = 400) -> bool:
    """Ask a running tonik serve daemon to exit."""
    return _send_command({"op": "stop"}, timeout_ms=timeout_ms, expect_reply=True) is not None


def set_remote_volume(volume: float, timeout_ms: int = 400) -> bool:
    """Update live playback volume on a running tonik serve daemon."""
    return _send_command({"op": "volume", "volume": volume}, timeout_ms=timeout_ms, expect_reply=True) is not None


class SpeechQueueServer:
    """Receives speak/status/stop commands from secondary tonik invocations or MCP."""

    def __init__(
        self,
        on_request: Callable[[SpeechRequest], None],
        on_status: Callable[[], dict],
        on_stop: Callable[[], None],
        on_volume: Optional[Callable[[float], None]] = None,
    ) -> None:
        self._on_request = on_request
        self._on_status = on_status
        self._on_stop = on_stop
        self._on_volume = on_volume
        self._server = QLocalServer()
        QLocalServer.removeServer(IPC_SERVER_NAME)
        self._server.listen(IPC_SERVER_NAME)
        self._server.newConnection.connect(self._accept_connection)

    def _accept_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is not None:
                sock.readyRead.connect(lambda s=sock: self._read_payload(s))
                sock.disconnected.connect(sock.deleteLater)

    def _read_payload(self, sock: QLocalSocket) -> None:
        raw = bytes(sock.readAll()).decode("utf-8", errors="replace").strip()
        for line in raw.splitlines():
            if not line:
                continue
            try:
                data = json.loads(line)
                op = data.pop("op", "speak")
                if op == "status":
                    self._write_reply(sock, self._on_status())
                elif op == "stop":
                    self._write_reply(sock, {"ok": True})
                    self._on_stop()
                elif op == "volume":
                    if self._on_volume is not None and "volume" in data:
                        self._on_volume(float(data["volume"]))
                    self._write_reply(sock, {"ok": True})
                else:
                    self._write_reply(sock, {"ok": True})
                    self._on_request(SpeechRequest(**data))
            except Exception:
                pass

    @staticmethod
    def _write_reply(sock: QLocalSocket, payload: dict) -> None:
        sock.write((json.dumps(payload) + "\n").encode("utf-8"))
        sock.flush()

    def close(self) -> None:
        self._server.close()
        QLocalServer.removeServer(IPC_SERVER_NAME)
