# Debian KDE Plasma (Wayland) 语音输入（STT）与跨窗口连续朗读（TTS）方案与实现计划

> [!NOTE]
> 本计划已通过 4 视角 **Goldfish Review**（Hostile Design Critic、Implementation Readiness、Skeptical Architect、Comprehension Auditor）审查，并完成 **egm-resolve** 全面修订（详见文末第 6 节修订记录）。

## 1. 目标与系统环境分析

### 1.1 目标
在当前 Linux 桌面环境下构建一套**高准确度、高灵敏度、低延迟**的语音工具套件（`voice-suite`），解决两大核心需求：
1. **语音输入（STT）**：面向软件开发者，主打**中文为主 + 夹杂英文开发词汇/单个字母缩写**（如 `git rebase`、`PR`、`API`、`ts`、`cd`、`useEffect`），针对**英文发音不标准**与**轻声说话不灵敏**做专门优化；采用**按住快捷键说话（Push-to-Talk）、松开整句高精度上屏**的交互，支持多后端一键切换与实测对比。
2. **跨窗口连续朗读（TTS）**：在浏览器、终端、Zed、VS Code 等任意窗口中，通过**安全分级取词**（Wayland Primary Selection 选区 / 剪贴板）或**框选屏幕区域 OCR** 捕获文本，按快捷键**流式分句秒开连续朗读**，支持暂停/继续、停止、跳句、调语速，主用微软 `edge-tts`（中英混读自然免费）+ 本地 `sherpa-onnx` 离线自动兜底。

### 1.2 当前系统环境实测结果
| 维度 | 检测结果 | 对方案的关键意义 |
| :--- | :--- | :--- |
| 系统与桌面 | Debian forky/sid，KDE Plasma 6 (**Wayland**，合成器为 **KWin**) | 全局按键监听、取词与跨窗口粘贴均需原生适配 Wayland |
| CPU / 内存 | AMD Ryzen AI 9 HX 370 (24 线程) / 30GB RAM (可用 23GB) | 本地跑 ONNX 模型（SenseVoiceSmall / Matcha-zh-en）速度极快（100~300ms） |
| 音频栈 | PipeWire 1.6.12（`pw-record` / `pw-cat` / `pw-play` 已装） | **直接通过 PipeWire 原生命令行管道采集与播放**，彻底规避 PortAudio (`sounddevice`) 热插拔断流问题 |
| 输入法与注入 | `fcitx5` + 用户级 `ydotoold` 运行中（`$XDG_RUNTIME_DIR/.ydotool_socket`，权限 `0600` 归属 `zxg`）+ `wl-clipboard 2.3.0` | 权限与套接字已就绪，可通过 `wl-copy` + `ydotool` 原始键码实现跨应用稳定上屏 |
| 截图与 OCR | `spectacle` / `grim` / `tesseract`（已含 `chi_sim`、`chi_tra`、`eng` 语言包）已装 | 直接用 `spectacle` + 系统 `tesseract` 做零依赖区域 OCR，避免 `rapidocr-onnxruntime` 与 `sherpa-onnx` 的 `libonnxruntime.so` ABI 冲突 |
| 无障碍组件 | `orca` / `speech-dispatcher` / `at-spi2-registryd` 已装（`espeak-ng` 未装） | 经评估不适合作为主方案（见 2.5 节） |
| 设备权限与 PATH | 用户 `zxg` 已在 `input` 组（gid 996）；`/home/zxg/.local/bin` 已在 `$PATH` | **无需 root** 即可通过 Linux 内核输入事件接口 **evdev** 监听全局按键按下/松开 |
| Python 环境 | 系统 Python 3.14.10，`uv 0.11.17` 已装 | 用 `uv` 独立托管 Python 3.12 环境，确保 `sherpa-onnx` 预编译 wheel 100% 兼容 |

---

## 2. 核心痛点分析与技术选型对比

### 2.1 为什么传统语音输入法在中英混说场景下效果差？
讯飞、小米、老版阿里等传统语音输入法主要依赖**纯声学模型 + 通用词库**。当用户用带中式口音的方式说出英文单词或字母缩写（如把 `rebase` 读成“瑞贝斯”、`PR` 读成“P啊”、`git` 读成“给特”）时，声学模型缺乏软件开发语境，极易将其强行匹配为同音汉字。

**破局方案**：采用 **「高灵敏度音频前端 + 原生音频大模型 / ASR+极速LLM 语义纠错 + 个人开发词表」**。

