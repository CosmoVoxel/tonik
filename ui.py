"""Minimal Windows bottom-pill UI with daemon (idle/working) and FIFO queue."""

from __future__ import annotations

import sys
from collections import deque
from pathlib import Path
from typing import Optional

import numpy as np
from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRectF,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget

from audio import AudioPlayer, detect_language, load_volume
from ipc import SpeechQueueServer, SpeechRequest, try_enqueue_remote
from states import ErrorState, PausedState, PillState, SpeakingState, SynthesizingState


class SynthWorker(QThread):
    """Synthesizes a SpeechRequest off the UI thread."""

    ready = Signal(object, int)
    failed = Signal(str)

    def __init__(self, request: SpeechRequest, tts_cache: dict) -> None:
        super().__init__()
        self._req = request
        self._tts_cache = tts_cache

    def run(self) -> None:
        try:
            if self._req.audio_path:
                import soundfile as sf

                wav, sr = sf.read(self._req.audio_path, dtype="float32", always_2d=False)
                if getattr(wav, "ndim", 1) > 1:
                    wav = wav.mean(axis=1)
                self.ready.emit(wav, int(sr))
                return

            from supertonic import TTS

            tts = self._tts_cache.get(self._req.model)
            if tts is None:
                tts = TTS(model=self._req.model, auto_download=True)
                self._tts_cache[self._req.model] = tts

            style = tts.get_voice_style(voice_name=self._req.voice)
            wav, _ = tts.synthesize(
                text=self._req.text,
                voice_style=style,
                total_steps=self._req.steps,
                speed=self._req.speed,
                lang=self._req.lang or detect_language(self._req.text),
            )
            if self._req.save:
                tts.save_audio(wav, self._req.save)
            self.ready.emit(wav, int(tts.sample_rate))
        except Exception as exc:
            self.failed.emit(str(exc))


def _icon_path() -> Optional[Path]:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    p = base / "assets" / "icon.png"
    return p if p.is_file() else None


