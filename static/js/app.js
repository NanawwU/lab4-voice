/* ========== 极简版：回到老师原版核心结构 ========== */

const socket = io();
const body = document.body;
const chatArea = document.getElementById('chatArea');
const messagesEl = document.getElementById('messages');
const landingEl = document.getElementById('landing');
const thinkingEl = document.getElementById('thinking');
const thinkingText = document.getElementById('thinkingText');
const voiceBtn = document.getElementById('voiceBtn');
const voiceBtnLabel = voiceBtn.querySelector('.voice-btn-label');
const recordingTimer = document.getElementById('recordingTimer');
const voiceBtnWrap = document.querySelector('.voice-btn-wrap');
const textInput = document.getElementById('textInput');
const sendBtn = document.getElementById('sendBtn');
const roleSelect = document.getElementById('roleSelect');
const modelSelect = document.getElementById('modelSelect');
const avatarWrap = document.getElementById('avatarWrap');
const connectionStatus = document.getElementById('connectionStatus');
const statusDot = connectionStatus.querySelector('.status-dot');
const statusHint = document.getElementById('statusHint');
const rateControl = document.getElementById('rateControl');
const volumeControl = document.getElementById('volumeControl');
const rateVal = document.getElementById('rateVal');
const volumeVal = document.getElementById('volumeVal');
const clearBtn = document.getElementById('clearBtn');
const roleBar = document.getElementById('roleBar');
const previewBtn = document.getElementById('previewBtn');

let isRecording = false;
let currentRole = roleSelect.value;

/* ========== 延伸实验：情绪中文标签 ========== */
const EMOTION_LABEL = {
    neutral: '平静', happy: '开心', sad: '低落',
    angry: '不满', surprised: '惊讶'
};

/* ========== 延伸实验：角色卡片栏点击切换 ========== */
function applyRole(id) {
    currentRole = id;
    body.className = `role-${id}`;
    roleSelect.value = id;
    // 主题色联动
    const theme = (window.ROLES && window.ROLES[id] && window.ROLES[id].theme) || '#667eea';
    document.documentElement.style.setProperty('--theme', theme);
    // 卡片高亮
    document.querySelectorAll('.role-chip').forEach(el => {
        el.classList.toggle('active', el.dataset.role === id);
    });
}

if (roleBar) {
    roleBar.addEventListener('click', (e) => {
        const chip = e.target.closest('.role-chip');
        if (chip) applyRole(chip.dataset.role);
    });
}

/* ========== 试听按钮 ========== */
if (previewBtn) {
    previewBtn.addEventListener('click', () => {
        socket.emit('preview_voice', { role: currentRole });
    });
}

// preview_audio 事件
socket.on('preview_audio', (data) => {
    if (data.audio_base64) {
        console.log(`🔊 试听 ${data.role}`);
        const url = `data:${data.mime || 'audio/mp3'};base64,${data.audio_base64}`;
        const a = new Audio(url);
        a.play().catch(err => alert('试听被阻止，请先点一下页面解锁音频'));
    }
});

/* ========== Role ========== */
applyRole(currentRole);
roleSelect.addEventListener('change', () => {
    applyRole(roleSelect.value);
});

/* ========== Connection ========== */
socket.on('connection_status', (data) => {
    if (data.status === 'connected') {
        statusDot.className = 'status-dot online';
        connectionStatus.querySelector('.status-text').textContent = '已连接';
    }
});
socket.on('disconnect', () => {
    statusDot.className = 'status-dot offline';
    connectionStatus.querySelector('.status-text').textContent = '已断开';
});

/* ========== Progress + Timer ========== */
let _thinkingStart = 0, _thinkingTimer = null;

function _startThinking() {
    _thinkingStart = Date.now();
    if (_thinkingTimer) clearInterval(_thinkingTimer);
    _thinkingTimer = setInterval(() => {
        const s = (Date.now() - _thinkingStart) / 1000;
        const t = document.getElementById('thinkingTimer');
        if (t) t.textContent = s.toFixed(1) + 's';
    }, 100);
}
function _stopThinking() {
    if (_thinkingTimer) clearInterval(_thinkingTimer);
    _thinkingTimer = null;
}

