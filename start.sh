#!/bin/bash
# ============ Lab4 一键启动 ============
# 双击或 ./start.sh 即可

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
MODEL_PATH="/Volumes/T7 1/llama-models/Qwen3.5-2B-Q4_K_M.gguf"
FLASK_PORT=5003

echo "🔊 Lab4 语音大模型交互 —— 一键启动"
echo "===================================="

# 1. 清理旧进程
echo "清理旧进程..."
pkill -f llama-server 2>/dev/null
pkill -f "python.*app.py" 2>/dev/null
sleep 1

# 2. 检查模型
if [ ! -f "$MODEL_PATH" ]; then
    echo "❌ 模型文件不存在: $MODEL_PATH"
    echo "   请检查移动硬盘是否挂载"
    exit 1
fi
echo "✅ 模型文件就绪"

# 3. 启动 llama-server（后台）
echo ""
echo "🚀 启动 llama-server..."
llama-server -m "$MODEL_PATH" \
  --host 127.0.0.1 --port 8080 --ctx-size 4096 -ngl 99 -n 2048 --reasoning off > /tmp/llama.log 2>&1 &
LLAMA_PID=$!
echo "   PID=$LLAMA_PID"

# 等模型加载（最多 30 秒）
echo -n "⏳ 模型加载中"
for i in $(seq 1 30); do
    sleep 1
    STATUS=$(curl -s http://127.0.0.1:8080/health 2>/dev/null)
    if echo "$STATUS" | grep -q '"status":"ok"'; then
        echo " ✅"
        break
    fi
    echo -n "."
done

# 4. 启动 Flask（后台）
echo ""
echo "🚀 启动 Flask..."
cd "$PROJECT_DIR" && rm -rf __pycache__
FLASK_PORT=$FLASK_PORT python3 app.py > /tmp/flask.log 2>&1 &
FLASK_PID=$!
echo "   PID=$FLASK_PID"

sleep 3

# 5. 最终检查
echo ""
echo "=== 最终状态 ==="
LLAMA_OK=$(curl -s http://127.0.0.1:8080/health 2>/dev/null | grep -c ok)
FLASK_OK=$(curl -s http://127.0.0.1:$FLASK_PORT/health 2>/dev/null | grep -c flask)

if [ "$LLAMA_OK" -gt 0 ] && [ "$FLASK_OK" -gt 0 ]; then
    echo "✅ llama-server: http://127.0.0.1:8080"
    echo "✅ Flask:        http://127.0.0.1:$FLASK_PORT"
    echo ""
    echo "🌐 正在打开浏览器..."
    open "http://127.0.0.1:$FLASK_PORT/"
    echo ""
    echo "💡 关闭此窗口不会停止服务"
    echo "   要停止运行: pkill -f llama-server; pkill -f 'python.*app.py'"
else
    echo "❌ 启动失败，请看日志:"
    [ "$LLAMA_OK" -eq 0 ] && echo "   llama: /tmp/llama.log" && tail -5 /tmp/llama.log
    [ "$FLASK_OK" -eq 0 ] && echo "   Flask: /tmp/flask.log" && tail -5 /tmp/flask.log
fi
