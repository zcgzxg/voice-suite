"""Read-only Wayland selection/clipboard capture and client-side region OCR."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

_TEXT_MIMES = (
    "text/plain;charset=utf-8",
    "text/plain",
    "UTF8_STRING",
)
_WL_PASTE_TIMEOUT_S = 0.5


@dataclass
class SelectionState:
    last_primary_hash: str = ""
    last_clipboard_hash: str = ""
    last_source: str = ""  # "primary" | "clipboard" | ""


def _sha256_text(text: str) -> str:
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def _run_wl_paste(args: list[str], timeout: float = _WL_PASTE_TIMEOUT_S) -> bytes | None:
    try:
        proc = await asyncio.create_subprocess_exec(
            "wl-paste",
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return None

    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        try:
            await proc.wait()
        except Exception:
            pass
        return None

    if proc.returncode != 0:
        return None
    return stdout


async def _read_wayland_source(primary: bool, max_bytes: int) -> str:
    prefix = ["--primary"] if primary else []
    types_raw = await _run_wl_paste([*prefix, "--list-types"])
    if not types_raw:
        return ""

    available = {line.strip() for line in types_raw.decode("utf-8", errors="ignore").splitlines() if line.strip()}
    chosen_mime = next((m for m in _TEXT_MIMES if m in available), None)
    if chosen_mime is None:
        return ""

    data = await _run_wl_paste([*prefix, "--no-newline", "--type", chosen_mime])
    if not data:
        return ""

    if len(data) > max_bytes:
        data = data[:max_bytes]
    return data.decode("utf-8", errors="ignore").strip()


async def capture_selection(state: SelectionState, max_bytes: int = 102400) -> str:
    """Capture text from Wayland Primary Selection or Clipboard without simulating Ctrl+C."""
    primary_text, clipboard_text = await asyncio.gather(
        _read_wayland_source(primary=True, max_bytes=max_bytes),
        _read_wayland_source(primary=False, max_bytes=max_bytes),
    )

    primary_hash = _sha256_text(primary_text)
    clipboard_hash = _sha256_text(clipboard_text)

    primary_changed = primary_hash != state.last_primary_hash
    clipboard_changed = clipboard_hash != state.last_clipboard_hash

    chosen_text = ""
    chosen_source = state.last_source

    if clipboard_changed and not primary_changed and clipboard_text:
        chosen_text = clipboard_text
        chosen_source = "clipboard"
    elif primary_changed and primary_text:
        chosen_text = primary_text
        chosen_source = "primary"
    else:
        # Neither changed (re-read) or changed source became empty
        if state.last_source == "clipboard" and clipboard_text:
            chosen_text = clipboard_text
            chosen_source = "clipboard"
        elif state.last_source == "primary" and primary_text:
            chosen_text = primary_text
            chosen_source = "primary"
        elif primary_text:
            chosen_text = primary_text
            chosen_source = "primary"
        elif clipboard_text:
            chosen_text = clipboard_text
            chosen_source = "clipboard"

    state.last_primary_hash = primary_hash
    state.last_clipboard_hash = clipboard_hash
    state.last_source = chosen_source
    return chosen_text


_RAPIDOCR_ENGINE: object | None = None


def _merge_rapidocr_results(results: list[object] | None) -> str:
    """Group RapidOCR text boxes into visual lines and join them cleanly."""
    if not results:
        return ""

    entries: list[tuple[float, float, float, str]] = []
    for item in results:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        box, raw_text = item[0], item[1]
        text = str(raw_text).strip()
        if not text:
            continue
        if isinstance(box, (list, tuple)) and len(box) >= 4:
            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
            y_mid = (min(ys) + max(ys)) / 2.0
            height = max(max(ys) - min(ys), 1.0)
            x_min = min(xs)
        else:
            y_mid = float(len(entries)) * 100.0
            height = 20.0
            x_min = 0.0
        entries.append((y_mid, x_min, height, text))

    if not entries:
        return ""

    entries.sort(key=lambda e: (e[0], e[1]))
    lines: list[list[tuple[float, float, float, str]]] = []
    for entry in entries:
        y_mid, _x_min, height, _text = entry
        if lines:
            prev_line = lines[-1]
            line_y = sum(item[0] for item in prev_line) / len(prev_line)
            line_h = max(max(item[2] for item in prev_line), height)
            if abs(y_mid - line_y) <= line_h * 0.6:
                prev_line.append(entry)
                continue
        lines.append([entry])

    merged_lines: list[str] = []
    for line in lines:
        line.sort(key=lambda e: e[1])
        buf = line[0][3]
        for seg in line[1:]:
            part = seg[3]
            if buf and part and buf[-1].isascii() and buf[-1].isalnum() and part[0].isascii() and part[0].isalnum():
                buf = f"{buf} {part}"
            else:
                buf = f"{buf}{part}"
        merged_lines.append(buf)
    return "\n".join(merged_lines).strip()


def _ocr_with_rapidocr(image_path: Path) -> str:
    """Run local PaddleOCR PP-OCRv4 ONNX inference via rapidocr-onnxruntime."""
    global _RAPIDOCR_ENGINE
    if _RAPIDOCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR

        _RAPIDOCR_ENGINE = RapidOCR()
    results, _ = _RAPIDOCR_ENGINE(str(image_path))  # type: ignore[operator]
    return _merge_rapidocr_results(results)


def _ocr_with_tesseract(image_path: Path, lang: str) -> str:
    """Run Tesseract CLI OCR on an image file."""
    try:
        tess = subprocess.run(
            ["tesseract", str(image_path), "stdout", "-l", lang, "--psm", "6"],
            capture_output=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("`tesseract` is not installed or not in PATH.") from exc

    if tess.returncode != 0:
        err_msg = tess.stderr.decode("utf-8", errors="ignore").strip()
        raise RuntimeError(f"tesseract failed (rc={tess.returncode}): {err_msg}")
    return tess.stdout.decode("utf-8", errors="ignore").strip()


def capture_ocr_region(
    lang: str = "chi_sim+eng",
    max_bytes: int = 102400,
    *,
    engine: str = "rapidocr",
) -> str:
    """Capture a screen region via KDE Spectacle and OCR it via RapidOCR or Tesseract.

    Returns "" silently if the user cancels Spectacle (Esc -> non-zero exit & 0-byte file).
    Raises RuntimeError if spectacle or the selected OCR backend fails unexpectedly.
    """
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    fd, tmp_name = tempfile.mkstemp(prefix="voice-ocr-", suffix=".png", dir=runtime_dir)
    os.chmod(tmp_name, 0o600)
    os.close(fd)
    tmp_path = Path(tmp_name)

    try:
        try:
            spec = subprocess.run(
                ["spectacle", "-r", "-b", "-n", "-o", str(tmp_path)],
                capture_output=True,
                check=False,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("`spectacle` is not installed or not in PATH.") from exc

        file_size = tmp_path.stat().st_size if tmp_path.exists() else 0
        if spec.returncode != 0 and file_size == 0:
            return ""
        if spec.returncode != 0:
            err_msg = spec.stderr.decode("utf-8", errors="ignore").strip()
            raise RuntimeError(f"spectacle failed (rc={spec.returncode}): {err_msg}")
        if file_size == 0:
            return ""

        selected = (engine or "rapidocr").strip().lower()
        if selected == "tesseract":
            text = _ocr_with_tesseract(tmp_path, lang)
        else:
            try:
                text = _ocr_with_rapidocr(tmp_path)
            except ImportError:
                text = _ocr_with_tesseract(tmp_path, lang)

        encoded = text.encode("utf-8")
        if len(encoded) > max_bytes:
            encoded = encoded[:max_bytes]
        return encoded.decode("utf-8", errors="ignore").strip()
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
