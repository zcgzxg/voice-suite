"""Async native-sample-rate TTS engines (Edge 24kHz, Qwen3-TTS 24kHz, Local Sherpa 16kHz)."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path
import struct
import time
from typing import Protocol

import edge_tts
from edge_tts.exceptions import NoAudioReceived
import httpx
import miniaudio
import numpy as np

from voice_suite.config import AppConfig, resolve_proxy, resolve_xdg_paths

MATCHA_DIRNAME = "matcha-icefall-zh-en"
VOCODER_FILENAME = "vocos-16khz-univ.onnx"
QWEN_TTS_GENERATION_PATH = "/api/v1/services/aigc/multimodal-generation/generation"


def _strip_wav_header(data: bytes) -> bytes:
    """Strip a RIFF/WAVE header if present and return raw PCM payload."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return data
    offset = 12
    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4]
        chunk_size = struct.unpack("<I", data[offset + 4 : offset + 8])[0]
        offset += 8
        if chunk_id == b"data":
            return data[offset:]
        offset += chunk_size + (chunk_size & 1)
    return data[44:] if len(data) > 44 else b""


def _is_qwen_invalid_text_error(code: int | str, detail: str) -> bool:
    """Return True if DashScope rejected non-speakable/empty-audio text without backend failure."""
    lower = detail.lower()
    if "invalid text" in lower or "invalid audio" in lower:
        return code == 400 or str(code) == "InvalidParameter" or "invalidparameter" in lower
    return False


def _resolve_qwen_tts_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if not url:
        return f"https://dashscope.aliyuncs.com{QWEN_TTS_GENERATION_PATH}"
    if "/compatible-mode" in url:
        url = url.split("/compatible-mode", 1)[0].rstrip("/")
    if url.endswith("/generation"):
        return url
    return f"{url}{QWEN_TTS_GENERATION_PATH}"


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


class QwenTTSEngine:
    """Cloud TTS via Alibaba DashScope Qwen3-TTS-Flash SSE at native 24 kHz mono s16le."""

    def __init__(self, config: AppConfig, *, api_key: str | None = None) -> None:
        self._config = config
        self._api_key = api_key
        self._circuit_open_until: float = 0.0

    @property
    def sample_rate(self) -> int:
        return 24000

    def is_circuit_open(self) -> bool:
        return time.monotonic() < self._circuit_open_until

    def trip_circuit(self) -> None:
        self._circuit_open_until = (
            time.monotonic() + self._config.tts.qwen_tts.circuit_breaker_s
        )

    def reset_circuit(self) -> None:
        self._circuit_open_until = 0.0

    def _resolve_api_key(self) -> str:
        if self._api_key is not None:
            return self._api_key.strip()
        return os.environ.get("DASHSCOPE_API_KEY", "").strip()

    async def _fetch_pcm(self, text: str, speed: float, proxy: str | None) -> bytes:
        api_key = self._resolve_api_key()
        if not api_key:
            raise TTSError("DASHSCOPE_API_KEY is not configured")

        qcfg = self._config.tts.qwen_tts
        url = _resolve_qwen_tts_url(qcfg.base_url)
        speech_rate = max(0.5, min(2.0, round(float(speed), 2)))

        payload = {
            "model": qcfg.model,
            "input": {
                "text": text,
                "voice": qcfg.voice,
                "language_type": qcfg.language_type,
            },
            "parameters": {
                "speech_rate": speech_rate,
            },
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-DashScope-SSE": "enable",
        }
        timeout = httpx.Timeout(
            connect=self._config.network.connect_timeout_s,
            read=qcfg.timeout_s,
            write=qcfg.timeout_s,
            pool=self._config.network.connect_timeout_s,
        )

        pcm_chunks: list[bytes] = []
        first_chunk = True
        async with httpx.AsyncClient(proxy=proxy, timeout=timeout) as client:
            async with client.stream("POST", url, json=payload, headers=headers) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="replace").strip()
                    if _is_qwen_invalid_text_error(resp.status_code, body):
                        return b""
                    raise TTSError(f"Qwen TTS HTTP {resp.status_code}: {body[:200]}")

                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw_json = line[5:].strip()
                    if not raw_json:
                        continue
                    try:
                        event = json.loads(raw_json)
                    except ValueError as exc:
                        raise TTSError("Qwen TTS returned invalid SSE JSON") from exc

                    if isinstance(event, dict) and event.get("code"):
                        code = str(event.get("code", ""))
                        msg = str(event.get("message", ""))
                        if _is_qwen_invalid_text_error(code, msg):
                            return b""
                        raise TTSError(f"Qwen TTS API error {code}: {msg}")

                    output = event.get("output") if isinstance(event, dict) else None
                    audio = output.get("audio") if isinstance(output, dict) else None
                    data_b64 = audio.get("data") if isinstance(audio, dict) else None
                    if not isinstance(data_b64, str) or not data_b64:
                        continue

                    chunk_bytes = base64.b64decode(data_b64)
                    if first_chunk:
                        chunk_bytes = _strip_wav_header(chunk_bytes)
                        first_chunk = False
                    if chunk_bytes:
                        pcm_chunks.append(chunk_bytes)

        return b"".join(pcm_chunks)

    async def synthesize(self, text: str, speed: float) -> bytes:
        if not text.strip():
            return b""
        if self.is_circuit_open():
            raise TTSError("Qwen TTS circuit breaker is open")

        proxy = resolve_proxy(self._config, allow_socks=True)
        total_timeout_s = max(self._config.tts.qwen_tts.timeout_s * 3.0, 30.0)
        try:
            return await asyncio.wait_for(
                self._fetch_pcm(text, speed, proxy),
                timeout=total_timeout_s,
            )
        except asyncio.CancelledError:
            raise
        except TTSError:
            self.trip_circuit()
            raise
        except Exception as exc:
            self.trip_circuit()
            detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            raise TTSError(f"Qwen TTS failed: {detail}") from exc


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