### 2.2 STT 后端方案对比（均支持在配置中一键切换与实测对比）

| 方案 | 引擎组合 | 中英混说 + 不标准口音 + 字母缩写准确率 | 端到端延迟 | 费用 / 联网 | 适用定位 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **后端 1（首选推荐）** | **Gemini 2.5 Flash 原生音频理解**（直传 WAV + 开发者 System Prompt + 热词表，关闭 thinking） | **极高（S 级）**：模型直接“听声+理解开发语境”，一步输出纠错后的中英文本与标点 | ~0.8 - 1.5s | 极低（有免费额度，付费约几分钱/小时）；需海外网络/代理 | **综合准确率天花板**，特别擅长中式口音英文词与单字母缩写 |
| **后端 2（国内直连首选）** | **阿里云百炼 `qwen3-asr-flash`**（支持 `system` 语境词表） | **很高（A+ 级）**：新一代通义多模态语音大模型，中文极稳 | ~0.6 - 1.2s | 极低（新用户有免费额度，按量极便宜）；国内直连极快 | **国内直连最稳最快**，大幅领先老一代阿里/讯飞 ASR |
| **后端 3（极速两阶段）** | **Groq `whisper-large-v3-turbo` (~200ms) + 极速 LLM 纠错 (~300ms)** | **高（A 级）**：Whisper 英文/字母底子好，LLM 兜底修正中英混杂与口癖 | **~0.5 - 0.8s（最快）** | Groq 免费额度大方；需海外网络 | **追求极致速度**且免费额度高 |
| **后端 4（纯本地离线兜底）** | **`sherpa-onnx` + `SenseVoiceSmall` (int8)** | **中上（B+ 级）**：纯离线中文很快很准，云端超时/断网时自动兜底 | **~0.15 - 0.3s** | 完全免费、纯离线 | **断网兜底 / 零隐私外泄**场景 |

### 2.3 解决“轻声说话不灵敏”的音频前端设计
1. **原生 PipeWire 采集**：使用 `pw-record --format s16 --rate 16000 --channels 1 -`（支持在配置中指定非蓝牙麦克风节点，避免蓝牙耳机切换 HSP/HFP 导致开头吞字）。
2. **抗按键杂音与轻声动态增益（AGC，自动增益控制）**：
   - 不使用激进的纯能量首尾裁剪（防止在 Push-to-Talk 场景下误切轻声辅音 `/s/`、`/f/`、`/t/`）；
   - 自动丢弃松键前最后 `40ms`（切除机械键盘松键“咔哒”声）；
   - 录音总时长 `< 0.25s` 自动丢弃（防误触），最长录音保护 `60s`（防卡键）；
   - 对音频应用 `80 Hz` 一阶高通滤波（滤除桌面共振与风扇低频噪声），计算底噪（10 分位帧能量）与有效语段 **RMS**（均方根音量）；仅当信噪比 `> 6 dB` 时应用动态增益，目标音量归一化至 `-18.0 dBFS`（满刻度分贝），最大增益上限 `+24.0 dB`，峰值硬/软限幅于 `-1.0 dBFS`（`0.891`）防止削波。
3. **短促状态反馈音**：通过 `pw-play` 播放极轻的 `40ms` 提示音（录音开始前播放完毕再启动采集，杜绝提示音串入麦克风），可在配置中关闭。

### 2.4 KDE Wayland 全窗口文本注入与 PTT 避坑方案
1. **PTT 触发键避坑（放弃 `KEY_RIGHTALT` 作为默认值）**：
   - 未独占抓取（`grab`）的 `KEY_RIGHTALT` 会把 `Alt`/`AltGr` 修饰键透传给目标窗口，松键时导致浏览器/VS Code/Konsole 焦点跳到菜单栏，使紧随其后的粘贴失效。
   - **默认改用非修饰键 `KEY_F9`（键码 `67`）**（可在配置中改为 `KEY_PAUSE` / `BTN_SIDE` 鼠标侧键等）；且在触发粘贴前，轮询 `evdev` 活跃按键确保所有修饰键已释放（超时 `150ms`）。
   - `evdev` 设备枚举时显式过滤虚拟设备（名称含 `ydotool` / `uinput` 或总线为 `BUS_VIRTUAL`），杜绝自触发死循环；支持 `ENODEV` 设备热插拔自动重连。
