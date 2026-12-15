"""Tests for voice_suite.models."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
import tarfile

import httpx
import pytest

from voice_suite.config import AppConfig
from voice_suite.models import (
    MODEL_MANIFEST,
    ModelSpec,
    download_and_verify,
    prepare_models,
    safe_extract_tar,
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_tar_bz2(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tf:
        for name, content in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(content)
            tf.addfile(info, io.BytesIO(content))
    return buf.getvalue()


def test_manifest_has_real_sha256_digests_and_urls() -> None:
    assert len(MODEL_MANIFEST) == 3
    for spec in MODEL_MANIFEST:
        assert spec.url.startswith("https://github.com/k2-fsa/sherpa-onnx/releases/download/")
        assert len(spec.sha256) == 64
        int(spec.sha256, 16)  # valid hex, not placeholder


def test_download_verify_atomic_replace_and_idempotent_skip(tmp_path: Path) -> None:
    payload = b"onnx-binary-data-12345"
    spec = ModelSpec(
        name="vocos-test",
        url="https://example.invalid/vocos.onnx",
        sha256=_sha256(payload),
        archive=False,
        target_relpath="vocos.onnx",
        expected_paths=("vocos.onnx",),
    )

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        res1 = prepare_models(tmp_path, AppConfig(), manifest=(spec,), client=client)
        assert res1 == {"vocos-test": "downloaded"}
        assert (tmp_path / "vocos.onnx").read_bytes() == payload
        assert not (tmp_path / ".vocos-test.tmp").exists()
        assert calls == 1

        # Second call skips idempotently
        res2 = prepare_models(tmp_path, AppConfig(), manifest=(spec,), client=client)
        assert res2 == {"vocos-test": "skipped"}
        assert calls == 1

        # --force re-downloads
        res3 = prepare_models(tmp_path, AppConfig(), force=True, manifest=(spec,), client=client)
        assert res3 == {"vocos-test": "downloaded"}
        assert calls == 2
    finally:
        client.close()


def test_sha256_mismatch_removes_tmp_and_raises(tmp_path: Path) -> None:
    spec = ModelSpec(
        name="bad-hash",
        url="https://example.invalid/model.onnx",
        sha256="0" * 64,
        archive=False,
        target_relpath="model.onnx",
        expected_paths=("model.onnx",),
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=b"bad")))
    try:
        with pytest.raises(ValueError, match="SHA-256 mismatch"):
            download_and_verify(spec, tmp_path, AppConfig(), client=client)
        assert not (tmp_path / ".bad-hash.tmp").exists()
        assert not (tmp_path / "model.onnx").exists()
    finally:
        client.close()


def test_safe_extract_tar_blocks_path_traversal(tmp_path: Path) -> None:
    evil_tar = tmp_path / "evil.tar.bz2"
    evil_tar.write_bytes(_make_tar_bz2({"../escape.txt": b"pwned"}))

    dest = tmp_path / "models"
    dest.mkdir()
    with pytest.raises(ValueError, match="Unsafe path traversal"):
        safe_extract_tar(evil_tar, dest)
    assert not (tmp_path / "escape.txt").exists()


def test_archive_download_and_extract(tmp_path: Path) -> None:
    tar_bytes = _make_tar_bz2(
        {
            "pkg/model.int8.onnx": b"model-bytes",
            "pkg/tokens.txt": b"tok\n",
        }
    )
    spec = ModelSpec(
        name="sensevoice-test",
        url="https://example.invalid/sv.tar.bz2",
        sha256=_sha256(tar_bytes),
        archive=True,
        expected_paths=("pkg/model.int8.onnx", "pkg/tokens.txt"),
    )
    client = httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=tar_bytes))
    )
    try:
        assert download_and_verify(spec, tmp_path, AppConfig(), client=client) is True
        assert (tmp_path / "pkg" / "model.int8.onnx").read_bytes() == b"model-bytes"
    finally:
        client.close()
