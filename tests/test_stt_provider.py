"""Tests for STT backends and fcitx5-vinput batch provider."""

from __future__ import annotations

import io
import math
from pathlib import Path
import sys
import wave

import httpx
import numpy as np
import pytest

from voice_suite.config import AppConfig
from voice_suite.stt import (
    GeminiSTTBackend,
    GroqLLMBackend,
    LocalSenseVoiceBackend,
    QwenASRBackend,
    STTError,
    STTResult,
)
from voice_suite.stt import provider as provider_mod


def _make_wav(duration_s: float = 0.6, sr: int = 16000) -> tuple[bytes, bytes]:
    t = np.arange(int(sr * duration_s)) / float(sr)
    pcm = np.round(0.2 * np.sin(2.0 * math.pi * 440.0 * t) * 32767.0).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    return pcm, buf.getvalue()


def _patch_async_client(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    def _factory(*args, **kwargs):
        kwargs.pop("proxy", None)
        return real_client(*args, transport=transport, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _factory)


async def test_gemini_backend_headers_thinking_budget_and_fence_strip(monkeypatch) -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["api_key"] = request.headers.get("x-goog-api-key")
        import json

        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": "```text\n请帮我 git rebase 一下\n```"}]
                        }
                    }
                ]
            },
        )

    _patch_async_client(monkeypatch, handler)
    _, wav_bytes = _make_wav()
    backend = GeminiSTTBackend(AppConfig(), api_key="test-gemini-key")
    res = await backend.transcribe(wav_bytes, ["git rebase", "PR"])

    assert res.text == "请帮我 git rebase 一下"
    assert res.backend == "gemini"
    assert seen["api_key"] == "test-gemini-key"
    body = seen["body"]
    assert isinstance(body, dict)
    assert body["generationConfig"]["temperature"] == 0.0
    assert body["generationConfig"]["thinkingConfig"]["thinkingBudget"] == 0

    # Gemini 3.x models use thinkingLevel=MINIMAL instead of thinkingBudget=0
    backend3 = GeminiSTTBackend(AppConfig(), api_key="test-gemini-key", model="gemini-3.5-flash-lite")
    res3 = await backend3.transcribe(wav_bytes, ["git rebase"])
    assert res3.text == "请帮我 git rebase 一下"
    assert seen["body"]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}


async def test_gemini_empty_candidates_raises(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"candidates": []})

    _patch_async_client(monkeypatch, handler)
    _, wav_bytes = _make_wav()
    backend = GeminiSTTBackend(AppConfig(), api_key="test-key")
    with pytest.raises(STTError):
        await backend.transcribe(wav_bytes, [])


async def test_qwen_asr_payload_and_response(monkeypatch) -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["sse"] = request.headers.get("x-dashscope-sse")
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={"output": {"text": "提交 PR 到 阿里云"}},
        )

    _patch_async_client(monkeypatch, handler)
    _, wav_bytes = _make_wav()
    backend = QwenASRBackend(
        AppConfig(),
        api_key="dash-key",
        base_url="https://ws.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
    )
    res = await backend.transcribe(wav_bytes, ["PR", " 阿里云 ", "PR", ""])
    assert res.text == "提交 PR 到 阿里云"
    assert (
        seen["url"]
        == "https://ws.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    )
    assert seen["auth"] == "Bearer dash-key"
    assert seen["sse"] == "disable"
    body = seen["body"]
    assert isinstance(body, dict)
    assert body["model"] == "qwen-audio-3.1-asr-flash"
    messages = body["input"]["messages"]
    assert messages[0]["content"][0]["type"] == "input_text"
    user_content = messages[1]["content"]
    assert user_content[0]["type"] == "input_audio"
    assert user_content[0]["input_audio"]["data"].startswith("data:audio/wav;base64,")
    assert body["parameters"]["format"] == "wav"
    assert body["parameters"]["sample_rate"] == "16000"
    assert body["parameters"]["language_hints"] == ["zh", "en"]
    assert body["parameters"]["vocabulary"] == {"PR": 4, "阿里云": 4}


async def test_qwen_asr_retries_transient_error_and_reports_exc_type(monkeypatch) -> None:
    attempts = {"count": 0}
    mode = {"fail_all": False}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if mode["fail_all"] or attempts["count"] == 1:
            raise httpx.ConnectTimeout("", request=request)
        return httpx.Response(200, json={"text": "重试成功"})

    _patch_async_client(monkeypatch, handler)
    _, wav_bytes = _make_wav()
    backend = QwenASRBackend(AppConfig(), api_key="dash-key")
    res = await backend.transcribe(wav_bytes, [])
    assert res.text == "重试成功"
    assert attempts["count"] == 2

    mode["fail_all"] = True
    with pytest.raises(STTError, match="ConnectTimeout"):
        await backend.transcribe(wav_bytes, [])


async def test_groq_stage1_empty_short_circuits(monkeypatch) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"text": "   "})

    _patch_async_client(monkeypatch, handler)
    _, wav_bytes = _make_wav()
    backend = GroqLLMBackend(AppConfig(), api_key="gsk-key")
    res = await backend.transcribe(wav_bytes, ["API"])
    assert res.text == ""
    assert len(calls) == 1
    assert calls[0].endswith("/audio/transcriptions")


