# Lab4 - TRAE IDE 开发语音大模型交互项目实验

> AIOT 智能体系系统设计 · Lab4 基础实验 + 延伸实验（多角色人格 + 情感化 TTS）

## 项目简介

基于 Flask + WebSocket + llama.cpp 本地大模型，实现语音与文本双输入的实时 AI 问答系统。延伸实验部分为 4 个独立角色（小甜 / 老陈 / 豆豆 / 阿暖）分别构建人格档案、音色、韵律基准，并基于回复内容做情绪识别，动态叠加韵律参数，让 AI 说话根据对话内容自动调整语气。

**架构**：Chrome Web Speech API（前端 ASR）→ Flask-SocketIO → llama-server（本地 Qwen3.5-2B）→ edge-tts / macOS say（TTS）→ WebSocket 回推 → 浏览器播放

## 功能一览

### 基础实验（Lab4 必做）
- 文本 / 语音双输入
- WebSocket 实时通信，处理中间推送进度
- llama.cpp GGUF 本地推理（2B Q4_K_M）
- edge-tts 在线 TTS，macOS say 命令离线兜底
- Chrome Web Speech API 前端 ASR
- 模型切换下拉框、语速音量滑块、localStorage 聊天记录
- 音频测试按钮、录音时长实时显示

### 延伸实验（多角色人格 + 情感化 TTS）
- **roles.py 配置中心**：4 个角色完整档案（system_prompt + edge_voice + rate/pitch 韵律基准 + theme 主题色）
- **情绪识别**：关键词匹配 5 种情绪（happy / sad / angry / surprised / neutral）
- **韵律叠加**：角色基准 + 情绪增量 → 最终传给 edge-tts 的 rate / pitch
- **角色上下文隔离**：每个角色独立维护对话历史，互相不可见
- **试听按钮**：🔊 即时播放角色固定开场白（不调 LLM）
- **主题色联动**：切换角色时页面主题色跟着变
- **情绪标签**：AI 回复顶部显示 `角色名 · 情绪`

## 目录结构

```
voice-talk-llm/
├── app.py                   # Flask + SocketIO 主程序
├── roles.py                 # 延伸实验：角色配置中心 + 情绪识别 + 韵律叠加
├── .env                     # 环境变量（需自行配置）
├── requirements.txt
├── start.sh                 # 一键启动脚本
├── static/
│   ├── css/style.css
│   └── js/app.js
├── templates/
│   └── index.html
└── models/                  # Vosk 模型（可选，ASR 回退用）
```

## 快速启动

### 前置依赖

| 依赖 | 版本 | 说明 |
|------|------|------|
| Python | 3.10+ | |
| Homebrew | 最新 | 用于安装 ffmpeg |
| ffmpeg | 7.x | `brew install ffmpeg` |
| llama.cpp | b3834+ | 编译出 llama-server |
| GGUF 模型 | Qwen3.5-2B-Q4_K_M.gguf 等 | 放到任意路径，.env 里配置 |

### 第 1 步：配置 .env

```bash
cp .env.example .env
# 编辑 .env，填实际的模型路径等
```

`.env` 关键项：

```
LLAMA_API_BASE=http://127.0.0.1:8080/v1
LLAMA_MODEL=qwen3.5-2b
FLASK_HOST=0.0.0.0
FLASK_PORT=5003
TTS_ENGINE=edge       # edge 或 sapi；macOS 上 edge 被代理拦截时自动降级为 say
```

### 第 2 步：启动 llama-server

```bash
llama-server -m "<你的模型路径>/Qwen3.5-2B-Q4_K_M.gguf" \
  --host 127.0.0.1 --port 8080 \
  --ctx-size 4096 -ngl 99 -n 2048 --reasoning off
```

> ⚠️ **Qwen3.5 系列必须加 `--reasoning off`**，否则思维链会占用所有 token 导致无正式回答返回。

### 第 3 步：启动 Flask

