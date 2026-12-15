# voice-suite：Debian KDE Plasma（Wayland）语音输入（STT）与跨窗口连续朗读（TTS）

*   **Author**: tn_zhuxg
*   **Status**: Draft
*   **Date**: 2026-12-14

--------------------------------------------------------------------------------

## Overview

`voice-suite` 是面向 Linux 桌面（Debian + KDE Plasma 6 Wayland）软件开发者的本地语音工具套件，覆盖两个高频场景：

1.  **基于 `fcitx5-vinput` 的自定义开发语境语音输入（STT Provider）**：复用开源 Fcitx5 语音输入插件 `fcitx5-vinput` 负责系统级按键触发、麦克风采集与原生输入法协议上屏；`voice-suite` 提供自定义批处理 ASR Provider，专注于信噪比感知动态增益（AGC）、中文夹杂英文开发词汇/单字母缩写（如 `git rebase`、`PR`、`API`、`ts`、`cd`、`useEffect`）的多云端模型识别与横向对比，以及断网本地离线兜底。
2.  **跨窗口连续朗读（Cross-Window TTS）**：在浏览器、终端、Zed、VS Code 等任意窗口中，通过选区、剪贴板或屏幕区域框选 OCR 获取文本，按句预合成连续朗读，支持播放控制与断网离线兜底。

整个套件遵循 XDG 目录规范，Python 依赖通过 `uv` 隔离在项目虚拟环境中，无需 `root` 权限、`input` 用户组或 `ydotoold`。

## The Problem

在 Debian KDE Plasma 6（Wayland）环境下，软件开发者日常面临两类语音交互障碍：

1.  **传统语音输入法在开发语境下识别率低，自研桌面注入维护成本高**：
    *   通用语音输入法（如讯飞、小米、旧版阿里 ASR）依赖纯声学模型与通用词库，缺乏软件开发上下文。当中式口音读出英文术语或单字母缩写（如 `rebase`、`PR`、`git`）时，容易被误匹配为同音汉字。
    *   办公或夜间场景下轻声说话时，原始麦克风音频信噪比不足，直接送入 ASR 容易漏字或误识别。
    *   脱离系统输入法框架自行实现全局按键监听与跨窗口注入（如 `evdev` + `ydotoold` + 剪贴板粘贴）会引入内核输入权限、虚拟设备自触发、剪贴板污染和焦点竞争等额外维护负担。
2.  **Linux 桌面缺少面向开发者的按需跨窗口朗读工具**：
    *   系统自带无障碍栈（Orca + Speech Dispatcher + AT-SPI）属于全盘接管模式，会持续播报切窗、按键与终端滚动日志，干扰正常视觉工作流；Zed（基于 GPUI）等应用对 AT-SPI 文本暴露不足；默认 `espeak-ng` 对中英混读按汉字音素或字母拼读切分，可懂度低。
    *   现有剪贴板朗读脚本往往通过模拟 `Ctrl+C` 取词，在终端窗口中会触发 `SIGINT` 中断正在运行的进程；且缺少针对代码块、URL、版本号、文件路径的文本预处理以及凭据防外泄机制。

本设计将 STT 与 TTS 解耦：STT 侧复用 `fcitx5-vinput` 的原生输入法上屏能力，在自定义 Provider 内实现音频 DSP 前处理与多后端识别/兜底；TTS 侧通过独立的用户级守护进程（`voice-tts-daemon`）与 CLI 客户端（`voice-tts-ctl`）实现只读分级取词、区域 OCR 与低延迟按句预合成朗读。

## Goals

*   **复用 Fcitx5 原生上屏链路**：通过 `fcitx5-vinput` 自定义批处理 Provider 接口接入 STT，无需 `evdev`、`input` 组、`ydotoold` 或剪贴板粘贴即可在支持 Fcitx5 Wayland IM 的应用中直接上屏。
*   **中英混合 STT 与多后端实测对比**：支持在 Gemini 2.5 Flash、阿里云百炼 `qwen-audio-3.1-asr-flash`、Groq（`whisper-large-v3-turbo` + LLM 纠错）及本地 `sherpa-onnx` SenseVoiceSmall 四个后端间通过配置切换，支持个人开发词表（`vocab`），并提供命令行实测对比工具。
*   **轻声说话音频前处理**：对原始 PCM 执行高通滤波、自适应尾音裁剪与信噪比感知动态增益归一化，避免截断轻声辅音，并过滤 `< 0.25s` 的无效短音频。
*   **只读分级取词与跨窗口连续朗读**：在任意窗口通过 Wayland Primary Selection、普通剪贴板或屏幕框选 OCR 获取文本，严禁模拟 `Ctrl+C`；支持云端 24 kHz 引擎（`edge-tts` 或阿里云百炼 `qwen3-tts-flash`）按句预合成连续朗读，控制指令（开始/停止、跳句、循环调速）抢占响应目标 `< 50 ms`。
*   **离线自动兜底与隐私保护**：云端 STT 超时或异常时自动降级本地 SenseVoiceSmall；云端 TTS 超时触发熔断并立即改用本地 `sherpa-onnx` Matcha-zh-en 续播（不丢句）；待朗读文本命中敏感凭据模式时强制使用本地 TTS。
*   **XDG 路径参数化与环境隔离**：全部 Python 依赖通过 `uv` 隔离在项目 `.venv/`，所有配置、缓存、状态与 systemd 服务使用 XDG 环境变量及 `%h`/`%E` 占位符。

## Non-Goals

*   **不自研桌面级全局按键监听与模拟粘贴注入引擎**：STT 的按键触发、麦克风录音调度与文本提交由 `fcitx5-vinput` + Fcitx5 负责；`voice-suite` 不维护 `evdev`、`ydotoold` 或 KWin 窗口脚本，首期也不提供 `wl-copy` 兜底注入。
*   **不支持 X11 会话或其他桌面环境（GNOME/Sway/Hyprland）**：TTS 快捷键与取词/OCR 集成仅针对 KDE Plasma 6 Wayland 与 KWin。
*   **不支持流式逐字上屏的 STT Provider（首期）**：自定义 Provider 首期采用 `fcitx5-vinput` 的批处理模式（`stream: false`），松键后整句纠错上屏，不实现流式双工 STT。
*   **不支持 TTS 暂停/继续（首期）**：TTS 仅提供开始/停止切换、跳句与循环调速，不维护句内精确暂停/续播偏移量。
*   **不提供图形化配置界面（GUI）**：`voice-suite` 自身配置通过 `$XDG_CONFIG_HOME/voice-suite/config.yaml` 与 `env` 文件管理（`fcitx5-vinput` 自身设置由其自带工具管理）。
*   **不替代系统级无障碍屏幕阅读器**：不接入 AT-SPI 无障碍树，不面向视障用户的全桌面导航场景。
*   **不支持 macOS、Windows 或移动端**：依赖 Linux Fcitx5、PipeWire、Wayland 与 `systemd --user`。

## Open Questions

*   **Question 1（已于 Phase 0 实机闭环：`fcitx5-vinput` 在 Debian 上的安装与批处理契约）**：已在 Debian `forky/sid` + KDE Plasma 6 Wayland 上实测安装 `fcitx5-vinput-lite 3.0.1`（`vinput-universe/vinput`），确认：
    1. 官方 `debian12_amd64.deb` 仅依赖 `fcitx5 (>= 5.0.5)`，可直接安装并需启用 `vinput-daemon.service`；
    2. 用户 Provider 脚本目录为 `${XDG_DATA_HOME:-$HOME/.local/share}/vinput/providers/voice-suite/`，宿主注册配置为 `~/.config/vinput/config.json` 的 `asr.providers[]`（`type: "command"`, `stream: false`, `timeout_ms: 15000`）；
    3. 批处理输入通过 `stdin` 传入 16 kHz mono `s16le` PCM（`provider.py` 同时兼容 `VINPUT_ASR_AUDIO_PATH` WAV），`stderr` 会被宿主转发为桌面通知因此正常识别需保持静默；
    4. 为避免短按停留在持续录音态，实机将 `~/.config/fcitx5/conf/vinput.conf` 设为 `TriggerMode=Hold`（松开即停，并附带 500 ms 尾缓冲）；因 `fcitx5-vinput` 无最小按住时长阈值，彻底防单点误触需改用不易误碰的 `TriggerKey`（如 `Super_R`/组合键）或提高 `audio.min_duration_s`（如 `0.85`）。

## Critical User Journeys (CUJs)

### CUJ 1: 开发者通过 `fcitx5-vinput` 中英混合轻声语音输入

*   **Given**: `fcitx5` 与 `fcitx5-vinput` 已安装并启用，且已将 `voice-suite` 注册为当前激活的自定义批处理 ASR Provider；焦点位于浏览器、终端、Zed 或 VS Code 输入框内，已配置至少一个云端 STT API Key（或本地模型已预下载）。
*   **When**: 用户触发 `fcitx5-vinput` 语音输入热键，以正常或轻声音量说出包含英文开发术语和单字母缩写的中文句子（例如“帮我把这个 PR 里的 TypeScript 类型改一下，顺便 git rebase 到 main 分支”）后结束录音。
*   **Then**: `voice-suite` Provider 对音频完成前处理并发送至主 STT 后端；识别结果去除换行符后通过 `stdout` 返回并由 Fcitx5 原生提交至当前光标位置，不修改系统剪贴板。

### CUJ 2: 断网或云端超时时的 STT 自动离线兜底

*   **Given**: `stt.fallback_to_local` 为 `true`，已预下载本地 `SenseVoiceSmall` 模型；网络断开或云端 API 请求超时/报错。
*   **When**: 用户通过 `fcitx5-vinput` 完成一段语音录制。
*   **Then**: Provider 捕获云端超时或异常后，自动将同一段处理后的音频交给本地 `SenseVoiceSmall` 引擎完成识别并输出至 `stdout` 正常上屏，不丢失本次语音。

### CUJ 3: 跨窗口选区/剪贴板连续朗读与实时播放控制

*   **Given**: `voice-tts.service` 正在运行，KDE 全局快捷键已注册。用户在浏览器、终端、VS Code 中鼠标拖选了一段含代码和版本号的技术文档（或在 Zed 中选中并按 `Ctrl+C` 复制）。
*   **When**: 用户按下 `Meta+Shift+U` 开始朗读；朗读过程中依次触发 `Meta+Shift+J`（跳过当前句）、`Meta+Shift+L`（循环切换语速：`1.25x -> 1.5x -> 1.75x -> 2.0x -> 1.0x`），最后再次按下 `Meta+Shift+U` 停止朗读。
*   **Then**: 文本经清洗与结构保护分句（不拆碎 `v1.2.3`、`audio.py`、`foo.bar()` 等标识，代码块默认朗读为“代码片段”）后按句预合成连续播放；所有控制快捷键在 `< 50 ms` 目标延迟内中断当前音频并生效；每次调速通过桌面通知提示当前倍速并持久化保存；在终端窗口取词不会发送 `Ctrl+C` 中断运行中的进程。

