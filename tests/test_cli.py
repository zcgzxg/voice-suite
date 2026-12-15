"""Tests for voice_suite.cli (voice-tts-ctl)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from voice_suite import cli as cli_mod
from voice_suite.config import AppConfig, XDGPaths
from voice_suite.tts.daemon import VoiceTTSDaemon


def test_cli_missing_socket_returns_1(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    rc = cli_mod.tts_ctl_main(["speak"])
    assert rc == 1
    assert "socket not found" in capsys.readouterr().err.lower()


def test_cli_ocr_cancel_exits_zero_silently(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setattr(cli_mod, "capture_ocr_region", lambda lang, max_bytes, engine="rapidocr": "")

    rc = cli_mod.tts_ctl_main(["ocr"])
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_cli_subcommands_send_expected_uds_payloads(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))

    sent: list[dict[str, object]] = []

    def fake_send(sock_path: Path, payload: dict[str, object], timeout_s: float = 3.0):
        sent.append(payload)
        return {"ok": True, "status": "ok", "speed": 1.25, "error": None}

    monkeypatch.setattr(cli_mod, "send_uds_command", fake_send)
    monkeypatch.setattr(cli_mod, "capture_ocr_region", lambda lang, max_bytes, engine="rapidocr": "OCR 文本")

    assert cli_mod.tts_ctl_main(["speak"]) == 0
    assert cli_mod.tts_ctl_main(["next"]) == 0
    assert cli_mod.tts_ctl_main(["cycle-speed"]) == 0
    assert cli_mod.tts_ctl_main(["ocr"]) == 0

    assert sent == [
        {"cmd": "speak"},
        {"cmd": "next"},
        {"cmd": "cycle_speed"},
        {"cmd": "speak_text", "text": "OCR 文本"},
    ]


async def test_cli_send_uds_command_against_real_unix_server(tmp_path: Path) -> None:
    paths = XDGPaths(
        config_dir=tmp_path / "cfg",
        cache_dir=tmp_path / "cache",
        state_dir=tmp_path / "state",
        runtime_dir=tmp_path / "run",
    )
    daemon = VoiceTTSDaemon(AppConfig(), paths)
    await daemon.start()
    try:
        resp = await asyncio.to_thread(
            cli_mod.send_uds_command, paths.tts_socket, {"cmd": "next"}
        )
        assert resp["ok"] is True
        assert resp["status"] == "idle"
    finally:
        await daemon.stop()
