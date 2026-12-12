"""Minimal Windows bottom-pill UI with daemon (idle/working) and FIFO queue."""

from __future__ import annotations

import html
import os
import sys
import time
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
    Slot,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QApplication, QWidget

from audio import AudioPlayer, prepare_audio
from ipc import SpeechQueueServer, SpeechRequest, try_enqueue_remote
from states import ErrorState, PausedState, PillState, SpeakingState, SynthesizingState
from tonik_log import event as log_event
from tonik_log import location


class SynthWorker(QThread):
    """Deliver one outcome through QThread.finished on the GUI thread."""

    def __init__(self, request: SpeechRequest, tts_cache: dict) -> None:
        super().__init__()
        self.request = request
        self._tts_cache = tts_cache
        self.error = self.result = None

    def run(self):
        try:
            req = self.request
            samples, rate = prepare_audio(req, self._tts_cache)
            self.result = AudioPlayer(
                samples, rate, device=req.device, volume=req.volume, request_id=req.request_id
            )
        except Exception as exc:
            self.error = exc


def _icon_path() -> Optional[Path]:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    p = base / "assets" / "icon.png"
    return p if p.is_file() else None


def frame_interval(refresh):
    # WSLg sometimes reports zero or a nominal refresh rate.
    return max(4, round(1000 / max(60.0, refresh)))


def scroll_offset(span, width, progress):
    return max(0, span - width) * min(1.0, max(0.0, (progress - 0.06) / 0.88))