2. **全窗口统一粘贴（零 KWin 动态脚本开销，兼容 IDE 内置终端）**：
   - 放弃每句话动态加载 KWin JS + 解析 `journalctl` 的脆弱做法（且 IDE 内置终端的窗口类名仍是 `code` / `dev.zed.Zed`）。
   - 默认采用 **`paste_mode: shift_insert`**：同时写入 `CLIPBOARD` 与 `PRIMARY`（`wl-copy` + `wl-copy --primary`，均带 `timeout=0.5s`），随后通过 `ydotool key` 发送原始 Linux 键码 **`Shift+Insert`（`42:1 110:1 110:0 42:0`）**——实测原生兼容 Konsole、Alacritty、Kitty、WezTerm、Chrome、Firefox、VS Code（含其内置终端）及 Zed。
   - 同时保留 `paste_mode: ctrl_v`（`29:1 47:1 47:0 29:0`）和 `ctrl_shift_v`（`29:1 42:1 47:1 47:0 42:0 29:0`）配置项。
3. **剪贴板竞争与 Klipper 兼容**：
   - 默认 `injector.restore_clipboard: false`（KDE 自带 Klipper `Meta+V` 剪贴板历史，避免 `150ms` 恢复过快导致 Electron/XWayland 粘贴出旧剪贴板内容）；若用户开启恢复，使用 `restore_delay_ms: 400`，并先用 `wl-paste --list-types`（`timeout=0.5s`）仅备份 `text/plain;charset=utf-8` 或 `text/plain`（非文本/空剪贴板跳过恢复）。
4. **安全锁屏保护**：
   - 录音前与粘贴前均查询 DBus `org.freedesktop.ScreenSaver.GetActive`，锁屏状态下立即中止，防止锁屏误录或误粘贴。

### 2.5 跨窗口获取屏幕文字的方案与系统无障碍对比

#### 为什么不直接用系统自带无障碍（Orca + Speech Dispatcher + AT-SPI）？
1. **STT 完全不支持**：KDE/Linux 系统无障碍仅负责屏幕朗读与键鼠辅助，无语音识别能力。
2. **Orca 属于“全盘接管型”工具**：开启后会持续播报每一次切窗、按键、菜单与终端日志刷屏，不适合正常视觉开发者按需朗读。
3. **四大应用 AT-SPI 兼容割裂**：Zed（基于自研 GPU 界面框架 **GPUI**）对 Linux AT-SPI 文本暴露极弱；VS Code 与浏览器开启完整无障碍树后会拖慢大文件/大网页；终端拿到的则是整块滚动缓冲区，难以定位阅读起点。
4. **默认音质差**：`speech-dispatcher` 默认使用 `espeak-ng` 机械电子音，中英混读生硬。

#### 本方案采用的安全分级取词 + 区域 OCR 策略
| 层级 | 触发方式 | 适用窗口与场景 | 安全与避坑设计 |
| :--- | :--- | :--- | :--- |
| **L1：Wayland Primary Selection（主力）** | 鼠标拖选文字后按 `Meta+R` | 终端、浏览器、大多数 VS Code 面板（拖选即读） | 先检 `wl-paste --primary --list-types`（仅文本 MIME，`timeout=0.5s`），**绝不在终端模拟 `Ctrl+C`**（防止发送 SIGINT 杀掉进程） |
| **L2：普通剪贴板智能回退** | 在 Zed 等未同步 Primary 的面板中 `Ctrl+C` 后按 `Meta+R` | Zed、XWayland 面板、已复制文本 | 同时记录 `last_primary_hash` 与 `last_clipboard_hash`：若 `clipboard` 有新变化而 `primary` 未变化则读 `clipboard`，否则优先读非空 `primary`（支持同一段选区重复按 `Meta+R` 重读） |
| **L3：框选屏幕区域 OCR 朗读（补充）** | 按 `Meta+Shift+O` 框选任意屏幕区域 | 不可拖选的弹窗、图片/PDF、终端滚屏日志、Zed 任意区域 | 在客户端 `voice-tts-ctl ocr` 中直接调用 `spectacle -r -b -n -o "$XDG_RUNTIME_DIR/voice-ocr-$$.png"`（`0600` 权限，`try/finally` 删除；按 `Esc` 取消静默退出）-> `tesseract <img.png> stdout -l chi_sim+eng --psm 6` -> 通过 Unix 域套接字（**UDS**）发给守护进程朗读 |

### 2.6 TTS 跨窗口连续朗读架构

