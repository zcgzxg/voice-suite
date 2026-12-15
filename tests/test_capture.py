"""Tests for voice_suite.tts.capture."""

from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess

import pytest

from voice_suite.tts import capture as cap_mod
from voice_suite.tts.capture import SelectionState, capture_ocr_region, capture_selection


class _FakeSubproc:
    def __init__(self, stdout: bytes, returncode: int = 0, delay: float = 0.0):
        self._stdout = stdout
        self.returncode = returncode
        self._delay = delay
        self.killed = False

    async def communicate(self):
        if self._delay:
            await asyncio.sleep(self._delay)
        return self._stdout, b""

    def kill(self):
        self.killed = True

    async def wait(self):
        return -9


def _mock_wl_paste(monkeypatch, primary_mimes: str, primary_data: bytes, clip_mimes: str, clip_data: bytes):
    async def fake_exec(*cmd, **kwargs):
        args = cmd[1:]
        is_primary = "--primary" in args
        if "--list-types" in args:
            out = (primary_mimes if is_primary else clip_mimes).encode("utf-8")
            return _FakeSubproc(out, 0)
        out = primary_data if is_primary else clip_data
        return _FakeSubproc(out, 0)

    monkeypatch.setattr(cap_mod.asyncio, "create_subprocess_exec", fake_exec)


async def test_selection_state_truth_table_and_reread_clipboard(monkeypatch) -> None:
    state = SelectionState()

    # 1. Both populated initially -> primary changed, so primary wins
    _mock_wl_paste(monkeypatch, "text/plain\n", b"primary-1", "text/plain\n", b"clip-1")
    assert await capture_selection(state) == "primary-1"
    assert state.last_source == "primary"

    # 2. Clipboard changes while primary stays the same (e.g. Ctrl+C in Zed) -> clipboard wins
    _mock_wl_paste(monkeypatch, "text/plain\n", b"primary-1", "text/plain\n", b"clip-2")
    assert await capture_selection(state) == "clip-2"
    assert state.last_source == "clipboard"

    # 3. Neither changes (user presses Meta+R again to re-read clipboard) -> must NOT jump back to old primary
    assert await capture_selection(state) == "clip-2"
    assert state.last_source == "clipboard"

    # 4. Primary changes -> primary wins
    _mock_wl_paste(monkeypatch, "text/plain\n", b"primary-2", "text/plain\n", b"clip-2")
    assert await capture_selection(state) == "primary-2"
    assert state.last_source == "primary"


async def test_mime_whitelist_and_max_bytes_truncation(monkeypatch) -> None:
    state = SelectionState()
    # Primary is image/png (rejected), clipboard is text/plain (accepted & truncated)
    _mock_wl_paste(monkeypatch, "image/png\n", b"\x89PNG", "text/plain;charset=utf-8\n", b"A" * 500)
    text = await capture_selection(state, max_bytes=100)
    assert len(text) == 100
    assert text == "A" * 100


async def test_wl_paste_timeout_kills_process(monkeypatch) -> None:
    hanging = _FakeSubproc(b"never", 0, delay=5.0)

    async def fake_exec(*cmd, **kwargs):
        return hanging

    monkeypatch.setattr(cap_mod.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(cap_mod, "_WL_PASTE_TIMEOUT_S", 0.05)

    res = await cap_mod._run_wl_paste(["--list-types"], timeout=0.05)
    assert res is None
    assert hanging.killed is True


def test_capture_ocr_region_cancel_returns_empty_and_cleans_temp(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    def fake_run(cmd, capture_output=True, check=False):
        # User pressed Esc: spectacle exits non-zero and leaves 0-byte file
        return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"")

    monkeypatch.setattr(cap_mod.subprocess, "run", fake_run)
    assert capture_ocr_region() == ""
    assert list(tmp_path.glob("voice-ocr-*.png")) == []


def test_capture_ocr_region_tesseract_success_and_cleanup(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    def fake_run(cmd, capture_output=True, check=False):
        if cmd[0] == "spectacle":
            out_path = Path(cmd[cmd.index("-o") + 1])
            out_path.write_bytes(b"fake-png-bytes")
            return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")
        if cmd[0] == "tesseract":
            assert "-l" in cmd
            assert "chi_sim+eng" in cmd
            return subprocess.CompletedProcess(cmd, 0, stdout="识别结果 Hello".encode("utf-8"), stderr=b"")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    monkeypatch.setattr(cap_mod.subprocess, "run", fake_run)
    assert capture_ocr_region("chi_sim+eng", engine="tesseract") == "识别结果 Hello"
    assert list(tmp_path.glob("voice-ocr-*.png")) == []


def test_capture_ocr_region_rapidocr_default_and_line_merge(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    def fake_run(cmd, capture_output=True, check=False):
        assert cmd[0] == "spectacle"
        out_path = Path(cmd[cmd.index("-o") + 1])
        out_path.write_bytes(b"fake-png-bytes")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    fake_boxes = [
        [[[10, 10], [200, 10], [200, 34], [10, 34]], "正在安装", 0.99],
        [[[210, 12], [400, 12], [400, 34], [210, 34]], "rapidocr", 0.98],
        [[[10, 50], [100, 50], [100, 74], [10, 74]], "Hello", 0.99],
        [[[110, 52], [200, 52], [200, 74], [110, 74]], "World", 0.99],
    ]
    monkeypatch.setattr(cap_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(cap_mod, "_RAPIDOCR_ENGINE", lambda _path: (fake_boxes, None))
    assert capture_ocr_region() == "正在安装rapidocr\nHello World"
    assert list(tmp_path.glob("voice-ocr-*.png")) == []


def test_capture_ocr_region_missing_binary_raises_and_cleans(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    def fake_run(cmd, capture_output=True, check=False):
        raise FileNotFoundError("spectacle not found")

    monkeypatch.setattr(cap_mod.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="spectacle"):
        capture_ocr_region()
    assert list(tmp_path.glob("voice-ocr-*.png")) == []