### CUJ 4: 不可选中内容的框选屏幕区域 OCR 朗读

*   **Given**: `voice-tts.service` 正在运行，系统已安装 `spectacle`（默认 OCR 引擎为本地 `rapidocr-onnxruntime`，可选兜底为 `tesseract` `chi_sim+eng`）。屏幕上显示不可拖选的图片、PDF 或弹窗文字。
*   **When**: 用户按下 `Meta+Shift+O`，框选目标屏幕区域并确认（或按 `Esc` 取消）。
*   **Then**: 确认框选后，`voice-tts-ctl ocr` 截取区域、通过 RapidOCR（PP-OCRv4 ONNX，或在 `ocr_engine: "tesseract"` / 缺失时回退 `tesseract`）识别中英文并发送给 `voice-tts-daemon` 抢占开始连续朗读，随后立即删除临时截图；若用户按 `Esc` 取消，命令静默退出且无残留文件。

### CUJ 5: 含敏感凭据文本或断网时的 TTS 隐私保护与离线兜底

*   **Given**: `voice-tts.service` 正在运行，`tts.secret_guard` 与 `tts.fallback_to_local` 均为 `true`，本地 `Matcha-zh-en` 模型与声码器已预下载。
*   **When**: 用户触发朗读一段包含 API Key 或私钥头（如 `sk-...`、`AIza...`、`ghp_...`、`BEGIN PRIVATE KEY`）的文本；或在朗读普通文本期间网络中断导致云端 TTS（`edge-tts` / `qwen_tts`）单句合成超时。
*   **Then**: 命中敏感凭据的文本不发送任何网络请求，直接由本地 `Matcha-zh-en` 合成朗读；网络中断时单句超时触发熔断，当前超时句立即改由本地模型重新合成，后续句子在熔断窗口内直接由本地模型连续播放，无丢句或卡死。

### CUJ 6: 多 STT 后端实测对比

*   **Given**: 用户已预下载本地模型并在 `$XDG_CONFIG_HOME/voice-suite/env` 中配置了一个或多个云端 API Key。
*   **When**: 用户在终端执行 `voice-benchmark-stt` 并录制一段包含中英开发术语的测试语音。
*   **Then**: 工具并行调用所有已配置有效 Key 的云端后端与本地 SenseVoiceSmall，并在终端输出各后端的端到端延迟与识别结果对比表（单后端失败时在对应行展示错误信息，不中断整体对比）。

## Technical Plan (Architecture)

### 运行环境与系统依赖假设

| 维度 | 目标环境与前置条件 | 架构约束 |
| :--- | :--- | :--- |
| 系统与桌面 | Linux + KDE Plasma 6（Wayland，合成器为 KWin） | TTS 选区/剪贴板与快捷键基于 Wayland / Plasma 6 原生接口 |
| 输入法框架 | `fcitx5`（含 `fcitx5-module-wayland` / GTK / Qt 前端）+ `fcitx5-vinput` | STT 的触发、录音采集与文本提交均由 `fcitx5-vinput` 与 Fcitx5 原生协议完成 |
| 计算资源 | 多核 x86_64 CPU | 本地 ONNX 推理（SenseVoiceSmall / Matcha-zh-en）在 CPU 上完成（预期单句推理延迟 100–300 ms） |
| 音频栈 | PipeWire（提供 `pw-record`、`pw-cat`） | TTS 播放与 `voice-benchmark-stt` 录音通过 PipeWire `--raw` 原生管道读写 PCM，规避 PortAudio 热插拔断流问题 |
| 剪贴板与 OCR | `wl-clipboard`、`spectacle`、`rapidocr-onnxruntime`（PP-OCRv4 ONNX，可选兜底 `tesseract` 含 `chi_sim`/`eng`） | TTS 只读分级取词与本地高精度区域 OCR（在短生命周期 `voice-tts-ctl` 进程中执行，与 `voice-tts-daemon` 的 `sherpa-onnx` 进程隔离，避免同进程 `libonnxruntime.so` 冲突） |
| Python 环境 | 安装 `uv`（托管 Python 3.12）；`$HOME/.local/bin` 在用户 `$PATH` 中 | 全部 Python 依赖隔离在项目 `.venv/`；无需 `root`、`input` 组或 `ydotoold` |

### 整体组件划分与目录规范

系统由一个 `fcitx5-vinput` 自定义 STT Provider 入口、一个 TTS 用户级守护进程以及三个辅助 CLI 入口组成，遵循 XDG 规范：

*   **STT 组件**：`voice-stt-provider`（`fcitx5-vinput` 自定义批处理 Provider 入口）、`voice-benchmark-stt`（多 STT 后端实测对比 CLI）。
*   **TTS 组件**：`voice-tts-daemon`（用户级守护进程，管理取词、合成与音频播放）、`voice-tts-ctl`（KDE 快捷键触发的 TTS/OCR 控制客户端）。
*   **公共组件**：`voice-prepare-models`（离线模型预下载与 SHA-256 校验）。
*   **XDG 路径约定**：
    *   配置：`$XDG_CONFIG_HOME/voice-suite/config.yaml`（默认 `$HOME/.config/voice-suite/config.yaml`）
    *   密钥与代理：`$XDG_CONFIG_HOME/voice-suite/env`（权限 `0600`；由 `voice-stt-provider`、`voice-benchmark-stt` 及 `voice-tts-daemon` 在启动时通过 `load_env_file` 按需读取，支持 `qwen_tts` 复用 `DASHSCOPE_API_KEY`）
    *   模型缓存：`$XDG_CACHE_HOME/voice-suite/models/`
    *   运行时状态与套接字：`$XDG_STATE_HOME/voice-suite/state.json`、`$XDG_RUNTIME_DIR/voice-tts.sock`（`0600`）
*   **网络与代理策略**：
    *   `config.yaml` 中的 `network.proxy` 非空时优先使用；留空时依次回退读取进程环境变量（及 `env` 文件）中的 `HTTPS_PROXY` / `ALL_PROXY`。
    *   云端 STT 与 `QwenTTSEngine` 使用 `httpx[socks]`（同时支持 `http://`、`https://` 与 `socks5://`）。
    *   **TTS（`edge-tts`）仅支持 `http://` / `https://` 代理**：由于 `edge-tts` 底层 `aiohttp` 原生不支持 `socks5://`，当解析得到的代理协议为 `socks5://` 或 `socks5h://` 时，`EdgeTTSEngine` 不向 `edge-tts` 传入代理（改为直连并在 `stderr` 记录一次告警），无需额外引入 `aiohttp-socks`。

### 子系统 1：基于 `fcitx5-vinput` 的 STT 自定义 Provider

```mermaid
flowchart LR
    U["用户触发 fcitx5-vinput 语音热键"] --> FV["fcitx5-vinput 宿主\nPipeWire 采集音频"]
    FV -->|"VINPUT_ASR_AUDIO_PATH WAV\n或 stdin 16kHz s16le mono PCM"| PR["voice-stt-provider\n加载 config.yaml 与 env"]
    PR --> DSP["音频前端 DSP\n过滤短音频 + 自适应尾裁剪\n80Hz 高通 + SNR 感知 AGC"]
    DSP --> STT{"主 STT 后端\ngemini / qwen_asr / groq_llm"}
    STT -->|"超时或异常"| LOC["本地兜底\nsherpa-onnx SenseVoiceSmall"]
    STT -->|"stdout: 去换行最终文本"| FV
    LOC -->|"stdout: 去换行最终文本"| FV
    FV -->|"Fcitx5 原生 IM commit\ntext-input-v3"| APP["当前焦点窗口光标处"]
```

#### 1. `fcitx5-vinput` 集成与批处理 Provider 协议

*   **宿主分工**：`fcitx5-vinput` 负责全局热键监听、麦克风采集与 Fcitx5 原生文本提交；`voice-suite` 按 Phase 0 实测确认的注册目录与清单格式注册批处理 Provider（`stream: false`），其入口脚本通过 `os.execv`（或直接指向 `.venv` 的可执行文件）调用 `$HOME/.local/bin/voice-stt-provider`，避免双重 Python 进程启动开销。
*   **输入输出契约**：
    *   **音频输入双兼容**：优先检查环境变量 `VINPUT_ASR_AUDIO_PATH`（若指向有效 WAV 文件则直接读取 PCM 与采样率）；未设置时从 `sys.stdin.buffer` 读取原始 16 kHz、单声道、16-bit 有符号小端（`s16le`）PCM 字节流，单次录音硬上限 `60s`（约 `1.92 MB` 原始 PCM），超出部分截断并向 `stderr` 记录告警。
    *   **环境变量覆盖**：统一支持 `VINPUT_ASR_BACKEND`、`VINPUT_ASR_SAMPLE_RATE`、`VINPUT_ASR_API_KEY`、`VINPUT_ASR_MODEL`、`VINPUT_ASR_BASE_URL`；其中 `API_KEY` / `MODEL` / `BASE_URL` 作用于当前激活后端（对 `groq_llm` 而言，`VINPUT_ASR_MODEL` 覆盖 Stage 1 Whisper 模型）。
    *   **输出与退出码**：向 `stdout` 仅输出剥离首尾空白及内部 `\r`/`\n`（替换为空格）后的 UTF-8 纯文本（无尾随换行符，防止在 Konsole/VS Code 终端中意外触发回车执行命令）；所有调试与错误日志严格输出至 `stderr` 且**禁止打印识别原文**。音频时长 `< 0.25s` 或识别结果为空时，输出空内容并以退出码 `0` 结束；主后端与本地兜底均失败时向 `stderr` 输出错误摘要并以退出码 `1` 结束。
*   **超时预算与本地冷启动权衡**：STT 单次端到端超时总预算需严格小于 Phase 0 实测得到的 `fcitx5-vinput` 宿主子进程超时上限，确保本地兜底有足够时间执行。`voice-stt-provider` 为短生命周期子进程，若触发本地 `SenseVoiceSmall` 兜底，`sherpa-onnx` 单次冷加载加推理预期耗时约 0.4–0.7 s（待实测验证）。

#### 2. 信噪比感知音频前处理（DSP）