```mermaid
flowchart LR
    A1[任意窗口选中/复制文本] -->|Meta+R| C1[voice-tts-ctl speak]
    A2[框选屏幕任意区域] -->|Meta+Shift+O| C2[voice-tts-ctl ocr\nspectacle + tesseract]
    C1 -->|UDS JSON| D[voice-tts-daemon\nasyncio + session_id]
    C2 -->|UDS JSON speak_text| D
    D --> G0[敏感凭据守卫\n检测到密钥自动切本地 TTS]
    G0 --> E[开发者文本清洗与安全分句\n不拆 v1.2.3 / audio.py / foo.bar]
    E --> F{TTS 合成队列\n统一 24kHz mono int16 PCM\n后台预合成 2 句}
    F -->|主引擎 2.5s 超时 + 60s 熔断| H[edge-tts >= 7.3.0\nminiaudio 解码至 24kHz int16]
    F -->|断网/熔断/含密钥自动兜底| I[sherpa-onnx Matcha-zh-en\n16kHz 重采样至 24kHz int16]
    H --> J[播放线程 20ms 切片 -> pw-cat --playback]
    I --> J
    K[控制快捷键\nMeta+Shift+P / Meta+Shift+R / Meta+] / Meta+Alt+= / -] -->|UDS JSON\n递增 session_id 即刻打断| J
```

---

## 3. User Review Required

> [!IMPORTANT]
> 本计划已按 Goldfish Review 解决所有高危冲突，最终默认配置如下（如无异议，回复确认即可开始实施）：
> 1. **Push-to-Talk 按键**：默认 **`KEY_F9`**（避免 `Right Alt` 触发应用菜单栏抢焦点，支持在 `config.yaml` 自定义为 `KEY_PAUSE` 或鼠标侧键 `BTN_SIDE`）。
> 2. **KDE 全局快捷键（已避开 KWin 缩放 `Meta+=/-` 与 KScreen `Meta+P` 冲突）**：
>    - `Meta+R`：朗读选区 / 剪贴板
>    - `Meta+Shift+O`：框选区域 OCR 朗读
>    - `Meta+Shift+P`：暂停 / 继续
>    - `Meta+Shift+R`：停止朗读
>    - `Meta+]`：跳过当前句
>    - `Meta+Alt+=` / `Meta+Alt+-`：语速加快 / 减慢（步进 `±0.15x`）
> 3. **安装路径**：代码与 `uv` 环境位于 `/home/zxg/code/github/voice-suite`，配置位于 `/home/zxg/.config/voice-suite/config.yaml`，密钥与代理位于 `/home/zxg/.config/voice-suite/env`（`0600`），CLI 软链至 `/home/zxg/.local/bin/`，用户服务位于 `/home/zxg/.config/systemd/user/`。

---

## 4. Proposed Changes

所有代码与依赖通过 `uv` 隔离安装在 `/home/zxg/code/github/voice-suite`，不修改系统 Python 3.14 或系统目录。

### 4.1 项目基础、依赖与配置层
#### [NEW] `/home/zxg/code/github/voice-suite/pyproject.toml`
- `requires-python = ">=3.12,<3.13"`
- 精简无冲突依赖（已移除 `sounddevice`、`rapidocr-onnxruntime`、`onnxruntime`）：
  - `evdev`
  - `numpy`
  - `httpx[socks]`（支持 Clash/v2ray `SOCKS5` 与 `HTTP` 代理）
  - `edge-tts>=7.3.0`
  - `miniaudio`
  - `pyyaml`
  - `sherpa-onnx`
- 开发依赖：`pytest`, `pytest-asyncio`
- `[project.scripts]` 导出 5 个入口（安装后通过 `ln -sf /home/zxg/code/github/voice-suite/.venv/bin/voice-* /home/zxg/.local/bin/` 暴露）：
  - `voice-ptt-daemon = "voice_suite.ptt_daemon:main"`
  - `voice-tts-daemon = "voice_suite.tts.daemon:main"`
  - `voice-tts-ctl = "voice_suite.cli:tts_ctl_main"`
  - `voice-benchmark-stt = "voice_suite.benchmark:main"`
  - `voice-prepare-models = "voice_suite.models:main"`

#### [NEW] `/home/zxg/.config/voice-suite/env`（模板文件，权限 `0600`）
```bash
# 按需填写至少一个云端 STT Key；不填则默认仅使用本地 SenseVoiceSmall
GEMINI_API_KEY=
DASHSCOPE_API_KEY=
GROQ_API_KEY=
# 若需代理访问 Gemini / Groq / Edge-TTS（支持 http:// 或 socks5://）
HTTPS_PROXY=
```

