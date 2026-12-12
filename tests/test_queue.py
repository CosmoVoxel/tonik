import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

import ui
from ipc import SpeechRequest


@pytest.fixture
def pill(mocker):
    for name in ("SpeechQueueServer", "SynthWorker", "AudioPlayer"):
        mocker.patch.object(ui, name)
    mocker.patch.object(ui.TonikPill, "_slide_in")
    mocker.patch.object(ui.TonikPill, "_slide_out")
    ui.SynthWorker.side_effect = lambda req, cache: mocker.Mock(
        request=req, result=ui.AudioPlayer.return_value, error=None
    )
    ui.AudioPlayer.return_value.get_levels.return_value = ui.np.zeros(18)
    ui.AudioPlayer.return_value.progress = 1.0
    window = ui.TonikPill(daemon=True)
    yield window
    window.dismiss()


def test_cancel_during_error(pill):
    pill.enqueue(SpeechRequest("A"))
    pill._worker.error = ValueError()
    pill._worker_finished()
    assert pill._advance.interval() == 2600
    assert pill._advance.isActive()
    pill.dismiss()
    pill.enqueue(SpeechRequest("B"))
    pill.enqueue(SpeechRequest("C"))
    assert not pill._advance.isActive()
    assert pill.status_dict()["queued"] == 1
    for text in ("B", "C"):
        assert pill._snippet == text
        pill._worker_finished()
        pill._player.is_finished = True
        pill._on_tick()
        assert pill._advance.interval() == 220
        pill._advance.timeout.emit()
    assert pill.status_dict()["state"] == "idle"
    assert ui.AudioPlayer.return_value.start.call_count == 2


@pytest.mark.parametrize("error", [None, RuntimeError()])
def test_late_worker_is_ignored(pill, error):
    pill.enqueue(SpeechRequest("A"))
    old = pill._worker
    old.error = error
    pill.dismiss()
    pill.enqueue(SpeechRequest("B"))
    assert pill._worker is old
    pill._worker_finished()
    ui.AudioPlayer.return_value.start.assert_not_called()
    assert pill._snippet == "B"
    assert pill._worker is not old


def test_space_toggles_pause(pill):
    pill.enqueue(SpeechRequest("A"))
    pill._worker_finished()
    pill._player.toggle_pause.side_effect = (True, False)
    for expected in (ui.PausedState, ui.SpeakingState):
        QTest.keyClick(pill, Qt.Key.Key_Space)
        assert isinstance(pill._state, expected)


def test_cancel_after_playback(pill):
    pill.enqueue(SpeechRequest("A"))
    pill._worker_finished()
    pill._player.is_finished = True
    pill._on_tick()
    pill.dismiss()
    assert not pill._advance.isActive()
    assert not pill._tick.isActive()


def test_classic_background_has_clear_corners(pill):
    image = pill.grab().toImage()
    scale = pill.devicePixelRatioF()
    assert image.pixelColor(round(120 * scale), round(25 * scale)).getRgb() == (10, 10, 10, 255)
    assert image.pixelColor(0, 0).alpha() == 0


def test_pause_preserves_long_text(pill):
    pill.enqueue(SpeechRequest("The long text stays put when paused. " * 4))
    pill._worker_finished()
    pill._progress = 0.48
    pill._player.toggle_pause.return_value = True
    pill._player.elapsed = 1
    pill._player.duration = 2
    before = pill.grab().toImage()
    QTest.keyClick(pill, Qt.Key.Key_Space)
    after = pill.grab().toImage()
    scale = pill.devicePixelRatioF()
    region = [round(x * scale) for x in (136, 10, 224, 18)]
    assert before.copy(*region) == after.copy(*region)
