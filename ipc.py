"""Local IPC queue server/client using Qt QLocalServer (Windows named pipes)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional
from uuid import uuid4

from PySide6.QtCore import QDir, QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from tonik_log import event

IPC_SERVER_NAME = os.getenv("TONIK_IPC_NAME", "tonik-tts-queue-v1")


@dataclass(frozen=True)
class SpeechRequest:
    text: str = ""
    audio_path: Optional[str] = None
    voice: str = "M1"
    lang: Optional[str] = None
    speed: float = 1.05
    steps: int = 8
    model: str = "supertonic-3"
    device: Optional[int] = None
    save: Optional[str] = None
    volume: Optional[float] = None
    request_id: str = field(default_factory=lambda: uuid4().hex)


class DeliveryError(RuntimeError):
    """The peer rejected the request or did not confirm delivery."""


def _send_command(payload: dict, timeout_ms: int = 400) -> Optional[dict]:
    sock = QLocalSocket()
    started = time.monotonic()
    sock.connectToServer(IPC_SERVER_NAME)
    if not sock.waitForConnected(timeout_ms):
        if sock.error() in (
            QLocalSocket.LocalSocketError.ServerNotFoundError,
            QLocalSocket.LocalSocketError.ConnectionRefusedError,
        ):
            return None
        raise DeliveryError("Daemon connection unavailable")
    try:
        deadline = time.monotonic() + timeout_ms / 1000
        sock.write((json.dumps(payload, ensure_ascii=False) + "\n").encode())
        sock.flush()
        while not sock.canReadLine():
            remaining = int((deadline - time.monotonic()) * 1000)
            if remaining <= 0 or not sock.waitForReadyRead(remaining):
                if not sock.canReadLine():
                    raise DeliveryError("No confirmation from daemon. Delivery unknown")
        try:
            reply = json.loads(bytes(sock.readLine()))
        except ValueError as exc:
            raise DeliveryError("Invalid daemon response") from exc
        if not isinstance(reply, dict):
            raise DeliveryError("Invalid daemon response")
        if payload["op"] != "status" and reply.get("ok") is not True:
            raise DeliveryError("Daemon rejected request")
        event("ipc", "reply", level="DEBUG", elapsed_ms=round((time.monotonic() - started) * 1000))
        return reply
    finally:
        sock.disconnectFromServer()
        event("ipc", "disconnected", level="DEBUG")


def try_enqueue_remote(req: SpeechRequest, timeout_ms: int = 400) -> bool:
    data = asdict(req)
    # rc.8 treats any non-control op as speech and rejects unknown dataclass fields.
    data["op"] = "speak/" + data.pop("request_id")
    try:
        accepted = _send_command(data, timeout_ms) is not None
    except DeliveryError:
        event("ipc", "unconfirmed", req.request_id, level="ERROR")
        raise
    event("ipc", "accepted" if accepted else "absent", req.request_id)
    return accepted


def query_remote_status(timeout_ms: int = 400) -> dict:
    try:
        return _send_command({"op": "status"}, timeout_ms) or {"state": "off", "queued": 0}
    except DeliveryError:
        event("ipc", "unresponsive", level="WARNING")
        return {"state": "unresponsive", "queued": 0}


def stop_remote_daemon(timeout_ms: int = 400, *, only_idle=False) -> bool:
    return _send_command({"op": "stop", "only_idle": only_idle}, timeout_ms) is not None


def set_remote_volume(volume: float, timeout_ms: int = 400) -> bool:
    return _send_command({"op": "volume", "volume": volume}, timeout_ms) is not None


class SpeechQueueServer:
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
        self._lock = QLockFile(QDir.temp().filePath(IPC_SERVER_NAME + ".lock"))
        if not self._lock.tryLock(0):
            raise DeliveryError("Another player is running")
        if query_remote_status()["state"] != "off":
            self._lock.unlock()
            raise DeliveryError("Another player is running")
        QLocalServer.removeServer(IPC_SERVER_NAME)
        if not self._server.listen(IPC_SERVER_NAME):
            self._lock.unlock()
            raise DeliveryError("Could not start the local queue")
        self._server.newConnection.connect(self._accept_connection)
        event("ipc", "listening")

    def _accept_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is not None:
                sock.readyRead.connect(lambda s=sock: self._read_payload(s))
                sock.disconnected.connect(sock.deleteLater)
                self._read_payload(sock)

    def _read_payload(self, sock: QLocalSocket) -> None:
        while sock.canReadLine():
            request_id = None
            try:
                data = json.loads(bytes(sock.readLine()))
                op, _, token = data.pop("op", "speak").partition("/")
                if op == "status":
                    self._write_reply(sock, self._on_status())
                    continue
                if op == "stop":
                    if data.get("only_idle") and self._on_status()["state"] != "idle":
                        raise ValueError("Busy")
                    self._write_reply(sock, {"ok": True})
                    self._on_stop()
                    return
                if op == "volume" and self._on_volume is not None:
                    self._on_volume(float(data["volume"]))
                elif op == "speak":
                    if "request_id" in data:
                        raise ValueError()
                    if token:
                        if len(token) != 32 or not all(c in "0123456789abcdef" for c in token):
                            raise ValueError()
                        request_id = data["request_id"] = token
                    req = SpeechRequest(**data)
                    if not isinstance(req.text, str) or (
                        req.audio_path is not None and not isinstance(req.audio_path, str)
                    ):
                        raise ValueError()
                    if not (req.audio_path or req.text.strip()):
                        raise ValueError()
                    self._on_request(req)
                else:
                    raise ValueError()
            except Exception as exc:
                event("ipc", "rejected", request_id, level="ERROR", error=type(exc).__name__)
                self._write_reply(sock, {"ok": False, "error": "Request rejected"})
            else:
                self._write_reply(sock, {"ok": True})

    @staticmethod
    def _write_reply(sock: QLocalSocket, payload: dict) -> None:
        sock.write((json.dumps(payload) + "\n").encode())
        sock.flush()

    def close(self) -> None:
        self._server.close()
        self._lock.unlock()
        event("ipc", "closed")