socket.on('progress', (data) => {
    hideLanding();
    thinkingText.textContent = data.text || data.step || '...';
    thinkingEl.style.display = 'flex';
    if (!_thinkingTimer) _startThinking();
    scrollToBottom();
});

/* ========== Text Send ========== */
sendBtn.addEventListener('click', sendText);
textInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendText(); }
});

function sendText() {
    const text = textInput.value.trim();
    if (!text) return;
    hideLanding();
    addMsg('user', text);
    textInput.value = '';
    thinkingText.textContent = 'AI 思考中...';
    thinkingEl.style.display = 'flex';
    socket.emit('text_message', {
        text, role: currentRole,
        model: modelSelect?.value || null,
        rate: parseInt(rateControl?.value || 0),
        volume: parseInt(volumeControl?.value || 100)
    });
}

/* ========== Voice Flow（前端 Web Speech API 识别 → 后端 LLM+TTS）========== */
// 用 Chrome 自带 Web Speech API 做识别，精度远好于后端 Vosk small
let _speechFinalText = '';
let _speechLastInterim = '';

voiceBtn.addEventListener('click', () => {
    // 🔑 AI 正在说话 → 立刻停掉，然后直接进入录音
    if (_currentPlayingAudio) {
        _currentPlayingAudio.pause();
        _currentPlayingAudio = null;
    }
    isRecording ? stopRecording() : startRecording();
});

/* ========== 语音识别：Chrome Web Speech API 原生 ==========
   核心原则：
   - 只在用户手动点按钮时 start / stop，不靠 Chrome 自动分段
   - stop 后让 Chrome 自然走 finalize 流程（最后一次 onresult → onend）
   - 加 2 秒超时兜底，防止 Chrome onend 延迟太久
*/
let _activeRecognition = null;   // 当前活跃的 SR 对象
let _speechFinalized = false;    // 防止 finalize 触发两次
let _bubbleEl = null;            // 当前录音气泡 DOM 引用（可靠）

function startRecording() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
        alert('你的浏览器不支持语音识别，请用 Chrome');
        return;
    }

    // 状态清零
    _speechFinalText = '';
    _speechLastInterim = '';
    _speechFinalized = false;

    // 创建 SR 对象
    const rec = new SR();
    rec.lang = 'zh-CN';
    rec.continuous = true;
    rec.interimResults = true;
    _activeRecognition = rec;

    // UI 状态
    isRecording = true;
    voiceBtnLabel.textContent = '点击停止';
    statusHint.textContent = '正在录音...（点击停止）';
    hideLanding();
    addMsg('user', '🎤 正在录音...');

    // 计时
    let sec = 0;
    recordingTimer.textContent = '0秒';
    const timer = setInterval(() => {
        sec++; recordingTimer.textContent = `${sec}秒`;
    }, 1000);
    rec._myTimer = timer;

    // 拿到刚才创建的气泡引用（存下来，不靠反复 querySelector）
    const msgs = messagesEl.querySelectorAll('.msg.user');
    _bubbleEl = msgs[msgs.length - 1];

    // 实时识别 → 更新气泡字幕
    rec.onresult = (ev) => {
        let interim = '';
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
            const r = ev.results[i];
            if (r.isFinal) _speechFinalText += r[0].transcript;
            else interim += r[0].transcript;
        }
        _speechLastInterim = interim;

        // 更新气泡
        const body = _bubbleEl?.querySelector('.msg-body');
        if (body) {
            let html = '';
            if (_speechFinalText) html += `<span>${_speechFinalText}</span>`;
            if (interim) html += `<span style="color:#888">${interim}</span>`;
            body.innerHTML = html || '🎤 正在录音...';
        }
    };

    rec.onerror = (ev) => {
        console.warn('[SR] error:', ev.error);
        if (ev.error === 'not-allowed') alert('请允许麦克风权限');
    };

    // Chrome stop() 之后自然触发 onend → 在这里 finalize
    // 不再自动重启（之前那个重启逻辑是罪魁祸首）
    rec.onend = () => {
        if (isRecording) {
            // Chrome 自动触发的 onend（用户停顿太久），我们不自动重启
            // 让用户自己决定继续还是停止
            // 但如果已经 finalize 过了就不要再处理
            return;
        }
        // 用户点了停止，等 Chrome 把 final 收完后 finalize
        if (!_speechFinalized) _finalizeSpeech();
    };

    try {
        rec.start();
    } catch(err) {
        alert('启动录音失败: ' + err.message);
        isRecording = false;
        if (timer) clearInterval(timer);
        _activeRecognition = null;
    }
}