*   **时长保护与自适应尾音裁剪**：音频时长 `< 0.25s` 直接丢弃返回 `None`；当音频时长 `>= 0.5s` 时裁除末尾 `40 ms` 消除松键瞬态杂音（`0.25s–0.5s` 超短指令如 `ls`、`PR` 不裁尾，避免截断尾辅音）。
*   **动态增益归一化（AGC）**：按 `20 ms` 帧长切分，应用 `80 Hz` 一阶高通滤波去除低频噪声；以帧 RMS 的 10 分位作为底噪估计，以能量最高的 30% 活跃帧 RMS 作为有效语段电平（含零除保护）。当信噪比 `> 6 dB` 时启用动态增益，目标有效 RMS 为 `-18.0 dBFS`、最大增益上限 `+24.0 dB`，并将实际增益限制在使全局峰值不超过 `-1.0 dBFS`（`0.891`）的范围内（按比例缩放而非硬削波，避免谐波失真）；当信噪比 `<= 6 dB` 时跳过增益，直接返回高通滤波后的未放大 WAV 字节流。
*   **`voice-benchmark-stt` 独立录音**：对比工具在终端交互模式下调用 `pw-record --raw --format s16 --rate 16000 --channels 1 -`（`audio.input_target` 非空时追加 `--target <input_target>`），通过停止信号结束录音并复用同一套 DSP 管线并行测试全部已配置后端。

#### 3. 多后端 STT 协议与兜底机制

所有后端实现统一协议 `STTBackend`（输入 WAV 字节与 `vocab` 词表，返回 `STTResult(text, latency_ms, backend)` 或抛出 `STTError`）：

| 后端标识 | 接口与鉴权 | 关键参数与后处理 | 预期延迟目标（待实测） |
| :--- | :--- | :--- | :--- |
| `gemini` | `POST {base_url}/models/{model}:generateContent`<br>默认 `base_url`: `https://generativelanguage.googleapis.com/v1beta`<br>鉴权：`x-goog-api-key` 请求头 | `model: gemini-2.5-flash`（新 Key 需用 `gemini-3.5-flash-lite` / `gemini-3.5-flash`）；`system_instruction` 注入开发语境与 `vocab`；`contents` 传 `inline_data`（`audio/wav` Base64）；`temperature: 0.0`，`gemini-2.5*` 传 `thinkingBudget: 0`、`gemini-3*` 传 `thinkingLevel: "MINIMAL"`；剥离外层 Markdown 代码围栏；空 `candidates` 抛 `STTError` | 0.8–4.0 s |
| `qwen_asr` | `POST {origin}/api/v1/services/aigc/multimodal-generation/generation`<br>默认 `base_url`: `https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation`（兼容工作空间域名或旧 `/compatible-mode/v1` 并自动归一化）<br>鉴权：`Authorization: Bearer`，`X-DashScope-SSE: disable` | `model: qwen-audio-3.1-asr-flash`；`input.messages` 首条传 `input_text` 开发语境提示，末条传 `input_audio`（`data:audio/wav;base64,...`）；`parameters` 传 `format="wav"`、`sample_rate`、`language_hints=["zh","en"]` 与 `vocabulary`（`vocab` 词表权重 `4`）；瞬断（`ConnectTimeout`/`ConnectError`/`RemoteProtocolError`/`502-504`）自动重试 1 次并保留异常类名 | 0.8–1.8 s |
| `groq_llm` | Stage 1：`POST {base_url}/audio/transcriptions`（`multipart/form-data`）<br>Stage 2：`POST {base_url}/chat/completions`<br>默认 `base_url`: `https://api.groq.com/openai/v1`<br>鉴权：`Authorization: Bearer` | Stage 1：`whisper-large-v3-turbo` + `prompt` 词表（若返回空串则直接返回 `""`，跳过 Stage 2）；Stage 2：`llama-3.3-70b-versatile`（`temperature: 0.0`）结合 `vocab` 纠错；**Stage 2 失败或超时时直接降级返回 Stage 1 文本**，仅 Stage 1 失败抛出 `STTError` | 0.8–1.8 s |
| `local_sensevoice` | `sherpa_onnx.OfflineRecognizer.from_sense_voice`（`model.int8.onnx` + `tokens.txt`） | `language="auto"`, `use_itn=True`；云端异常或超时且 `fallback_to_local: true` 时自动接管 | 0.15–0.3 s（热态）/ 0.4–0.7 s（冷启） |

### 子系统 2：跨窗口连续朗读（TTS）与区域 OCR

```mermaid
flowchart LR
    A1["任意窗口选区 / 剪贴板"] -->|"Meta+Shift+U"| C1["voice-tts-ctl speak"]
    A2["屏幕任意区域"] -->|"Meta+Shift+O"| C2["voice-tts-ctl ocr\nspectacle + RapidOCR"]
    C1 -->|"UDS JSON speak"| D["voice-tts-daemon\n纯 asyncio + session_id"]
    C2 -->|"UDS JSON speak_text"| D
    D --> CAP["只读分级取词\nL1 Primary / L2 Clipboard\nMIME 白名单 + 100KB 上限"]
    CAP --> G0["敏感凭据守卫（清洗前）\n命中密钥强制切本地 TTS"]
    G0 --> E["开发者文本清洗与结构保护分句\n保留 v1.2.3 / audio.py / foo.bar"]
    E --> F{"asyncio 播放任务\n预合成 1 句 + 引擎原生采样率"}
    F -->|"云端主引擎超时 + 60s 熔断\n超时句立即本地重试并告警"| H["EdgeTTSEngine / QwenTTSEngine\n24kHz int16"]
    F -->|"断网 / 熔断 / 含密钥"| I["LocalSherpaTTSEngine\nMatcha 原生 16kHz int16"]
    H --> J["asyncio 子进程管道\npw-cat --playback --raw --rate N"]
    I --> J
    K["控制快捷键\nMeta+Shift+U 启停 / Meta+Shift+J 跳句 / Meta+Shift+L 调速"] -->|"UDS JSON\n取消任务 + terminate pw-cat"| J
```

#### 1. 只读分级取词与客户端 OCR

*   **L1（Wayland Primary Selection）与 L2（普通剪贴板）**：`voice-tts-daemon` 通过 `asyncio.create_subprocess_exec` 异步调用 `wl-paste`（`timeout=0.5s`），对 L1 与 L2 **均执行** `--list-types` 文本 MIME 白名单校验（仅接受 `text/plain;charset=utf-8`、`text/plain`、`UTF8_STRING`，跳过图片等非文本内容），严禁在任何窗口模拟 `Ctrl+C`，并对输入文本施加 `100 KB` 上限截断。
*   **确定性双源选择规则**：守护进程维护内存状态 `SelectionState(last_primary_hash, last_clipboard_hash, last_source)`：
    *   若 Clipboard 哈希变化且 Primary 哈希未变化（例如在 Zed 中执行 `Ctrl+C` 后按 `Meta+Shift+U`）-> 朗读 Clipboard，更新 `last_source = "clipboard"`；
    *   若 Primary 哈希变化 -> 朗读非空 Primary，更新 `last_source = "primary"`；
    *   若两者均未变化（重复按 `Meta+Shift+U` 重读）-> 优先重读 `last_source` 对应源（非空时），避免重读剪贴板时意外回跳旧 Primary；否则依次回退至非空 Primary / 非空 Clipboard。
*   **L3（框选区域 OCR）**：由客户端 `voice-tts-ctl ocr` 直接在 GUI 会话环境中执行（与 `voice-tts-daemon` 进程隔离）。在 `$XDG_RUNTIME_DIR` 创建 `0600` 临时 PNG -> 运行 `spectacle -r -b -n -o <tmp.png>`（若退出码非 0 且临时文件为 0 字节，判定为用户按 `Esc` 取消并静默返回 `""`；若命令缺失或异常则输出错误至 `stderr`）-> 默认调用本地 `rapidocr-onnxruntime`（PP-OCRv4 ONNX，含同行文本框合并）识别（若 `tts.ocr_engine: "tesseract"` 或未安装 RapidOCR 则回退 `tesseract <tmp.png> stdout -l chi_sim+eng --psm 6`）-> `try/finally` 删除临时文件 -> 非空时通过 UDS 发送 `speak_text` 给守护进程。

#### 2. 敏感凭据守卫、开发者文本清洗与结构保护分句

*   **凭据守卫（`secret_guard: true`，在文本清洗前执行）**：对原始文本匹配明确的有界正则集合：`\bsk-[A-Za-z0-9_-]{16,}`、`\bAIza[0-9A-Za-z_-]{30,}`、`\bgsk_[A-Za-z0-9]{20,}`、`\bghp_[A-Za-z0-9]{30,}`、`\bgithub_pat_[A-Za-z0-9_]{20,}`、`\bAKIA[0-9A-Z]{16}\b`、`-----BEGIN [A-Z ]*PRIVATE KEY-----`、`://[^/\s:@]+:[^/\s@]+@`。命中任一模式即标记本次会话强制仅使用本地 TTS，不发往云端引擎（`edge-tts` / `qwen_tts`）。
*   **开发者文本清洗**：
    1. 按 `code_block_mode` 处理 Markdown 代码围栏（含未闭合围栏）：默认 `summarize` 替换为“代码片段”，`read` 仅剥离围栏标记行；
    2. 合并 OCR/终端单换行硬折行（保留 `\n\n` 段落分隔）；
    3. 先将 Markdown 链接 `[label](url)` 替换为 `label`，再将剩余 `https?://[^\s)\]>]+` 替换为“链接”（避免吞掉末尾右括号或标点）；
    4. 仅剥离行首标题 `#+\s+` 与成对 `**...**`/行内反引号，避免误伤 `C#`、`#123`、`2**3`。
*   **结构保护分句**：使用 `(?<=[。！？!?]|(?<!\d)\.(?=\s|$))` 切句，保护 `v1.2.3`、`audio.py`、`foo.bar()`；对超过精确阈值 `120` 字符的长句按优先级（中文/英文逗号分号冒号顿号 -> 空白符 -> 120 字符硬切）进行软切分，并跳过不含任何字母/数字的纯符号/分隔线片段（如 `──────────`、`---`、`（）`）。

#### 3. 纯 `asyncio` 音频管线、原生采样率 `pw-cat` 与 UDS 协议

