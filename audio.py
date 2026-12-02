"""Audio playback and text-language helpers for tonik."""

from __future__ import annotations

import re
import threading
from typing import Optional

import numpy as np


def detect_language(text: str) -> str:
    """Pick a Supertonic language code from script characters."""
    if re.search(r"[\u0400-\u04FF]", text):
        return "uk" if re.search(r"[іїєґІЇЄҐ]", text) else "ru"
    if re.search(r"[\u3040-\u30FF]", text):
        return "ja"
    if re.search(r"[\uAC00-\uD7AF]", text):
        return "ko"
    if re.search(r"[\u0600-\u06FF]", text):
        return "ar"
    return "en"


def format_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


class AudioPlayer:
    """Thread-safe sounddevice player with real-time bar level metering."""

    def __init__(self, samples: np.ndarray, sample_rate: int, device: Optional[int] = None) -> None:
        import sounddevice as sd

        self._sd = sd
        self.samples = self._normalize(samples)
        self.sample_rate = int(sample_rate)
        self.total_frames = int(self.samples.shape[0])
        self.device = device

        self._lock = threading.Lock()
        self._cursor = 0
        self._paused = False
        self._stopped = False
        self._finished = False
        self._levels = np.zeros(18, dtype=np.float32)
        self._stream: Optional[sd.OutputStream] = None

    @staticmethod
    def _normalize(samples: np.ndarray) -> np.ndarray:
        arr = np.asarray(samples, dtype=np.float32).squeeze()
        if arr.ndim > 1:
            arr = arr.mean(axis=0)
        peak = float(np.max(np.abs(arr))) if arr.size else 0.0
        return arr * (0.95 / peak) if peak > 0.99 else arr

    @property
    def duration(self) -> float:
        return self.total_frames / float(self.sample_rate) if self.sample_rate else 0.0

    @property
    def elapsed(self) -> float:
        with self._lock:
            return self._cursor / float(self.sample_rate) if self.sample_rate else 0.0

    @property
    def progress(self) -> float:
        if self.total_frames <= 0:
            return 1.0
        with self._lock:
            return min(1.0, self._cursor / float(self.total_frames))

    @property
    def is_finished(self) -> bool:
        with self._lock:
            return self._finished

    def toggle_pause(self) -> bool:
        with self._lock:
            self._paused = not self._paused
            return self._paused

    def get_levels(self) -> np.ndarray:
        with self._lock:
            return self._levels.copy()

    def start(self) -> None:
        self._stream = self._sd.OutputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            device=self.device,
            blocksize=1024,
            callback=self._audio_callback,
        )
        self._stream.start()

    def _audio_callback(self, outdata: np.ndarray, frames: int, _time_info, _status) -> None:
        with self._lock:
            if self._stopped or self._finished:
                outdata.fill(0)
                raise self._sd.CallbackStop()
            if self._paused:
                outdata.fill(0)
                self._levels *= 0.75
                return

            end = min(self._cursor + frames, self.total_frames)
            chunk_len = end - self._cursor
            if chunk_len <= 0:
                outdata.fill(0)
                self._finished = True
                self._levels *= 0.5
                raise self._sd.CallbackStop()

            chunk = self.samples[self._cursor : end]
            outdata[:chunk_len, 0] = chunk
            if chunk_len < frames:
                outdata[chunk_len:, 0] = 0.0
            self._cursor = end
            self._update_levels(chunk)
            if self._cursor >= self.total_frames:
                self._finished = True

    def _update_levels(self, chunk: np.ndarray) -> None:
        bars = len(self._levels)
        if chunk.size < bars:
            rms = float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0
            target = np.full(bars, min(1.0, rms * 4.5), dtype=np.float32)
        else:
            slices = np.array_split(chunk, bars)
            raw = np.array(
                [float(np.sqrt(np.mean(s * s))) if s.size else 0.0 for s in slices],
                dtype=np.float32,
            )
            pos = np.linspace(-1.0, 1.0, bars, dtype=np.float32)
            target = np.clip(raw * 5.2 * (1.0 - 0.25 * (pos * pos)), 0.04, 1.0)
        self._levels = self._levels * 0.45 + target * 0.55

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
