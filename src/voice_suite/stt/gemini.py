"""Gemini 2.5 Flash STT backend via Google Generative Language REST API."""

from __future__ import annotations

import base64
import re
import time

import httpx

from voice_suite.config import AppConfig, resolve_proxy
from voice_suite.stt.base import STTError, STTResult

_FENCE_RE = re.compile(r"^\s*```(?:[a-zA-Z0-9_-]+)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL)


def _strip_code_fences(text: str) -> str:
    m = _FENCE_RE.match(text)
    return m.group(1).strip() if m else text.strip()


def _build_system_prompt(vocab: list[str]) -> str:
    base = (
        "You are a precise speech-to-text transcriber for a Chinese-speaking software developer. "
        "Transcribe the audio faithfully into Chinese mixed with English developer terms, commands, "
        "identifiers, and acronyms (e.g., git rebase, PR, API, TypeScript, useEffect, ts, cd). "
        "Output ONLY the transcribed text without explanations, quotes, or Markdown formatting."
    )
    if vocab:
        terms = ", ".join(vocab)
        return f"{base}\nPreferred developer vocabulary: {terms}"
    return base


class GeminiSTTBackend:
    name = "gemini"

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
        self._base_url = (base_url or config.stt.gemini.base_url).rstrip("/")
        self._model = model or config.stt.gemini.model

    async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult:
        if not self._api_key:
            raise STTError("GEMINI_API_KEY is not configured")

        t0 = time.perf_counter()
        url = f"{self._base_url}/models/{self._model}:generateContent"
        audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
        thinking_config = (
            {"thinkingLevel": "MINIMAL"}
            if self._model.startswith("gemini-3")
            else {"thinkingBudget": 0}
        )
        payload = {
            "system_instruction": {"parts": [{"text": _build_system_prompt(vocab)}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": "audio/wav", "data": audio_b64}},
                        {"text": "Transcribe this audio."},
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
                "thinkingConfig": thinking_config,
            },
        }
        headers = {
            "x-goog-api-key": self._api_key,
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
            raise STTError(f"Gemini request failed: {exc}") from exc

        if resp.status_code >= 400:
            raise STTError(f"Gemini HTTP {resp.status_code}")

        try:
            data = resp.json()
        except ValueError as exc:
            raise STTError("Gemini returned invalid JSON") from exc

        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise STTError("Gemini returned empty candidates")

        first = candidates[0] if isinstance(candidates[0], dict) else {}
        content = first.get("content") if isinstance(first.get("content"), dict) else {}
        parts = content.get("parts") if isinstance(content.get("parts"), list) else []
        texts = [str(p["text"]) for p in parts if isinstance(p, dict) and "text" in p]
        if not texts:
            finish_reason = first.get("finishReason", "UNKNOWN")
            raise STTError(f"Gemini returned no text (finishReason={finish_reason})")

        text = _strip_code_fences("".join(texts))
        latency_ms = (time.perf_counter() - t0) * 1000.0
        return STTResult(text=text, latency_ms=latency_ms, backend=self.name)
