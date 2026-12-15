"""STT subpackage exports and backend factory."""

from __future__ import annotations

import os

from voice_suite.config import AppConfig
from voice_suite.stt.base import STTBackend, STTError, STTResult
from voice_suite.stt.gemini import GeminiSTTBackend
from voice_suite.stt.groq_llm import GroqLLMBackend
from voice_suite.stt.local_sensevoice import LocalSenseVoiceBackend
from voice_suite.stt.qwen_asr import QwenASRBackend

__all__ = [
    "STTBackend",
    "STTError",
    "STTResult",
    "GeminiSTTBackend",
    "QwenASRBackend",
    "GroqLLMBackend",
    "LocalSenseVoiceBackend",
    "create_stt_backend",
]


def create_stt_backend(
    name: str,
    config: AppConfig,
    overrides: dict[str, str] | None = None,
) -> STTBackend:
    """Instantiate an STTBackend by name with optional VINPUT_ASR_* overrides."""
    ov = overrides or {}
    api_key_ov = ov.get("api_key", "").strip()
    model_ov = ov.get("model", "").strip() or None
    base_url_ov = ov.get("base_url", "").strip() or None

    if name == "gemini":
        return GeminiSTTBackend(
            config,
            api_key=api_key_ov or os.environ.get("GEMINI_API_KEY", ""),
            base_url=base_url_ov,
            model=model_ov,
        )
    if name == "qwen_asr":
        return QwenASRBackend(
            config,
            api_key=api_key_ov or os.environ.get("DASHSCOPE_API_KEY", ""),
            base_url=base_url_ov,
            model=model_ov,
        )
    if name == "groq_llm":
        return GroqLLMBackend(
            config,
            api_key=api_key_ov or os.environ.get("GROQ_API_KEY", ""),
            base_url=base_url_ov,
            whisper_model=model_ov,
        )
    if name == "local_sensevoice":
        return LocalSenseVoiceBackend(config)

    raise STTError(f"Unknown STT backend: {name}")
