"""TTS/OCR control client CLI (voice-tts-ctl)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import socket
import sys
from typing import Any

from voice_suite.config import load_config, resolve_xdg_paths
from voice_suite.tts.capture import capture_ocr_region


def send_uds_command(
    sock_path: Path,
    payload: dict[str, Any],
    timeout_s: float = 3.0,
) -> dict[str, Any]:
    """Send a JSON-Lines command to voice-tts-daemon over Unix Domain Socket."""
    if not sock_path.exists():
        raise RuntimeError(
            f"TTS daemon socket not found at {sock_path}. Is `voice-tts.service` running?"
        )

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout_s)
        try:
            client.connect(str(sock_path))
        except ConnectionRefusedError as exc:
            raise RuntimeError(
                f"Connection refused on {sock_path}. Is `voice-tts.service` running?"
            ) from exc
        except OSError as exc:
            raise RuntimeError(f"Failed to connect to {sock_path}: {exc}") from exc

        wire = (json.dumps(payload) + "\n").encode("utf-8")
        client.sendall(wire)

        chunks: list[bytes] = []
        while True:
            try:
                part = client.recv(4096)
            except socket.timeout as exc:
                raise RuntimeError("Timed out waiting for voice-tts-daemon response.") from exc
            if not part:
                break
            chunks.append(part)
            if b"\n" in part:
                break

    raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
    if not raw:
        raise RuntimeError("Empty response from voice-tts-daemon.")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError(f"Malformed JSON response from voice-tts-daemon: {raw}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Unexpected response format from voice-tts-daemon.")
    return data


def tts_ctl_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="voice-tts-ctl",
        description="Control voice-tts-daemon playback and trigger region OCR.",
    )
    parser.add_argument(
        "command",
        choices=("speak", "ocr", "next", "cycle-speed"),
        help="Action to perform.",
    )
    args = parser.parse_args(argv)

    paths = resolve_xdg_paths()
    config = load_config(paths.config_file)

    if args.command == "ocr":
        try:
            text = capture_ocr_region(
                lang=config.tts.ocr_lang,
                max_bytes=config.tts.max_text_bytes,
                engine=config.tts.ocr_engine,
            )
        except Exception as exc:
            print(f"[voice-tts-ctl] OCR error: {exc}", file=sys.stderr)
            return 1
        if not text:
            return 0
        payload: dict[str, Any] = {"cmd": "speak_text", "text": text}
    elif args.command == "cycle-speed":
        payload = {"cmd": "cycle_speed"}
    else:
        payload = {"cmd": args.command}

    try:
        resp = send_uds_command(paths.tts_socket, payload)
    except RuntimeError as exc:
        print(f"[voice-tts-ctl] {exc}", file=sys.stderr)
        return 1

    if not resp.get("ok"):
        print(f"[voice-tts-ctl] Daemon error: {resp.get('error')}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(tts_ctl_main())