class TonikPill(QWidget):
    """Frameless bottom-center black/red/white audio pill with FIFO queue."""

    def __init__(self, initial: Optional[SpeechRequest] = None, daemon: bool = False) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(420, 58)
        self.setMouseTracking(True)
        if icon := _icon_path():
            self.setWindowIcon(QIcon(str(icon)))

        self._daemon = daemon
        self._tts_cache: dict = {}
        self._queue: deque[SpeechRequest] = deque([initial] if initial else [])
        self._state: PillState = SynthesizingState()
        self._snippet = ""
        self._levels = np.full(18, 0.12, dtype=np.float32)
        self._phase = 0.0
        self._player: Optional[AudioPlayer] = None
        self._worker: Optional[SynthWorker] = None
        self._close_hover = False
        self._drag_offset: Optional[QPoint] = None
        self._working = False
        self._advancing = False
        self._exiting = False

        self._server = SpeechQueueServer(self.enqueue, self.status_dict, self.shutdown, self._set_live_volume)
        self._tick = QTimer(self)
        self._tick.setInterval(30)
        self._tick.timeout.connect(self._on_tick)

        if self._queue:
            self._start_next()

    def status_dict(self) -> dict:
        return {"state": "working" if self._working else "idle", "queued": len(self._queue)}

    def enqueue(self, req: SpeechRequest) -> None:
        if self._exiting:
            return
        self._queue.append(req)
        if not self._working:
            self._start_next()
        else:
            self.update()

    def _set_live_volume(self, volume: float) -> None:
        if self._player is not None:
            self._player.set_volume(volume)

    def _start_next(self) -> None:
        if not self._queue:
            self._finish_batch()
            return

        req = self._queue.popleft()
        self._advancing = False
        self._snippet = Path(req.audio_path).name if req.audio_path else " ".join(req.text.split())
        self._state = SynthesizingState()

        if self._player is not None:
            self._player.stop()
            self._player = None

        if not self._working:
            self._working = True
            self._tick.start()
            self._slide_in()

        self._worker = SynthWorker(req, self._tts_cache)
        self._worker.ready.connect(lambda wav, sr: self._on_audio_ready(wav, sr, req.device, req.volume))
        self._worker.failed.connect(self._on_synth_failed)
        self._worker.start()

    def _finish_batch(self) -> None:
        self._working = False
        self._tick.stop()
        if self._player is not None:
            self._player.stop()
            self._player = None

        if self._daemon:
            self._slide_out(self.hide)
        else:
            self.shutdown()

    def dismiss(self) -> None:
        """Stop current playback and clear queue; stay idle in daemon mode."""
        self._queue.clear()
        self._finish_batch()

    def shutdown(self) -> None:
        """Stop server and exit the Qt application."""
        if self._exiting:
            return
        self._exiting = True
        self._queue.clear()
        self._tick.stop()
        self._server.close()
        if self._player is not None:
            self._player.stop()
        if self.isVisible():
            self._slide_out(QApplication.quit)
        else:
            QApplication.quit()

    def _slide_in(self) -> None:
        avail = QGuiApplication.primaryScreen().availableGeometry()
        end_pos = QPoint(
            avail.x() + (avail.width() - self.width()) // 2,
            avail.y() + avail.height() - self.height() - 18,
        )
        start_pos = QPoint(end_pos.x(), end_pos.y() + 44)
        self.move(start_pos)
        self.setWindowOpacity(0.0)
        self.show()
        self._animate_move_opacity(start_pos, end_pos, 0.0, 1.0, 240, QEasingCurve.Type.OutCubic)

    def _slide_out(self, on_done) -> None:
        start_pos = self.pos()
        end_pos = QPoint(start_pos.x(), start_pos.y() + 36)
        self._animate_move_opacity(
            start_pos, end_pos, self.windowOpacity(), 0.0, 190, QEasingCurve.Type.InCubic, on_done
        )

    def _animate_move_opacity(
        self, start_pos, end_pos, start_op, end_op, duration_ms, curve, on_done=None
    ) -> None:
        self._anim_pos = QPropertyAnimation(self, b"pos", self)
        self._anim_pos.setDuration(duration_ms)
        self._anim_pos.setStartValue(start_pos)
        self._anim_pos.setEndValue(end_pos)
        self._anim_pos.setEasingCurve(curve)

        self._anim_op = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim_op.setDuration(duration_ms)
        self._anim_op.setStartValue(start_op)
        self._anim_op.setEndValue(end_op)
        if on_done is not None:
            self._anim_op.finished.connect(on_done)

        self._anim_pos.start()
        self._anim_op.start()

    def _on_audio_ready(
        self, wav: np.ndarray, sample_rate: int, device: Optional[int], volume: Optional[float]
    ) -> None:
        if not self._working or self._exiting:
            return
        try:
            vol = load_volume() if volume is None else volume
            self._player = AudioPlayer(wav, sample_rate, device=device, volume=vol)
            self._player.start()
            self._state = SpeakingState()
        except Exception as exc:
            self._on_synth_failed(str(exc))

    def _on_synth_failed(self, msg: str) -> None:
        self._state = ErrorState(msg)
        QTimer.singleShot(2600, self._start_next)

    def _on_tick(self) -> None:
        self._phase += 0.16
        self._levels = self._state.next_levels(self._levels, self._phase, self._player)
        if (
            isinstance(self._state, SpeakingState)
            and self._player is not None
            and self._player.is_finished
            and not self._advancing
        ):
            self._advancing = True
            QTimer.singleShot(220, self._start_next)
        self.update()

    def _close_rect(self) -> QRectF:
        return QRectF(self.width() - 38, (self.height() - 24) / 2, 24, 24)

    def mouseMoveEvent(self, event) -> None:
        hover = self._close_rect().contains(event.position())
        if hover != self._close_hover:
            self._close_hover = hover
            self.setCursor(Qt.CursorShape.PointingHandCursor if hover else Qt.CursorShape.ArrowCursor)
            self.update()
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._close_rect().contains(event.position()):
                self.dismiss()
                return
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseReleaseEvent(self, _event) -> None:
        self._drag_offset = None

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
        elif event.key() == Qt.Key.Key_Space and self._player is not None:
            paused = self._player.toggle_pause()
            self._state = PausedState() if paused else SpeakingState()
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._draw_background(painter)
        self._draw_dot(painter)
        content_x = self._draw_waveform(painter)
        self._draw_content(painter, content_x)
        self._draw_close_button(painter)

    def _draw_background(self, painter: QPainter) -> None:
        path = QPainterPath()
        path.addRoundedRect(QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0), 22.0, 22.0)
        painter.fillPath(path, QColor("#0A0A0A"))
        painter.setPen(QPen(QColor("#242424"), 1.0))
        painter.drawPath(path)

    def _draw_dot(self, painter: QPainter) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._state.dot_color(self._phase))
        painter.drawEllipse(QRectF(16.0, (self.height() - 7.0) / 2.0, 7.0, 7.0))

    def _draw_waveform(self, painter: QPainter) -> float:
        bar_x0, bar_w, bar_gap, max_h, cy = 33.0, 2.5, 2.5, 24.0, self.height() / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, self._state.waveform_alpha))
        for i, lvl in enumerate(self._levels):
            bh = max(3.0, float(lvl) * max_h)
            painter.drawRoundedRect(QRectF(bar_x0 + i * (bar_w + bar_gap), cy - bh / 2.0, bar_w, bh), 1.2, 1.2)
        return bar_x0 + len(self._levels) * (bar_w + bar_gap) + 12.0

    def _draw_content(self, painter: QPainter, content_x: float) -> None:
        badge_w = 24.0 if self._queue else 0.0
        content_w = self.width() - content_x - 50.0 - badge_w

        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Medium))
        painter.setPen(QColor("#F5F5F5"))
        elided = painter.fontMetrics().elidedText(
            self._state.status_text(self._snippet), Qt.TextElideMode.ElideRight, int(content_w)
        )
        painter.drawText(
            QRectF(content_x, 10.0, content_w, 18.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided,
        )

        if self._queue:
            painter.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
            painter.setPen(QColor("#EF4444"))
            painter.drawText(
                QRectF(content_x + content_w + 2.0, 10.0, 22.0, 18.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"+{len(self._queue)}",
            )

        track_w = max(40.0, self.width() - content_x - 50.0 - 64.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#262626"))
        painter.drawRoundedRect(QRectF(content_x, 35.0, track_w, 3.0), 1.5, 1.5)
        progress = self._state.progress(self._player)
        if progress > 0.0:
            painter.setBrush(QColor("#EF4444"))
            painter.drawRoundedRect(QRectF(content_x, 35.0, max(3.0, track_w * progress), 3.0), 1.5, 1.5)

        painter.setFont(QFont("Consolas", 8))
        painter.setPen(QColor("#A3A3A3"))
        painter.drawText(
            QRectF(content_x + track_w + 6.0, 28.0, 58.0, 16.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            self._state.time_text(self._player),
        )

    def _draw_close_button(self, painter: QPainter) -> None:
        cr = self._close_rect()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#EF4444") if self._close_hover else QColor(239, 68, 68, 28))
        painter.drawEllipse(cr)

        x_color = QColor("#FFFFFF") if self._close_hover else QColor("#EF4444")
        painter.setPen(QPen(x_color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        pad = 7.5
        painter.drawLine(QPoint(int(cr.left() + pad), int(cr.top() + pad)), QPoint(int(cr.right() - pad), int(cr.bottom() - pad)))
        painter.drawLine(QPoint(int(cr.right() - pad), int(cr.top() + pad)), QPoint(int(cr.left() + pad), int(cr.bottom() - pad)))


def show_or_enqueue(req: SpeechRequest) -> int:
    """Enqueue onto a running TonikPill if present, otherwise start one."""
    qt_app = QApplication.instance() or QApplication(sys.argv)
    if icon := _icon_path():
        qt_app.setWindowIcon(QIcon(str(icon)))
    if try_enqueue_remote(req):
        return 0
    _pill = TonikPill(initial=req, daemon=False)
    return qt_app.exec()


def run_daemon(warm: bool = False, model: str = "supertonic-3", voice: str = "M1") -> int:
    """Run tonik in idle/working daemon mode on the current desktop."""
    qt_app = QApplication.instance() or QApplication(sys.argv)
    if icon := _icon_path():
        qt_app.setWindowIcon(QIcon(str(icon)))
    qt_app.setQuitOnLastWindowClosed(False)
    pill = TonikPill(initial=None, daemon=True)
    if warm:
        from supertonic import TTS

        tts = TTS(model=model, auto_download=True)
        _ = tts.get_voice_style(voice_name=voice)
        pill._tts_cache[model] = tts
    return qt_app.exec()
