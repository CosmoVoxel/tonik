"""State pattern hierarchy for the Tonik bottom-pill UI."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from typing import Optional

import numpy as np
from PySide6.QtGui import QColor

from audio import AudioPlayer, format_time


class PillState(ABC):
    """Abstract base state for TonikPill visual and playback behavior."""

    waveform_alpha: int = 130

    @abstractmethod
    def dot_color(self, phase: float) -> QColor:
        """Return indicator dot color."""

    @abstractmethod
    def status_text(self, snippet: str) -> str:
        """Return primary status line."""

    @abstractmethod
    def next_levels(self, current: np.ndarray, phase: float, player: Optional[AudioPlayer]) -> np.ndarray:
        """Compute next waveform bar levels."""

    def progress(self, player: Optional[AudioPlayer]) -> float:
        return player.progress if player else 0.0

    def time_text(self, player: Optional[AudioPlayer]) -> str:
        if not player:
            return "--:--"
        return f"{format_time(player.elapsed)} / {format_time(player.duration)}"


class SynthesizingState(PillState):
    """Model is generating speech audio."""

    waveform_alpha = 130

    def dot_color(self, _phase: float) -> QColor:
        return QColor("#737373")

    def status_text(self, _snippet: str) -> str:
        return "Preparing audio..."

    def next_levels(self, current: np.ndarray, phase: float, _player: Optional[AudioPlayer]) -> np.ndarray:
        idx = np.arange(len(current), dtype=np.float32)
        return 0.14 + 0.14 * np.sin(phase + idx * 0.42)

    def progress(self, _player: Optional[AudioPlayer]) -> float:
        return 0.0


class SpeakingState(PillState):
    """Audio is actively playing."""

    waveform_alpha = 235

    def dot_color(self, phase: float) -> QColor:
        color = QColor("#EF4444")
        color.setAlpha(int(175 + 80 * (0.5 + 0.5 * math.sin(phase * 1.4))))
        return color

    def status_text(self, snippet: str) -> str:
        return snippet

    def next_levels(self, current: np.ndarray, _phase: float, player: Optional[AudioPlayer]) -> np.ndarray:
        return player.get_levels() if player else current


class PausedState(PillState):
    """Playback is paused by user."""

    waveform_alpha = 140

    def dot_color(self, _phase: float) -> QColor:
        return QColor("#A3A3A3")

    def status_text(self, snippet: str) -> str:
        return f"Paused — {snippet}"

    def next_levels(self, current: np.ndarray, _phase: float, _player: Optional[AudioPlayer]) -> np.ndarray:
        return current * 0.85 + 0.04 * 0.15


class ErrorState(PillState):
    """Synthesis or playback failed."""

    waveform_alpha = 80

    def __init__(self, message: str) -> None:
        self.message = message

    def dot_color(self, _phase: float) -> QColor:
        return QColor("#EF4444")

    def status_text(self, _snippet: str) -> str:
        return f"Error: {self.message}"

    def next_levels(self, current: np.ndarray, _phase: float, _player: Optional[AudioPlayer]) -> np.ndarray:
        return np.full_like(current, 0.06)

    def progress(self, _player: Optional[AudioPlayer]) -> float:
        return 0.0

    def time_text(self, _player: Optional[AudioPlayer]) -> str:
        return "!"
