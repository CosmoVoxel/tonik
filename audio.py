"""Audio playback, LUFS loudness normalization, and volume config for tonik."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

import numpy as np
from platformdirs import user_config_path

from ipc import SpeechRequest
from tonik_log import elapsed, event


def _config_path() -> Path:
    return user_config_path("tonik", appauthor=False, roaming=True) / "config.json"


def settings() -> dict:
    try:
        data = json.loads(_config_path().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        event("config", "fallback", level="WARNING")
    return {}


def save_settings(**values):
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {**settings(), **values}
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp, indent=2)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    event("config", "saved")


def clamp_volume(volume: float) -> float:
    return round(max(0.0, min(1.5, float(volume))), 2)


def load_volume() -> float:
    """Return saved output volume multiplier (0.0 to 1.5, default 1.0)."""
    try:
        return clamp_volume(settings().get("volume", 1.0))
    except (TypeError, ValueError):
        return 1.0


def save_volume(volume: float) -> float:
    vol = clamp_volume(volume)
    save_settings(volume=vol)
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
    if re.search(r"[ąćęłńśźż]", text, re.I):
        return "pl"
    return "en"


def prepare_audio(req: SpeechRequest, cache: dict):
    """Decode or synthesize in the caller's worker, shared by CLI and Qt."""
    started = time.monotonic()
    if req.audio_path:
        import soundfile as sf

        wav, rate = sf.read(req.audio_path, dtype="float32", always_2d=True)
        if not len(wav):
            raise ValueError("Empty recording")
        event("decoder", "decoded", req.request_id, frames=len(wav), rate=rate, elapsed_ms=elapsed(started))
        return wav.mean(axis=1), int(rate)

    from supertonic import TTS

    if req.model not in cache:
        event("synth", "loading", req.request_id)
        cache[req.model] = TTS(model=req.model, auto_download=True)
    else:
        event("synth", "cache_hit", req.request_id)
    tts = cache[req.model]
    lang = req.lang or detect_language(req.text)
    event("synth", "prepare", req.request_id, lang=lang, voice=req.voice)
    wav, _ = tts.synthesize(
        text=req.text,
        voice_style=tts.get_voice_style(voice_name=req.voice),
        total_steps=req.steps,
        speed=req.speed,
        lang=lang,
    )
    if req.save:
        tts.save_audio(wav, req.save)
        event("synth", "exported", req.request_id)
    event("synth", "ready", req.request_id, elapsed_ms=elapsed(started))
    return wav, int(tts.sample_rate)


def format_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def normalize_loudness(samples: np.ndarray, sample_rate: int, target_lufs: float = -16.0) -> np.ndarray:
    """Normalize speech loudness using pyloudnorm (ITU-R BS.1770-4) with -1 dBFS peak ceiling."""
    import pyloudnorm as pyln

    arr = np.atleast_1d(np.asarray(samples, dtype=np.float32).squeeze())
    if arr.ndim > 1:
        arr = arr.mean(axis=0)
    if not arr.size or float(np.max(np.abs(arr))) < 1e-6:
        return arr

    # Meter requires > 0.4s of audio; fall back to peak normalization for tiny clips.
    if arr.shape[0] > int(sample_rate * 0.45):
        loudness = pyln.Meter(int(sample_rate)).integrated_loudness(arr)
        if math.isfinite(loudness):
            # Apply the smaller gain once so intermediate peaks never clip.
            peak = float(np.max(np.abs(arr)))
            gain = min(10 ** ((target_lufs - loudness) / 20), 10 ** (-1 / 20) / peak)
            arr = arr * gain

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
        request_id: Optional[str] = None,
    ) -> None:

        self.request_id = request_id
        self.sample_rate = int(sample_rate)
        self.samples = normalize_loudness(samples, self.sample_rate)
        self.total_frames = int(self.samples.shape[0])
        if not self.total_frames:
            raise ValueError("Empty recording")
        self.device = device
        event(
            "audio",
            "normalized",
            request_id,
            frames=self.total_frames,
            rate=self.sample_rate,
            peak=float(np.max(np.abs(self.samples))),
        )
        self._clipped = 0

        self._lock = threading.Lock()
        self._volume = clamp_volume(load_volume() if volume is None else volume)
        self._cursor = 0
        self._paused = False
        self._stopped = False
        self._finished = False
        self._levels = np.zeros(18, dtype=np.float32)
        self._weights = 5.2 * (1 - 0.25 * np.linspace(-1, 1, 18, dtype=np.float32) ** 2)
        self._meter_size = 0
        self._stream = None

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
        event("audio", "volume", self.request_id, volume=self._volume)

    def toggle_pause(self) -> bool:
        with self._lock:
            self._paused = not self._paused
            return self._paused

    def get_levels(self) -> np.ndarray:
        with self._lock:
            return self._levels.copy()

    def start(self) -> None:
        import sounddevice as sd

        self._sd = sd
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
        event(
            "audio", "started", self.request_id, device=self.device, rate=self.sample_rate, volume=self._volume
        )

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

            chunk = outdata[:chunk_len, 0]
            np.multiply(self.samples[self._cursor : end], self._volume, out=chunk)
            if self._volume > 1:
                self._clipped += int(np.count_nonzero(np.abs(chunk) > 1))
                np.clip(chunk, -1.0, 1.0, out=chunk)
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
            if self._meter_size != chunk.size:
                # Preserve array_split's uneven bins for the last audio block.
                width, extra = divmod(chunk.size, bars)
                lengths = np.full(bars, width, dtype=np.intp)
                lengths[:extra] += 1
                self._starts = lengths.cumsum() - lengths
                self._lengths = lengths.astype(np.float32)
                self._meter_size = chunk.size
            raw = np.sqrt(np.add.reduceat(chunk * chunk, self._starts) / self._lengths)
            target = np.clip(raw * self._weights, 0.04, 1.0)
        self._levels = self._levels * 0.45 + target * 0.55

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception as exc:
                event("audio", "close_failed", self.request_id, error=type(exc).__name__, level="ERROR")
            event(
                "audio",
                "finished" if self._finished else "stopped",
                self.request_id,
                frames=self._cursor,
                clipped=self._clipped,
            )
            self._stream = None
