"""Multi-backend STT benchmark CLI (voice-benchmark-stt)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import os
import sys
import threading

from voice_suite.audio import process_pcm, record_pipewire
from voice_suite.config import AppConfig, load_config, load_env_file, resolve_xdg_paths
from voice_suite.stt import STTBackend, STTResult, create_stt_backend

_CLOUD_ENV_KEYS = (
    ("gemini", "GEMINI_API_KEY"),
    ("qwen_asr", "DASHSCOPE_API_KEY"),
    ("groq_llm", "GROQ_API_KEY"),
)


@dataclass(frozen=True)
class BenchmarkRow:
    backend: str
    ok: bool
    latency_ms: float | None
    output: str


def is_valid_api_key(value: str | None) -> bool:
    """Filter out empty values and template placeholder keys."""
    if not value:
        return False
    stripped = value.strip()
    if not stripped:
        return False
    upper = stripped.upper()
    if upper.startswith("YOUR_") or "PLACEHOLDER" in upper or "CHANGE_ME" in upper:
        return False
    return True


def select_benchmark_backends(config: AppConfig) -> list[STTBackend]:
    """Build all cloud backends with valid API keys plus local_sensevoice."""
    backends: list[STTBackend] = []
    for name, env_var in _CLOUD_ENV_KEYS:
        if is_valid_api_key(os.environ.get(env_var)):
            backends.append(create_stt_backend(name, config))
    backends.append(create_stt_backend("local_sensevoice", config))
    return backends


async def run_benchmark(
    wav_bytes: bytes,
    config: AppConfig,
    backends: list[STTBackend] | None = None,
) -> list[BenchmarkRow]:
    """Run all selected STT backends in parallel, isolating per-backend failures."""
    targets = backends if backends is not None else select_benchmark_backends(config)

    async def _run_one(backend: STTBackend) -> STTResult:
        return await backend.transcribe(wav_bytes, config.stt.vocab)

    raw_results = await asyncio.gather(
        *(_run_one(b) for b in targets),
        return_exceptions=True,
    )

    rows: list[BenchmarkRow] = []
    for backend, res in zip(targets, raw_results):
        if isinstance(res, BaseException):
            rows.append(
                BenchmarkRow(
                    backend=backend.name,
                    ok=False,
                    latency_ms=None,
                    output=f"ERROR: {res}",
                )
            )
        else:
            rows.append(
                BenchmarkRow(
                    backend=res.backend,
                    ok=True,
                    latency_ms=res.latency_ms,
                    output=res.text,
                )
            )
    return rows


def format_benchmark_table(rows: list[BenchmarkRow]) -> str:
    """Format benchmark results into a clean terminal table."""
    lines = [
        f"{'Backend':<18} | {'Status':<6} | {'Latency':>9} | Output",
        "-" * 78,
    ]
    for row in rows:
        status = "OK" if row.ok else "FAIL"
        latency = f"{row.latency_ms:7.1f}ms" if row.latency_ms is not None else f"{'-':>9}"
        lines.append(f"{row.backend:<18} | {status:<6} | {latency} | {row.output}")
    return "\n".join(lines)


def main() -> int:
    paths = resolve_xdg_paths()
    config = load_config(paths.config_file)
    load_env_file(paths.env_file)

    backends = select_benchmark_backends(config)
    names = ", ".join(b.name for b in backends)
    print(f"Configured STT backends: {names}")
    input("Press Enter to start recording...")

    stop_event = threading.Event()
    recorded: list[bytes] = []

    def _rec() -> None:
        recorded.append(
            record_pipewire(
                config.audio.input_target or None,
                config.audio.sample_rate,
                stop_event=stop_event,
            )
        )

    rec_thread = threading.Thread(target=_rec, daemon=True)
    rec_thread.start()
    input("Recording... Press Enter to stop.")
    stop_event.set()
    rec_thread.join(timeout=5.0)

    raw_pcm = recorded[0] if recorded else b""
    wav_bytes = process_pcm(
        raw_pcm,
        config.audio.sample_rate,
        config.audio,
        max_duration_s=config.stt.max_duration_s,
    )
    if wav_bytes is None:
        print("Audio too short or empty; nothing to benchmark.", file=sys.stderr)
        return 1

    rows = asyncio.run(run_benchmark(wav_bytes, config, backends=backends))
    print()
    print(format_benchmark_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
