# voice-suite Custom Batch ASR Provider (`fcitx5-vinput` v3.x)

本目录提供适配 `fcitx5-vinput`（`vinput-universe/vinput` v3.0.1+）的自定义批处理 ASR Provider（`stream: false`）。

## 实测契约（`fcitx5-vinput` v3.0.1）

- **用户 Provider 脚本目录**：`${XDG_DATA_HOME:-$HOME/.local/share}/vinput/providers/voice-suite/`
- **宿主配置文件**：`${XDG_CONFIG_HOME:-$HOME/.config}/vinput/config.json`
- **默认宿主超时**：`timeout_ms: 15000`（可在 `asr.providers[]` 中按需调整；大于 `voice-suite` 云端超时 + 本地兜底总预算）
- **批处理输入（双兼容）**：
  - `fcitx5-vinput` v3.0.1 批处理模式（`stream: false`）通过 `stdin` 管道直接传入原始 `16000 Hz`、单声道、`s16le` PCM 字节流；
  - 若上游/测试环境设置了 `VINPUT_ASR_AUDIO_PATH` 指向有效 WAV 文件，`voice-stt-provider` 会优先读取该文件。
- **批处理输出**：
  - `stdout`：去除内部换行符与首尾空白后的 UTF-8 纯文本（无尾随 `\n`）；
  - `stderr`：在 `vinput` v3.0.1 中会转发为桌面通知，因此正常识别时保持静默，仅在致命错误时输出单行摘要并以退出码 `1` 退出。

## 支持的环境变量覆盖

- `VINPUT_ASR_BACKEND`：覆盖默认后端（`gemini` / `qwen_asr` / `groq_llm` / `local_sensevoice`）
- `VINPUT_ASR_SAMPLE_RATE`：覆盖 `stdin` PCM 采样率（默认 `16000`）
- `VINPUT_ASR_API_KEY`：覆盖当前激活后端的 API Key
- `VINPUT_ASR_MODEL`：覆盖当前激活后端模型（对 `groq_llm` 覆盖 Stage 1 Whisper 模型）
- `VINPUT_ASR_BASE_URL`：覆盖当前激活后端 Base URL

## 注册方式

`scripts/install.sh` 会自动将本目录复制到 `${XDG_DATA_HOME:-$HOME/.local/share}/vinput/providers/voice-suite/`；随后在 `~/.config/vinput/config.json` 的 `asr.providers` 中加入 `provider.json` 所示条目并将 `asr.active_provider` 设为 `"voice-suite"`（或执行 `vinput provider use voice-suite`）。
