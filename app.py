# -*- coding: utf-8 -*-
"""Lab4 语音大模型交互系统：Flask + WebSocket + llama.cpp(llama-server) + edge-tts
说明：Flask-SocketIO 使用 threading 异步模式（配合 simple-websocket 提供 WebSocket 通道）。
不采用 eventlet：其在 Windows/Python3.9 下存在 greendns 解析失败与出站请求挂起等兼容问题。
"""
import os
import wave
import json
import base64
import time
from dotenv import load_dotenv
from flask import Flask, render_template, jsonify, request
from flask_socketio import SocketIO, emit
import edge_tts
import asyncio
import speech_recognition as sr
from pydub import AudioSegment
from vosk import Model as VoskModel, KaldiRecognizer
import requests
# ── 延伸实验：角色配置中心 ──
from roles import (ROLES, DEFAULT_ROLE, get_role, normalize_role,
                   build_voice_params, public_roles, detect_emotion)
try:
    import webrtcvad
    HAS_WEBRTCVAD = True
except ImportError:
    HAS_WEBRTCVAD = False

# 加载环境变量
load_dotenv()

# 初始化 Flask 应用
app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY')

# 初始化 SocketIO（threading 异步模式，simple-websocket 提供 WebSocket 通道）
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

# 初始化核心服务客户端
class LlamaServerClient:
    """llama.cpp llama-server 客户端（OpenAI 兼容接口）
    延伸实验：按角色隔离上下文 + system_prompt 从 roles.py 读取
    """

    MAX_HISTORY = 8  # 每个角色保留最近 8 条对话

    def __init__(self):
        self.api_base = os.getenv('LLAMA_API_BASE')
        self.model = os.getenv('LLAMA_MODEL')
        # 每个角色独立维护对话历史（延伸实验：避免角色切换上下文混淆）
        self.role_histories = {}  # {role_id: [消息, ...]}

    def chat(self, user_input, role=None):
        """与大模型对话，按角色维护上下文 + system prompt"""
        role_id = normalize_role(role)
        role_cfg = get_role(role_id)
        history = self.role_histories.setdefault(role_id, [])

        # system prompt 每轮临时置于最前，不进入历史，保证人格不被截断
        messages = [{"role": "system", "content": role_cfg["system_prompt"]}]
        messages.extend(history[-self.MAX_HISTORY:])
        messages.append({"role": "user", "content": user_input})
        history.append({"role": "user", "content": user_input})

        try:
            t0 = time.time()
            response = requests.post(
                f"{self.api_base}/chat/completions",
                json={"model": self.model, "messages": messages, "stream": False},
                timeout=120
            )
            response.raise_for_status()
            ai_text = response.json()["choices"][0]["message"]["content"].strip()
            dt_ms = (time.time() - t0) * 1000
            history.append({"role": "assistant", "content": ai_text})
            self.role_histories[role_id] = history[-self.MAX_HISTORY:]
            print(f"   [LLM] {role_cfg['name']} 回复 {len(ai_text)}字 | 耗时={dt_ms:.0f}ms")
            return ai_text, dt_ms
        except Exception as e:
            print(f"大模型对话错误: {str(e)}")
            return f"大模型交互失败：{str(e)}", 0

    def set_model(self, model_name):
        """切换模型（切换后清空所有角色的历史）"""
        if model_name and model_name != self.model:
            self.model = model_name
            self.role_histories.clear()


