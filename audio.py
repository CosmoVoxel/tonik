"""Audio playback, LUFS loudness normalization, and volume config for tonik."""

from __future__ import annotations

import json
import math
import os
import re
import sys
import threading
from pathlib import Path
from typing import Optional

import numpy as np


def _config_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "tonik" / "config.json"


def clamp_volume(volume: float) -> float:
    return round(max(0.0, min(1.5, float(volume))), 2)


def load_volume() -> float:
    """Return saved output volume multiplier (0.0 to 1.5, default 1.0)."""
    path = _config_path()
    if not path.exists():
        return 1.0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return clamp_volume(data.get("volume", 1.0))
    except Exception:
        return 1.0


def save_volume(volume: float) -> float:
    """Persist output volume multiplier and return clamped value."""
    vol = clamp_volume(volume)
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["volume"] = vol
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return vol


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


def normalize_loudness(samples: np.ndarray, sample_rate: int, target_lufs: float = -16.0) -> np.ndarray:
    """Normalize speech loudness using pyloudnorm (ITU-R BS.1770-4) with -1 dBFS peak ceiling."""
    import pyloudnorm as pyln

    arr = np.asarray(samples, dtype=np.float32).squeeze()
    if arr.ndim > 1:
        arr = arr.mean(axis=0)
    if not arr.size or float(np.max(np.abs(arr))) < 1e-6:
        return arr

    # Meter requires > 0.4s of audio; fall back to peak normalization for tiny clips.
    if arr.shape[0] > int(sample_rate * 0.45):
        loudness = pyln.Meter(int(sample_rate)).integrated_loudness(arr)
        if math.isfinite(loudness):
            arr = pyln.normalize.loudness(arr, loudness, target_lufs)

    if float(np.max(np.abs(arr))) > 0.891:  # -1.0 dBFS ceiling
        arr = pyln.normalize.peak(arr, -1.0)
    return np.asarray(arr, dtype=np.float32)


class AudioPlayer:
    """Thread-safe sounddevice player with real-time bar level metering."""

    def __init__(
        self,
        samples: np.ndarray,
        sample_rate: int,
        device: Optional[int] = None,
        volume: Optional[float] = None,
    ) -> None:
        import sounddevice as sd

        self._sd = sd
        self.sample_rate = int(sample_rate)
        self.samples = normalize_loudness(samples, self.sample_rate)
        self.total_frames = int(self.samples.shape[0])
        self.device = device

        self._lock = threading.Lock()
        self._volume = clamp_volume(load_volume() if volume is None else volume)
        self._cursor = 0
        self._paused = False
        self._stopped = False
        self._finished = False
        self._levels = np.zeros(18, dtype=np.float32)
        self._stream: Optional[sd.OutputStream] = None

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

    def set_volume(self, volume: float) -> None:
        with self._lock:
            self._volume = clamp_volume(volume)

    def toggle_pause(self) -> bool:
        with self._lock:
            self._paused = not self._paused
            return self._paused

    def get_levels(self) -> np.ndarray:
        with self._lock:
            return self._levels.copy()

    def start(self) -> None:
        def _cb(outdata: np.ndarray, frames: int, _t, _s) -> None:
            self._audio_callback(outdata, frames)

        self._stream = self._sd.OutputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            device=self.device,
            blocksize=1024,
            callback=_cb,
        )
        self._stream.start()

    def _audio_callback(self, outdata: np.ndarray, frames: int) -> None:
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

            chunk = np.clip(self.samples[self._cursor : end] * self._volume, -1.0, 1.0)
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
