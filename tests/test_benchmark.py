"""Tests for voice_suite.benchmark."""

from __future__ import annotations

from voice_suite.benchmark import (
    format_benchmark_table,
    is_valid_api_key,
    run_benchmark,
    select_benchmark_backends,
)
from voice_suite.config import AppConfig
from voice_suite.stt.base import STTError, STTResult


def test_is_valid_api_key_filters_placeholders() -> None:
    assert not is_valid_api_key(None)
    assert not is_valid_api_key("")
    assert not is_valid_api_key("   ")
    assert not is_valid_api_key("YOUR_GEMINI_API_KEY")
    assert not is_valid_api_key("your_dashscope_api_key")
    assert not is_valid_api_key("placeholder-token")
    assert is_valid_api_key("AIzaSyRealKey1234567890")


def test_select_benchmark_backends_skips_unconfigured(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaRealKey123")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "YOUR_DASHSCOPE_API_KEY")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    backends = select_benchmark_backends(AppConfig())
    names = [b.name for b in backends]
    assert names == ["gemini", "local_sensevoice"]


async def test_run_benchmark_isolates_failures_and_formats_table() -> None:
    class OkBackend:
        name = "gemini"

        async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult:
            return STTResult(text="git rebase main", latency_ms=420.5, backend="gemini")

    class FailBackend:
        name = "qwen_asr"

        async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult:
            raise STTError("HTTP 401")

    rows = await run_benchmark(b"RIFF....", AppConfig(), backends=[OkBackend(), FailBackend()])
    assert len(rows) == 2
    assert rows[0].ok is True
    assert rows[0].output == "git rebase main"
    assert rows[1].ok is False
    assert "HTTP 401" in rows[1].output

    table = format_benchmark_table(rows)
    assert "gemini" in table
    assert "420.5ms" in table
    assert "qwen_asr" in table
    assert "FAIL" in table