*   **异步统一引擎协议**：所有引擎实现 `TTSEngine` 协议，暴露只读属性 `sample_rate: int` 与 `async def synthesize(self, text: str, speed: float) -> bytes`（返回单声道 `int16` PCM）：
    *   `EdgeTTSEngine`（`sample_rate = 24000`）：使用 `edge-tts>=7.3.0` 按 `rate = f"{round((speed - 1.0) * 100):+d}%"` 收集单句 MP3，经 `asyncio.to_thread(miniaudio.decode, ...)` 解码为 24 kHz mono `int16`；`edge_tts.exceptions.NoAudioReceived`（纯标点片段）返回 `b""` 且**不触发熔断**；单句超时（`edge_timeout_s`）或网络异常触发 `60s` 熔断，并在 `stderr` 记录降级告警，**触发超时的当前句立即改由本地引擎重新合成**（不丢句）。
    *   `QwenTTSEngine`（`sample_rate = 24000`，`tts.engine: "qwen_tts"`）：复用 `DASHSCOPE_API_KEY` 与 `httpx[socks]`，以 `X-DashScope-SSE: enable` 流式调用阿里云百炼 `qwen3-tts-flash`（`/api/v1/services/aigc/multimodal-generation/generation`，支持工作空间域名），原生透传 `parameters.speech_rate`（限幅 `0.5`–`2.0`）与 `voice`（如 `Cherry`、`Serena`、`Ethan`、`Maia` 等），自动剥离首个 SSE 音频块的 RIFF/WAVE 头并拼接输出 24 kHz mono `int16` PCM；对不可朗读文本引起的 `InvalidParameter`（如 `invalid text`/`invalid audio`）直接返回 `b""` 且**不触发熔断**；使用 `qwen_tts.timeout_s`（默认 `15.0s`）作为 SSE 读写超时上限（整句流式总上限 `max(timeout_s * 3, 30s)`），超时或服务端/网络异常触发 `15s` 熔断（`qwen_tts.circuit_breaker_s`）并降级本地引擎。
    *   `LocalSherpaTTSEngine`（`sample_rate = 16000`，使用模型原生采样率，不做 `np.interp` 重采样）：加载 `OfflineTtsMatchaModelConfig`（使用 `acoustic_model`、`vocoder`、`tokens`、`lexicon`、`data_dir` 与 `rule_fsts`，不使用废弃的 `dict_dir`），通过 `asyncio.to_thread` 执行推理，经 `np.clip(samples, -1.0, 1.0) * 32767` 量化为 `int16`。
*   **纯 `asyncio` 抢占与状态机**：守护进程完全运行在 `asyncio` 事件循环中（无阻塞 `queue.Queue`、无独立播放线程、无 20 ms 手动切片）。维护 `(sentences, current_idx, is_speaking, session_id)`：
    *   播放协程按序合成并播放 `current_idx`，同时以可取消 `asyncio.Task` 预合成 `current_idx + 1`（1 句前瞻）；通过 `asyncio.create_subprocess_exec("pw-cat", "--playback", "--raw", "--format", "s16", "--rate", str(engine.sample_rate), "--channels", "1", "-")` 按当前引擎原生采样率写入 PCM。
    *   收到抢占指令时，立即递增 `session_id`、取消活跃播放/预合成任务并 `terminate()`（超时回退 `kill()`）当前 `pw-cat` 子进程，直接清空 OS 管道与 PipeWire 缓冲，实现 `< 50 ms` 目标停播响应。
    *   **指令语义**：
        *   `speak`：若 `is_speaking` 为 `true` -> 立即停止（`status: "stopped"`）；若空闲 -> 异步取词并从 `current_idx = 0` 开始朗读（`status: "playing"` 或 `"empty"`）。
        *   `speak_text`：无条件抢占当前朗读并从 `current_idx = 0` 开始朗读传入文本（`status: "playing"` 或 `"empty"`）。
        *   `next`：空闲时无操作（`status: "idle"`）；处于最后一句时停止（`status: "stopped"`）；否则抢占并从 `current_idx + 1` 续播（`status: "skipped"`）。
        *   `cycle_speed`：按离散 5 档 `[1.0, 1.25, 1.5, 1.75, 2.0]`（默认 `1.25`，`2.0 -> 1.0` 回绕）更新语速，通过临时文件 + `os.replace` 原子持久化 `{"speed": <float>}` 至 `$XDG_STATE_HOME/voice-suite/state.json`（损坏或缺失时回退默认 `1.25`），异步调用 `notify-send` 提示当前倍速；若正在朗读则抢占并从 `current_idx` 按新语速重播（`status: "speed_updated"`）。
*   **UDS JSON-Lines 协议**：守护进程启动时探测并清理残留的 `$XDG_RUNTIME_DIR/voice-tts.sock`，以 `umask 0o077` 创建套接字（权限 `0600`）。
    *   请求：`{"cmd": "speak" | "speak_text" | "next" | "cycle_speed", "text": "..."}`
    *   响应：`{"ok": true | false, "status": "playing" | "stopped" | "skipped" | "speed_updated" | "idle" | "empty" | "error", "speed": 1.25, "error": null | "..."}`

### 桌面集成（KDE 快捷键与 Systemd 用户服务）

*   **KDE Plasma 6 快捷键**：由 `scripts/install_kde_shortcuts.sh` 在 `${XDG_DATA_HOME:-$HOME/.local/share}/applications/` 生成 4 个 `.desktop` 文件（`voice-tts-speak.desktop`、`voice-tts-ocr.desktop`、`voice-tts-next.desktop`、`voice-tts-speed.desktop`，包含 `Type=Application`、`NoDisplay=true`、`StartupNotify=false`、`X-KDE-GlobalAccel-CommandShortcut=true`、`X-KDE-Shortcuts=<Key>` 及安装期展开的绝对 `Exec=$HOME/.local/bin/voice-tts-ctl <subcmd>`），先执行 `kbuildsycoca6 --noincremental` 再使用 Plasma 6 `kwriteconfig6 --file kglobalshortcutsrc --group services --group <id>.desktop --key _launch "<Key>,none,<FriendlyName>"` 绑定无冲突的右手区 `Meta+Shift+` 预设快捷键（避开 KDE Spectacle 占用的 `Meta+R` 系列录屏热键）：
    *   `Meta+Shift+U`（开始/停止朗读）、`Meta+Shift+O`（框选 OCR 朗读）、`Meta+Shift+J`（跳句）、`Meta+Shift+L`（循环调速：`1.25x -> 1.5x -> 1.75x -> 2.0x -> 1.0x`）。
    *   通过 `systemctl --user restart plasma-kglobalaccel.service` 刷新快捷键缓存（而非仅调用 `KWin reconfigure`）。
*   **Systemd 用户服务**：仅部署 `voice-tts.service`（STT 生命周期由 `fcitx5` / `fcitx5-vinput` 管理），包含完整 `[Unit]` / `[Service]` / `[Install]` 节段：
    *   `PartOf=graphical-session.target`、`After=graphical-session.target plasma-kwin_wayland.service pipewire.service pipewire-pulse.service`（不使用 `ConditionEnvironment=WAYLAND_DISPLAY`，避免 KWin 晚于 systemd 条件求值导出变量导致服务被永久跳过）；
    *   不在 systemd 单元中硬编码密钥（`voice-tts-daemon` 在启动时由代码加载 `0600` 的 `$XDG_CONFIG_HOME/voice-suite/env` 以支持 `qwen_tts`）；
    *   `Type=simple`、`ExecStart=%h/.local/bin/voice-tts-daemon`、`Restart=on-failure`、`RestartSec=2`、`WantedBy=graphical-session.target`。

## Alternatives Considered

### Alternative A: 自研独立 STT 守护进程（`evdev` + PipeWire + `wl-copy` + `ydotool`）

*   **Pros**: 对按键状态机、录音起止和跨窗口注入拥有完全控制权；不依赖 `fcitx5-vinput` 的 Debian 打包兼容或目标应用的 Wayland `text-input-v3` 实现。
*   **Cons**: 需将用户加入 `input` 组并维护用户级 `ydotoold`，引入虚拟设备过滤、DBus 锁屏检查、修饰键释放等待及剪贴板写入（与 Klipper 竞争）等额外输入子系统组件。
*   **Reason for Rejection**: 优先复用开源 `fcitx5-vinput` 走 Fcitx5 原生输入法协议上屏，将 STT 侧自研范围收敛至音频 DSP 与多后端 Provider。

### Alternative B: 使用系统自带无障碍栈（Orca + Speech Dispatcher + AT-SPI）实现跨窗口朗读

*   **Pros**: 系统内置，无需额外部署守护进程、剪贴板取词或区域 OCR。
*   **Cons**: 不提供 STT 能力；全盘接管模式持续播报切窗、按键与终端滚动日志，Zed（GPUI）AT-SPI 暴露不足，VS Code/浏览器开启完整无障碍树增加大页面开销，`espeak-ng` 中英混读可懂度低。
*   **Reason for Rejection**: 无法满足开发者按需朗读和自然中英混读需求。

### Alternative C: 使用现有开源 Linux TTS 工具（`Select Reader` / `Whisrs` / `Speech Note`）

*   **Pros**: 开箱即用，可减少部分 TTS 客户端与播放控制代码。
*   **Cons**: `Select Reader` 基于本地 Kokoro 模型偏英文，缺少中英混读优化、框选 OCR 与凭据守卫；`Whisrs` 缺少开发者文本结构保护分句、框选 OCR 与敏感凭据强制本地降级；`Speech Note` 偏完整桌面 GUI 而非轻量跨窗口快捷键朗读。
*   **Reason for Rejection**: 现有工具无法同时满足中英混读、终端只读取词、区域 OCR 与凭据防外泄约束。

### Alternative D: 在 Python 内使用 `rapidocr-onnxruntime` 做 OCR 与 `sounddevice`（PortAudio）处理音频

*   **Pros**: 全 Python 依赖，无需调用 `tesseract`、`pw-record`、`pw-cat` 等系统命令。
*   **Cons**: `rapidocr-onnxruntime` + `onnxruntime` 与 `sherpa-onnx` 在同一虚拟环境中存在 `libonnxruntime.so` ABI 冲突风险并增加运行时依赖体积；`sounddevice`（PortAudio）在蓝牙耳机或 USB 麦克风热插拔、PipeWire 路由切换时易出现断流报错。
*   **Reason for Rejection**: 音频侧复用原生 PipeWire `--raw` 管道可避免 PortAudio 热插拔故障；OCR 侧在短生命周期客户端进程 `voice-tts-ctl` 中调用 `spectacle + RapidOCR`（可选回退 `tesseract`），既获得了暗色主题中英混排高精度，又与 `voice-tts-daemon` 的 `sherpa-onnx` 进程天然隔离，不发生 `libonnxruntime.so` 冲突。

### Alternative E: 在 TTS 取词时模拟 `Ctrl+C` 复制选区

*   **Pros**: 在不写入 Wayland Primary Selection 的应用中也能单键取词。
*   **Cons**: 在终端窗口中发送 `Ctrl+C` 会向前台进程发送 `SIGINT`，中断正在运行的构建、测试或服务。
*   **Reason for Rejection**: 终端误杀进程风险不可接受，改为 L1 Primary Selection + L2 剪贴板回退 + L3 框选 OCR。

### Alternative F: 单一云端 STT 或纯本地离线 STT（不提供多后端切换与对比）