function stopRecording() {
    isRecording = false;
    voiceBtnLabel.textContent = '处理中...';
    statusHint.textContent = 'AI 思考中...';

    // 停计时器
    const timer = _activeRecognition?._myTimer;
    if (timer) { clearInterval(timer); recordingTimer.textContent = ''; }

    // 让 Chrome 自然停止，不要立即清空对象
    // Chrome stop() 是异步的：stop → 最后一次 onresult（interim→final）→ onend
    try { _activeRecognition?.stop(); } catch(_) {}

    // 兜底：如果 Chrome 2 秒内还没触发 onend（极端情况），我们强制 finalize
    setTimeout(() => {
        if (!_speechFinalized) _finalizeSpeech();
    }, 2000);
}

function _finalizeSpeech() {
    if (_speechFinalized) return;
    _speechFinalized = true;

    // 清理引用
    _activeRecognition = null;

    // 组合最终文本：
    // 优先用 final（Chrome 确认过的），如果 final 为空就用最后一次 interim
    let text = (_speechFinalText || '') + (_speechLastInterim || '');
    text = text.trim();

    // 清空状态
    _speechFinalText = '';
    _speechLastInterim = '';

    if (!text) {
        alert('没听清你说了什么，请再说一次');
        voiceBtnLabel.textContent = '点击说话';
        statusHint.textContent = '点击麦克风开始说话';
        _bubbleEl = null;
        return;
    }

    // 把气泡里的临时字幕换成最终识别文本
    const body = _bubbleEl?.querySelector('.msg-body');
    if (body) body.textContent = text;
    _bubbleEl = null;

    // 发送给后端
    thinkingText.textContent = 'AI 思考中...';
    thinkingEl.style.display = 'flex';
    socket.emit('text_message', {
        text, role: currentRole,
        model: modelSelect?.value || null,
        rate: parseInt(rateControl?.value || 0),
        volume: parseInt(volumeControl?.value || 100)
    });
}

/* ========== AI Response ========== */
socket.on('ai_response', (data) => {
    hideThinking();

    if (data.recognized_text) {
        const msgs = messagesEl.querySelectorAll('.msg.user');
        const lastUser = msgs[msgs.length - 1];
        if (lastUser) {
            const body = lastUser.querySelector('.msg-body');
            if (body) body.textContent = data.recognized_text;
        }
    }

    // AI 文字回复（延伸实验：带角色·情绪标签）
    if (data.text) {
        const roleName = data.role_name || '';
        const emotionLabel = EMOTION_LABEL[data.emotion] || '';
        addMsg('ai', data.text, roleName, emotionLabel);
        // 打印时延到 Console（用于评测表 5）
        if (data.timing) {
            console.log(`⏱️ 时延 ASR=${data.timing.asr_ms ?? '-'}ms LLM=${data.timing.llm_ms}ms TTS=${data.timing.tts_ms}ms TOTAL=${data.timing.total_ms}ms 情绪=${data.emotion}`);
        }
    }
    if (data.audio_base64 && data.audio_base64.length > 100) {
        playAudio(data.audio_base64, data.mime || 'audio/mp3');
    }

    voiceBtnLabel.textContent = '点击说话';
    statusHint.textContent = '点击麦克风开始说话';
});