```bash
pip install -r requirements.txt
FLASK_PORT=5003 python3 app.py
```

### 第 4 步：打开浏览器

```
http://127.0.0.1:5003/
```

首次使用请先**点击页面任意位置**解锁浏览器音频播放，再点麦克风或文字输入框开始交互。

### 一键启动

```bash
./start.sh
```

脚本会自动清理旧进程、等待 llama-server 就绪、启动 Flask 并打开浏览器。

## 延伸实验核心设计

### 角色扩展流程（新增一个角色只需 4 步）

在 `roles.py` 的 `ROLES` 字典里加一条：

```python
"new_role": {
    "name": "新角色名",
    "edge_voice": "zh-CN-XxxNeural",   # edge-tts 音色
    "system_prompt": "...",             # 人格描述
    "rate": 0,                          # 基准语速（+/- %）
    "pitch": 0,                         # 基准音高（+/- Hz）
    "volume": 100,                      # 音量
    "theme": "#ffffff",                 # 主题色
},
```

### 韵律叠加公式

```
最终 rate  = 角色.rate  + 情绪增量.rate
最终 pitch = 角色.pitch + 情绪增量.pitch
```

例：老陈（role.rate=-5%）回复低落用户（sad 情绪 rate=-8%）→ 最终 rate=-13%，听起来比平时更慢更低沉。

## 评测数据

### 语音链路时延（M2 Max）

| 阶段 | 实测 | 备注 |
|------|------|------|
| 前端 ASR（Chrome） | ~85ms | 浏览器原生识别 |
| LLM 推理 | 620-810ms | llama-server -ngl 99 全量 GPU offload |
| TTS 合成（edge-tts） | 2800-3300ms | 网络延迟主导 |
| **端到端** | **3600-4300ms** | LLM + TTS 为硬瓶颈 |

### 端到端事件流

```
Chrome ASR → WebSocket text_message → Flask reply()
  ├─ llama-server.chat()          → ai_text, llm_ms
  ├─ detect_emotion(ai_text)       → emotion_key
  ├─ build_voice_params(role, emo) → voice, rate, pitch
  └─ edge_tts.Communicate(...)      → audio_base64, tts_ms
  └─ emit('ai_response', {text, audio, emotion, timing})
```

## 实验报告

完整实验报告（含所有章节、表格、数据流图、SOP 检查表）：
📝 [Lab4+延伸实验报告（飞书文档）](https://my.feishu.cn/docx/UK13dNKy2oVVTHxrYwOcJsevnqe)

## 演示录像

3-5 分钟录屏，覆盖角色切换、音色试听、情绪调制、上下文隔离。待录制完成后同步提交至本仓库根目录 `demo.mp4`。

## 技术栈

| 组件 | 技术 |
|------|------|
| 前端 | Chrome Web Speech API + Web Audio API |
| 后端 | Python 3.9 + Flask 3.0 + Flask-SocketIO 5.3 |
| 推理 | llama.cpp / llama-server（Qwen3.5-2B-Q4_K_M.gguf） |
| TTS | edge-tts 7.4.2（在线） + macOS say（离线兜底） |
| 音频处理 | pydub + ffmpeg |
| 设计 | 纯 SVG 简笔画头像 + CSS 主题色联动 |

## 常见问题

| 问题 | 解决 |
|------|------|
| Chrome 自动播放拦截，没声音没报错 | 先点页面任意位置解锁音频；工具栏保留「🔊 测试」按钮让用户手动解锁 |
| edge-tts 报 403 | 本地 Mac 终端运行（不走沙箱）；rate/pitch/volume 必须带 +/- 前缀 |
| Vosk 中文识别不准 | 换前端 Chrome Web Speech API，精度显著优于 Vosk small |
| 旧 Flask 进程没杀干净占端口 | `lsof -i :PORT -t \| xargs kill -9` |
| llama-server 512 token 被思维链占满 | 启动加 `--reasoning off` |

## License

Lab 课程作业，勿直接提交。
