import json

import numpy as np
import pytest
import soundfile as sf

import audio
import ipc
import tonik
import tonik_log
import ui


@pytest.mark.parametrize(
    "phrase, lang",
    [
        ("Привет", "ru"),
        ("Cześć", "pl"),
        ("Hello", "en"),
        ("Żółć", "pl"),
        ("Привет hello", "ru"),
        ("Łódź", "pl"),
    ],
)
def test_languages(phrase, lang):
    assert audio.detect_language(phrase) == lang


def test_explicit_language(mocker):
    model = mocker.Mock(sample_rate=24000)
    model.synthesize.return_value = (np.zeros(1), None)
    req = ipc.SpeechRequest("Cześć", lang="en")
    audio.prepare_audio(req, {req.model: model})
    assert model.synthesize.call_args.kwargs["lang"] == "en"


@pytest.mark.parametrize("data", [[], [0.1], [0], [1.0, -1.0], np.zeros(48000), np.ones((1, 200))])
def test_edge_lengths(data):
    arr = audio.normalize_loudness(data, 24000)
    assert arr.ndim == 1
    assert np.all(np.abs(arr) <= 0.892)


def test_file_inputs(tmp_path):
    path = tmp_path / "dźwięk тест.wav"
    req = ipc.SpeechRequest(audio_path=str(path))
    for n in (1, 40, 48000):
        sf.write(path, np.full((n, 2), 0.25), 24000)
        data, rate = audio.prepare_audio(req, {})
        assert (len(data), data.ndim, rate) == (n, 1, 24000)
    sf.write(path, np.zeros(0), 24000)
    with pytest.raises(ValueError):
        audio.prepare_audio(req, {})
    path.write_bytes(b"bad")
    assert tonik.run_headless(req) == 1