class TextToSpeechService:
    """TTS 引擎抽象 + 角色-语音映射（加分项）
    四种角色：清甜女声、沉稳男声、亲切童声、温柔女声
    每个角色同时映射 edge-tts 语音包（在线）和 macOS say 声音（离线兜底）
    """

    # 角色-语音映射表（加分项）
    # 注意：edge-tts 7.x 后微软更新了可用语音包，只有下面这些 zh-CN 有效
    ROLE_VOICE_MAP = {
        # role_id:    (角色显示名,   edge-tts 语音包,                         macOS say 声音名（预留）)
        'sweet_girl':  ('清甜女声', 'zh-CN-XiaoyiNeural',                    'Tingting'),
        'steady_man':  ('沉稳男声', 'zh-CN-YunjianNeural',                   'Reed (中文（中国大陆）)'),
        'cute_child':  ('亲切童声', 'zh-CN-YunxiaNeural',                    'Flo (中文（中国大陆）)'),
        'warm_girl':   ('温柔女声', 'zh-CN-XiaoxiaoNeural',                 'Shelley (中文（中国大陆）)'),
    }
    DEFAULT_ROLE = 'sweet_girl'

    def __init__(self):
        self.name = os.getenv('TTS_ENGINE', 'sapi').strip().lower()
        if self.name not in ('sapi', 'edge'):
            self.name = 'sapi'
        self._sapi_voice = None

    @staticmethod
    def _clean_tts_text(text):
        """清洗文本供 TTS 朗读：只去掉 emoji、括号内动作描述、markdown
        ⚠️ emoji 正则要小心范围，不能跨到 CJK 中文区（U+4E00~U+9FFF）
        """
        import re
        if not text:
            return '好的'

        # 1. 去掉所有 emoji（精确范围，避免覆盖中文）
        #    分多个互不跨越的 emoji 区段，不能用 U+24C2-U+1F251 那种超大范围！
        emoji_pattern = re.compile(
            "["
            u"\U0001F600-\U0001F64F"  # Emoticons
            u"\U0001F300-\U0001F5FF"  # Misc Symbols & Pictographs
            u"\U0001F680-\U0001F6FF"  # Transport & Map
            u"\U0001F1E6-\U0001F1FF"  # Flags (exact subset, not U+1F1E0-U+1F1FF)
            u"\U00002700-\U000027BF"  # Dingbats
            u"\U0001F900-\U0001F9FF"  # Supplemental Symbols
            u"\U0001FA70-\U0001FAFF"  # Symbols & Pictographs Extended-A
            u"\U0000FE00-\U0000FE0F"  # Variation Selectors
            u"\u200d"                  # Zero Width Joiner
            u"\u20e3"                  # Combining Enclosing Keycap
            u"\ufe0f"                  # Variation Selector 16
            "]+", flags=re.UNICODE)
        text = emoji_pattern.sub('', text)

        # 2. 去掉括号里的动作/表情描述（LLM 常出 "(微笑)" "（挥手）" 这种）
        text = re.sub(r'[（(][^)）]*[)）]', '', text)

        # 3. 去掉 markdown 标记（*加粗* **加粗**）
        text = re.sub(r'\*{1,3}', '', text)

        # 4. 去掉行首行尾空白 + 多余空格
        text = re.sub(r'\s+', ' ', text).strip()

        # 5. 去掉重复标点（！！！→！）
        text = re.sub(r'([，。！？、,!?])\1+', r'\1', text)

        return text or '好的'

    def generate_audio(self, text, voice, rate=0, pitch=0, volume=100):
        """生成语音，返回 (base64, mime, dt_ms)。延伸实验：rate/pitch/volume 都从 roles 算好传进来"""
        text = self._clean_tts_text(text)
        print(f"[TTS] voice={voice} rate={rate:+d}% pitch={pitch:+d}Hz volume={volume}%")
        if self.name == 'sapi':
            audio, mime = self._gen_sapi(text, voice, rate)
            return audio, mime, 0
        return self._gen_edge(text, voice, rate=rate, pitch=pitch, volume=volume)

    def _gen_sapi(self, text):
        try:
            import comtypes.client
            if self._sapi_voice is None:
                comtypes.CoInitialize()
                self._sapi_voice = comtypes.client.CreateObject("SAPI.SpVoice")
            import uuid
            path = os.path.abspath(f"static/audio/_tts_{uuid.uuid4().hex[:8]}.wav")
            stream = comtypes.client.CreateObject("SAPI.SpFileStream")
            stream.Format.Type = 22  # SAFT22kHz16BitMono
            stream.Open(path, 3)  # SSFMCreateForWrite
            self._sapi_voice.AudioOutputStream = stream
            self._sapi_voice.Speak(text)  # 同步调用：返回即合成完毕
            stream.Close()
            self._sapi_voice.AudioOutputStream = None
            with open(path, 'rb') as f:
                audio = base64.b64encode(f.read()).decode('utf-8')
            os.remove(path)
            return audio, 'audio/wav'
        except Exception as e:
            print(f"SAPI TTS 错误: {str(e)}")
            return None, None

    def _gen_edge(self, text, voice, rate=0, pitch=0, volume=100):
        async def _gen():
            # 配置 TTS 参数（延伸实验：rate/pitch/volume 带正负号）
            communicate = edge_tts.Communicate(
                text, voice,
                rate=f"{rate:+d}%",
                pitch=f"{pitch:+d}Hz",
                volume=f"{volume:+d}%"
            )
            audio_bytes = b""
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_bytes += chunk["data"]
            return audio_bytes

        try:
            t0 = time.time()
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            audio_bytes = loop.run_until_complete(_gen())
            loop.close()
            dt_ms = (time.time() - t0) * 1000
            audio_base64 = base64.b64encode(audio_bytes).decode('utf-8')
            print(f"   [TTS] edge-tts 音频大小={len(audio_bytes)}B | 耗时={dt_ms:.0f}ms")
            return audio_base64, 'audio/mp3', dt_ms
        except Exception as e:
            import traceback; traceback.print_exc()
            print(f"TTS 生成错误: {str(e)}")
            return None, None, 0


