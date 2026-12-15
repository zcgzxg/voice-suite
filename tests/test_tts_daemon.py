"""Tests for voice_suite.tts.daemon and voice_suite.tts.engines."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from edge_tts.exceptions import NoAudioReceived
import pytest

from voice_suite.config import AppConfig, QwenTTSConfig, TTSConfig, XDGPaths
from voice_suite.tts import daemon as daemon_mod
from voice_suite.tts import engines as engines_mod
from voice_suite.tts.engines import (
    EdgeTTSEngine,
    QwenTTSEngine,
    TTSError,
    _is_qwen_invalid_text_error,
    _resolve_qwen_tts_url,
    _strip_wav_header,
)


class _FakeStdin:
    def write(self, data: bytes) -> None:
        pass

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        pass


class _FakePwCat:
    def __init__(self, cmd: tuple[str, ...], hold_event: asyncio.Event | None = None):
        self.cmd = cmd
        self.stdin = _FakeStdin()
        self.returncode: int | None = None
        self.terminated = False
        self.killed = False
        self._hold = hold_event
        self._done = asyncio.Event()
        if hold_event is None:
            self.returncode = 0
            self._done.set()

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15
        self._done.set()

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        self._done.set()

    async def wait(self) -> int:
        if self._hold is not None:
            done_task = asyncio.create_task(self._done.wait())
            hold_task = asyncio.create_task(self._hold.wait())
            _, pending = await asyncio.wait(
                {done_task, hold_task}, return_when=asyncio.FIRST_COMPLETED
            )
            for p in pending:
                p.cancel()
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


class _MockEngine:
    def __init__(self, sample_rate: int, fail_once: bool = False):
        self._sr = sample_rate
        self.fail_once = fail_once
        self.calls: list[tuple[str, float]] = []

    @property
    def sample_rate(self) -> int:
        return self._sr

    async def synthesize(self, text: str, speed: float) -> bytes:
        self.calls.append((text, speed))
        if self.fail_once:
            self.fail_once = False
            raise TTSError("simulated timeout")
        return b"\x00\x01" * 160


def _make_paths(tmp_path: Path) -> XDGPaths:
    return XDGPaths(
        config_dir=tmp_path / "cfg",
        cache_dir=tmp_path / "cache",
        state_dir=tmp_path / "state",
        runtime_dir=tmp_path / "run",
    )


async def test_daemon_uds_speak_next_preempt_and_cycle_speed(monkeypatch, tmp_path: Path) -> None:
    spawned_pw: list[_FakePwCat] = []
    notify_calls: list[tuple[str, ...]] = []
    hold = asyncio.Event()

    async def fake_exec(*cmd, **kwargs):
        if cmd[0] == "pw-cat":
            proc = _FakePwCat(cmd, hold_event=hold)
            spawned_pw.append(proc)
            return proc
        if cmd[0] == "notify-send":
            notify_calls.append(cmd)
            return _FakePwCat(cmd, hold_event=None)
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(daemon_mod.asyncio, "create_subprocess_exec", fake_exec)

    edge = _MockEngine(24000)
    local = _MockEngine(16000)
    paths = _make_paths(tmp_path)

    async def fake_capture(state, max_bytes):
        return "第一句。第二句。"

    d = daemon_mod.VoiceTTSDaemon(
        AppConfig(), paths, edge_engine=edge, local_engine=local, capture_fn=fake_capture
    )

    # Idle next -> idle
    r_idle = await d.handle_command({"cmd": "next"})
    assert r_idle["status"] == "idle"

    # Speak starts playing sentence 0
    r_play = await d.handle_command({"cmd": "speak"})
    assert r_play == {"ok": True, "status": "playing", "speed": 1.25, "error": None}
    await asyncio.sleep(0.02)
    assert len(spawned_pw) == 1
    assert "--raw" in spawned_pw[0].cmd
    assert "24000" in spawned_pw[0].cmd

    # cycle_speed wraps & persists & preempts current pw-cat
    r_spd = await d.handle_command({"cmd": "cycle_speed"})
    assert r_spd["status"] == "speed_updated"
    assert r_spd["speed"] == 1.5
    assert spawned_pw[0].terminated is True
    persisted = json.loads(paths.state_file.read_text(encoding="utf-8"))
    assert persisted == {"speed": 1.5}
    await asyncio.sleep(0.02)
    assert len(notify_calls) >= 1

    # next skips to sentence 1
    r_next = await d.handle_command({"cmd": "next"})
    assert r_next["status"] == "skipped"
    await asyncio.sleep(0.02)
    assert d.current_idx == 1

    # next on last sentence stops
    r_stop = await d.handle_command({"cmd": "next"})
    assert r_stop["status"] == "stopped"
    assert d.is_speaking is False

    # Wrap speed 1.5 -> 1.75 -> 2.0 -> 1.0
    for expected in (1.75, 2.0, 1.0):
        res = await d.handle_command({"cmd": "cycle_speed"})
        assert res["speed"] == expected


async def test_daemon_secret_guard_forces_local_16k(monkeypatch, tmp_path: Path) -> None:
    spawned_pw: list[_FakePwCat] = []

    async def fake_exec(*cmd, **kwargs):
        proc = _FakePwCat(cmd, hold_event=None)
        if cmd[0] == "pw-cat":
            spawned_pw.append(proc)
        return proc

    monkeypatch.setattr(daemon_mod.asyncio, "create_subprocess_exec", fake_exec)

    edge = _MockEngine(24000)
    local = _MockEngine(16000)
    d = daemon_mod.VoiceTTSDaemon(
        AppConfig(), _make_paths(tmp_path), edge_engine=edge, local_engine=local
    )

    resp = await d.handle_command(
        {"cmd": "speak_text", "text": "我的密钥是 sk-1234567890abcdef1234"}
    )
    assert resp["status"] == "playing"
    await asyncio.sleep(0.03)
    assert len(edge.calls) == 0
    assert len(local.calls) == 1
    assert len(spawned_pw) == 1
    assert "16000" in spawned_pw[0].cmd


async def test_edge_timeout_trips_circuit_and_retries_same_sentence_locally(
    monkeypatch, tmp_path: Path
) -> None:
    spawned_pw: list[_FakePwCat] = []

    async def fake_exec(*cmd, **kwargs):
        proc = _FakePwCat(cmd, hold_event=None)
        if cmd[0] == "pw-cat":
            spawned_pw.append(proc)
        return proc

    monkeypatch.setattr(daemon_mod.asyncio, "create_subprocess_exec", fake_exec)

    cfg = AppConfig(tts=TTSConfig(edge_timeout_s=0.05, edge_circuit_breaker_s=60.0))
    edge = EdgeTTSEngine(cfg)

    async def slow_fetch(text, rate, proxy):
        await asyncio.sleep(1.0)
        return b""

    monkeypatch.setattr(edge, "_fetch_mp3", slow_fetch)

    local = _MockEngine(16000)
    d = daemon_mod.VoiceTTSDaemon(cfg, _make_paths(tmp_path), edge_engine=edge, local_engine=local)

    await d.handle_command({"cmd": "speak_text", "text": "第一句。第二句。"})
    await asyncio.sleep(0.15)

    assert edge.is_circuit_open() is True
    # Both sentences played locally without dropping sentence 0
    assert [c[0] for c in local.calls] == ["第一句。", "第二句。"]
    assert all("16000" in p.cmd for p in spawned_pw)


async def test_edge_no_audio_received_does_not_trip_circuit(monkeypatch) -> None:
    cfg = AppConfig()
    edge = EdgeTTSEngine(cfg)

    async def raise_no_audio(text, rate, proxy):
        raise NoAudioReceived("no audio")

    monkeypatch.setattr(edge, "_fetch_mp3", raise_no_audio)
    out = await edge.synthesize("...", 1.25)
    assert out == b""
    assert edge.is_circuit_open() is False


def test_qwen_tts_helpers() -> None:
    assert (
        _resolve_qwen_tts_url("https://ws.cn-beijing.maas.aliyuncs.com/compatible-mode/v1")
        == "https://ws.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    )
    assert (
        _resolve_qwen_tts_url(
            "https://ws.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
        )
        == "https://ws.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    )

    pcm = b"\x01\x02\x03\x04"
    wav = b"RIFF" + (36 + len(pcm)).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little")
    wav += b"\x00" * 16 + b"data" + len(pcm).to_bytes(4, "little") + pcm
    assert _strip_wav_header(wav) == pcm
    assert _strip_wav_header(pcm) == pcm


async def test_daemon_uses_qwen_tts_and_falls_back_on_error(
    monkeypatch, tmp_path: Path, capsys
) -> None:
    spawned_pw: list[_FakePwCat] = []

    async def fake_exec(*cmd, **kwargs):
        proc = _FakePwCat(cmd, hold_event=None)
        if cmd[0] == "pw-cat":
            spawned_pw.append(proc)
        return proc

    monkeypatch.setattr(daemon_mod.asyncio, "create_subprocess_exec", fake_exec)

    cfg = AppConfig(tts=TTSConfig(engine="qwen_tts", fallback_to_local=True))
    edge = _MockEngine(24000)
    qwen = _MockEngine(24000)
    local = _MockEngine(16000)
    d = daemon_mod.VoiceTTSDaemon(
        cfg, _make_paths(tmp_path), edge_engine=edge, qwen_engine=qwen, local_engine=local
    )

    await d.handle_command({"cmd": "speak_text", "text": "你好世界。"})
    await asyncio.sleep(0.03)
    assert len(qwen.calls) == 1
    assert len(edge.calls) == 0
    assert len(local.calls) == 0
    assert "24000" in spawned_pw[0].cmd

    # On QwenTTSEngine error, daemon logs warning and falls back to local
    qwen.fail_once = True
    await d.handle_command({"cmd": "speak_text", "text": "测试降级。"})
    await asyncio.sleep(0.03)
    assert len(local.calls) == 1
    assert "16000" in spawned_pw[-1].cmd
    assert "falling back to local" in capsys.readouterr().err


async def test_qwen_tts_missing_key_trips_circuit(monkeypatch) -> None:
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    cfg = AppConfig(tts=TTSConfig(engine="qwen_tts", qwen_tts=QwenTTSConfig(timeout_s=1.0)))
    qwen = QwenTTSEngine(cfg)
    with pytest.raises(TTSError, match="DASHSCOPE_API_KEY"):
        await qwen.synthesize("测试", 1.25)
    assert qwen.is_circuit_open() is True


async def test_qwen_tts_invalid_text_does_not_trip_circuit(monkeypatch) -> None:
    assert _is_qwen_invalid_text_error(
        400,
        'id:1\nevent:error\n:HTTP_STATUS/400\ndata:{"code":"InvalidParameter","message":"Due to invalid text, invalid audio was returned."}',
    )
    assert _is_qwen_invalid_text_error("InvalidParameter", "Due to invalid text, invalid audio was returned.")
    assert not _is_qwen_invalid_text_error(400, '{"code":"InvalidParameter","message":"Invalid voice"}')

    class _FakeResp:
        def __init__(self, status_code: int, body: bytes):
            self.status_code = status_code
            self._body = body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aread(self) -> bytes:
            return self._body

        async def aiter_lines(self):
            for line in self._body.decode("utf-8").splitlines():
                yield line

    class _FakeClient:
        status_to_return = 400
        body_to_return = b'data:{"code":"InvalidParameter","message":"Due to invalid text, invalid audio was returned."}'

        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, method, url, json=None, headers=None):
            return _FakeResp(self.status_to_return, self.body_to_return)

    monkeypatch.setattr(engines_mod.httpx, "AsyncClient", _FakeClient)
    cfg = AppConfig(tts=TTSConfig(engine="qwen_tts", qwen_tts=QwenTTSConfig(timeout_s=1.0, circuit_breaker_s=15.0)))
    qwen = QwenTTSEngine(cfg, api_key="test-key")

    assert await qwen.synthesize("────", 1.25) == b""
    assert qwen.is_circuit_open() is False

    _FakeClient.status_to_return = 500
    _FakeClient.body_to_return = b'{"message":"internal error"}'
    with pytest.raises(TTSError, match="Qwen TTS HTTP 500"):
        await qwen.synthesize("正常文本", 1.25)
    assert qwen.is_circuit_open() is True