*   **Pros**: 配置和代码体积更小。
*   **Cons**: 纯云端在断网、代理异常或配额用尽时完全不可用；纯本地 SenseVoiceSmall 对中式口音英文开发术语与单字母缩写的识别率（待实测假设）预计低于原生音频大模型，且缺少横向对比能力难以评估最优后端。
*   **Reason for Rejection**: 采用多云端可切换 + 本地 SenseVoiceSmall 自动兜底 + 对比工具，兼顾开发语境识别与断网可用性。

### Alternative G: 仅使用纯本地 Matcha-zh-en，以及使用 D-Bus 替代 UDS

*   **Pros**: 纯本地 `Matcha-zh-en` 无网络延迟与外部依赖；D-Bus 与 KDE 生态原生集成。
*   **Cons**: 纯本地 `Matcha-zh-en`（16 kHz 3-step）在长文朗读与高倍速下的自然度和可懂度明显弱于云端神经语音；D-Bus 需引入 `dbus-next`/`pydbus` 依赖与 introspection 样板，而单用户本地控制通过 `0600` UDS JSON-Lines 即可满足。
*   **Reason for Rejection**: 保留 `edge-tts`（零成本默认）并支持阿里云百炼 `qwen_tts`（`qwen3-tts-flash`，国内低延迟高自然度，复用现有百炼 Key），配合 `60s` 熔断自动降级本地 `Matcha-zh-en`，并以轻量 UDS 协议保持最小依赖面。

## Non-Functional Requirements

*   **Security & Privacy**:
    *   云端 API Key 与代理模板集中存放于 `$XDG_CONFIG_HOME/voice-suite/env`（权限 `0600`），不写入仓库或 `config.yaml`，由 `voice-stt-provider`、`voice-benchmark-stt` 及 `voice-tts-daemon`（仅在启用 `qwen_tts` 时使用 `DASHSCOPE_API_KEY`）在启动时加载。
    *   TTS UDS 套接字 `$XDG_RUNTIME_DIR/voice-tts.sock`（`0600`）与 OCR 临时截图（`0600`，`try/finally` 删除）仅当前用户可访问。
    *   `tts.secret_guard: true` 在文本清洗前拦截密钥模式并强制改用本地 Matcha 合成；所有 `stderr`/journald 日志禁止输出用户识别原文或待朗读原文。
    *   云端 STT 音频会发送至所选服务商：使用 Gemini API 时，Google AI Studio 免费层数据按条款可能用于模型改进；如需避免数据用于训练，需绑定付费计费层（如 Google AI Pro 附赠抵扣金）或切换至本地 `local_sensevoice`。
*   **Performance & Latency（目标预算，需在 Phase 4 实测校验）**:
    *   STT 端到端识别目标延迟：云端后端 `0.5–1.8 s`（Gemini 强制 `thinkingBudget: 0`）；本地 SenseVoiceSmall 兜底冷启动预期 `0.4–0.7 s`。
    *   TTS 控制指令（UDS 收到命令至 `pw-cat` 进程终止）目标响应延迟 `< 50 ms`。
    *   所有 `wl-paste` 异步子进程强制 `timeout=0.5s`；`edge-tts` 单句超时 `2.5s` 并触发 `60s` 熔断且当前句立即本地重试。
*   **Rollout & Rollback**:
    *   所有 Python 依赖隔离安装在项目 `.venv/`，CLI 软链至 `$HOME/.local/bin/`，不修改系统 Python。
    *   回滚路径：执行 `scripts/uninstall.sh`（停用并删除 `voice-tts.service`、清理 `voice-tts-*.desktop` 与 `kglobalshortcutsrc` 对应键值并重启 `plasma-kglobalaccel.service`、删除 `$HOME/.local/bin/voice-*` 软链与已安装的 `fcitx5-vinput` Provider），即可停用服务并还原快捷键与输入法 Provider；传入 `--purge` 时一并删除 `$XDG_CONFIG_HOME/voice-suite`、`$XDG_CACHE_HOME/voice-suite` 与 `$XDG_STATE_HOME/voice-suite`。

## Risks & Limits

| 风险 / 边界 | 影响 | 缓解措施 |
| :--- | :--- | :--- |
| **`fcitx5-vinput` Debian 兼容或契约偏差** | STT 无法安装或无法在 Zed/VS Code/Konsole 提交文本 | 作为 Phase 0 前置 Spike 实机验证后再实施 STT 集成；`provider.py` 同时兼容 `VINPUT_ASR_AUDIO_PATH` 与 `stdin` PCM |
| **`edge-tts` 非官方端点失效或限流** | 云端 TTS 持续 401/403 或超时 | 超时 + `60s` 熔断自动降级本地 `Matcha-zh-en` 并输出 `stderr` 告警，且当前超时句立即本地重试；支持切换 `tts.engine: "qwen_tts"`（阿里云百炼 `qwen3-tts-flash`）或 `tts.engine: "local"` 纯离线运行 |
| **`secret_guard` 正则漏报** | 未匹配规则的专有源码或自定义凭据发往云端 TTS | 覆盖主流密钥前缀（含本套件自身的 `AIza`/`gsk_`）与私钥/带密码 URL；高敏场景可切 `tts.engine: "local"` |
| **输入载荷过大（长录音 / 大剪贴板）** | 超出云端 API 载荷上限或引发内存/正则卡顿 | STT 录音硬截断 `60s`（`1.92 MB`）；TTS 选区/剪贴板/OCR 文本硬截断 `100 KB` |
| **终端误执行换行符 / LLM 幻觉文本** | STT 识别文本含 `\n` 在终端直接触发执行 | `voice-stt-provider` 输出前强制替换 `\r`/`\n` 为空格并去除首尾空白 |
| **PipeWire 路由切换或 `pw-cat` 异常退出** | TTS 播放中断或管道写入 `BrokenPipeError` | 每次播放/抢占按需启停 `pw-cat`，捕获 `BrokenPipeError` 清理子进程并恢复空闲态 |
| **纯符号文本触发百炼 `HTTP 400 InvalidParameter` 与代理建连超时** | 分隔线/空括号等无可发音片段导致 `qwen3-tts-flash` 报错并误熔断整分钟；代理/TUN 抖动导致 `connect_timeout_s` 过短断连 | `cleaner` 过滤不含字母/数字的纯符号片段；`QwenTTSEngine` 对 `InvalidParameter`（`invalid text`/`invalid audio`）返回 `b""` 且不熔断，熔断窗口缩至 `15s`；代理或长句场景可在用户 `config.yaml` / `vinput` `timeout_ms` 中适当放宽超时 |

## Additional Resources

