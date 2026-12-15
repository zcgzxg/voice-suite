"""Local offline sherpa-onnx SenseVoiceSmall STT backend."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path
import time
import wave

import numpy as np

from voice_suite.config import AppConfig, resolve_xdg_paths
from voice_suite.stt.base import STTError, STTResult

SENSEVOICE_DIRNAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"


class LocalSenseVoiceBackend:
    name = "local_sensevoice"

    def __init__(self, config: AppConfig, *, models_dir: Path | None = None) -> None:
        self._config = config
        self._models_dir = models_dir if models_dir is not None else resolve_xdg_paths().models_dir
        self._recognizer = None

    def _ensure_recognizer(self):
        if self._recognizer is not None:
            return self._recognizer

        model_dir = self._models_dir / SENSEVOICE_DIRNAME
        model_path = model_dir / "model.int8.onnx"
        tokens_path = model_dir / "tokens.txt"
        if not model_path.is_file() or not tokens_path.is_file():
            raise STTError(
                f"Local SenseVoice model missing in {model_dir}. "
                "Please run `voice-prepare-models` to download offline models."
            )

        try:
            import sherpa_onnx
        except ImportError as exc:
            raise STTError(f"sherpa_onnx is unavailable: {exc}") from exc

        self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model_path),
            tokens=str(tokens_path),
            language="auto",
            use_itn=True,
        )
        return self._recognizer

    def _transcribe_sync(self, wav_bytes: bytes) -> str:
        recognizer = self._ensure_recognizer()
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            sample_rate = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        stream = recognizer.create_stream()
        stream.accept_waveform(sample_rate, samples)
        recognizer.decode_stream(stream)
        return str(stream.result.text).strip()

    async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult:
        del vocab  # SenseVoiceSmall does not take dynamic runtime hotwords
        t0 = time.perf_counter()
        try:
            text = await asyncio.to_thread(self._transcribe_sync, wav_bytes)
        except STTError:
            raise
        except Exception as exc:
            raise STTError(f"Local SenseVoice inference failed: {exc}") from exc
        latency_ms = (time.perf_counter() - t0) * 1000.0
        return STTResult(text=text, latency_ms=latency_ms, backend=self.name)