# 实例化服务
llm_client = LlamaServerClient()
tts_service = TextToSpeechService()

# 初始化 Vosk 离线语音识别模型（models/ 目录存在则优先本地离线识别，课堂无外网也可用）
VOSK_MODEL_DIR = os.path.join('models', 'vosk-model-small-cn-0.22')
vosk_model = None
try:
    if os.path.isdir(VOSK_MODEL_DIR):
        vosk_model = VoskModel(VOSK_MODEL_DIR)
        print(f"Vosk 离线识别模型已加载: {VOSK_MODEL_DIR}")
except Exception as e:
    print(f"Vosk 模型加载失败, 将回退 Google 在线识别: {e}")


def recognize_speech(wav_path):
    """语音识别：优先 Vosk 本地离线识别，回退 Google Web Speech API（需联网）"""
    if vosk_model is not None:
        try:
            wf = wave.open(wav_path, 'rb')
            rec = KaldiRecognizer(vosk_model, 16000)
            rec.AcceptWaveform(wf.readframes(wf.getnframes()))
            wf.close()
            text = (json.loads(rec.FinalResult()).get('text') or '').replace(' ', '')
            if text:
                return text
        except Exception as e:
            print(f"Vosk 识别异常, 回退 Google: {e}")
    # 回退 Google Web Speech API（需联网）
    r = sr.Recognizer()
    with sr.AudioFile(wav_path) as source:
        audio_data = r.record(source)
        return r.recognize_google(audio_data, language='zh-CN')


# 路由配置
@app.route('/')
def index():
    """渲染前端页面（延伸实验：传入角色表给前端渲染角色栏）"""
    return render_template('index.html', roles=public_roles(), default_role=DEFAULT_ROLE)


@app.route('/health')
def health():
    """REST 健康检查（含 llama-server 连通性）"""
    try:
        r = requests.get(f"{os.getenv('LLAMA_API_BASE').rsplit('/v1', 1)[0]}/health", timeout=5)
        llm_ok = (r.status_code == 200)
    except Exception:
        llm_ok = False
    return jsonify({'flask': 'ok', 'llama_server': 'ok' if llm_ok else 'unreachable'})


def reply(user_text, role_id, client_rate=0, client_volume=100):
    """统一回复管线：大模型 → 情绪识别 → 角色/情绪韵律 → TTS
    返回 dict，含 ai_text、audio_base64、mime、emotion、role_name、各阶段耗时
    """
    t_total = time.time()

    # 1. LLM
    ai_text, llm_ms = llm_client.chat(user_text, role=role_id)

    # 2. 角色基准韵律 + 情绪增量 → 最终 TTS 参数
    #    同时检测用户输入和 AI 回复的情绪，用户表达了情绪优先用用户的
    voice, rate, pitch, volume, emotion_key = build_voice_params(role_id, user_text, ai_text)
    # 前端滑块传入的 rate/volume 作为额外叠加（可选微调）
    rate += client_rate

    # 3. TTS
    audio_b64, mime, tts_ms = tts_service.generate_audio(
        ai_text, voice=voice, rate=rate, pitch=pitch, volume=volume)

    total_ms = (time.time() - t_total) * 1000
    role_cfg = get_role(role_id)
    print(f"⏱️ 时延 | LLM={llm_ms:.0f}ms TTS={tts_ms:.0f}ms TOTAL={total_ms:.0f}ms | 情绪={emotion_key}")

    return {
        "text": ai_text,
        "audio_base64": audio_b64,
        "mime": mime,
        "role": role_id,
        "role_name": role_cfg["name"],
        "emotion": emotion_key,
        "timing": {"llm_ms": int(llm_ms), "tts_ms": int(tts_ms), "total_ms": int(total_ms)},
    }


# WebSocket 事件处理
@socketio.on('connect')
def handle_connect():
    """客户端连接成功"""
    print(f"客户端 {request.sid} 已连接")
    emit('connection_status', {'status': 'connected', 'message': '连接成功'})


@socketio.on('disconnect')
def handle_disconnect():
    """客户端断开连接"""
    print(f"客户端 {request.sid} 已断开")


