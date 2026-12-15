"""Alibaba DashScope Qwen3-ASR-Flash STT backend."""

from __future__ import annotations

import base64
import time

import httpx

from voice_suite.config import AppConfig, resolve_proxy
from voice_suite.stt.base import STTError, STTResult


class QwenASRBackend:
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
        url = f"{self._base_url}/chat/completions"
        audio_b64 = base64.b64encode(wav_bytes).decode("ascii")

        messages: list[dict[str, object]] = []
        if vocab:
            messages.append({"role": "system", "content": ", ".join(vocab)})
        else:
            messages.append({"role": "system", "content": ""})

        messages.append(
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
            }
        )

        payload = {
            "model": self._model,
            "messages": messages,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        timeout = httpx.Timeout(
            connect=self._config.network.connect_timeout_s,
            read=self._config.network.read_timeout_s,
            write=self._config.network.read_timeout_s,
            pool=self._config.network.connect_timeout_s,
        )
        proxy = resolve_proxy(self._config, allow_socks=True)

        try:
            async with httpx.AsyncClient(proxy=proxy, timeout=timeout) as client:
                resp = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise STTError(f"Qwen ASR request failed: {exc}") from exc

        if resp.status_code >= 400:
            raise STTError(f"Qwen ASR HTTP {resp.status_code}")

        try:
            data = resp.json()
        except ValueError as exc:
            raise STTError("Qwen ASR returned invalid JSON") from exc

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise STTError("Qwen ASR returned empty choices")

        msg = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = msg.get("content") if isinstance(msg, dict) else None
        if content is None:
            raise STTError("Qwen ASR returned missing content")

        text = str(content).strip()
        latency_ms = (time.perf_counter() - t0) * 1000.0
        return STTResult(text=text, latency_ms=latency_ms, backend=self.name)
