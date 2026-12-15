"""STT backend protocol, result dataclass, and error type."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class STTResult:
    text: str
    latency_ms: float
    backend: str


class STTError(Exception):
    """Raised when an STT backend fails to transcribe audio."""


class STTBackend(Protocol):
    name: str

    async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult: ...
