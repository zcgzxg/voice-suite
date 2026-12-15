# voice-suite

面向 Debian KDE Plasma 6（Wayland）软件开发者的中英混合语音输入（STT）与跨窗口连续朗读（TTS）工具套件。

## 核心能力

- **基于 `fcitx5-vinput` 的开发语境语音输入（STT Provider）**：复用 `fcitx5-vinput` 负责系统级热键、录音采集与 Fcitx5 原生上屏；`voice-suite` 提供自定义批处理 Provider（`stream: false`），内置 80 Hz 高通滤波、自适应尾音裁剪与信噪比感知动态增益（AGC），支持阿里云百炼 `qwen-audio-3.1-asr-flash`（推荐中英混合开发场景，原生支持即时热词权重与上下文增强）、Gemini（`gemini-2.5-flash` / `gemini-3.5-flash`）、Groq（`whisper-large-v3-turbo` + `llama-3.3-70b-versatile`）以及本地 `sherpa-onnx` SenseVoiceSmall 自动离线兜底，并提供 `voice-benchmark-stt` 多后端实测对比工具。
- **纯 `asyncio` 跨窗口连续朗读（TTS）**：独立用户级守护进程 `voice-tts-daemon` 与控制客户端 `voice-tts-ctl`，支持 Wayland Primary Selection / 剪贴板只读分级取词（严禁模拟 `Ctrl+C`）与 `spectacle + RapidOCR`（本地 PaddleOCR PP-OCRv4 ONNX，保留 `tesseract` 可选兜底）区域 OCR 朗读；内置敏感凭据守卫（命中密钥强制本地合成）、开发者文本结构保护分句、云端 24 kHz 引擎（阿里云百炼 `qwen3-tts-flash` SSE 流式或 `edge-tts`）按句预合成 + 本地 `sherpa-onnx` Matcha-zh-en（16 kHz 原生采样率）熔断自动兜底，支持开始/停止、跳句与 5 档循环调速（`1.0x`–`2.0x`）。

## 系统前置依赖

- Debian + KDE Plasma 6（Wayland / KWin）
- `fcitx5` + `fcitx5-vinput`（推荐 `fcitx5-vinput-lite` v3.0.1+）
- PipeWire（`pw-record`、`pw-cat`）
- `wl-clipboard`（`wl-paste`）、`spectacle`、`tesseract`（含 `chi_sim`、`eng`）、`kwriteconfig6`、`notify-send`
- `uv`（托管 Python 3.12 虚拟环境）

## 安装与初始化

```bash
# 1. 运行幂等安装脚本（创建 .venv、软链 CLI、生成 XDG 配置、部署 Provider、systemd 服务与 KDE 快捷键）
./scripts/install.sh

# 2. 按需配置云端 API Key（权限 0600，供 STT 与 `qwen_tts` 引擎按需读取）
$EDITOR "${XDG_CONFIG_HOME:-$HOME/.config}/voice-suite/env"

# 3. 预下载并校验离线兜底模型（SenseVoiceSmall + Matcha-zh-en + Vocos）
voice-prepare-models

# 4. 在 fcitx5-vinput 中启用 voice-suite Provider
vinput provider use voice-suite
```

## 语音输入（STT）配置建议与多后端切换

- **防误触按键模式**：在 `~/.config/fcitx5/conf/vinput.conf` 顶层设置 `TriggerMode=Hold`（需先 `fcitx5-remote -e` 停止后再修改，避免退出覆写）可关闭短按持续录音的 `Tap` 开关模式；注意 `fcitx5-vinput` 在 `Hold` 模式下按下仍会立即录音并附带 500 ms 尾缓冲，单点误触同样会产生约 0.6–0.76 s 音频。如需彻底防止单点误触，建议更换不易误碰的 `TriggerKey`（如 `Super_R` 或组合键），或将 `audio.min_duration_s` 提高至 `0.85`。
- **超时配置建议（代理链路 / 长句识别）**：若系统通过本地代理/TUN 转发流量或经常口述 30–60 s 长句，建议适当放宽 `config.yaml` 的 `network.connect_timeout_s`（如 `10.0`）、`network.read_timeout_s`（如 `25.0`），并同步调高 `~/.config/vinput/config.json` 中对应 provider 的 `timeout_ms`（如 `35000`）。
- **避免双重增益**：在 `~/.config/vinput/config.json` 中设置 `"normalize_audio": false`，统一交由 `voice-suite` 内部的 80 Hz 高通滤波与 SNR 感知 AGC 处理。
- **阿里云百炼工作空间 Key**：若使用百炼工作空间 API Key（`sk-ws-...`），请将 `config.yaml` 中的 `stt.qwen_asr.base_url` 设为控制台提供的该工作空间原生推理地址（`https://<workspace>.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation`，兼容旧 `/compatible-mode/v1` 写法并自动转换）；若 TTS 同时启用 `tts.engine: "qwen_tts"`（`qwen3-tts-flash`，默认音色 `Cherry`，可在 `tts.qwen_tts.voice` 切换如 `Serena`、`Ethan`、`Maia` 等），请同步将 `tts.qwen_tts.base_url` 替换为同一工作空间地址并重启 `voice-tts.service`。
- **多 Provider 切换**：可在 `~/.config/vinput/config.json` 的 `asr.providers` 中注册多个条目，并通过 `env: {"VINPUT_ASR_BACKEND": "gemini"}` 等环境变量覆盖后端，再使用 `vinput provider use <id>` 随时切换。

## 默认快捷键（TTS）

| 快捷键 | 功能 |
| :--- | :--- |
| `Meta+Shift+U` | 开始 / 停止朗读（选区 / 剪贴板） |
| `Meta+Shift+O` | 框选屏幕区域 OCR 朗读（`Esc` 静默取消） |
| `Meta+Shift+J` | 跳过当前句 |
| `Meta+Shift+L` | 循环切换语速（`1.25x -> 1.5x -> 1.75x -> 2.0x -> 1.0x`） |

## 回滚与卸载

```bash
# 停用服务、清理快捷键、移除软链与 Provider（默认保留用户配置与模型缓存）
./scripts/uninstall.sh

# 连同配置、模型缓存与状态目录一并删除
./scripts/uninstall.sh --purge
```

## 文档

- 设计与实现计划：[docs/design/implementation-plan.md](docs/design/implementation-plan.md)