@pytest.mark.parametrize("volume, peak, clipped", [(0, 0, 0), (1, 0.8, 0), (1.5, 1, 2)])
def test_playback(volume, peak, clipped, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    player = audio.AudioPlayer(np.array([0.8, -0.8]), 24000, volume=volume)
    block = np.ones((4, 1))
    assert player.toggle_pause()
    player._audio_callback(block, 4)
    assert player.elapsed == 0
    assert not block.any()
    player.toggle_pause()
    player._audio_callback(block, 4)
    assert block.max() == pytest.approx(peak)
    assert player._clipped == clipped
    assert player.is_finished


def test_meter_matches_split():
    x = np.linspace(-0.2, 0.2, 1024, dtype=np.float32)
    player = audio.AudioPlayer(x, 24000)
    for data in (x, x[:53], x):
        rms = np.array([np.sqrt(np.mean(a*a)) for a in np.array_split(data, 18)])
        expected = player.get_levels()*0.45 + np.clip(rms*player._weights, 0.04, 1)*0.55
        player._update_levels(data)
        np.testing.assert_allclose(player.get_levels(), expected, atol=1e-6)


def test_uv_rollback(mocker):
    import tonik_update
    run = mocker.patch.object(tonik_update.subprocess, "run")
    mocker.patch.object(tonik_update.subprocess, "check_output", return_value="tonik 0.1")
    with pytest.raises(RuntimeError):
        tonik_update.replace_tool(["uv", "tool", "install", "project@v0.3"], "0.2")
    assert run.call_args.args[0][-1] == "project@v0.2"


def test_volume_persists(tmp_path, monkeypatch):
    monkeypatch.setattr(audio, "_config_path", lambda: tmp_path / "prefs")
    audio.save_volume(0.35)
    assert audio.load_volume() == 0.35


def test_scroll():
    assert ui.scroll_offset(100, 200, 1) == 0
    assert [ui.scroll_offset(500, 200, p) for p in (0, 0.5, 1)] == [0, 150, 300]


def test_private_and_drained(tmp_path, monkeypatch):
    log = tmp_path / "trace.jsonl"
    monkeypatch.setenv("TONIK_LOG_FILE", str(log))
    monkeypatch.setenv("TONIK_LOG_LEVEL", "DEBUG")
    tonik_log.configure("daemon")
    req = ipc.SpeechRequest("private phrase")
    tonik_log.event("audio", "test", req.request_id, text=req.text, path=str(log))
    tonik_log.finish()
    result = log.read_text(encoding="utf-8")
    assert req.text not in result
    assert "trace.jsonl" not in result
    assert "file" not in result
    assert json.loads(result.splitlines()[-1])["request_id"] == req.request_id


def test_unavailable_directory(tmp_path, monkeypatch):
    file = tmp_path / "file"
    file.touch()
    monkeypatch.setenv("TONIK_LOG_FILE", str(file / "trace"))
    tonik_log.configure("daemon")
    assert tonik_log.location() == "off"


def test_rollback(tmp_path):
    exe, new, mcp = [tmp_path / name for name in ("tonik", "new", "mcp")]
    exe.write_bytes(b"old")
    mcp.write_bytes(b"old-mcp")
    new.write_bytes(b"new")
    with pytest.raises(OSError):
        tonik._replace_binaries({exe: new, mcp: tmp_path / "missing"})
    assert exe.read_bytes() == b"old"
    assert mcp.read_bytes() == b"old-mcp"


@pytest.mark.parametrize("state,restart", [("idle", True), ("idle", False), ("off", True), ("working", True)])
def test_recovery(state, restart, mocker):
    mocker.patch.object(tonik, "query_remote_status", return_value={"state": state})
    mocker.patch.object(tonik, "_wait_for_daemon")
    stop = mocker.patch.object(tonik, "stop_remote_daemon")
    start = mocker.patch.object(tonik, "_spawn_detached_serve")
    with pytest.raises(RuntimeError):
        tonik._apply_update(mocker.Mock(side_effect=RuntimeError()), restart)
    assert stop.called == (state == "idle")
    assert start.called == (state == "idle" and restart)


@pytest.mark.parametrize("hz, interval", [(0, 17), (60, 17), (120, 8), (144, 7), (240, 4)])
def test_refresh_rate(hz, interval):
    assert ui.frame_interval(hz) == interval


def test_rotation_excludes_other_library_messages(tmp_path, monkeypatch):
    from loguru import logger

    monkeypatch.setattr(tonik_log, "_ROTATION", 1024)
    monkeypatch.setenv("TONIK_LOG_FILE", str(tmp_path / "events.jsonl"))
    tonik_log.configure("daemon")
    try:
        logger.info("external message must stay out")
        for i in range(24):
            tonik_log.event("audio", "ready", frames=i)
    finally:
        tonik_log.finish()
    files = list(tmp_path.glob("*.jsonl"))
    assert len(files) > 1
    rows = [json.loads(line) for path in files for line in path.read_text().splitlines()]
    assert len(rows) == 25
    assert {row["component"] for row in rows} == {"audio", "daemon"}


def test_release_lookup_failure_keeps_daemon(mocker):
    mocker.patch.object(tonik, "query_remote_status", return_value={"state": "idle"})
    mocker.patch.object(tonik, "_latest_github_release", side_effect=OSError())
    stop = mocker.patch.object(tonik, "stop_remote_daemon")
    with pytest.raises(tonik.typer.Exit):
        tonik.upgrade()
    stop.assert_not_called()


def test_version_and_catalog():
    import tomllib
    from pathlib import Path

    from packaging.version import Version

    import mcp_server
    import states

    meta = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    assert Version(tonik.APP_VERSION) == Version(meta["project"]["version"])
    assert [t.name for t in mcp_server.mcp._tool_manager.list_tools()] == ["speak", "play", "status"]
    assert audio.format_time(65) == "1:05"
    assert states.SynthesizingState().status_text("x") == "Preparing audio..."
    assert states.SpeakingState().status_text("hi") == "hi"
    assert "Paused" in states.PausedState().status_text("hi")
    assert states.ErrorState("boom").time_text(None) == "!"


def test_autostart_unicode(tmp_path, monkeypatch):
    fake = tmp_path / "mój тест" / "tonik.py"
    fake.parent.mkdir()
    (fake.parent / ".git").mkdir()
    monkeypatch.setattr(tonik, "__file__", str(fake))
    path, command = tonik._autostart_target(warm=True)
    assert tmp_path in path.parents
    assert str(fake) in command
    assert "serve --foreground --warm" in command
    tonik.autostart("install", warm=True)
    assert path.read_text(encoding="utf-8") == command
    tonik.autostart("uninstall")
    assert not path.exists()


def test_slow_storage_and_disk_error(tmp_path, monkeypatch, mocker):
    from threading import Event

    started, release = Event(), Event()
    monkeypatch.setenv("TONIK_LOG_FILE", str(tmp_path / "events.jsonl"))
    tonik_log.configure("daemon")

    def slow(*args):
        started.set()
        release.wait(5)
        raise OSError("no space")

    mocker.patch.object(tonik_log._writer, "log", side_effect=slow)
    try:
        tonik_log.event("audio", "test")
        assert started.wait(1)
        for i in range(500):
            tonik_log.event("audio", "frame_count", frames=i)
        assert tonik_log._pending.full()
    finally:
        release.set()
        tonik_log.finish()


def test_frozen_asset_missing(tmp_path):
    with pytest.raises(KeyError):
        tonik._stage_binaries({"assets": []}, tmp_path)


def test_log_flushed_on_process_exit(tmp_path):
    import os
    import subprocess
    import sys

    path = tmp_path / "exit.jsonl"
    subprocess.run(
        [sys.executable, "-c", "import tonik_log as log; log.configure('daemon'); log.event('daemon','shutdown')"],
        env=dict(os.environ, TONIK_LOG_FILE=str(path)),
        check=True,
        timeout=15,
    )
    assert json.loads(path.read_text().splitlines()[-1])["event"] == "shutdown"
