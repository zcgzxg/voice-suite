"""Alibaba DashScope Qwen-Audio-ASR STT backend (native multimodal-generation API)."""

from __future__ import annotations

import asyncio
import base64
import time

import httpx

from voice_suite.config import (
    AppConfig,
    resolve_dashscope_generation_url,
    resolve_proxy,
)
from voice_suite.stt.base import STTError, STTResult

_DEFAULT_CONTEXT_PROMPT = (
    "说话者是一名使用 Linux 的软件开发者，输入常为中英文混排的技术词汇、云平台名称与缩写。"
)
_MAX_HOTWORDS = 2000
_DEFAULT_HOTWORD_WEIGHT = 4
_RETRYABLE_EXC_TYPES = (
    httpx.ConnectTimeout,
    httpx.ConnectError,
    httpx.RemoteProtocolError,
)
_RETRYABLE_STATUS_CODES = {502, 503, 504}


def _build_vocabulary(vocab: list[str]) -> dict[str, int]:
    """Build DashScope instant hotword weight mapping from configured vocab terms."""
    mapping: dict[str, int] = {}
    for raw in vocab:
        term = raw.strip()
        if not term or term in mapping:
            continue
        mapping[term] = _DEFAULT_HOTWORD_WEIGHT
        if len(mapping) >= _MAX_HOTWORDS:
            break
    return mapping


def _extract_asr_text(data: dict[str, object]) -> str:
    """Extract recognized full text from a DashScope native ASR response."""
    code = data.get("code")
    output = data.get("output")
    if code and not isinstance(output, dict) and "text" not in data:
        message = str(data.get("message") or "").strip()[:200]
        raise STTError(f"Qwen ASR error ({code}): {message}" if message else f"Qwen ASR error ({code})")

    if isinstance(output, dict):
        if "text" in output and output["text"] is not None:
            return str(output["text"]).strip()
        sentence = output.get("sentence")
        if isinstance(sentence, dict) and "text" in sentence and sentence["text"] is not None:
            return str(sentence["text"]).strip()

    if "text" in data and data["text"] is not None:
        return str(data["text"]).strip()

    raise STTError("Qwen ASR returned missing output text")


class QwenASRBackend:
    """Cloud STT via Alibaba DashScope Qwen-Audio-ASR multimodal-generation API."""

    name = "qwen_asr"

    def __init__(
        self,
        config: AppConfig,
        *,
        api_key: str,
        base_url: str | None = None,
        model: str | None = None,
    ) -> None:
        self._config = config
        self._api_key = api_key.strip()
        self._base_url = (base_url or config.stt.qwen_asr.base_url).rstrip("/")
        self._model = model or config.stt.qwen_asr.model

    async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult:
        if not self._api_key:
            raise STTError("DASHSCOPE_API_KEY is not configured")

        t0 = time.perf_counter()
        url = resolve_dashscope_generation_url(self._base_url)
        audio_b64 = base64.b64encode(wav_bytes).decode("ascii")

        messages: list[dict[str, object]] = [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": _DEFAULT_CONTEXT_PROMPT}],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_audio",
                        "input_audio": {
                            "data": f"data:audio/wav;base64,{audio_b64}",
                        },
                    }
                ],
            },
        ]

        parameters: dict[str, object] = {
            "format": "wav",
            "sample_rate": str(self._config.audio.sample_rate),
            "language_hints": ["zh", "en"],
        }
        vocabulary = _build_vocabulary(vocab)
        if vocabulary:
            parameters["vocabulary"] = vocabulary

        payload = {
            "model": self._model,
            "input": {"messages": messages},
            "parameters": parameters,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "X-DashScope-SSE": "disable",
        }
        timeout = httpx.Timeout(
            connect=self._config.network.connect_timeout_s,
            read=self._config.network.read_timeout_s,
            write=self._config.network.read_timeout_s,
            pool=self._config.network.connect_timeout_s,
        )
        proxy = resolve_proxy(self._config, allow_socks=True)

        resp: httpx.Response | None = None
        max_attempts = 2
        for attempt in range(max_attempts):
            try:
                async with httpx.AsyncClient(proxy=proxy, timeout=timeout) as client:
                    resp = await client.post(url, json=payload, headers=headers)
            except _RETRYABLE_EXC_TYPES as exc:
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(0.2)
                    continue
                detail = str(exc).strip()
                msg = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
                raise STTError(f"Qwen ASR request failed: {msg}") from exc
            except httpx.HTTPError as exc:
                detail = str(exc).strip()
                msg = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
                raise STTError(f"Qwen ASR request failed: {msg}") from exc

            if resp.status_code in _RETRYABLE_STATUS_CODES and attempt + 1 < max_attempts:
                await asyncio.sleep(0.2)
                continue
            break

        assert resp is not None
        if resp.status_code >= 400:
            detail = resp.text.strip()[:200]
            raise STTError(
                f"Qwen ASR HTTP {resp.status_code}: {detail}"
                if detail
                else f"Qwen ASR HTTP {resp.status_code}"
            )

        try:
            data = resp.json()
        except ValueError as exc:
            raise STTError("Qwen ASR returned invalid JSON") from exc

        if not isinstance(data, dict):
            raise STTError("Qwen ASR returned invalid payload type")

        text = _extract_asr_text(data)
        latency_ms = (time.perf_counter() - t0) * 1000.0
        return STTResult(text=text, latency_ms=latency_ms, backend=self.name)
