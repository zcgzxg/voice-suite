"""Groq two-stage STT backend: Whisper-large-v3-turbo + Llama-3.3-70b-versatile correction."""

from __future__ import annotations

import sys
import time

import httpx

from voice_suite.config import AppConfig, resolve_proxy
from voice_suite.stt.base import STTError, STTResult


class GroqLLMBackend:
    name = "groq_llm"

    def __init__(
        self,
        config: AppConfig,
        *,
        api_key: str,
        base_url: str | None = None,
        whisper_model: str | None = None,
        llm_model: str | None = None,
    ) -> None:
        self._config = config
        self._api_key = api_key.strip()
        self._base_url = (base_url or config.stt.groq_llm.base_url).rstrip("/")
        self._whisper_model = whisper_model or config.stt.groq_llm.whisper_model
        self._llm_model = llm_model or config.stt.groq_llm.llm_model

    async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult:
        if not self._api_key:
            raise STTError("GROQ_API_KEY is not configured")

        t0 = time.perf_counter()
        headers = {"Authorization": f"Bearer {self._api_key}"}
        timeout = httpx.Timeout(
            connect=self._config.network.connect_timeout_s,
            read=self._config.network.read_timeout_s,
            write=self._config.network.read_timeout_s,
            pool=self._config.network.connect_timeout_s,
        )
        proxy = resolve_proxy(self._config, allow_socks=True)

        async with httpx.AsyncClient(proxy=proxy, timeout=timeout) as client:
            # Stage 1: Whisper transcription
            stage1_url = f"{self._base_url}/audio/transcriptions"
            form_data: dict[str, str] = {
                "model": self._whisper_model,
                "response_format": "json",
            }
            if vocab:
                form_data["prompt"] = ", ".join(vocab)

            try:
                resp1 = await client.post(
                    stage1_url,
                    headers=headers,
                    data=form_data,
                    files={"file": ("audio.wav", wav_bytes, "audio/wav")},
                )
            except httpx.HTTPError as exc:
                raise STTError(f"Groq Whisper request failed: {exc}") from exc

            if resp1.status_code >= 400:
                raise STTError(f"Groq Whisper HTTP {resp1.status_code}")

            try:
                data1 = resp1.json()
            except ValueError as exc:
                raise STTError("Groq Whisper returned invalid JSON") from exc

            raw_text = str(data1.get("text", "")).strip()
            if not raw_text:
                latency_ms = (time.perf_counter() - t0) * 1000.0
                return STTResult(text="", latency_ms=latency_ms, backend=self.name)

            # Stage 2: LLM developer-context correction (gracefully degrades to Stage 1 on failure)
            stage2_url = f"{self._base_url}/chat/completions"
            vocab_hint = f" Preferred terms: {', '.join(vocab)}." if vocab else ""
            system_msg = (
                "Fix ASR errors, punctuation, and English software developer terms/acronyms in the "
                "Chinese-English transcript while preserving exact meaning. Output ONLY the corrected "
                f"text without explanations.{vocab_hint}"
            )
            payload2 = {
                "model": self._llm_model,
                "temperature": 0.0,
                "messages": [
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": raw_text},
                ],
            }

            final_text = raw_text
            try:
                resp2 = await client.post(
                    stage2_url,
                    headers={**headers, "Content-Type": "application/json"},
                    json=payload2,
                )
                if resp2.status_code >= 400:
                    print(
                        f"[voice-suite] Groq Stage 2 LLM HTTP {resp2.status_code}; using Stage 1 transcript.",
                        file=sys.stderr,
                    )
                else:
                    data2 = resp2.json()
                    choices = data2.get("choices")
                    if isinstance(choices, list) and choices:
                        msg = choices[0].get("message") if isinstance(choices[0], dict) else None
                        corrected = msg.get("content") if isinstance(msg, dict) else None
                        if corrected and str(corrected).strip():
                            final_text = str(corrected).strip()
            except (httpx.HTTPError, ValueError) as exc:
                print(
                    f"[voice-suite] Groq Stage 2 LLM failed ({type(exc).__name__}); using Stage 1 transcript.",
                    file=sys.stderr,
                )

        latency_ms = (time.perf_counter() - t0) * 1000.0
        return STTResult(text=final_text, latency_ms=latency_ms, backend=self.name)
