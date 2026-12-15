"""Shared configuration schema, XDG path resolution, env loader, and proxy policy."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import sys
from typing import Any
from urllib.parse import urlparse

import yaml


@dataclass(frozen=True)
class XDGPaths:
    config_dir: Path
    cache_dir: Path
    state_dir: Path
    runtime_dir: Path

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.yaml"

    @property
    def env_file(self) -> Path:
        return self.config_dir / "env"

    @property
    def models_dir(self) -> Path:
        return self.cache_dir / "models"

    @property
    def state_file(self) -> Path:
        return self.state_dir / "state.json"

    @property
    def tts_socket(self) -> Path:
        return self.runtime_dir / "voice-tts.sock"


@dataclass
class NetworkConfig:
    proxy: str = ""
    connect_timeout_s: float = 3.0
    read_timeout_s: float = 8.0


@dataclass
class GeminiSTTConfig:
    base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    model: str = "gemini-2.5-flash"


DASHSCOPE_GENERATION_PATH = "/api/v1/services/aigc/multimodal-generation/generation"


@dataclass
class QwenASRConfig:
    base_url: str = f"https://dashscope.aliyuncs.com{DASHSCOPE_GENERATION_PATH}"
    model: str = "qwen-audio-3.1-asr-flash"


@dataclass
class GroqLLMConfig:
    base_url: str = "https://api.groq.com/openai/v1"
    whisper_model: str = "whisper-large-v3-turbo"
    llm_model: str = "llama-3.3-70b-versatile"


@dataclass
class STTConfig:
    backend: str = "gemini"
    fallback_to_local: bool = True
    max_duration_s: float = 60.0
    vocab: list[str] = field(default_factory=list)
    gemini: GeminiSTTConfig = field(default_factory=GeminiSTTConfig)
    qwen_asr: QwenASRConfig = field(default_factory=QwenASRConfig)
    groq_llm: GroqLLMConfig = field(default_factory=GroqLLMConfig)


@dataclass
class AudioConfig:
    input_target: str = ""
    sample_rate: int = 16000
    min_duration_s: float = 0.25
    tail_trim_ms: int = 40
    target_rms_dbfs: float = -18.0
    max_gain_db: float = 24.0
    peak_limit_dbfs: float = -1.0


@dataclass
class QwenTTSConfig:
    base_url: str = f"https://dashscope.aliyuncs.com{DASHSCOPE_GENERATION_PATH}"
    model: str = "qwen3-tts-flash"
    voice: str = "Cherry"
    language_type: str = "Auto"
    timeout_s: float = 15.0
    circuit_breaker_s: float = 15.0


@dataclass
class TTSConfig:
    engine: str = "edge"
    fallback_to_local: bool = True
    edge_voice: str = "zh-CN-XiaoxiaoNeural"
    edge_timeout_s: float = 2.5
    edge_circuit_breaker_s: float = 60.0
    qwen_tts: QwenTTSConfig = field(default_factory=QwenTTSConfig)
    default_speed: float = 1.25
    speed_presets: list[float] = field(default_factory=lambda: [1.0, 1.25, 1.5, 1.75, 2.0])
    max_text_bytes: int = 102400
    code_block_mode: str = "summarize"
    secret_guard: bool = True
    ocr_engine: str = "rapidocr"
    ocr_lang: str = "chi_sim+eng"


@dataclass
class AppConfig:
    network: NetworkConfig = field(default_factory=NetworkConfig)
    stt: STTConfig = field(default_factory=STTConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)


def resolve_xdg_paths() -> XDGPaths:
    """Resolve XDG directories for voice-suite."""
    home = Path.home()
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or (home / ".cache"))
    state_home = Path(os.environ.get("XDG_STATE_HOME") or (home / ".local" / "state"))
    runtime_env = os.environ.get("XDG_RUNTIME_DIR")
    runtime_dir = Path(runtime_env) if runtime_env else Path(f"/run/user/{os.getuid()}")
    return XDGPaths(
        config_dir=config_home / "voice-suite",
        cache_dir=cache_home / "voice-suite",
        state_dir=state_home / "voice-suite",
        runtime_dir=runtime_dir,
    )


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def load_config(path: Path | None = None) -> AppConfig:
    """Load AppConfig from YAML file, falling back to defaults for missing file or fields."""
    cfg_path = path if path is not None else resolve_xdg_paths().config_file
    if not cfg_path.exists():
        return AppConfig()

    raw_text = cfg_path.read_text(encoding="utf-8")
    data = _as_dict(yaml.safe_load(raw_text))

    net_d = _as_dict(data.get("network"))
    net_defaults = NetworkConfig()
    network = NetworkConfig(
        proxy=str(net_d.get("proxy", net_defaults.proxy) or ""),
        connect_timeout_s=float(net_d.get("connect_timeout_s", net_defaults.connect_timeout_s)),
        read_timeout_s=float(net_d.get("read_timeout_s", net_defaults.read_timeout_s)),
    )

    stt_d = _as_dict(data.get("stt"))
    stt_defaults = STTConfig()
    gem_d = _as_dict(stt_d.get("gemini"))
    qwen_d = _as_dict(stt_d.get("qwen_asr"))
    groq_d = _as_dict(stt_d.get("groq_llm"))
    vocab_raw = stt_d.get("vocab", stt_defaults.vocab)
    vocab = [str(v) for v in vocab_raw] if isinstance(vocab_raw, list) else []

    stt = STTConfig(
        backend=str(stt_d.get("backend", stt_defaults.backend)),
        fallback_to_local=bool(stt_d.get("fallback_to_local", stt_defaults.fallback_to_local)),
        max_duration_s=float(stt_d.get("max_duration_s", stt_defaults.max_duration_s)),
        vocab=vocab,
        gemini=GeminiSTTConfig(
            base_url=str(gem_d.get("base_url", stt_defaults.gemini.base_url)),
            model=str(gem_d.get("model", stt_defaults.gemini.model)),
        ),
        qwen_asr=QwenASRConfig(
            base_url=str(qwen_d.get("base_url", stt_defaults.qwen_asr.base_url)),
            model=str(qwen_d.get("model", stt_defaults.qwen_asr.model)),
        ),
        groq_llm=GroqLLMConfig(
            base_url=str(groq_d.get("base_url", stt_defaults.groq_llm.base_url)),
            whisper_model=str(groq_d.get("whisper_model", stt_defaults.groq_llm.whisper_model)),
            llm_model=str(groq_d.get("llm_model", stt_defaults.groq_llm.llm_model)),
        ),
    )

    aud_d = _as_dict(data.get("audio"))
    aud_defaults = AudioConfig()
    audio = AudioConfig(
        input_target=str(aud_d.get("input_target", aud_defaults.input_target) or ""),
        sample_rate=int(aud_d.get("sample_rate", aud_defaults.sample_rate)),
        min_duration_s=float(aud_d.get("min_duration_s", aud_defaults.min_duration_s)),
        tail_trim_ms=int(aud_d.get("tail_trim_ms", aud_defaults.tail_trim_ms)),
        target_rms_dbfs=float(aud_d.get("target_rms_dbfs", aud_defaults.target_rms_dbfs)),
        max_gain_db=float(aud_d.get("max_gain_db", aud_defaults.max_gain_db)),
        peak_limit_dbfs=float(aud_d.get("peak_limit_dbfs", aud_defaults.peak_limit_dbfs)),
    )

    tts_d = _as_dict(data.get("tts"))
    tts_defaults = TTSConfig()
    qwen_tts_d = _as_dict(tts_d.get("qwen_tts"))
    presets_raw = tts_d.get("speed_presets", tts_defaults.speed_presets)
    speed_presets = (
        [float(x) for x in presets_raw]
        if isinstance(presets_raw, list) and len(presets_raw) > 0
        else list(tts_defaults.speed_presets)
    )
    tts = TTSConfig(
        engine=str(tts_d.get("engine", tts_defaults.engine)),
        fallback_to_local=bool(tts_d.get("fallback_to_local", tts_defaults.fallback_to_local)),
        edge_voice=str(tts_d.get("edge_voice", tts_defaults.edge_voice)),
        edge_timeout_s=float(tts_d.get("edge_timeout_s", tts_defaults.edge_timeout_s)),
        edge_circuit_breaker_s=float(
            tts_d.get("edge_circuit_breaker_s", tts_defaults.edge_circuit_breaker_s)
        ),
        qwen_tts=QwenTTSConfig(
            base_url=str(qwen_tts_d.get("base_url", tts_defaults.qwen_tts.base_url)),
            model=str(qwen_tts_d.get("model", tts_defaults.qwen_tts.model)),
            voice=str(qwen_tts_d.get("voice", tts_defaults.qwen_tts.voice)),
            language_type=str(qwen_tts_d.get("language_type", tts_defaults.qwen_tts.language_type)),
            timeout_s=float(qwen_tts_d.get("timeout_s", tts_defaults.qwen_tts.timeout_s)),
            circuit_breaker_s=float(
                qwen_tts_d.get("circuit_breaker_s", tts_defaults.qwen_tts.circuit_breaker_s)
            ),
        ),
        default_speed=float(tts_d.get("default_speed", tts_defaults.default_speed)),
        speed_presets=speed_presets,
        max_text_bytes=int(tts_d.get("max_text_bytes", tts_defaults.max_text_bytes)),
        code_block_mode=str(tts_d.get("code_block_mode", tts_defaults.code_block_mode)),
        secret_guard=bool(tts_d.get("secret_guard", tts_defaults.secret_guard)),
        ocr_engine=str(tts_d.get("ocr_engine", tts_defaults.ocr_engine)),
        ocr_lang=str(tts_d.get("ocr_lang", tts_defaults.ocr_lang)),
    )

    return AppConfig(network=network, stt=stt, audio=audio, tts=tts)


def load_env_file(path: Path) -> None:
    """Parse KEY=VALUE env file and populate os.environ via setdefault (does not override)."""
    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key, value)


_SOCKS_WARNED: set[str] = set()


def resolve_proxy(config: AppConfig, allow_socks: bool = True) -> str | None:
    """Resolve effective proxy URL: config.network.proxy > HTTPS_PROXY > ALL_PROXY.

    When allow_socks=False (e.g. for edge-tts / aiohttp), socks5:// and socks5h://
    proxies are skipped with a single stderr warning and None is returned.
    """
    candidates = [
        config.network.proxy.strip(),
        os.environ.get("HTTPS_PROXY", "").strip() or os.environ.get("https_proxy", "").strip(),
        os.environ.get("ALL_PROXY", "").strip() or os.environ.get("all_proxy", "").strip(),
    ]
    proxy = next((c for c in candidates if c), None)
    if not proxy:
        return None

    scheme = urlparse(proxy).scheme.lower()
    if not allow_socks and scheme in ("socks5", "socks5h", "socks4", "socks4a"):
        if proxy not in _SOCKS_WARNED:
            _SOCKS_WARNED.add(proxy)
            print(
                f"[voice-suite] edge-tts does not support {scheme}:// proxy; falling back to direct connection.",
                file=sys.stderr,
            )
        return None

    return proxy


def resolve_dashscope_generation_url(base_url: str) -> str:
    """Normalize a DashScope/Bailian base URL to the native multimodal-generation endpoint."""
    url = base_url.strip().rstrip("/")
    if not url:
        return f"https://dashscope.aliyuncs.com{DASHSCOPE_GENERATION_PATH}"
    if "/compatible-mode" in url:
        url = url.split("/compatible-mode", 1)[0].rstrip("/")
    if url.endswith("/generation"):
        return url
    return f"{url}{DASHSCOPE_GENERATION_PATH}"