@socketio.on('voice_message')
def handle_voice_message(data):
    """处理语音消息"""
    voice_base64 = data.get('voice_base64', '')
    role = normalize_role(data.get('role'))

    print(f"🎤 [voice_message] | role={role} | base64长度={len(voice_base64)}")

    if not voice_base64 or len(voice_base64) < 100:
        emit('ai_response', {'text': '未收到语音数据，请确保录音后再发送', 'audio_base64': None, 'mime': None})
        return

    temp_audio_path = "static/audio/temp.wav"
    try:
        llm_client.set_model(data.get('model'))

        emit('progress', {'step': 'convert', 'text': '处理录音中...'})
        voice_bytes = base64.b64decode(voice_base64)
        os.makedirs(os.path.dirname(temp_audio_path), exist_ok=True)
        with open(temp_audio_path, 'wb') as f:
            f.write(voice_bytes)

        audio = AudioSegment.from_file(temp_audio_path)
        audio = audio.set_channels(1).set_frame_rate(16000)
        audio_duration = len(audio) / 1000.0
        if audio_duration < 0.3:
            emit('ai_response', {'text': '录音太短了，请再试一次', 'audio_base64': None})
            return
        audio.export(temp_audio_path, format="wav")

        emit('progress', {'step': 'asr', 'text': '识别语音中...'})
        t0_asr = time.time()
        user_text = recognize_speech(temp_audio_path)
        asr_ms = (time.time() - t0_asr) * 1000
        print(f"   [ASR] '{user_text}' | 耗时={asr_ms:.0f}ms")

        if not user_text:
            emit('ai_response', {'text': '没听清你说了什么，请靠近麦克风再说一次', 'audio_base64': None})
            return

        emit('progress', {'step': 'llm', 'text': 'AI 思考中...'})
        emit('progress', {'step': 'tts', 'text': '生成语音中...'})

        result = reply(user_text, role,
                       client_rate=int(data.get('rate', 0)),
                       client_volume=int(data.get('volume', 100)))
        result['recognized_text'] = user_text
        result['timing']['asr_ms'] = int(asr_ms)

        emit('ai_response', result)

    except Exception as e:
        import traceback; traceback.print_exc()
        emit('ai_response', {'text': f'语音处理失败：{str(e)}', 'audio_base64': None})
    finally:
        if os.path.exists(temp_audio_path):
            os.remove(temp_audio_path)


@socketio.on('text_message')
def handle_text_message(data):
    """处理文本消息（延伸实验：角色+情绪+韵律全链路）"""
    user_text = (data.get('text') or '').strip()
    role = normalize_role(data.get('role'))
    if not user_text:
        emit('ai_response', {'text': '请输入有效内容', 'audio_base64': None})
        return
    llm_client.set_model(data.get('model'))
    emit('progress', {'step': 'llm', 'text': 'AI 思考中...'})
    emit('progress', {'step': 'tts', 'text': '生成语音中...'})
    result = reply(user_text, role,
                   client_rate=int(data.get('rate', 0)),
                   client_volume=int(data.get('volume', 100)))
    emit('ai_response', result)


@socketio.on('preview_voice')
def handle_preview(data):
    """延伸实验：试听当前角色音色（不调用大模型，不写入历史）"""
    role_id = normalize_role(data.get('role'))
    role_cfg = get_role(role_id)
    preview_text = f"你好，我是{role_cfg['name']}，很高兴认识你。"
    voice, rate, pitch, volume, _ = build_voice_params(role_id, preview_text, preview_text)
    audio_b64, mime, _ = tts_service.generate_audio(
        preview_text, voice=voice, rate=rate, pitch=pitch, volume=volume)
    print(f"🔊 [preview] {role_cfg['name']} 试听 | rate={rate:+d}% pitch={pitch:+d}Hz")
    emit('preview_audio', {'audio_base64': audio_b64, 'mime': mime, 'role': role_id})


# 主函数
if __name__ == '__main__':
    print("=" * 50)
    print("🔊 Lab4 + 延伸实验 启动 | 角色配置:")
    for rid, cfg in ROLES.items():
        print(f"   {rid:15s} → {cfg['name']}({cfg['desc']}) | voice={cfg['edge_voice']} | rate={cfg['rate']:+d}% pitch={cfg['pitch']:+d}Hz")
    print("=" * 50)
    print(f"启动服务: http://{os.getenv('FLASK_HOST')}:{os.getenv('FLASK_PORT')}")
    socketio.run(
        app,
        host=os.getenv('FLASK_HOST'),
        port=int(os.getenv('FLASK_PORT')),
        debug=os.getenv('FLASK_DEBUG') == 'true',
        use_reloader=False,
        allow_unsafe_werkzeug=True
    )
