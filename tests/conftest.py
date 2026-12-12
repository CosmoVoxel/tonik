import os
from uuid import uuid4

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session", autouse=True)
def qt_app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def isolated_profile(monkeypatch, tmp_path):
    import ipc

    name = "tonik-test-" + uuid4().hex
    monkeypatch.setattr(ipc, "IPC_SERVER_NAME", name)
    monkeypatch.setenv("TONIK_IPC_NAME", name)
    for key in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(key, str(tmp_path))
    for key in ("TONIK_LOG_LEVEL", "TONIK_LOG_FILE"):
        monkeypatch.delenv(key, raising=False)