async def test_groq_stage2_failure_degrades_to_stage1(monkeypatch, capsys) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "帮我看下这个 API"})
        return httpx.Response(503, text="Service Unavailable")

    _patch_async_client(monkeypatch, handler)
    _, wav_bytes = _make_wav()
    backend = GroqLLMBackend(AppConfig(), api_key="gsk-key")
    res = await backend.transcribe(wav_bytes, ["API"])
    assert res.text == "帮我看下这个 API"
    err = capsys.readouterr().err
    assert "Stage 2" in err
    assert "帮我看下这个 API" not in err


async def test_local_sensevoice_missing_model_raises(tmp_path: Path) -> None:
    _, wav_bytes = _make_wav()
    backend = LocalSenseVoiceBackend(AppConfig(), models_dir=tmp_path)
    with pytest.raises(STTError, match="voice-prepare-models"):
        await backend.transcribe(wav_bytes, [])


async def test_provider_fallback_to_local_and_newline_strip(monkeypatch) -> None:
    class FailingPrimary:
        name = "gemini"

        async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult:
            raise STTError("network timeout")

    class FakeLocal:
        name = "local_sensevoice"

        async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult:
            return STTResult(text="第一行\n第二行\r\n", latency_ms=120.0, backend="local_sensevoice")

    def fake_factory(name: str, config: AppConfig, overrides=None):
        return FailingPrimary() if name == "gemini" else FakeLocal()

    monkeypatch.setattr(provider_mod, "create_stt_backend", fake_factory)
    pcm, _ = _make_wav(0.6)
    out = await provider_mod.run_provider(pcm, 16000, AppConfig())
    assert out == "第一行 第二行"


def test_provider_main_audio_path_and_stdin(monkeypatch, tmp_path: Path, capsys) -> None:
    pcm, wav_bytes = _make_wav(0.6)
    wav_path = tmp_path / "in.wav"
    wav_path.write_bytes(wav_bytes)

    class EchoBackend:
        name = "gemini"

        async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult:
            return STTResult(text="hello\nworld", latency_ms=10.0, backend="gemini")

    monkeypatch.setattr(provider_mod, "create_stt_backend", lambda name, cfg, overrides=None: EchoBackend())
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("VINPUT_ASR_AUDIO_PATH", str(wav_path))

    rc = provider_mod.main()
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.out == "hello world"
    assert not captured.out.endswith("\n")

    # Test stdin mode
    monkeypatch.delenv("VINPUT_ASR_AUDIO_PATH", raising=False)

    class FakeStdin:
        def __init__(self, data: bytes):
            self.buffer = io.BytesIO(data)

    monkeypatch.setattr(sys, "stdin", FakeStdin(pcm))
    rc2 = provider_mod.main()
    assert rc2 == 0
    assert capsys.readouterr().out == "hello world"


def test_provider_main_all_fail_returns_exit_1(monkeypatch, tmp_path: Path, capsys) -> None:
    pcm, _ = _make_wav(0.6)

    class AlwaysFail:
        name = "gemini"

        async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult:
            raise STTError("boom")

    monkeypatch.setattr(provider_mod, "create_stt_backend", lambda name, cfg, overrides=None: AlwaysFail())
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.delenv("VINPUT_ASR_AUDIO_PATH", raising=False)

    class FakeStdin:
        def __init__(self, data: bytes):
            self.buffer = io.BytesIO(data)

    monkeypatch.setattr(sys, "stdin", FakeStdin(pcm))
    rc = provider_mod.main()
    assert rc == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "STT failed" in captured.err


def test_entry_py_missing_binary_exits_1(tmp_path: Path) -> None:
    import os
    import subprocess

    entry_script = Path(__file__).resolve().parent.parent / "providers" / "fcitx5-vinput" / "voice-suite" / "entry.py"
    env = dict(os.environ)
    env["VOICE_STT_PROVIDER_BIN"] = str(tmp_path / "does-not-exist")
    proc = subprocess.run(
        [sys.executable, str(entry_script)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert proc.stdout == ""
    assert "voice-stt-provider not found" in proc.stderr