*   [`fcitx5-vinput` 开源项目](https://github.com/fcitx5-vinput/fcitx5-vinput)

## Future Improvements

*   **本地 STT 常驻服务化**：若用户将 `local_sensevoice` 设为日常主后端，可将 `voice-stt-provider` 的本地推理拆分到常驻 UDS 服务，避免每次调用的冷加载开销。
*   **流式双工 STT Provider**：适配 `fcitx5-vinput` 的 `stream: true` 模式，支持长段口述实时出字。
*   **非 IME 应用兜底注入**：若实机测试发现个别 XWayland 或 Zed 面板无法通过 Fcitx5 提交文本，可按需补充可选的 `wl-copy` 提示模式。

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### Phasing & Checkpoints

为降低集成风险，实施分为 5 个增量阶段，每阶段通过门禁后再进入下一阶段：

*   **Phase 0（前置 Spike，阻塞 STT 集成）**：在目标 Debian KDE Plasma 6 Wayland 机器实测 `fcitx5-vinput` 安装、四大目标应用（Chrome/Firefox、Konsole、Zed、VS Code）的 Fcitx5 文本提交、用户 Provider 注册目录精确路径与清单格式、宿主超时上限，以及批处理音频传入方式（`VINPUT_ASR_AUDIO_PATH` vs `stdin`），将实测结论回填至 Phase 4 脚本与 Provider 入口。
*   **Phase 1（工程骨架、配置与音频 DSP）**：创建 `pyproject.toml`、`examples/*`、`src/voice_suite/{__init__,config,audio}.py` 与 `tests/test_{config,audio}.py`。
    *   **Checkpoint 1**：`uv sync` 成功，`uv run python -c "import sherpa_onnx"` 无 ABI 报错，`uv run pytest tests/test_config.py tests/test_audio.py` 退出码 `0`。
*   **Phase 2（多后端 STT Provider 与对比 CLI）**：创建 `src/voice_suite/stt/*`、`src/voice_suite/benchmark.py` 与 `tests/test_{stt_provider,benchmark}.py`。
    *   **Checkpoint 2**：`uv run pytest tests/test_stt_provider.py tests/test_benchmark.py` 退出码 `0`。
*   **Phase 3（纯 `asyncio` TTS 守护进程与控制 CLI）**：创建 `src/voice_suite/tts/*`、`src/voice_suite/cli.py` 与 `tests/test_{capture,cleaner,tts_daemon,cli}.py`。
    *   **Checkpoint 3**：`uv run pytest tests/test_capture.py tests/test_cleaner.py tests/test_tts_daemon.py tests/test_cli.py` 退出码 `0`。
*   **Phase 4（离线模型管理、桌面集成与全量验收）**：创建 `src/voice_suite/models.py`、`tests/test_models.py`、`providers/fcitx5-vinput/voice-suite/*`、`systemd/voice-tts.service`、`scripts/*` 并更新 `README.md`。
    *   **Checkpoint 4**：`uv run pytest tests/` 全部用例退出码 `0`，并完成 `Verification Plan` 实机基准与端到端核验。

### Target Files to Create/Modify

#### 1. `pyproject.toml` (Create)

*   **Type / Scope**: Python 项目与依赖配置（`uv` 托管）
*   **Proposed Changes**: 配置 `[build-system]`（`hatchling`，`src/` 布局）、`name = "voice-suite"`、`version = "0.1.0"`、`requires-python = ">=3.12,<3.13"`；声明运行依赖 `numpy`、`httpx[socks]`、`edge-tts>=7.3.0`、`miniaudio`、`pyyaml`、`sherpa-onnx>=1.10,<2.0`、`sherpa-onnx-core>=1.10,<2.0`（不含 `evdev`、`sounddevice`、`rapidocr-onnxruntime`、`onnxruntime`、`aiohttp-socks`）；声明开发依赖 `pytest`、`pytest-asyncio` 及 `[tool.pytest.ini_options]`（`asyncio_mode = "auto"`）；在 `[project.scripts]` 导出 5 个入口：`voice-stt-provider`（`voice_suite.stt.provider:main`）、`voice-tts-daemon`（`voice_suite.tts.daemon:main`）、`voice-tts-ctl`（`voice_suite.cli:tts_ctl_main`）、`voice-benchmark-stt`（`voice_suite.benchmark:main`）、`voice-prepare-models`（`voice_suite.models:main`）。

#### 2. `examples/env.example` (Create)

*   **Type / Scope**: 密钥与代理环境变量模板（部署至 `$XDG_CONFIG_HOME/voice-suite/env`，权限 `0600`）
*   **Proposed Changes**: 提供 `GEMINI_API_KEY`、`DASHSCOPE_API_KEY`（供 `qwen-audio-3.1-asr-flash` 与 `qwen3-tts-flash` 共用）、`GROQ_API_KEY` 与 `HTTPS_PROXY`（注明 STT 与 `qwen_tts` 支持 `http://`/`https://`/`socks5://`，TTS `edge-tts` 仅支持 `http://`/`https://`）占位项及中文注释。

#### 3. `examples/config.example.yaml` (Create)

*   **Type / Scope**: 套件主配置模板（部署至 `$XDG_CONFIG_HOME/voice-suite/config.yaml`）
*   **Proposed Changes**: 定义完整 YAML Schema 与默认值：
    *   `network`: `proxy: ""`、`connect_timeout_s: 3.0`、`read_timeout_s: 8.0`
    *   `stt`: `backend: "gemini"`、`fallback_to_local: true`、`max_duration_s: 60.0`、`vocab: []`；`gemini: {base_url: "https://generativelanguage.googleapis.com/v1beta", model: "gemini-2.5-flash"}`、`qwen_asr: {base_url: "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation", model: "qwen-audio-3.1-asr-flash"}`、`groq_llm: {base_url: "https://api.groq.com/openai/v1", whisper_model: "whisper-large-v3-turbo", llm_model: "llama-3.3-70b-versatile"}`
    *   `audio`: `input_target: ""`（PipeWire 节点名，留空使用默认源）、`sample_rate: 16000`、`min_duration_s: 0.25`、`tail_trim_ms: 40`、`target_rms_dbfs: -18.0`、`max_gain_db: 24.0`、`peak_limit_dbfs: -1.0`
    *   `tts`: `engine: "edge"`（可选 `edge | qwen_tts | local`）、`fallback_to_local: true`、`edge_voice: "zh-CN-XiaoxiaoNeural"`、`edge_timeout_s: 2.5`、`edge_circuit_breaker_s: 60.0`、`qwen_tts: {base_url: "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation", model: "qwen3-tts-flash", voice: "Cherry", language_type: "Auto", timeout_s: 15.0, circuit_breaker_s: 15.0}`、`default_speed: 1.25`、`speed_presets: [1.0, 1.25, 1.5, 1.75, 2.0]`、`max_text_bytes: 102400`、`code_block_mode: "summarize"`、`secret_guard: true`、`ocr_engine: "rapidocr"`、`ocr_lang: "chi_sim+eng"`。

#### 4. `src/voice_suite/__init__.py` (Create)

*   **Type / Scope**: Python 包初始化模块
*   **Proposed Changes**: 声明 `__version__ = "0.1.0"`（与 `pyproject.toml` 一致）。

#### 5. `src/voice_suite/config.py` (Create)

*   **Type / Scope**: 共享配置与 XDG 路径解析模块
*   **Proposed Changes**: 定义 `AppConfig`、`NetworkConfig`、`STTConfig`、`AudioConfig`、`QwenTTSConfig`、`TTSConfig`、`XDGPaths` dataclass 与 `resolve_xdg_paths() -> XDGPaths`、`load_config(path: Path | None = None) -> AppConfig`（文件缺失或部分字段缺失时回退默认值）、`load_env_file(path: Path) -> None`（忽略空行与 `#` 注释，剥离可选 `export ` 与首尾引号，使用 `os.environ.setdefault` 不覆盖进程已有环境变量）、`resolve_proxy(config: AppConfig, allow_socks: bool = True) -> str | None`（按 `network.proxy` > `HTTPS_PROXY` > `ALL_PROXY` 解析；当 `allow_socks=False` 且协议为 `socks5://`/`socks5h://` 时记录告警并返回 `None`）。

#### 6. `src/voice_suite/models.py` (Create)

*   **Type / Scope**: 离线模型预下载与校验 CLI（`voice-prepare-models`）
*   **Proposed Changes**: 实现 `main()`（支持 `--force` 重新下载）与模型清单 `MODEL_MANIFEST`（包含 `k2-fsa/sherpa-onnx` GitHub Releases 精确下载 URL、归档文件 SHA-256 摘要及目标相对路径），通过 `httpx[socks]` 复用 `resolve_proxy()` 下载至 `.tmp` 文件校验 SHA-256 后原子替换，解压时启用路径穿越防护，部署至 `$XDG_CACHE_HOME/voice-suite/models/`：
    *   STT：`sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2` -> `models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/{model.int8.onnx,tokens.txt}`
    *   TTS 声学模型：`matcha-icefall-zh-en.tar.bz2` -> `models/matcha-icefall-zh-en/{model-steps-3.onnx,tokens.txt,lexicon.txt,espeak-ng-data/,phone-zh.fst,date-zh.fst,number-zh.fst}`（不含不存在的 `dict/`）
    *   TTS 声码器：`vocos-16khz-univ.onnx` -> `models/vocos-16khz-univ.onnx`
    支持幂等跳过已存在且完整的文件。

#### 7. `src/voice_suite/audio.py` (Create)

*   **Type / Scope**: 音频 DSP 前处理与 PipeWire 录音辅助模块
*   **Proposed Changes**:
    *   `process_pcm(raw_pcm: bytes, sample_rate: int, cfg: AudioConfig, max_duration_s: float = 60.0) -> bytes | None`：超过 `max_duration_s` 截断并告警；`< cfg.min_duration_s` 返回 `None`；时长 `>= 0.5s` 时裁除末尾 `cfg.tail_trim_ms`；应用 80 Hz 一阶高通滤波（`alpha = RC / (RC + dt)`）；按 20 ms 帧计算 10 分位底噪 RMS 与高能量 30% 活跃帧 RMS；仅当 `SNR > 6 dB` 时应用动态增益至 `target_rms_dbfs`（上限 `max_gain_db`，且增益按峰值上限 `0.891` 等比封顶防削波）；`SNR <= 6 dB` 时保留高通滤波后的未放大音频；封装为内存 WAV 字节流。
    *   `read_wav_pcm(wav_path: Path) -> tuple[bytes, int]`：供 `VINPUT_ASR_AUDIO_PATH` 路径读取 WAV PCM 与采样率。
    *   `record_pipewire(input_target: str | None, sample_rate: int, stop_event: threading.Event | None = None) -> bytes`：启动 `pw-record --raw --format s16 --rate <sample_rate> --channels 1 -`（`input_target` 非空时追加 `--target <input_target>`），当 `stop_event` 触发时发送 `SIGINT`（超时回退 `SIGTERM`）并返回采集的原始 PCM。

#### 8. `src/voice_suite/stt/__init__.py` (Create)

*   **Type / Scope**: STT 子包入口与工厂
*   **Proposed Changes**: 导出 `STTBackend`、`STTResult`、`STTError` 与 `create_stt_backend(name: str, config: AppConfig, overrides: dict[str, str] | None = None) -> STTBackend`。

#### 9. `src/voice_suite/stt/base.py` (Create)

*   **Type / Scope**: STT 抽象协议与数据结构
*   **Proposed Changes**: 定义 `STTResult(text: str, latency_ms: float, backend: str)`、`STTError(Exception)` 与 `STTBackend` 协议（`async def transcribe(self, wav_bytes: bytes, vocab: list[str]) -> STTResult`）。

#### 10. `src/voice_suite/stt/gemini.py` (Create)

*   **Type / Scope**: Gemini 2.5 Flash STT 后端
*   **Proposed Changes**: 使用 `httpx.AsyncClient`（`proxy=resolve_proxy(cfg, allow_socks=True)`、`connect_timeout_s`/`read_timeout_s`）请求 `POST {base_url}/models/{model}:generateContent`，通过 `x-goog-api-key` 请求头鉴权；发送 `system_instruction`（开发语境与 `vocab`）、`contents`（`inline_data` Base64 `audio/wav`）与 `generationConfig: {"temperature": 0.0, "thinkingConfig": {"thinkingBudget": 0}}`；提取文本并剥离外层 Markdown 代码围栏，空 `candidates`/安全拦截/网络异常统一包装为 `STTError`。

#### 11. `src/voice_suite/stt/qwen_asr.py` (Create)

*   **Type / Scope**: 阿里云百炼 `qwen-audio-3.1-asr-flash` STT 后端
*   **Proposed Changes**: 通过 `resolve_dashscope_generation_url` 自动归一化原生端点（`POST .../api/v1/services/aigc/multimodal-generation/generation`），`X-DashScope-SSE: disable`；`input.messages` 发送 `input_text` 开发语境提示与 `input_audio`（`data:audio/wav;base64,...`），`parameters` 传入 `format="wav"`、`sample_rate`、`language_hints=["zh", "en"]` 及 `vocabulary`（`vocab` 映射权重 `4`）；支持瞬断（`ConnectTimeout`/`ConnectError`/`RemoteProtocolError`/`502-504`）重试 1 次并将异常类名/HTTP 详情包装为 `STTError`。

#### 12. `src/voice_suite/stt/groq_llm.py` (Create)

*   **Type / Scope**: Groq Whisper + LLM 两阶段 STT 后端
*   **Proposed Changes**: 使用 `Authorization: Bearer <GROQ_API_KEY>`；Stage 1 以 `multipart/form-data` 请求 `POST {base_url}/audio/transcriptions`（`whisper_model` + `prompt` 词表 + `response_format="json"`），若返回空串直接返回空 `STTResult` 跳过 Stage 2；Stage 2 请求 `POST {base_url}/chat/completions`（`llm_model`，`temperature: 0.0`）结合 `vocab` 修正中英术语与标点；**Stage 2 超时或失败时向 `stderr` 记录告警并直接返回 Stage 1 文本**，仅 Stage 1 失败抛出 `STTError`。

#### 13. `src/voice_suite/stt/local_sensevoice.py` (Create)

*   **Type / Scope**: 本地离线 `sherpa-onnx` SenseVoiceSmall 后端
*   **Proposed Changes**: 惰性加载 `$XDG_CACHE_HOME/voice-suite/models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/{model.int8.onnx,tokens.txt}`，封装 `sherpa_onnx.OfflineRecognizer.from_sense_voice(..., language="auto", use_itn=True)`，通过 `asyncio.to_thread` 解码 WAV 并推理；模型缺失时抛出明确提示运行 `voice-prepare-models` 的 `STTError`。

#### 14. `src/voice_suite/stt/provider.py` (Create)

*   **Type / Scope**: `fcitx5-vinput` 批处理自定义 Provider 主入口（`voice-stt-provider`）
*   **Proposed Changes**: 实现 `main()`：加载 `config.yaml` 与 `env`（`setdefault`），解析 `VINPUT_ASR_BACKEND`、`VINPUT_ASR_SAMPLE_RATE`、`VINPUT_ASR_API_KEY`、`VINPUT_ASR_MODEL`、`VINPUT_ASR_BASE_URL`；优先读取 `VINPUT_ASR_AUDIO_PATH` WAV 文件，否则读取 `sys.stdin.buffer` 原始 `s16le` mono PCM；调用 `audio.process_pcm()`（返回 `None` 时以退出码 `0` 结束）；调用主 `STTBackend`，抛出 `STTError` 且 `fallback_to_local: true` 时降级 `LocalSenseVoiceBackend`；将结果中的 `\r`/`\n` 替换为空格并 `.strip()` 后直接写入 `sys.stdout`（无尾随换行）；诊断日志仅写 `sys.stderr` 且不输出识别原文；全部后端失败时返回退出码 `1`。

#### 15. `src/voice_suite/benchmark.py` (Create)

*   **Type / Scope**: 多 STT 后端实测对比 CLI（`voice-benchmark-stt`）
*   **Proposed Changes**: 实现终端回车开始/停止录音（通过 `threading.Event` 控制 `audio.record_pipewire`）、单次 DSP 处理、过滤空值或模板占位 API Key、`asyncio.gather(..., return_exceptions=True)` 并行调用所有已配置云端后端及本地 SenseVoiceSmall，在终端输出延迟（ms）、状态与识别文本对比表（失败后端展示错误摘要）。

#### 16. `src/voice_suite/tts/__init__.py` (Create)

*   **Type / Scope**: TTS 子包初始化模块
*   **Proposed Changes**: 标记 `voice_suite.tts` 子包。

#### 17. `src/voice_suite/tts/capture.py` (Create)

*   **Type / Scope**: Wayland 只读分级取词与客户端区域 OCR 模块
*   **Proposed Changes**:
    *   实现 `SelectionState(last_primary_hash, last_clipboard_hash, last_source)` 与异步 `capture_selection(state, max_bytes=102400) -> str`：通过 `asyncio.create_subprocess_exec` 调用 `wl-paste`（`timeout=0.5s`），对 Primary 与 Clipboard 均执行文本 MIME 白名单过滤与 `max_bytes` 截断，按确定性双源规则返回待朗读文本，严禁模拟 `Ctrl+C`。
    *   实现 `capture_ocr_region(lang: str = "chi_sim+eng", max_bytes: int = 102400, *, engine: str = "rapidocr") -> str`：在 `$XDG_RUNTIME_DIR` 创建 `0600` 临时 PNG，运行 `spectacle -r -b -n -o <tmp.png>`；若退出码非 0 且文件为 0 字节则静默返回 `""`（用户取消），若命令不存在或异常则抛出明确错误；否则默认通过 `rapidocr-onnxruntime`（含同行文本框合并 `_merge_rapidocr_results`）识别，并在 `engine == "tesseract"` 或 `ImportError` 时回退 `tesseract <tmp.png> stdout -l <lang> --psm 6`，按 `max_bytes` 截断并 `try/finally` 删除临时文件。

#### 18. `src/voice_suite/tts/cleaner.py` (Create)

*   **Type / Scope**: 开发者文本清洗、凭据守卫与结构保护分句模块
*   **Proposed Changes**:
    *   实现 `contains_secret(text: str) -> bool`（在清洗前调用），匹配有界凭据正则集合（`\bsk-[A-Za-z0-9_-]{16,}`、`\bAIza[0-9A-Za-z_-]{30,}`、`\bgsk_[A-Za-z0-9]{20,}`、`\bghp_[A-Za-z0-9]{30,}`、`\bgithub_pat_[A-Za-z0-9_]{20,}`、`\bAKIA[0-9A-Z]{16}\b`、`-----BEGIN [A-Z ]*PRIVATE KEY-----`、`://[^/\s:@]+:[^/\s@]+@`）。
    *   实现 `clean_and_split(text: str, code_block_mode: str = "summarize", max_chars: int = 120) -> list[str]`：按 `code_block_mode` 处理闭合/未闭合代码围栏、合并 OCR 单换行、先替换 `[label](url)` 再替换 `https?://[^\s)\]>]+`、仅剥离行首 `#+\s+` 与成对 `**...**`/反引号、用 `(?<=[。！？!?]|(?<!\d)\.(?=\s|$))` 分句并对超过 `120` 字符的长句按标点 -> 空白 -> 硬切优先级软切分。

#### 19. `src/voice_suite/tts/engines.py` (Create)

*   **Type / Scope**: 异步原生采样率 TTS 合成引擎模块
*   **Proposed Changes**:
    *   定义异步 `TTSEngine` 协议（`sample_rate: int`、`async def synthesize(self, text: str, speed: float) -> bytes`）。
    *   实现 `EdgeTTSEngine`（`sample_rate = 24000`）：`proxy=resolve_proxy(cfg, allow_socks=False)`（仅透传 `http://`/`https://`，SOCKS5 自动跳过并告警），`rate = f"{round((speed - 1.0) * 100):+d}%"`，`miniaudio.decode` 放 `asyncio.to_thread` 转码为 24 kHz mono `int16`；`NoAudioReceived` 返回 `b""` 不触发熔断；超时或网络异常触发 `60s` 熔断并抛出 `TTSError` 交由守护进程对该句立即本地重试。
    *   实现 `QwenTTSEngine`（`sample_rate = 24000`）：使用 `httpx.AsyncClient`（`proxy=resolve_proxy(cfg, allow_socks=True)`）与 `DASHSCOPE_API_KEY`，以 `X-DashScope-SSE: enable` 请求阿里云百炼 `qwen3-tts-flash`，透传 `parameters.speech_rate`（限幅 `0.5`–`2.0`），剥离首块 RIFF/WAVE 头返回 24 kHz mono `int16` PCM；超时或 API 异常触发熔断并抛出 `TTSError`。
    *   实现 `LocalSherpaTTSEngine`（`sample_rate = 16000`）：加载 `OfflineTtsMatchaModelConfig`（`acoustic_model`、`vocoder`、`tokens`、`lexicon`、`data_dir`，配合 `rule_fsts`，不传已废弃的 `dict_dir`），通过 `asyncio.to_thread` 合成，经 `np.clip(samples, -1.0, 1.0) * 32767` 输出 16 kHz `int16` PCM（不做 `np.interp` 重采样）。

#### 20. `src/voice_suite/tts/daemon.py` (Create)

*   **Type / Scope**: 纯 `asyncio` TTS 用户级守护进程（`voice-tts-daemon`）
*   **Proposed Changes**: 启动时加载 `$XDG_CONFIG_HOME/voice-suite/env` 与 `config.yaml`，清理残留 `$XDG_RUNTIME_DIR/voice-tts.sock` 并以 `umask 0o077` 监听；处理 JSON-Lines 请求（`speak`、`speak_text`、`next`、`cycle_speed`），返回含 `ok`/`status`/`speed`/`error` 的响应；维护 `(sentences, current_idx, is_speaking, session_id)` 与内存 `SelectionState`；按 `tts.engine` 路由至 `EdgeTTSEngine`、`QwenTTSEngine` 或 `LocalSherpaTTSEngine`，以纯 `asyncio` 播放任务（1 句前瞻预合成）向 `pw-cat --playback --raw --format s16 --rate <engine.sample_rate> --channels 1 -` 写入 PCM；云端引擎抛 `TTSError` 时向 `stderr` 记录降级告警并立即以 `LocalSherpaTTSEngine` 重试当前句；收到抢占指令立即取消任务并 `terminate()`/`kill()` `pw-cat`；`cycle_speed` 原子更新 `$XDG_STATE_HOME/voice-suite/state.json` 并异步触发 `notify-send`；不向日志输出用户文本。

#### 21. `src/voice_suite/cli.py` (Create)

*   **Type / Scope**: TTS/OCR 控制客户端 CLI（`voice-tts-ctl`）
*   **Proposed Changes**: 实现 `tts_ctl_main()` 解析 `speak | ocr | next | cycle-speed`；`ocr` 子命令在当前 GUI 进程执行 `capture_ocr_region()`，返回空串时静默退出码 `0`，非空时发送 `speak_text`；其余子命令直接发送 UDS JSON-Lines 指令；针对套接字不存在、连接被拒、超时与响应格式异常输出明确错误提示至 `stderr` 并返回非零退出码 `1`。

#### 22. `providers/fcitx5-vinput/voice-suite/entry.py` (Create)

*   **Type / Scope**: `fcitx5-vinput` 自定义 Provider 注册入口脚本
*   **Proposed Changes**: 添加 `#!/usr/bin/env python3`（`chmod +x`），仅依赖 Python 标准库，定位 `$HOME/.local/bin/voice-stt-provider`；若可执行文件缺失则输出错误至 `stderr` 并以退出码 `1` 退出；否则通过 `os.execv` 直接替换进程透传 `stdin`/`stdout`/`stderr` 与环境变量，避免双重 Python 启动开销。

#### 23. `providers/fcitx5-vinput/voice-suite/README.md` (Create)

*   **Type / Scope**: `fcitx5-vinput` Provider 说明与注册清单模板
*   **Proposed Changes**: 按 Phase 0 实测确认的 `fcitx5-vinput` 注册表规范说明批处理模式（`stream: false`）、`VINPUT_ASR_AUDIO_PATH` / `stdin` PCM 双兼容输入契约及 5 个 `VINPUT_ASR_*` 覆盖变量（如 Phase 0 确认需要 JSON/TOML 注册清单文件，一并置于同目录）。

#### 24. `systemd/voice-tts.service` (Create)

*   **Type / Scope**: `systemd --user` 服务单元模板
*   **Proposed Changes**: 完整定义 `[Unit]`（`PartOf=graphical-session.target`、`After=graphical-session.target plasma-kwin_wayland.service pipewire.service pipewire-pulse.service`）、`[Service]`（`Type=simple`、`ExecStart=%h/.local/bin/voice-tts-daemon`、`Restart=on-failure`、`RestartSec=2`，**不配置 `ConditionEnvironment=WAYLAND_DISPLAY` 与 `EnvironmentFile`**）与 `[Install]`（`WantedBy=graphical-session.target`）。

#### 25. `scripts/install_kde_shortcuts.sh` (Create)

*   **Type / Scope**: KDE Plasma 6 全局快捷键注册脚本
*   **Proposed Changes**: 在 `${XDG_DATA_HOME:-$HOME/.local/share}/applications/` 生成 4 个 `.desktop` 文件（`voice-tts-{speak,ocr,next,speed}.desktop`，写入展开后的绝对 `Exec=$HOME/.local/bin/voice-tts-ctl <subcmd>` 及 `X-KDE-Shortcuts=<Key>`），先运行 `kbuildsycoca6 --noincremental`，再使用 `kwriteconfig6 --file kglobalshortcutsrc --group services --group <id>.desktop --key _launch "<Key>,none,<FriendlyName>"` 绑定预设快捷键（`Meta+Shift+U`、`Meta+Shift+O`、`Meta+Shift+J`、`Meta+Shift+L`），并执行 `systemctl --user restart plasma-kglobalaccel.service` 生效。

#### 26. `scripts/install.sh` (Create)

*   **Type / Scope**: 幂等安装与初始化脚本
*   **Proposed Changes**: 执行 `uv sync`、将 5 个 CLI 软链至 `$HOME/.local/bin/`、非破坏性复制（`if [ ! -e ... ]`）`examples/config.example.yaml` -> `$XDG_CONFIG_HOME/voice-suite/config.yaml` 与 `examples/env.example` -> `$XDG_CONFIG_HOME/voice-suite/env`（`chmod 600`）、将 `providers/fcitx5-vinput/voice-suite/` 安装至 Phase 0 确认的 `fcitx5-vinput` 用户 Provider 目录、部署并启用 `voice-tts.service`、调用 `scripts/install_kde_shortcuts.sh`。

#### 27. `scripts/uninstall.sh` (Create)

*   **Type / Scope**: 回滚与卸载脚本
*   **Proposed Changes**: 停用并移除 `voice-tts.service`、删除 `voice-tts-*.desktop`、使用 `kwriteconfig6 --file kglobalshortcutsrc --delete` 清理对应快捷键组并重启 `plasma-kglobalaccel.service`、删除 `$HOME/.local/bin/voice-*` 软链与已安装的 `fcitx5-vinput` Provider 目录；默认保留用户配置与模型缓存，传入 `--purge` 时删除 `$XDG_CONFIG_HOME/voice-suite`、`$XDG_CACHE_HOME/voice-suite` 与 `$XDG_STATE_HOME/voice-suite`。

#### 28. `README.md` (Modify)

*   **Type / Scope**: 项目说明文档
*   **Proposed Changes**: 更新架构概述（反映 `fcitx5-vinput` 自定义 Provider + 纯 `asyncio` `voice-tts-daemon` 方案）、**移除现存第 7 行中与设计不符的“暂停/继续”表述**（改为“开始/停止、跳句与循环调速”）、补充系统前置依赖、安装与回滚命令以及设计文档链接。

#### 29. `tests/test_config.py` (Create)

*   **Type / Scope**: 单元测试（配置、XDG 路径与代理策略）
*   **Proposed Changes**: 验证默认/缺失/部分 YAML 加载、XDG 环境变量覆盖、`env` 文件解析（注释/引号/`export` 且不覆盖已有环境变量），以及 `resolve_proxy` 在 `allow_socks=True/False` 下的优先级与 SOCKS5 过滤逻辑。

#### 30. `tests/test_audio.py` (Create)

*   **Type / Scope**: 单元测试（音频 DSP 与 PipeWire 录音参数）
*   **Proposed Changes**: 验证 80 Hz 高通滤波、自适应 40 ms 尾裁剪（`>= 0.5s` 裁剪、`0.25s–0.5s` 保留）、`SNR > 6 dB` 动态增益与防削波封顶、`SNR <= 6 dB` 不放大且原样返回 WAV、`< 0.25s` 返回 `None`、`> 60s` 截断，以及 `record_pipewire` 传递 `--raw` 与可选 `--target`。

#### 31. `tests/test_stt_provider.py` (Create)

*   **Type / Scope**: 单元测试（STT 多后端解析、兜底与 Provider 协议）
*   **Proposed Changes**: Mock `httpx` 与本地 `sherpa-onnx`，验证 Gemini（`x-goog-api-key`、`thinkingBudget: 0`、围栏剥离）、Qwen-Audio-ASR（原生端点归一化、`input_text`/`input_audio` 载荷、`vocabulary` 映射、`ConnectTimeout` 重试 1 次及异常类名上报）、Groq（Stage 1 空串短路、Stage 2 失败降级返回 Stage 1 文本）、云端异常降级本地 SenseVoice、`VINPUT_ASR_AUDIO_PATH` 与 `stdin` 双输入、`stdout` 换行剥离与退出码 `0`/`1`，以及 `entry.py` 缺失二进制时的错误退出。

#### 32. `tests/test_benchmark.py` (Create)

*   **Type / Scope**: 单元测试（多后端对比 CLI）
*   **Proposed Changes**: Mock `record_pipewire` 与各后端，验证占位符 Key 过滤、单后端报错不中断其余后端对比以及结果表输出格式。

#### 33. `tests/test_capture.py` (Create)

*   **Type / Scope**: 单元测试（只读分级取词与 OCR 临时文件管理）
*   **Proposed Changes**: Mock 异步 `wl-paste`、`spectacle`、RapidOCR 与 `tesseract`，验证 `SelectionState` 真值表（含重读剪贴板不回跳旧 Primary）、L1/L2 MIME 白名单与 `100 KB` 截断、`timeout=0.5s`、`spectacle` 非零退出且 0 字节文件（`Esc` 取消）静默返回空串、RapidOCR 默认路径与同行文本框合并、`tesseract` 可选路径、命令缺失抛错及临时文件 `try/finally` 删除。

#### 34. `tests/test_cleaner.py` (Create)

*   **Type / Scope**: 单元测试（文本清洗、结构保护分句与凭据守卫）
*   **Proposed Changes**: 验证技术文本不拆碎 `v1.2.3`/`audio.py`/`foo.bar()`、精确 `120` 字符软切分优先级、`code_block_mode`（含未闭合围栏）、不误伤 `C#`/`2**3`/URL 尾标点、OCR 单换行合并、跳过无可发音纯符号片段（如分隔线/空括号/纯 emoji 且保留含符号正常句），以及 `contains_secret` 命中 `sk-`/`AIza`/`gsk_`/`ghp_`/`BEGIN PRIVATE KEY` 且对 `disk-space`/`task-1` 无误报。

#### 35. `tests/test_tts_daemon.py` (Create)

*   **Type / Scope**: 单元测试（纯 `asyncio` TTS 守护进程与引擎熔断降级）
*   **Proposed Changes**: Mock `edge-tts`、`qwen_tts`、`sherpa-onnx`、`pw-cat` 与 `notify-send`，验证 UDS JSON-Lines 状态表、`pw-cat` 传入 `--raw` 与引擎原生采样率（`24000`/`16000`）、抢占时取消任务并调用 `pw-cat.terminate()`（验证调用顺序与状态转换，不依赖易抖动的墙钟计时）、`next` 在空闲/末句边界、`speak_text` 抢占、`cycle_speed` 5 档回绕重载当前句与 `state.json` 原子持久化、`secret_guard` 跳过云端引擎、`NoAudioReceived` 不触发熔断、`QwenTTSEngine` URL 解析/WAV 头剥离/缺 Key 熔断/`InvalidParameter` 空音频不熔断而 `HTTP 500` 触发熔断/路由降级告警，以及 `edge-tts` 超时触发 `60s` 熔断并立即本地重试当前句。

#### 36. `tests/test_cli.py` & `tests/test_models.py` (Create)

*   **Type / Scope**: 单元测试（控制客户端与模型校验）
*   **Proposed Changes**: `test_cli.py` 验证 `speak`/`ocr`/`next`/`cycle-speed` 子命令、OCR `Esc` 静默退出码 `0` 与守护进程未运行错误提示；`test_models.py` 验证 SHA-256 校验、原子 `.tmp` 替换、路径穿越拦截、幂等跳过与 `--force`。

### Verification Plan

*   **Phase 0（前置环境与 `fcitx5-vinput` 实机检查）**:
    *   验证目标 Debian 机器可安装并运行 `fcitx5-vinput`，确认用户 Provider 注册目录路径、注册清单格式、`stream: false` 批处理输入契约（`VINPUT_ASR_AUDIO_PATH` 或 `stdin`）及宿主超时上限。
    *   验证系统命令可用：`pw-record --help`、`pw-cat --help`、`wl-paste --version`、`spectacle --version`、`tesseract --list-langs`（输出包含 `chi_sim` 与 `eng`）。
*   **Environment & ABI Check**:
    *   执行 `uv sync` 创建 `.venv/`，并运行 `uv run python -c "import sherpa_onnx, miniaudio, edge_tts, httpx, numpy, yaml"` 确认无 `onnxruntime` ABI 或动态库加载报错。
*   **Unit Tests**:
    *   运行 `uv run pytest tests/`，覆盖全部 8 个测试模块（外部子进程、网络与 ONNX 边界使用 mock），退出码为 `0`。
*   **STT Multi-Backend Benchmark**:
    *   运行 `voice-prepare-models` 预下载并校验离线模型；配置至少 1 个云端 API Key 至 `$XDG_CONFIG_HOME/voice-suite/env`。
    *   运行 `voice-benchmark-stt`，在正常说话（约 `-20` 至 `-15 dBFS`）与轻声说话（约 `-35` 至 `-28 dBFS`）条件下各录 3 段包含预设英文术语（`PR`、`git rebase`、`TypeScript`、`useEffect`、`API`）的句子，记录各后端延迟与术语命中率以确定默认后端。
*   **E2E / Cross-Window Manual Verification**:
    *   **STT 上屏**：在 Chrome/Firefox、Konsole、Zed、VS Code（含内置终端）中通过 `fcitx5-vinput` 触发语音输入，确认提交文本与识别结果一致、无乱码/无意外换行执行且未修改系统剪贴板；断网状态下确认自动降级本地 SenseVoiceSmall 上屏。
    *   **TTS 连续朗读与 OCR**：在上述 4 个应用中测试 `Meta+Shift+U`（启停切换）与 `Meta+Shift+O`（框选 OCR 及 `Esc` 取消），确认 `Meta+Shift+J` 跳句、`Meta+Shift+L` 5 档循环调速（`2.0x -> 1.0x` 回绕、通知提示与重启后保持）、含 `sk-`/`AIza` 文本无外发网络请求直接本地合成，以及断网时超时句自动本地重试且不丢句。
    *   **Rollback Check**：执行 `scripts/uninstall.sh`，确认 `systemctl --user status voice-tts.service` 为未安装/未运行、`voice-tts-*.desktop` 与 `$HOME/.local/bin/voice-*` 软链已删除、`kglobalshortcutsrc` 对应项已移除且用户配置仍保留（传入 `--purge` 时 XDG 目录一并删除）。

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

*Drafted with EGM*