#### [NEW] `/home/zxg/.config/voice-suite/config.yaml`
完整规范化配置（含所有开关与默认值）：
```yaml
network:
  proxy: ""                 # 留空则读取环境变量 HTTPS_PROXY / ALL_PROXY
  connect_timeout_s: 3.0
  read_timeout_s: 8.0

stt:
  backend: "gemini"         # gemini | qwen_asr | groq_llm | local_sensevoice
  fallback_to_local: true
  notify_enabled: true
  ptt_key: "KEY_F9"         # KEY_F9 | KEY_PAUSE | BTN_SIDE 等 evdev 键名
  max_duration_s: 60.0
  vocab:
    - Git
    - rebase
    - commit
    - PR
    - API
    - TypeScript
    - Zed
    - VS Code
    - fcitx5
    - Wayland
    - PipeWire
    - kubectl
    - Docker
    - useEffect
  gemini:
    model: "gemini-2.5-flash"
    base_url: "https://generativelanguage.googleapis.com/v1beta"
  qwen_asr:
    model: "qwen3-asr-flash"
    base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1"
  groq_llm:
    asr_model: "whisper-large-v3-turbo"
    llm_model: "llama-3.3-70b-versatile"
    base_url: "https://api.groq.com/openai/v1"

audio:
  input_target: ""          # 留空使用 PipeWire 默认源，可填固定非蓝牙麦克风节点名
  sample_rate: 16000
  min_duration_s: 0.25
  tail_trim_ms: 40          # 切除松键瞬态点击音
  target_rms_dbfs: -18.0
  max_gain_db: 24.0
  peak_limit_dbfs: -1.0
  chime_enabled: true

injector:
  paste_mode: "shift_insert" # shift_insert | ctrl_v | ctrl_shift_v
  restore_clipboard: false
  restore_delay_ms: 400

tts:
  engine: "edge"            # edge | local_matcha
  fallback_to_local: true
  edge_voice: "zh-CN-XiaoxiaoNeural"
  edge_timeout_s: 2.5
  edge_circuit_breaker_s: 60.0
  default_speed: 1.1        # 范围 0.7 - 2.0，持久化于 ~/.local/state/voice-suite/state.json
  speed_step: 0.15
  prefetch_sentences: 2
  code_block_mode: "summarize" # summarize（读作“代码片段”）| read
  secret_guard: true        # 命中 sk-/ghp_/PRIVATE KEY 时自动降级本地 TTS，避免外泄
  ocr_lang: "chi_sim+eng"
```

---

