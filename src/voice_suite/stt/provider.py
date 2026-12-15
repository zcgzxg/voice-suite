"""fcitx5-vinput batch custom ASR provider entrypoint (voice-stt-provider)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import re
import sys

from voice_suite.audio import process_pcm, read_wav_pcm
from voice_suite.config import AppConfig, load_config, load_env_file, resolve_xdg_paths
from voice_suite.stt import STTError, create_stt_backend

_NEWLINE_RE = re.compile(r"[\r\n]+")


def sanitize_output(text: str) -> str:
    """Replace CR/LF with single spaces and strip leading/trailing whitespace."""
    return _NEWLINE_RE.sub(" ", text).strip()


async def run_provider(
    raw_pcm: bytes,
    sample_rate: int,
    config: AppConfig,
    *,
    backend_name: str | None = None,
    overrides: dict[str, str] | None = None,
) -> str:
    """Run DSP + primary STT backend with optional fallback to local SenseVoice."""
    wav_bytes = process_pcm(
        raw_pcm,
        sample_rate,
        config.audio,
        max_duration_s=config.stt.max_duration_s,
    )
    if wav_bytes is None:
        return ""

    primary_name = (backend_name or config.stt.backend).strip() or "gemini"
    primary = create_stt_backend(primary_name, config, overrides=overrides)
    try:
        result = await primary.transcribe(wav_bytes, config.stt.vocab)
        return sanitize_output(result.text)
    except STTError as primary_exc:
        if config.stt.fallback_to_local and primary_name != "local_sensevoice":
            try:
                local = create_stt_backend("local_sensevoice", config)
                fallback_result = await local.transcribe(wav_bytes, config.stt.vocab)
                return sanitize_output(fallback_result.text)
            except STTError as local_exc:
                raise STTError(
                    f"Primary ({primary_name}) failed: {primary_exc}; "
                    f"local fallback failed: {local_exc}"
                ) from local_exc
        raise


def main() -> int:
    paths = resolve_xdg_paths()
    config = load_config(paths.config_file)
    load_env_file(paths.env_file)

    backend_name = os.environ.get("VINPUT_ASR_BACKEND", "").strip() or config.stt.backend
    sample_rate_env = os.environ.get("VINPUT_ASR_SAMPLE_RATE", "").strip()
    sample_rate = int(sample_rate_env) if sample_rate_env.isdigit() else config.audio.sample_rate

    overrides = {
        "api_key": os.environ.get("VINPUT_ASR_API_KEY", ""),
        "model": os.environ.get("VINPUT_ASR_MODEL", ""),
        "base_url": os.environ.get("VINPUT_ASR_BASE_URL", ""),
    }

    audio_path_env = os.environ.get("VINPUT_ASR_AUDIO_PATH", "").strip()
    try:
        if audio_path_env and Path(audio_path_env).is_file():
            raw_pcm, sample_rate = read_wav_pcm(Path(audio_path_env))
        else:
            raw_pcm = sys.stdin.buffer.read()
    except Exception as exc:
        print(f"Failed to read audio input: {exc}", file=sys.stderr, flush=True)
        return 1

    try:
        text = asyncio.run(
            run_provider(
                raw_pcm,
                sample_rate,
                config,
                backend_name=backend_name,
                overrides=overrides,
            )
        )
    except STTError as exc:
        print(f"STT failed: {exc}", file=sys.stderr, flush=True)
        return 1
    except Exception as exc:
        print(f"Unexpected STT error: {type(exc).__name__}", file=sys.stderr, flush=True)
        return 1

    if text:
        sys.stdout.write(text)
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
