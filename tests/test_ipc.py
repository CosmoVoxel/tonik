import json
import os
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import QBuffer, QIODevice

import ipc


def test_frames(mocker):
    server = object.__new__(ipc.SpeechQueueServer)
    server._write_reply = mocker.Mock()
    server._on_request = mocker.Mock(side_effect=[RuntimeError(), None])
    sock = QBuffer()
    sock.open(QIODevice.OpenModeFlag.ReadWrite)
    sock.write(b'{"op":"speak","text":"hel')
    sock.seek(0)
    server._read_payload(sock)
    server._write_reply.assert_not_called()
    sock.seek(sock.size())
    sock.write(b'lo"}\n{"text":"next"}\n')
    sock.seek(0)
    server._read_payload(sock)
    assert [c.args[1]["ok"] for c in server._write_reply.call_args_list] == [False, True]
    assert server._on_request.call_args.args[0].text == "next"


@pytest.mark.parametrize("response", [b'{"ok":false}\n', b"bad\n", b""])
def test_delivery_outcomes(response, mocker):
    sock = mocker.patch.object(ipc, "QLocalSocket").return_value
    sock.canReadLine.return_value = bool(response)
    sock.readLine.return_value = response
    sock.waitForReadyRead.return_value = False
    with pytest.raises(ipc.DeliveryError):
        ipc.try_enqueue_remote(ipc.SpeechRequest("test"))


def test_roundtrip(mocker):
    code = """
import ipc,json
from PySide6.QtCore import QCoreApplication
app=QCoreApplication([])
items=[]
server=ipc.SpeechQueueServer(items.append,lambda:dict(state="idle",queued=len(items)),app.quit)
app.exec()
server.close()
print(json.dumps([r.request_id for r in items]))
"""
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, env=os.environ.copy(), text=True)
    try:
        for _ in range(100):
            if ipc.query_remote_status()["state"] == "idle":
                break
            time.sleep(0.05)
        assert ipc.query_remote_status()["state"] == "idle"
        with pytest.raises(ipc.DeliveryError):
            ipc.SpeechQueueServer(mocker.Mock(), mocker.Mock(), mocker.Mock())
        items = [ipc.SpeechRequest("A"), ipc.SpeechRequest(audio_path="sample.wav"), ipc.SpeechRequest("C")]
        for req in items:
            assert ipc.try_enqueue_remote(req)
        assert ipc.query_remote_status()["queued"] == 3
        assert ipc.stop_remote_daemon()
        result, _ = p.communicate(timeout=10)
        assert json.loads(result) == [req.request_id for req in items]
    finally:
        if p.poll() is None:
            p.terminate()
            p.wait()


def test_mcp_keeps_request_id(mocker, tmp_path):
    import mcp_server

    send = mocker.patch.object(mcp_server, "try_enqueue_remote", return_value=True)
    mocker.patch.object(mcp_server, "query_remote_status", return_value={"state": "working"})
    result = mcp_server.speak("private")
    assert result["request_id"] == send.call_args.args[0].request_id
    assert result["queued"] is True
    assert str(tmp_path) not in str(mcp_server.play(str(tmp_path / "absent.wav")))
    send.side_effect = ipc.DeliveryError("unknown")
    assert mcp_server.speak("private")["queued"] is False