### 4.2 模型管理与 STT（语音输入）模块
#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/models.py`
- 提供 `voice-prepare-models` 命令，预先下载并校验（SHA-256）离线兜底模型至 `~/.cache/voice-suite/models/`，避免断网时首次加载失败：
  - **STT 本地模型**：`sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17`（`model.int8.onnx` + `tokens.txt`）
  - **TTS 本地模型**：`matcha-icefall-zh-en.tar.bz2`（含 `model-steps-3.onnx`、`tokens.txt`、`lexicon.txt`、`espeak-ng-data/`、`dict/`）+ 独立声码器 `vocos-16khz-univ.onnx`

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/audio.py`
- 使用 `pw-record --format s16 --rate 16000 --channels 1 -` 子进程实时采集 PCM（若指定 `audio.input_target` 则传 `--target`）
- 实现 `80 Hz` 高通滤波、松键尾段 `40ms` 裁剪、底噪门限 + 信噪比感知 RMS 归一化与峰值限幅、WAV 内存打包、40ms 轻提示音（`pw-play`）

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/stt/base.py`
- 定义 `STTResult(text: str, latency_ms: float, backend: str)`、`STTError` 异常类及 `STTBackend` 协议

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/stt/gemini.py`
- 使用 `httpx.AsyncClient` 直连 `POST {base_url}/models/{model}:generateContent`
- 请求体包含 `system_instruction`（开发者中英混说/单字母缩写纠错提示 + `vocab` 词表）、`inline_data`（`mime_type: "audio/wav"` Base64）及 `generationConfig: {"temperature": 0.0, "thinkingConfig": {"thinkingBudget": 0}}`（关闭思考 token 确保 `<1.5s` 低延迟），自动剥离多余 Markdown 围栏

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/stt/qwen_asr.py`
- 直连阿里云百炼 DashScope `POST {base_url}/chat/completions`（`model: "qwen3-asr-flash"`），按官方规范将 `role: "system"` 仅用于传入热词上下文文本，`user` 传入 `input_audio` Base64 Data URI

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/stt/groq_llm.py`
- Stage 1：`POST {base_url}/audio/transcriptions`（`whisper-large-v3-turbo` + `prompt` 词表提示）
- Stage 2：`POST {base_url}/chat/completions`（`llama-3.3-70b-versatile`）结合 `vocab` 修正同音错字、英文开发术语与标点

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/stt/local_sensevoice.py`
- 封装 `sherpa_onnx.OfflineRecognizer.from_sense_voice(model=..., tokens=..., language="auto", use_itn=True)`，惰性加载并常驻内存

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/injector.py`
- 封装 `wl-copy` / `wl-paste`（全部强制 `timeout=0.5s`，优雅处理非零退出）
- 写入 `wl-copy` 与 `wl-copy --primary` 后，调用 `ydotool key` 发送原始键码（默认 `Shift+Insert`: `42:1 110:1 110:0 42:0`）
- 启动时健康检查 `$YDOTOOL_SOCKET` 可写性；若注入失败则保留文本在剪贴板并弹 `notify-send` 提示用户手动粘贴，不丢字

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/ptt_daemon.py`
- 严格状态机：`IDLE -> RECORDING -> PROCESSING -> IDLE`（处理期间忽略误重按）
- `evdev` 监听：过滤非键盘及虚拟 `ydotool`/`uinput` 设备，支持 `ENODEV` 自动重扫、60s 录音超时保护
- 锁屏检查：调用 DBus `org.freedesktop.ScreenSaver.GetActive`，锁屏时拒绝录音和粘贴
- 云端 STT 异常/超时自动降级 `LocalSenseVoiceBackend`

---

### 4.3 TTS（跨窗口连续朗读）与 OCR 模块
#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/tts/capture.py`
- `capture_selection(state)`：通过 `wl-paste --primary --list-types` 与 `wl-paste --list-types`（`timeout=0.5s`）过滤非文本 MIME，结合 `(last_primary_hash, last_clipboard_hash)` 实现精准选区/剪贴板优先级，**绝不模拟 `Ctrl+C`**
- `capture_ocr_region(lang)`：在 `$XDG_RUNTIME_DIR` 创建 `0600` 临时文件调用 `spectacle -r -b -n -o <tmp.png>`（用户按 `Esc` 取消返回空字符串），执行 `tesseract <tmp.png> stdout -l chi_sim+eng --psm 6`，`try/finally` 清理临时文件

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/tts/cleaner.py`
- 开发者文本清洗与安全分句：
  - 代码围栏按 `code_block_mode` 处理（默认替换为“代码片段”）；去除 Markdown 标记（`#`、`**`、行内反引号）；`https?://\S+` 替换为“链接”
  - 敏感凭据守卫检测（`sk-`、`ghp_`、`BEGIN PRIVATE KEY` 等）
  - 安全分句正则：`(?<=[。！？!?]|(?<!\d)\.(?=\s|$))`（绝不拆碎 `v1.2.3`、`audio.py`、`foo.bar()`），单句上限 ~120 字

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/tts/engines.py`
- 统一接口：`synthesize(text: str, speed: float) -> bytes`（固定返回 **24000 Hz, mono, int16 PCM**）
- `EdgeTTSEngine`：收集单句 MP3 后用 `miniaudio.decode(..., output_format=SampleFormat.SIGNED16, nchannels=1, sample_rate=24000)` 转码；带 `2.5s` 单句超时 + `60s` 熔断器
- `LocalSherpaTTSEngine`：加载 `OfflineTtsMatchaModelConfig`（含 `espeak-ng-data`、`dict_dir`、`vocos-16khz-univ.onnx`），将 16kHz float32 通过 `np.interp` 重采样至 24kHz `int16`

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/tts/daemon.py`
- 监听 `$XDG_RUNTIME_DIR/voice-tts.sock`（`umask 0o077`，权限 `0600`）
- JSON-Lines UDS 协议：
  - 请求：`{"cmd": "speak"|"speak_text"|"toggle"|"stop"|"next"|"faster"|"slower", "text": "..."}`
  - 响应：`{"ok": true|false, "status": "...", "error": null|"..."}`
