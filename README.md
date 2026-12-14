# voice-suite

面向 Debian KDE Plasma (Wayland) 开发者的高精度中英混合语音输入（STT）与跨窗口连续朗读（TTS）工具套件。

## 核心能力
- **Push-to-Talk 语音输入（STT）**：面向中文为主 + 夹杂英文开发词汇/单字母缩写场景，支持轻声高灵敏度动态增益，支持多后端（Gemini 2.5 Flash、Qwen3-ASR-Flash、Groq Whisper + LLM、本地 `sherpa-onnx` SenseVoiceSmall 兜底）切换与实测对比，兼容浏览器、终端、Zed、VS Code（含内置终端）上屏。
- **跨窗口连续朗读（TTS）**：支持 Wayland Primary Selection / 剪贴板安全分级取词与 `spectacle + tesseract` 区域 OCR 朗读，主用 `edge-tts` 流式分句播放 + 本地 `sherpa-onnx` Matcha-zh-en 离线自动兜底，支持暂停/继续、停止、跳句与调速。

## 文档
- 设计与实现计划：[docs/design/implementation-plan.md](docs/design/implementation-plan.md)
