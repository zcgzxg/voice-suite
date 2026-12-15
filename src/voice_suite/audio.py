"""Audio DSP preprocessing (80Hz HPF, adaptive tail trim, SNR-aware AGC) and PipeWire recording."""

from __future__ import annotations

import io
import math
from pathlib import Path
import signal
import subprocess
import sys
import threading
import wave

import numpy as np

from voice_suite.config import AudioConfig

_HIGHPASS_CUTOFF_HZ = 80.0
_FRAME_MS = 20
_SNR_THRESHOLD_DB = 6.0
_EPS = 1e-12


def _highpass_80hz(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    """Apply a first-order 80 Hz high-pass filter: y[n] = alpha * (y[n-1] + x[n] - x[n-1])."""
    if samples.size == 0:
        return samples
    rc = 1.0 / (2.0 * math.pi * _HIGHPASS_CUTOFF_HZ)
    dt = 1.0 / float(sample_rate)
    alpha = rc / (rc + dt)

    out = np.empty_like(samples, dtype=np.float64)
    out[0] = samples[0]
    prev_y = float(samples[0])
    prev_x = float(samples[0])
    # Vectorized diff + simple recurrence; for <=60s @ 16kHz (<=960k samples) this is fast in C via scipy-free loop or chunking,
    # Wait: in pure Python a 960k loop would take ~0.25s; let's check speed or vectorize via exact exponential filter if needed.
    # For 16kHz 3-5s (48k-80k samples) a Python loop takes ~10ms, 60s takes ~150ms. Let's keep it exact and clean!
    for i in range(1, samples.size):
        x = float(samples[i])
        y = alpha * (prev_y + x - prev_x)
        out[i] = y
        prev_y = y
        prev_x = x
    return out


def _encode_wav_bytes(samples_f64: np.ndarray, sample_rate: int) -> bytes:
    """Quantize float64 [-1, 1] mono samples to 16-bit PCM WAV bytes."""
    clipped = np.clip(samples_f64, -1.0, 1.0)
    pcm_i16 = np.round(clipped * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_i16.tobytes())
    return buf.getvalue()


def process_pcm(
    raw_pcm: bytes,
    sample_rate: int,
    cfg: AudioConfig,
    max_duration_s: float = 60.0,
) -> bytes | None:
    """Preprocess raw s16le mono PCM and return WAV bytes, or None if shorter than min_duration_s."""
    if not raw_pcm or sample_rate <= 0:
        return None

    # Ensure even byte length for s16le
    usable_len = len(raw_pcm) - (len(raw_pcm) % 2)
    if usable_len == 0:
        return None

    max_samples = int(max_duration_s * sample_rate)
    max_bytes = max_samples * 2
    if usable_len > max_bytes:
        print(
            f"[voice-suite] Audio exceeded {max_duration_s:.1f}s limit; truncating.",
            file=sys.stderr,
        )
        raw_pcm = raw_pcm[:max_bytes]
    else:
        raw_pcm = raw_pcm[:usable_len]

    samples_i16 = np.frombuffer(raw_pcm, dtype="<i2")
    duration_s = samples_i16.size / float(sample_rate)
    if duration_s < cfg.min_duration_s:
        return None

    # Adaptive tail trim: only trim when duration >= 0.5s so ultra-short utterances (0.25s-0.5s) keep trailing consonants
    if duration_s >= 0.5 and cfg.tail_trim_ms > 0:
        trim_samples = int(sample_rate * cfg.tail_trim_ms / 1000.0)
        if 0 < trim_samples < samples_i16.size:
            samples_i16 = samples_i16[:-trim_samples]

    samples = samples_i16.astype(np.float64) / 32768.0

    # 80 Hz first-order high-pass filter
    filtered = _highpass_80hz(samples, sample_rate)

    # Frame-based SNR estimation (20 ms frames)
    frame_len = max(1, int(sample_rate * _FRAME_MS / 1000.0))
    n_frames = filtered.size // frame_len
    if n_frames == 0:
        return _encode_wav_bytes(filtered, sample_rate)

    frames = filtered[: n_frames * frame_len].reshape(n_frames, frame_len)
    frame_rms = np.sqrt(np.mean(frames * frames, axis=1) + _EPS)

    noise_rms = float(np.percentile(frame_rms, 10))
    top_k = max(1, int(math.ceil(n_frames * 0.30)))
    sorted_rms = np.sort(frame_rms)
    active_rms = float(np.mean(sorted_rms[-top_k:]))

    snr_db = 20.0 * math.log10((active_rms + _EPS) / (noise_rms + _EPS))

    if snr_db > _SNR_THRESHOLD_DB and active_rms > _EPS:
        target_rms = 10.0 ** (cfg.target_rms_dbfs / 20.0)
        desired_gain_db = 20.0 * math.log10(target_rms / active_rms)
        gain_db = min(max(desired_gain_db, -cfg.max_gain_db), cfg.max_gain_db)
        gain_linear = 10.0 ** (gain_db / 20.0)

        peak = float(np.max(np.abs(filtered)))
        peak_limit = 10.0 ** (cfg.peak_limit_dbfs / 20.0)
        if peak > _EPS and peak * gain_linear > peak_limit:
            gain_linear = peak_limit / peak

        output = filtered * gain_linear
    else:
        output = filtered

    return _encode_wav_bytes(output, sample_rate)


def read_wav_pcm(wav_path: Path) -> tuple[bytes, int]:
    """Read mono/stereo 16-bit WAV file and return (mono_s16le_pcm_bytes, sample_rate)."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())

    if sampwidth != 2:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes (expected 2)")

    if channels == 1:
        return raw, sample_rate

    # Downmix multi-channel to mono
    samples = np.frombuffer(raw, dtype="<i2").reshape(-1, channels).astype(np.float64)
    mono = np.round(np.mean(samples, axis=1)).astype("<i2")
    return mono.tobytes(), sample_rate


def record_pipewire(
    input_target: str | None,
    sample_rate: int,
    stop_event: threading.Event | None = None,
) -> bytes:
    """Record raw s16le mono PCM via PipeWire pw-record until stop_event is set (or EOF)."""
    cmd = [
        "pw-record",
        "--raw",
        "--format",
        "s16",
        "--rate",
        str(sample_rate),
        "--channels",
        "1",
    ]
    if input_target:
        cmd.extend(["--target", input_target])
    cmd.append("-")

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdout is not None

    chunks: list[bytes] = []

    def _reader() -> None:
        assert proc.stdout is not None
        while True:
            data = proc.stdout.read(4096)
            if not data:
                break
            chunks.append(data)

    reader_thread = threading.Thread(target=_reader, daemon=True)
    reader_thread.start()

    if stop_event is not None:
        stop_event.wait()
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    else:
        proc.wait()

    reader_thread.join(timeout=2.0)
    return b"".join(chunks)