- 单调递增 `session_id` 并发控制：
  - 生产者协程预合成后续 2 句写入 `queue.Queue(maxsize=2)`，携带 `session_id`；
  - 播放线程以 `20ms`（`960` 字节）切片写入 `pw-cat --playback --format s16 --rate 24000 --channels 1 -`；
  - 收到 `stop`/`next`/`speak`/`faster`/`slower` 时立即递增 `session_id`、丢弃过期缓冲、中止当前切片（`<50ms` 响应），`faster`/`slower` 持久化至 `~/.local/state/voice-suite/state.json` 并从当前句/下一句按新语速续播

#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/cli.py`
- `tts_ctl_main()`：解析 `speak | ocr | toggle | stop | next | faster | slower`；其中 `ocr` 子命令在客户端进程内直接运行 `capture_ocr_region()` 再发送 `speak_text` 给守护进程（确保 `spectacle` 继承完整 GUI 会话环境）

---

### 4.4 实测对比、KDE 快捷键与 Systemd 集成
#### [NEW] `/home/zxg/code/github/voice-suite/src/voice_suite/benchmark.py`
- 交互式实测工具（`voice-benchmark-stt`）：录一段中英混说语音，并行调用所有已配置 Key 的云端后端 + 本地 SenseVoice，输出耗时与识别结果对比表。

#### [NEW] `/home/zxg/code/github/voice-suite/scripts/install_kde_shortcuts.sh`
- 在 `~/.local/share/applications/` 生成 7 个 `voice-tts-*.desktop` 文件（`NoDisplay=true`、`StartupNotify=false`、`X-KDE-GlobalAccel-CommandShortcut=true`、`Exec=/home/zxg/.local/bin/voice-tts-ctl <subcmd>`）
- 使用 `kwriteconfig6 --file kglobalshortcutsrc` 注册不冲突的默认快捷键，并调用 `qdbus6 org.kde.KWin /KWin reconfigure`

#### [NEW] `~/.config/systemd/user/voice-ptt.service` & `voice-tts.service`
两个用户服务均严格声明图形会话依赖与环境变量：
```ini
[Unit]
PartOf=graphical-session.target
After=graphical-session.target pipewire.service pipewire-pulse.service
ConditionEnvironment=WAYLAND_DISPLAY

[Service]
Type=simple
EnvironmentFile=-%h/.config/voice-suite/env
Environment=YDOTOOL_SOCKET=%t/.ydotool_socket
ExecStart=/home/zxg/.local/bin/voice-ptt-daemon   # 或 voice-tts-daemon
Restart=on-failure
RestartSec=2

[Install]
WantedBy=graphical-session.target
```

---

## 5. Verification Plan

### 5.1 自动化测试
```bash
cd /home/zxg/code/github/voice-suite
uv run pytest tests/
```
所有测试均 mock 外部子进程/网络/DBus 边界，覆盖：
- `tests/test_audio.py`：80Hz 高通滤波、40ms 尾段裁剪、低音量 SNR 感知 AGC 增益与限幅、`<0.25s` 误触丢弃。
- `tests/test_stt_fallback.py`：Gemini（验证 `thinkingBudget: 0` 与围栏剥离）/ Qwen3-ASR / Groq 响应解析，及云端超时自动降级本地 SenseVoice。
- `tests/test_injector.py`：mock `wl-copy`/`wl-paste`/`ydotool`，验证 `timeout=0.5s`、非文本 MIME 跳过、原始键码输出与失败保底提示。
- `tests/test_ptt_daemon.py`：虚拟 `ydotool` 设备过滤、锁屏中止、`IDLE -> RECORDING -> PROCESSING` 状态机防重入。
- `tests/test_capture.py`：Primary vs Clipboard 哈希优先级（含同选区重复朗读与 Zed 复制覆盖）、`spectacle` 按 `Esc` 取消无报错与临时文件清理。
- `tests/test_cleaner.py`：技术文本不拆碎 `v1.2.3`/`audio.py`/`foo.bar()`、Markdown/URL 清洗与敏感凭据守卫触发。
- `tests/test_tts_daemon.py`：UDS JSON 协议、`session_id` 即刻打断、语速变更清队列重载、`edge-tts` 2.5s 超时 + 60s 熔断降级至 24kHz 重采样本地 Matcha。

