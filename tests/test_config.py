"""Tests for voice_suite.config."""

from __future__ import annotations

from pathlib import Path

from voice_suite import config as cfg_mod
from voice_suite.config import (
    AppConfig,
    NetworkConfig,
    load_config,
    load_env_file,
    resolve_proxy,
    resolve_xdg_paths,
)


def test_load_config_defaults_when_missing(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "nonexistent.yaml")
    assert cfg.stt.backend == "gemini"
    assert cfg.stt.fallback_to_local is True
    assert cfg.stt.max_duration_s == 60.0
    assert cfg.audio.sample_rate == 16000
    assert cfg.audio.min_duration_s == 0.25
    assert cfg.audio.tail_trim_ms == 40
    assert cfg.tts.engine == "edge"
    assert cfg.tts.default_speed == 1.25
    assert cfg.tts.speed_presets == [1.0, 1.25, 1.5, 1.75, 2.0]
    assert cfg.tts.secret_guard is True


def test_load_config_partial_yaml(tmp_path: Path) -> None:
    p = tmp_path / "config.yaml"
    p.write_text(
        """
network:
  proxy: "http://127.0.0.1:7890"
stt:
  backend: "qwen_asr"
  vocab: ["git rebase", "PR", "useEffect"]
tts:
  code_block_mode: "read"
""",
        encoding="utf-8",
    )
    cfg = load_config(p)
    assert cfg.network.proxy == "http://127.0.0.1:7890"
    assert cfg.network.connect_timeout_s == 3.0
    assert cfg.stt.backend == "qwen_asr"
    assert cfg.stt.vocab == ["git rebase", "PR", "useEffect"]
    assert cfg.stt.gemini.model == "gemini-2.5-flash"
    assert cfg.tts.code_block_mode == "read"
    assert cfg.tts.edge_voice == "zh-CN-XiaoxiaoNeural"
    assert cfg.tts.qwen_tts.model == "qwen3-tts-flash"
    assert cfg.tts.qwen_tts.voice == "Cherry"


def test_load_config_qwen_tts_overrides(tmp_path: Path) -> None:
    p = tmp_path / "config.yaml"
    p.write_text(
        """
tts:
  engine: "qwen_tts"
  qwen_tts:
    base_url: "https://ws.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    model: "qwen3-tts-flash"
    voice: "Serena"
    language_type: "Chinese"
    timeout_s: 12.0
    circuit_breaker_s: 30.0
""",
        encoding="utf-8",
    )
    cfg = load_config(p)
    assert cfg.tts.engine == "qwen_tts"
    assert cfg.tts.qwen_tts.base_url.startswith("https://ws.cn-beijing.maas.aliyuncs.com/")
    assert cfg.tts.qwen_tts.voice == "Serena"
    assert cfg.tts.qwen_tts.language_type == "Chinese"
    assert cfg.tts.qwen_tts.timeout_s == 12.0
    assert cfg.tts.qwen_tts.circuit_breaker_s == 30.0


def test_resolve_xdg_paths_overrides(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))

    paths = resolve_xdg_paths()
    assert paths.config_file == tmp_path / "cfg" / "voice-suite" / "config.yaml"
    assert paths.env_file == tmp_path / "cfg" / "voice-suite" / "env"
    assert paths.models_dir == tmp_path / "cache" / "voice-suite" / "models"
    assert paths.state_file == tmp_path / "state" / "voice-suite" / "state.json"
    assert paths.tts_socket == tmp_path / "run" / "voice-tts.sock"


def test_load_env_file_parses_and_does_not_override(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("EXISTING_KEY", "from_process")
    monkeypatch.delenv("QUOTED_KEY", raising=False)
    monkeypatch.delenv("EXPORTED_KEY", raising=False)

    env_path = tmp_path / "env"
    env_path.write_text(
        """
# comment line
   
EXISTING_KEY="from_file"
QUOTED_KEY='hello-world'
export EXPORTED_KEY="bar=baz"
""",
        encoding="utf-8",
    )

    load_env_file(env_path)
    import os

    assert os.environ["EXISTING_KEY"] == "from_process"
    assert os.environ["QUOTED_KEY"] == "hello-world"
    assert os.environ["EXPORTED_KEY"] == "bar=baz"


def test_resolve_proxy_priority_and_socks_policy(monkeypatch, capsys) -> None:
    cfg_mod._SOCKS_WARNED.clear()
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.delenv("ALL_PROXY", raising=False)
    monkeypatch.delenv("all_proxy", raising=False)

    # Config proxy wins over env
    monkeypatch.setenv("HTTPS_PROXY", "http://env-https:8080")
    monkeypatch.setenv("ALL_PROXY", "socks5://env-all:1080")
    cfg = AppConfig(network=NetworkConfig(proxy="http://cfg-proxy:7890"))
    assert resolve_proxy(cfg, allow_socks=True) == "http://cfg-proxy:7890"
    assert resolve_proxy(cfg, allow_socks=False) == "http://cfg-proxy:7890"

    # Fallback to HTTPS_PROXY then ALL_PROXY
    cfg_empty = AppConfig()
    assert resolve_proxy(cfg_empty, allow_socks=True) == "http://env-https:8080"

    monkeypatch.delenv("HTTPS_PROXY")
    assert resolve_proxy(cfg_empty, allow_socks=True) == "socks5://env-all:1080"
    assert resolve_proxy(cfg_empty, allow_socks=False) is None
    err = capsys.readouterr().err
    assert "socks5://" in err
