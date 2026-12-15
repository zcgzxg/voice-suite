# voice-suite 设计文档索引（SITEMAP）

本目录存放 `voice-suite` 项目的技术设计文档与实现计划，按 EGM 规范维护索引。

| Document | Date | Author | Components | Description |
| :------- | :--- | :----- | :--------- | :---------- |
| [implementation-plan.md](implementation-plan.md) | 2026-12-14 | tn_zhuxg | [`src/voice_suite/stt/`](../../src/voice_suite/stt/), [`src/voice_suite/tts/`](../../src/voice_suite/tts/), [`providers/fcitx5-vinput/voice-suite/`](../../providers/fcitx5-vinput/voice-suite/), [`scripts/`](../../scripts/), [`systemd/voice-tts.service`](../../systemd/voice-tts.service) | 面向 Debian KDE Plasma 6（Wayland）开发者的中英混合语音输入（基于 `fcitx5-vinput` 的自定义批处理 STT Provider，支持多云端后端与本地 SenseVoiceSmall 兜底）与跨窗口连续朗读（`voice-tts-daemon` / `voice-tts-ctl`，支持只读分级取词、RapidOCR 区域识别、敏感凭据守卫、云端 24 kHz 引擎与本地 Matcha-zh-en 兜底）的整体架构设计与实现计划。 |