### 5.2 实测对比验证（STT 准确率）
1. 运行 `voice-prepare-models` 预下载离线模型，配置至少 1~2 个云端 API Key 到 `~/.config/voice-suite/env`。
2. 运行 `voice-benchmark-stt`，用正常音量与**轻声说话**各录 2~3 段含英文开发词与单字母缩写的句子（如“帮我把这个 PR 里的 TypeScript 类型改一下，顺便 git rebase 到 main 分支”），横向对比准确率与延迟。

### 5.3 跨窗口手动验证
1. **STT 上屏**：分别在浏览器、终端、Zed、VS Code（含内置终端）中按住 `F9` 说话并松开，验证中英开发词准确上屏、无菜单栏焦点丢失。
2. **TTS 连续朗读**：在四大应用中测试 `Meta+R`（选区/剪贴板）与 `Meta+Shift+O`（框选 OCR），验证 `Meta+Shift+P` 暂停/继续、`Meta+]` 跳句、`Meta+Alt+=/-` 调速、`Meta+Shift+R` 停止及断网自动降级本地 TTS。

---

## 6. Goldfish Review 审查与 egm-resolve 修订摘要

| 编号 | 来源与级别 | 核心问题 | 已落地的修订方案 |
| :--- | :--- | :--- | :--- |
| R1 | Design / Readiness / Zoom-Out (**CRITICAL**) | `KEY_RIGHTALT` 透传导致应用菜单抢焦点、粘贴失效；缺少虚拟设备过滤与锁屏保护 | 默认 PTT 改为非修饰键 `KEY_F9`；粘贴前等待修饰键释放；过滤 `ydotool`/`uinput` 虚拟设备；接入 `ScreenSaver.GetActive` 锁屏保护 |
| R2 | Design / Readiness / Zoom-Out (**CRITICAL**) | KWin 6 无同步取活跃窗口 DBus、动态 JS 脆弱且对 IDE 内置终端失效；`150ms` 剪贴板恢复竞争、`wl-paste` 无超时 | 默认改为 `wl-copy` + `wl-copy --primary` + `Shift+Insert` 原始键码（`42:1 110:1 110:0 42:0`）；全量 `wl-paste/wl-copy` 加 `0.5s` 超时；默认关闭自动恢复（开启时 `400ms` + 文本 MIME 校验） |
| R3 | Zoom-Out / Design (**CRITICAL**) | `sherpa-onnx` 与 `rapidocr-onnxruntime` + `onnxruntime` 同环境存在 `libonnxruntime.so` ABI 冲突且依赖臃肿 | 移除 `rapidocr-onnxruntime` 与 `onnxruntime`，复用系统已装且含 `chi_sim+eng` 的 `tesseract` + `spectacle` |
| R4 | Readiness / Zoom-Out / Comp (**CRITICAL**) | `Meta+P`（KScreen）与 `Meta+=/-`（KWin 缩放）冲突；缺少 Plasma 6 快捷键注册脚本 | 改用无冲突默认键 `Meta+Shift+P`、`Meta+Alt+=`、`Meta+Alt+-`，新增 `scripts/install_kde_shortcuts.sh` 通过 `.desktop` + `kwriteconfig6` 注册 |
| R5 | Design / Zoom-Out / Readiness (**HIGH**) | `sounddevice` (PortAudio) 热插拔易报错；`edge-tts` (24kHz) 与 `matcha` (16kHz) 采样率不匹配；预缓冲导致调速/打断失步 | 移除 `sounddevice`，全链路改用 PipeWire 原生 `pw-record`/`pw-cat`；统一 24kHz `int16` PCM + `session_id` 20ms 切片抢占 + 60s 熔断器 |
| R6 | Readiness / Design / Comp (**HIGH**) | 云端 REST 参数/代理 `httpx[socks]`/Gemini `thinkingBudget: 0`/离线模型完整资产（`espeak-ng-data` + `vocos`）与 `systemd` 环境变量缺失 | 补齐 `~/.config/voice-suite/env`、`httpx[socks]`、完整 REST 载荷、`voice-prepare-models` 预下载校验及完整 `systemd --user` 单元定义 |
| R7 | Design / Readiness / Comp (**MEDIUM/LOW**) | Primary vs Clipboard 回退逻辑缺陷、OCR 归属不一致、`benchmark_stt` 打包路径不匹配、分句拆碎版本号、单元测试缺口 | 修复双哈希选区优先级、统一 `voice-tts-ctl ocr` 客户端执行、移入 `src/voice_suite/benchmark.py`、修正安全分句正则并补齐 7 组单元测试 |
