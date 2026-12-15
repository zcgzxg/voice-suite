"""Tests for voice_suite.audio."""

from __future__ import annotations

import io
import math
from pathlib import Path
import threading
import wave

import numpy as np

from voice_suite.audio import process_pcm, read_wav_pcm, record_pipewire
from voice_suite.config import AudioConfig


def _make_sine_pcm(
    freq_hz: float,
    duration_s: float,
    amplitude: float,
    sample_rate: int = 16000,
) -> bytes:
    t = np.arange(int(sample_rate * duration_s)) / float(sample_rate)
    wave_f = amplitude * np.sin(2.0 * math.pi * freq_hz * t)
    return np.round(np.clip(wave_f, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _decode_wav(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0, sr


def test_short_audio_returns_none() -> None:
    cfg = AudioConfig()
    raw = _make_sine_pcm(440.0, 0.20, 0.2)
    assert process_pcm(raw, 16000, cfg) is None


def test_adaptive_tail_trim() -> None:
    cfg = AudioConfig(tail_trim_ms=40)
    # 0.35s (between 0.25s and 0.5s) -> NOT trimmed
    raw_short = _make_sine_pcm(440.0, 0.35, 0.2)
    wav_short = process_pcm(raw_short, 16000, cfg)
    assert wav_short is not None
    samples_short, sr = _decode_wav(wav_short)
    assert sr == 16000
    assert samples_short.size == int(16000 * 0.35)

    # 1.0s (>= 0.5s) -> trimmed by 40ms (640 samples)
    raw_long = _make_sine_pcm(440.0, 1.0, 0.2)
    wav_long = process_pcm(raw_long, 16000, cfg)
    assert wav_long is not None
    samples_long, _ = _decode_wav(wav_long)
    assert samples_long.size == int(16000 * 1.0) - int(16000 * 0.04)


def test_highpass_attenuates_low_frequency() -> None:
    cfg = AudioConfig()
    # Constant 20 Hz hum (no quiet frames -> SNR <= 6 dB, so AGC is bypassed and we measure pure HPF)
    raw_20hz = _make_sine_pcm(20.0, 0.6, 0.5)
    wav_bytes = process_pcm(raw_20hz, 16000, cfg)
    assert wav_bytes is not None
    out, _ = _decode_wav(wav_bytes)
    in_rms = 0.5 / math.sqrt(2)
    out_rms = float(np.sqrt(np.mean(out * out)))
    assert out_rms < in_rms * 0.5


def test_snr_aware_agc_boosts_quiet_speech_without_clipping() -> None:
    cfg = AudioConfig(target_rms_dbfs=-18.0, max_gain_db=24.0, peak_limit_dbfs=-1.0)
    sr = 16000
    # 0.5s quiet background + 0.5s soft speech (440 Hz, amplitude 0.02 -> ~-37 dBFS)
    bg = _make_sine_pcm(440.0, 0.5, 0.0005, sr)
    speech = _make_sine_pcm(440.0, 0.5, 0.02, sr)
    wav_bytes = process_pcm(bg + speech, sr, cfg)
    assert wav_bytes is not None
    out, _ = _decode_wav(wav_bytes)
    peak = float(np.max(np.abs(out)))
    # Boosted significantly above 0.02, yet peak stays <= -1.0 dBFS (~0.891)
    assert peak > 0.1
    assert peak <= 0.895


def test_low_snr_skips_agc() -> None:
    cfg = AudioConfig()
    sr = 16000
    # Steady constant-amplitude tone across all frames -> active_rms ~= noise_rms -> SNR ~= 0 dB <= 6 dB
    raw = _make_sine_pcm(1000.0, 0.6, 0.01, sr)
    wav_bytes = process_pcm(raw, sr, cfg)
    assert wav_bytes is not None
    out, _ = _decode_wav(wav_bytes)
    # Not boosted by AGC
    assert float(np.max(np.abs(out))) < 0.02


def test_max_duration_truncation(capsys) -> None:
    cfg = AudioConfig(tail_trim_ms=0)
    raw = _make_sine_pcm(440.0, 2.0, 0.1, sample_rate=16000)
    wav_bytes = process_pcm(raw, 16000, cfg, max_duration_s=1.0)
    assert wav_bytes is not None
    out, _ = _decode_wav(wav_bytes)
    assert out.size == 16000
    assert "truncating" in capsys.readouterr().err.lower()


def test_read_wav_pcm(tmp_path: Path) -> None:
    wav_path = tmp_path / "sample.wav"
    pcm = _make_sine_pcm(440.0, 0.3, 0.2, 16000)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(pcm)
    out_pcm, sr = read_wav_pcm(wav_path)
    assert sr == 16000
    assert out_pcm == pcm


def test_record_pipewire_passes_raw_and_target(monkeypatch) -> None:
    captured_cmd: list[str] = []

    class FakeProc:
        def __init__(self, cmd, stdout=None, stderr=None):
            captured_cmd.extend(cmd)
            self.stdout = io.BytesIO(b"\x01\x02\x03\x04")
            self.stderr = io.BytesIO(b"")
            self._rc = None

        def poll(self):
            return self._rc

        def send_signal(self, sig):
            self._rc = 0

        def wait(self, timeout=None):
            self._rc = 0
            return 0

    monkeypatch.setattr("voice_suite.audio.subprocess.Popen", FakeProc)
    stop = threading.Event()
    stop.set()
    data = record_pipewire("alsa_input.usb", 16000, stop_event=stop)
    assert data == b"\x01\x02\x03\x04"
    assert "pw-record" in captured_cmd[0]
    assert "--raw" in captured_cmd
    assert "--target" in captured_cmd
    assert "alsa_input.usb" in captured_cmd
