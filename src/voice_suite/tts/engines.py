"""Async native-sample-rate TTS engines (EdgeTTSEngine 24kHz, LocalSherpaTTSEngine 16kHz)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import time
from typing import Protocol

import edge_tts
from edge_tts.exceptions import NoAudioReceived
import miniaudio
import numpy as np

from voice_suite.config import AppConfig, resolve_proxy, resolve_xdg_paths

MATCHA_DIRNAME = "matcha-icefall-zh-en"
VOCODER_FILENAME = "vocos-16khz-univ.onnx"


class TTSError(Exception):
    """Raised when a TTS synthesis call fails or times out."""


class TTSEngine(Protocol):
    @property
    def sample_rate(self) -> int: ...

    async def synthesize(self, text: str, speed: float) -> bytes: ...


class EdgeTTSEngine:
    """Cloud TTS via edge-tts at native 24 kHz mono s16le with HTTP-only proxy & circuit breaker."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._circuit_open_until: float = 0.0

    @property
    def sample_rate(self) -> int:
        return 24000

    def is_circuit_open(self) -> bool:
        return time.monotonic() < self._circuit_open_until

    def trip_circuit(self) -> None:
        self._circuit_open_until = time.monotonic() + self._config.tts.edge_circuit_breaker_s

    def reset_circuit(self) -> None:
        self._circuit_open_until = 0.0

    async def _fetch_mp3(self, text: str, rate: str, proxy: str | None) -> bytes:
        kwargs: dict[str, object] = {
            "voice": self._config.tts.edge_voice,
            "rate": rate,
        }
        if proxy:
            kwargs["proxy"] = proxy
        communicate = edge_tts.Communicate(text, **kwargs)
        chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                data = chunk.get("data")
                if isinstance(data, (bytes, bytearray)):
                    chunks.append(bytes(data))
        return b"".join(chunks)

    @staticmethod
    def _decode_mp3_to_pcm(mp3_bytes: bytes) -> bytes:
        decoded = miniaudio.decode(
            mp3_bytes,
            output_format=miniaudio.SampleFormat.SIGNED16,
            nchannels=1,
            sample_rate=24000,
        )
        return bytes(decoded.samples)

    async def synthesize(self, text: str, speed: float) -> bytes:
        if not text.strip():
            return b""
        if self.is_circuit_open():
            raise TTSError("Edge TTS circuit breaker is open")

        rate = f"{round((speed - 1.0) * 100):+d}%"
        proxy = resolve_proxy(self._config, allow_socks=False)

        try:
            mp3_bytes = await asyncio.wait_for(
                self._fetch_mp3(text, rate, proxy),
                timeout=self._config.tts.edge_timeout_s,
            )
        except NoAudioReceived:
            # Punctuation-only or non-speakable fragment: do NOT trip circuit breaker
            return b""
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.trip_circuit()
            raise TTSError(f"Edge TTS failed: {type(exc).__name__}: {exc}") from exc

        if not mp3_bytes:
            return b""

        try:
            return await asyncio.to_thread(self._decode_mp3_to_pcm, mp3_bytes)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise TTSError(f"MP3 decode failed: {exc}") from exc


class LocalSherpaTTSEngine:
    """Offline sherpa-onnx Matcha-zh-en TTS at native 16 kHz mono s16le (no resampling)."""

    def __init__(self, config: AppConfig, *, models_dir: Path | None = None) -> None:
        self._config = config
        self._models_dir = models_dir if models_dir is not None else resolve_xdg_paths().models_dir
        self._tts = None

    @property
    def sample_rate(self) -> int:
        return 16000

    def _ensure_tts(self):
        if self._tts is not None:
            return self._tts

        matcha_dir = self._models_dir / MATCHA_DIRNAME
        acoustic_model = matcha_dir / "model-steps-3.onnx"
        tokens = matcha_dir / "tokens.txt"
        lexicon = matcha_dir / "lexicon.txt"
        data_dir = matcha_dir / "espeak-ng-data"
        vocoder = self._models_dir / VOCODER_FILENAME

        missing = [
            p for p in (acoustic_model, tokens, lexicon, data_dir, vocoder) if not p.exists()
        ]
        if missing:
            raise TTSError(
                f"Local Matcha TTS assets missing ({missing[0]}). "
                "Please run `voice-prepare-models`."
            )

        try:
            import sherpa_onnx
        except ImportError as exc:
            raise TTSError(f"sherpa_onnx is unavailable: {exc}") from exc

        fst_names = ("phone-zh.fst", "date-zh.fst", "number-zh.fst")
        rule_fsts = ",".join(
            str(matcha_dir / name) for name in fst_names if (matcha_dir / name).is_file()
        )

        matcha_cfg = sherpa_onnx.OfflineTtsMatchaModelConfig(
            acoustic_model=str(acoustic_model),
            vocoder=str(vocoder),
            tokens=str(tokens),
            lexicon=str(lexicon),
            data_dir=str(data_dir),
        )
        model_cfg = sherpa_onnx.OfflineTtsModelConfig(
            matcha=matcha_cfg,
            num_threads=max(1, min(4, (os.cpu_count() or 2))),
        )
        tts_cfg = sherpa_onnx.OfflineTtsConfig(
            model=model_cfg,
            rule_fsts=rule_fsts,
        )
        self._tts = sherpa_onnx.OfflineTts(tts_cfg)
        return self._tts

    def _synthesize_sync(self, text: str, speed: float) -> bytes:
        tts = self._ensure_tts()
        audio = tts.generate(text, sid=0, speed=speed)
        samples = np.asarray(audio.samples, dtype=np.float32)
        if samples.size == 0:
            return b""
        clipped = np.clip(samples, -1.0, 1.0)
        pcm_i16 = np.round(clipped * 32767.0).astype("<i2")
        return pcm_i16.tobytes()

    async def synthesize(self, text: str, speed: float) -> bytes:
        if not text.strip():
            return b""
        try:
            return await asyncio.to_thread(self._synthesize_sync, text, speed)
        except TTSError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise TTSError(f"Local Matcha TTS failed: {exc}") from exc


import os  # noqa: E402