class TonikPill(QWidget):
    """Frameless bottom-center black/red/white audio pill with FIFO queue."""

    def __init__(self, initial: Optional[SpeechRequest] = None, daemon: bool = False) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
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
        self._current = None
        self.exit_code = 0
        self._on_done = None
        self._animation = QPropertyAnimation(self, b"pos", self)
        self._animation.finished.connect(self._animation_done)
        self._advance = QTimer(self)
        self._advance.setSingleShot(True)
        self._advance.timeout.connect(self._start_next)
        self._reduced = os.getenv("TONIK_REDUCED_MOTION", "0") == "1"
        self._motion = not self._reduced and not QGuiApplication.platformName().startswith("wayland")
        self.setWindowTitle("Tonik")
        log_event("ui", "display", backend=QGuiApplication.platformName())
        self._exiting = False

        self._server = SpeechQueueServer(self.enqueue, self.status_dict, self.shutdown, self._set_live_volume)
        self._tick = QTimer(self)
        self._tick.setTimerType(Qt.TimerType.PreciseTimer)
        self._tick.setInterval(frame_interval(self.screen().refreshRate()))
        self._last_frame = time.monotonic()
        self._scroll_width = 0.0
        self._text_cache = None
        self._progress = 0.0
        self._tick.timeout.connect(self._on_tick)
        self.winId()
        self.windowHandle().screenChanged.connect(self._screen_changed)

        if self._queue:
            self._start_next()

    def _screen_changed(self, screen):
        if screen is not None:
            self._tick.setInterval(frame_interval(screen.refreshRate()))

    def status_dict(self) -> dict:
        return {
            "state": "working" if self._working else "idle",
            "queued": len(self._queue),
            "backend": QGuiApplication.platformName(),
            "diagnostics": location(),
        }

    def enqueue(self, req: SpeechRequest) -> None:
        if self._exiting:
            raise RuntimeError("Closing")
        self._queue.append(req)
        log_event("queue", "enqueue", req.request_id, count=len(self._queue))
        if not self._working:
            self._start_next()
        else:
            self.update()

    def _set_live_volume(self, volume: float) -> None:
        if self._player is not None:
            self._player.set_volume(volume)

    def _start_next(self) -> None:
        self._advance.stop()
        if self._player is not None:
            self._player.stop()
            self._player = None
        if not self._queue:
            self._finish_batch()
            return
        req = self._queue.popleft()
        self._current = req
        self._progress = 0.0
        self._scroll_width = 0.0
        self._text_cache = None
        log_event("queue", "dequeue", req.request_id, count=len(self._queue))
        self._snippet = Path(req.audio_path).name if req.audio_path else " ".join(req.text.split())
        self.setToolTip("<qt>" + html.escape(self._snippet) + "</qt>")
        self.setAccessibleName(self._snippet)
        self._state = SynthesizingState()
        if not self._working:
            self._working = True
            self._last_frame = time.monotonic()
            self._tick.start()
            self._slide_in()
        if self._worker is None:
            self._prepare()

    def _prepare(self):
        self._worker = SynthWorker(self._current, self._tts_cache)
        self._worker.finished.connect(self._worker_finished)
        self._worker.start()

    @Slot()
    def _worker_finished(self):
        worker, self._worker = self._worker, None
        worker.wait()
        worker.deleteLater()
        if self._exiting:
            QApplication.exit(0)
            return
        if worker.request is not self._current:
            log_event("queue", "stale_result", worker.request.request_id)
            if self._current:
                self._prepare()
            return
        req = self._current
        try:
            if worker.error:
                raise worker.error
            self._player = worker.result
            self._player.start()
            self._state = SpeakingState()
            log_event("ui", "speaking", req.request_id)
        except Exception as exc:
            if self._player:
                self._player.stop()
                self._player = None
            log_event("ui", "failed", req.request_id, error=type(exc).__name__, level="ERROR")
            self._state = ErrorState("Cannot play audio" if req.audio_path else "Speech unavailable")
            self._advance.start(2600)
            if not self._daemon:
                self.exit_code = 1

    def _clear(self):
        self._advance.stop()
        self._tick.stop()
        self._working = False
        self._queue.clear()
        self._current = None
        if self._player is not None:
            self._player.stop()
            self._player = None

    def _finish_batch(self):
        self._clear()
        if self._daemon:
            self._slide_out(self.hide)
        else:
            self.shutdown()

    def dismiss(self):
        if self._current:
            log_event("queue", "cancel", self._current.request_id, count=len(self._queue))
        self._finish_batch()

    def shutdown(self):
        if self._exiting:
            return
        self._exiting = True
        self._clear()
        self._server.close()
        log_event("daemon", "shutdown")
        if self._worker is not None:
            self.hide()
        elif self.isVisible():
            self._slide_out(lambda: QApplication.exit(0))
        else:
            QApplication.quit()

    def closeEvent(self, e):
        if self._exiting:
            e.accept()
            return
        e.ignore()
        self.dismiss()

    def _slide_in(self):
        avail = QGuiApplication.primaryScreen().availableGeometry()
        end = QPoint(avail.center().x() - self.width() // 2, avail.bottom() - self.height() - 17)
        self._animation.stop()
        if self._motion:
            self.move(end + QPoint(0, 44))
        else:
            self.move(end)
        self.show()
        if self._motion:
            self._animate(end, 240, QEasingCurve.Type.OutCubic)

    def _slide_out(self, on_done):
        self._animation.stop()
        if not self._motion:
            on_done()
            return
        self._animate(self.pos() + QPoint(0, 36), 190, QEasingCurve.Type.InCubic, on_done)

    def _animate(self, end, duration, curve, on_done=None):
        self._animation.setStartValue(self.pos())
        self._animation.setEndValue(end)
        self._animation.setDuration(duration)
        self._animation.setEasingCurve(curve)
        self._on_done = on_done
        self._animation.start()

    def _animation_done(self):
        if self._on_done:
            self._on_done()

    def _on_tick(self):
        now = time.monotonic()
        dt = min(0.1, now - self._last_frame)
        self._last_frame = now
        self._phase += dt * 5.33
        levels = self._state.next_levels(self._levels, self._phase, self._player)
        if isinstance(self._state, SpeakingState):
            self._levels += (levels - self._levels) * min(1.0, dt * 24)
            # Interpolate between audio callbacks while following the playback clock.
            target = self._player.progress
            self._scroll_width = min(24.0, self._scroll_width + dt * 96) if self._queue else 0.0
            if self._player.is_finished:
                self._progress = 1.0
            elif self._player.duration > 0:
                delta = dt / self._player.duration
                self._progress = min(
                    target, self._progress + delta + max(0, target - self._progress - 2 * delta) * 0.2
                )
        else:
            self._levels = levels
        if isinstance(self._state, SpeakingState) and self._player.is_finished and not self._advance.isActive():
            self._advance.start(220)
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
            log_event("ui", "paused" if paused else "resumed", self._current.request_id)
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
        text = self._state.status_text(self._snippet)
        metrics = painter.fontMetrics()
        if isinstance(self._state, PausedState) and metrics.horizontalAdvance(text) > content_w:
            text = self._snippet
        width = content_w
        viewport = QRectF(content_x, 10.0, width, 18.0)
        align = Qt.AlignmentFlag
        color = QColor("#F5F5F5")
        painter.save()
        painter.setClipRect(viewport)
        if self._reduced or not self._player:
            text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(width))
        span = metrics.horizontalAdvance(text)
        shift = scroll_offset(span, width + badge_w - self._scroll_width, self._progress)
        if span > width and span < 16000:
            # Cache a 2x strip to retain fractional horizontal movement on low-DPI screens.
            if self._text_cache is None or self._text_cache[0] != text:
                strip = QImage((span + 4) * 2, 36, QImage.Format.Format_ARGB32_Premultiplied)
                strip.fill(Qt.GlobalColor.transparent)
                canvas = QPainter(strip)
                canvas.scale(2, 2)
                canvas.setFont(painter.font())
                canvas.setPen(color)
                canvas.drawText(QRectF(0, 0, span + 4, 18), align.AlignLeft | align.AlignVCenter, text)
                canvas.end()
                self._text_cache = (text, strip)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(viewport, self._text_cache[1], QRectF(shift * 2, 0, width * 2, 36))
        else:
            painter.drawText(
                QRectF(content_x - shift, 10, max(width, span + 2), 18),
                align.AlignLeft | align.AlignVCenter,
                text,
            )
        painter.restore()

        if self._queue:
            painter.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
            painter.setPen(QColor("#EF4444"))
            painter.drawText(
                QRectF(content_x + content_w + 2.0, 10.0, 22.0, 18.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"+{len(self._queue)}",
            )

        painter.setFont(QFont("Consolas", 8))
        time_text = self._state.time_text(self._player)
        time_width = max(58, painter.fontMetrics().horizontalAdvance(time_text) + 2)
        track_w = max(40.0, self.width() - content_x - 56.0 - time_width)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#262626"))
        painter.drawRoundedRect(QRectF(content_x, 35.0, track_w, 3.0), 1.5, 1.5)
        progress = self._progress
        if progress > 0.0:
            painter.setBrush(QColor("#EF4444"))
            painter.drawRoundedRect(QRectF(content_x, 35.0, max(3.0, track_w * progress), 3.0), 1.5, 1.5)

        painter.setPen(QColor("#A3A3A3"))
        painter.drawText(
            QRectF(content_x + track_w + 6.0, 28.0, time_width, 16.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            time_text,
        )

    def _draw_close_button(self, painter: QPainter) -> None:
        cr = self._close_rect()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#EF4444") if self._close_hover else QColor(239, 68, 68, 28))
        painter.drawEllipse(cr)

        x_color = QColor("#FFFFFF") if self._close_hover else QColor("#EF4444")
        painter.setPen(QPen(x_color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        pad = 7.5
        painter.drawLine(
            QPoint(int(cr.left() + pad), int(cr.top() + pad)),
            QPoint(int(cr.right() - pad), int(cr.bottom() - pad)),
        )
        painter.drawLine(
            QPoint(int(cr.right() - pad), int(cr.top() + pad)),
            QPoint(int(cr.left() + pad), int(cr.bottom() - pad)),
        )


def show_or_enqueue(req: SpeechRequest) -> int:
    """Enqueue onto a running TonikPill if present, otherwise start one."""
    qt_app = QApplication.instance() or QApplication(sys.argv)
    if icon := _icon_path():
        qt_app.setWindowIcon(QIcon(str(icon)))
    if try_enqueue_remote(req):
        return 0
    _pill = TonikPill(initial=req, daemon=False)
    qt_app.setQuitOnLastWindowClosed(False)
    code = qt_app.exec()
    return code or _pill.exit_code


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