/* ========== 老师原版 playAudio（简单直接）========== */
let _currentPlayingAudio = null;

function playAudio(base64, mime) {
    try {
        // 先停掉之前的
        if (_currentPlayingAudio) {
            _currentPlayingAudio.pause();
            _currentPlayingAudio = null;
        }

        const url = `data:${mime};base64,${base64}`;
        console.log('🎵 playAudio mime=', mime, 'base64长度=', base64.length);

        const audio = new Audio(url);
        _currentPlayingAudio = audio;

        audio.play().then(() => {
            console.log('✅ 开始播放');
        }).catch(err => {
            console.error('❌ 播放失败:', err.message);
            // Chrome 自动播放策略被 block
            alert('AI 语音播放被浏览器阻止！\n\n请点击一下页面任意位置解锁音频，然后点重新播放');
            // 提供手动播放按钮
            const msgs = messagesEl.querySelectorAll('.msg.ai');
            const lastAI = msgs[msgs.length - 1];
            if (lastAI) {
                const body = lastAI.querySelector('.msg-body');
                if (body && !body.querySelector('.replay-btn')) {
                    const btn = document.createElement('button');
                    btn.className = 'replay-btn';
                    btn.textContent = '🔊 重新播放';
                    btn.onclick = () => audio.play();
                    body.appendChild(btn);
                }
            }
        });
    } catch (err) {
        console.error('❌ Audio error:', err);
    }
}

/* ========== UI Helpers ========== */
function addMsg(type, text, roleName, emotionLabel) {
    const div = document.createElement('div');
    div.className = `msg ${type}`;
    if (type === 'user') {
        div.innerHTML = `<div class="msg-body"></div>`;
    } else {
        // 延伸实验：AI 消息顶部加角色·情绪标签
        const label = (roleName && emotionLabel) ? `<div class="msg-meta">${roleName} · ${emotionLabel}</div>`
                    : roleName ? `<div class="msg-meta">${roleName}</div>` : '';
        div.innerHTML = `<div class="msg-avatar"></div><div class="msg-wrap">${label}<div class="msg-body"></div></div>`;
    }
    const body = div.querySelector('.msg-body');
    if (body) body.textContent = text;
    messagesEl.appendChild(div);
    scrollToBottom();
    return div;
}

function hideLanding() { if (landingEl) landingEl.style.display = 'none'; }
function hideThinking() { _stopThinking(); thinkingEl.style.display = 'none'; }
function scrollToBottom() { chatArea.scrollTop = chatArea.scrollHeight; }

/* ========== Controls ========== */
function bindControls() {
    if (rateControl) rateControl.addEventListener('input', () => rateVal.textContent = rateControl.value);
    if (volumeControl) volumeControl.addEventListener('input', () => volumeVal.textContent = volumeControl.value);
    if (clearBtn) clearBtn.addEventListener('click', () => {
        if (_currentPlayingAudio) _currentPlayingAudio.pause();
        if (isRecording) { isRecording = false; try { _activeRecognition?.stop(); } catch(_) {} }
        messagesEl.innerHTML = '';
        hideLanding(); hideThinking();
        localStorage.removeItem('chatHistory');
    });
}
bindControls();

/* ========== localStorage ========== */
function saveHistory(type, content) {
    let h = JSON.parse(localStorage.getItem('chatHistory') || '[]');
    h.push({ type, content, time: Date.now() });
    localStorage.setItem('chatHistory', JSON.stringify(h.slice(-50)));
}
function loadHistory() {
    const h = JSON.parse(localStorage.getItem('chatHistory') || '[]');
    if (h.length) { hideLanding(); h.forEach(m => addMsg(m.type, m.content)); }
}

/* ========== Boot ========== */
document.addEventListener('DOMContentLoaded', () => {
    if (!window.MediaRecorder) alert('请使用 Chrome 浏览器');
    loadHistory();
});
