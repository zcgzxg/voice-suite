"""Offline model manifest, SHA-256 verified downloader, and safe extractor (voice-prepare-models)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import sys
import tarfile

import httpx

from voice_suite.config import AppConfig, load_config, resolve_proxy, resolve_xdg_paths


@dataclass(frozen=True)
class ModelSpec:
    name: str
    url: str
    sha256: str
    archive: bool
    expected_paths: tuple[str, ...]
    target_relpath: str = ""


MODEL_MANIFEST: tuple[ModelSpec, ...] = (
    ModelSpec(
        name="sensevoice-int8",
        url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
            "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2"
        ),
        sha256="7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e",
        archive=True,
        expected_paths=(
            "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/model.int8.onnx",
            "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/tokens.txt",
        ),
    ),
    ModelSpec(
        name="matcha-zh-en",
        url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
            "matcha-icefall-zh-en.tar.bz2"
        ),
        sha256="271b804af570400d3bcdcb53bf6e53cc9f75180ee763b9f13eb5eaf2b0d086ef",
        archive=True,
        expected_paths=(
            "matcha-icefall-zh-en/model-steps-3.onnx",
            "matcha-icefall-zh-en/tokens.txt",
            "matcha-icefall-zh-en/lexicon.txt",
            "matcha-icefall-zh-en/espeak-ng-data",
            "matcha-icefall-zh-en/phone-zh.fst",
            "matcha-icefall-zh-en/date-zh.fst",
            "matcha-icefall-zh-en/number-zh.fst",
        ),
    ),
    ModelSpec(
        name="vocos-16khz-univ",
        url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/vocoder-models/"
            "vocos-16khz-univ.onnx"
        ),
        sha256="b599142a1fb8ff03de3e84ac35ff537c619e56f4267a6fe894851a42844acf9e",
        archive=False,
        target_relpath="vocos-16khz-univ.onnx",
        expected_paths=("vocos-16khz-univ.onnx",),
    ),
)


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_extract_tar(archive_path: Path, dest_dir: Path) -> None:
    """Extract tar archive with strict path traversal protection."""
    dest_resolved = dest_dir.resolve()
    with tarfile.open(archive_path, "r:*") as tf:
        members = tf.getmembers()
        for member in members:
            if member.issym() or member.islnk():
                link_target = (dest_resolved / Path(member.name).parent / member.linkname).resolve()
                if not link_target.is_relative_to(dest_resolved):
                    raise ValueError(f"Unsafe symlink in archive: {member.name} -> {member.linkname}")
            target = (dest_resolved / member.name).resolve()
            if not target.is_relative_to(dest_resolved):
                raise ValueError(f"Unsafe path traversal in archive: {member.name}")
        tf.extractall(dest_dir, members=members, filter="data")


def is_spec_ready(spec: ModelSpec, models_dir: Path) -> bool:
    for rel in spec.expected_paths:
        p = models_dir / rel
        if not p.exists():
            return False
    if not spec.archive and spec.target_relpath:
        target = models_dir / spec.target_relpath
        if compute_sha256(target) != spec.sha256:
            return False
    return True


def download_and_verify(
    spec: ModelSpec,
    models_dir: Path,
    config: AppConfig,
    *,
    force: bool = False,
    client: httpx.Client | None = None,
) -> bool:
    """Download, verify SHA-256, and deploy a single model spec.

    Returns True if downloaded, False if skipped (already present and valid).
    """
    models_dir.mkdir(parents=True, exist_ok=True)
    if not force and is_spec_ready(spec, models_dir):
        return False

    tmp_path = models_dir / f".{spec.name}.tmp"
    proxy = resolve_proxy(config, allow_socks=True)
    timeout = httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)

    own_client = client is None
    http = client or httpx.Client(proxy=proxy, timeout=timeout, follow_redirects=True)
    try:
        h = hashlib.sha256()
        with http.stream("GET", spec.url) as resp:
            resp.raise_for_status()
            with tmp_path.open("wb") as out:
                for chunk in resp.iter_bytes(chunk_size=262144):
                    out.write(chunk)
                    h.update(chunk)

        actual_sha = h.hexdigest()
        if actual_sha != spec.sha256:
            tmp_path.unlink(missing_ok=True)
            raise ValueError(
                f"SHA-256 mismatch for {spec.name}: expected {spec.sha256}, got {actual_sha}"
            )

        if spec.archive:
            safe_extract_tar(tmp_path, models_dir)
            tmp_path.unlink(missing_ok=True)
        else:
            dest = models_dir / spec.target_relpath
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    finally:
        if own_client:
            http.close()

    return True


def prepare_models(
    models_dir: Path,
    config: AppConfig,
    *,
    force: bool = False,
    manifest: tuple[ModelSpec, ...] = MODEL_MANIFEST,
    client: httpx.Client | None = None,
) -> dict[str, str]:
    results: dict[str, str] = {}
    for spec in manifest:
        downloaded = download_and_verify(spec, models_dir, config, force=force, client=client)
        results[spec.name] = "downloaded" if downloaded else "skipped"
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="voice-prepare-models",
        description="Download and SHA-256 verify offline sherpa-onnx models for voice-suite.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-download and verify all models even if already present.",
    )
    args = parser.parse_args(argv)

    paths = resolve_xdg_paths()
    config = load_config(paths.config_file)
    try:
        results = prepare_models(paths.models_dir, config, force=args.force)
    except Exception as exc:
        print(f"[voice-prepare-models] Error: {exc}", file=sys.stderr)
        return 1

    for name, status in results.items():
        print(f"  {name}: {status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
