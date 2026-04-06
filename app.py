"""
双模型教学对比助手 — 后端服务
- 支持 Gemma 4 / Qwen 3.5 27B (Ollama) / Claude (CLI)
- 双模型并行流式对比 + 单模型流式生成
- 评分 + 历史记录
"""
import json
import os
import subprocess
import time
import uuid
import queue
import threading
import urllib.request
from pathlib import Path
from flask import Flask, request, jsonify, Response, stream_with_context, send_from_directory
from flask_cors import CORS

app = Flask(__name__, static_folder=".")
CORS(app)

# ===== 配置 =====
OLLAMA_URL = "http://localhost:11434/api/chat"
ASR_URL = "http://localhost:8099"
TTS_URL = "http://localhost:8097"
CLAUDE_CMD = "claude.cmd"
CLAUDE_MODEL = "sonnet"
HISTORY_DIR = Path(__file__).parent / "history"
HISTORY_DIR.mkdir(exist_ok=True)

# 模型注册表
MODELS = {
    "gemma4": {"name": "Gemma 4 8B", "type": "ollama", "model_id": "gemma4"},
    "gemma4_31b": {"name": "Gemma 4 31B", "type": "ollama", "model_id": "gemma4:31b"},
    "gemma4_26b": {"name": "Gemma 4 26B MoE", "type": "ollama", "model_id": "gemma4:26b"},
    "qwen": {"name": "Qwen 3.5 27B", "type": "ollama", "model_id": "qwen3.5:27b"},
    "qwopus": {"name": "Qwopus 3.5 27B", "type": "ollama", "model_id": "qwopus:27b"},
    "claude": {"name": "Claude Sonnet", "type": "claude", "model_id": CLAUDE_MODEL},
    "qwen_coder": {
        "name": "Qwen3-Coder",
        "type": "openai_compat",
        "model_id": "qwen3-coder-plus",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "api_key_env": "DASHSCOPE_API_KEY",
        "extra_body": {"enable_thinking": True, "thinking_budget": 2048},
    },
    "minimax": {
        "name": "MiniMax 2.7",
        "type": "openai_compat",
        "model_id": "MiniMax-M2.7",
        "base_url": "https://api.minimax.io/v1",
        "api_key_env": "MINIMAX_API_KEY",
        "extra_body": {},
    },
}

# 难度级别描述
LEVEL_DESC = {
    1: "幼儿园小朋友（5-6岁）：用最简单的词汇，短句子，生活中的比喻，像讲故事一样",
    2: "小学低年级（7-9岁）：简单词汇，具体形象的例子，活泼有趣的语气",
    3: "小学高年级（10-12岁）：可以用稍微复杂的概念，但要配合生动的类比",
    4: "初中生（13-15岁）：可以引入抽象概念，但需要具体例子辅助理解",
    5: "高中生（16-18岁）：可以使用学科术语，逻辑推理，适当的深度分析",
    6: "大学生（18-22岁）：专业术语，学术视角，跨学科联系，批判性思维",
    7: "研究生/专业人士：学术深度，前沿概念，方法论分析，行业洞察",
}

# 教学模式提示词
MODE_PROMPTS = {
    "explain": "根据提出的知识点，生成清晰易懂的解释。{level_desc}。100-200字。输出纯中文，禁止emoji、符号、markdown。",
    "example": "根据知识点，生成贴近学生生活的具体范例或类比。{level_desc}。80-150字。输出纯中文，禁止emoji、符号、markdown。",
    "quiz": "根据知识点，出一道随堂检测题（选择题或简答题），含答案。{level_desc}。80-120字。输出纯中文，禁止emoji、符号、markdown。",
    "summary": "将知识点浓缩为简明扼要的总结。{level_desc}。50-100字。输出纯中文，禁止emoji、符号、markdown。",
    "quote": "将知识点提炼为一句朗朗上口的金句或口诀，15-30字。{level_desc}。只输出金句本身。输出纯中文。",
}


def build_system_prompt(mode, level):
    """构建系统提示词"""
    lvl = LEVEL_DESC.get(level, LEVEL_DESC[4])
    template = MODE_PROMPTS.get(mode, MODE_PROMPTS["explain"])
    return f"你是教学辅助AI。目标受众：{lvl}。\n{template.format(level_desc=lvl)}"


def build_user_prompt(topic, question, knowledge=""):
    """构建用户提示词"""
    parts = []
    if topic:
        parts.append(f"【教学主题】：{topic}")
    if question:
        parts.append(f"【问题】：{question}")
    if knowledge:
        parts.append(f"【参考知识】：\n{knowledge[:2000]}")
    return "\n".join(parts)


# ===== Ollama 流式调用 =====
def _stream_ollama(model_id, system_prompt, user_prompt, result_queue, model_key, max_tokens=500, temperature=0.7):
    """Ollama 流式调用，chunk 放入队列"""
    payload = json.dumps({
        "model": model_id,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": True,
        "think": False,
        "options": {"num_predict": max_tokens, "temperature": temperature},
    }).encode("utf-8")

    start_time = time.time()
    total_tokens = 0
    full_text = ""
    try:
        req = urllib.request.Request(
            OLLAMA_URL, data=payload,
            headers={"Content-Type": "application/json; charset=utf-8"}
        )
        resp = urllib.request.urlopen(req, timeout=180)
        for line in resp:
            chunk = json.loads(line.decode("utf-8"))
            content = chunk.get("message", {}).get("content", "")
            if content:
                full_text += content
                total_tokens += 1
                result_queue.put((model_key, {"text": content, "done": False}))
            if chunk.get("done"):
                elapsed = time.time() - start_time
                result_queue.put((model_key, {
                    "done": True,
                    "full_text": full_text,
                    "time_ms": int(elapsed * 1000),
                    "total_tokens": chunk.get("eval_count", total_tokens),
                    "tokens_per_second": round(chunk.get("eval_count", total_tokens) / max(elapsed, 0.1), 1),
                    "char_count": len(full_text),
                }))
                break
    except Exception as e:
        result_queue.put((model_key, {"error": str(e), "done": True}))


# ===== Claude CLI 调用 =====
def _stream_claude(system_prompt, user_prompt, result_queue, model_key):
    """Claude CLI 调用，结果逐字推送模拟流式"""
    cmd = [CLAUDE_CMD, "-p", "--model", CLAUDE_MODEL, "--output-format", "text"]
    if system_prompt:
        cmd.extend(["--system-prompt", system_prompt])

    start_time = time.time()
    try:
        proc = subprocess.run(
            cmd, input=user_prompt.encode("utf-8"),
            capture_output=True, timeout=120
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace")
            result_queue.put((model_key, {"error": f"Claude CLI 失败: {err}", "done": True}))
            return

        full_text = proc.stdout.decode("utf-8").strip()
        elapsed = time.time() - start_time

        # 逐字推送模拟流式效果
        for ch in full_text:
            result_queue.put((model_key, {"text": ch, "done": False}))

        result_queue.put((model_key, {
            "done": True,
            "full_text": full_text,
            "time_ms": int(elapsed * 1000),
            "total_tokens": len(full_text),
            "tokens_per_second": round(len(full_text) / max(elapsed, 0.1), 1),
            "char_count": len(full_text),
        }))
    except Exception as e:
        result_queue.put((model_key, {"error": str(e), "done": True}))


# ===== OpenAI 兼容 API 流式调用 =====
def _stream_openai_compat(model_info, system_prompt, user_prompt, result_queue, model_key, temperature=0.7):
    """通过 OpenAI 兼容 API 流式调用云模型（Qwen Coder / MiniMax 等）"""
    api_key = os.environ.get(model_info.get("api_key_env", ""), "")
    if not api_key:
        result_queue.put((model_key, {"error": f"缺少 API Key: 请设置环境变量 {model_info.get('api_key_env', '')}", "done": True}))
        return

    base_url = model_info["base_url"].rstrip("/")
    url = f"{base_url}/chat/completions"

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_prompt})

    body = {
        "model": model_info["model_id"],
        "messages": messages,
        "stream": True,
        "temperature": temperature,
        "max_tokens": 1000,
    }
    # 合并模型特有参数（如 enable_thinking）
    extra = model_info.get("extra_body", {})
    body.update(extra)

    payload = json.dumps(body).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Authorization": f"Bearer {api_key}",
    }

    start_time = time.time()
    full_text = ""
    total_tokens = 0

    try:
        req = urllib.request.Request(url, data=payload, headers=headers)
        resp = urllib.request.urlopen(req, timeout=180)
        for raw_line in resp:
            line = raw_line.decode("utf-8").strip()
            if not line.startswith("data: "):
                continue
            data_str = line[6:]
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
                delta = chunk.get("choices", [{}])[0].get("delta", {})
                content = delta.get("content", "")
                if content:
                    full_text += content
                    total_tokens += 1
                    result_queue.put((model_key, {"text": content, "done": False}))
            except json.JSONDecodeError:
                continue

        elapsed = time.time() - start_time
        result_queue.put((model_key, {
            "done": True,
            "full_text": full_text,
            "time_ms": int(elapsed * 1000),
            "total_tokens": total_tokens,
            "tokens_per_second": round(total_tokens / max(elapsed, 0.1), 1),
            "char_count": len(full_text),
        }))
    except Exception as e:
        result_queue.put((model_key, {"error": str(e), "done": True}))


def _start_model_thread(model_key, system_prompt, user_prompt, result_queue, temperature=0.7):
    """根据模型类型启动对应的调用线程"""
    model_info = MODELS.get(model_key)
    if not model_info:
        result_queue.put((model_key, {"error": f"未知模型: {model_key}", "done": True}))
        return

    if model_info["type"] == "ollama":
        t = threading.Thread(
            target=_stream_ollama,
            args=(model_info["model_id"], system_prompt, user_prompt, result_queue, model_key),
            kwargs={"temperature": temperature}
        )
    elif model_info["type"] == "claude":
        t = threading.Thread(
            target=_stream_claude,
            args=(system_prompt, user_prompt, result_queue, model_key)
        )
    elif model_info["type"] == "openai_compat":
        t = threading.Thread(
            target=_stream_openai_compat,
            args=(model_info, system_prompt, user_prompt, result_queue, model_key),
            kwargs={"temperature": temperature}
        )
    else:
        result_queue.put((model_key, {"error": f"不支持的模型类型: {model_info['type']}", "done": True}))
        return

    t.daemon = True
    t.start()
    return t


# ===== API 路由 =====

@app.route("/")
def index():
    return send_from_directory(".", "test_full.html")


@app.route("/pcm_processor.js")
def pcm_js():
    return send_from_directory(".", "pcm_processor.js", mimetype="application/javascript")


@app.route("/set_keys", methods=["POST"])
def set_keys():
    """前端传入 API Key，设置到环境变量"""
    data = request.json or {}
    for key, value in data.items():
        if value and key in ("DASHSCOPE_API_KEY", "MINIMAX_API_KEY"):
            os.environ[key] = value
    return jsonify({"ok": True})


@app.route("/chat", methods=["POST"])
def chat():
    """多轮对话流式生成"""
    data = request.json or {}
    messages = data.get("messages", [])
    model_key = data.get("model", "gemma4")
    temperature = max(0.0, min(2.0, data.get("temperature", 0.7)))

    if not messages:
        return jsonify({"error": "缺少 messages"}), 400

    model_info = MODELS.get(model_key)
    if not model_info:
        return jsonify({"error": f"未知模型: {model_key}"}), 400

    # Ollama 多轮对话
    if model_info["type"] == "ollama":
        payload = json.dumps({
            "model": model_info["model_id"],
            "messages": messages,
            "stream": True,
            "think": False,
            "options": {"num_predict": 1000, "temperature": temperature},
        }).encode("utf-8")

        def stream_ollama():
            try:
                req = urllib.request.Request(
                    OLLAMA_URL, data=payload,
                    headers={"Content-Type": "application/json; charset=utf-8"}
                )
                resp = urllib.request.urlopen(req, timeout=180)
                for line in resp:
                    chunk = json.loads(line.decode("utf-8"))
                    content = chunk.get("message", {}).get("content", "")
                    if content:
                        yield f"data: {json.dumps({'text': content}, ensure_ascii=False)}\n\n"
                    if chunk.get("done"):
                        yield f"data: {json.dumps({'done': True})}\n\n"
                        break
            except Exception as e:
                yield f"data: {json.dumps({'error': str(e)})}\n\n"

        return Response(
            stream_with_context(stream_ollama()),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        )

    # Claude CLI 多轮（拼接 messages 为文本）
    elif model_info["type"] == "claude":
        sys_msg = ""
        user_text = ""
        for msg in messages:
            if msg["role"] == "system":
                sys_msg = msg["content"]
            else:
                prefix = "用户" if msg["role"] == "user" else "助手"
                user_text += f"【{prefix}】：{msg['content']}\n\n"

        result_queue = queue.Queue()
        _start_model_thread(model_key, sys_msg, user_text, result_queue, temperature)

        def stream_claude():
            while True:
                try:
                    _, chunk = result_queue.get(timeout=180)
                    yield f"data: {json.dumps({k: v for k, v in chunk.items() if k != 'full_text'}, ensure_ascii=False)}\n\n"
                    if chunk.get("done"):
                        break
                except queue.Empty:
                    yield f"data: {json.dumps({'error': '超时'})}\n\n"
                    break

        return Response(
            stream_with_context(stream_claude()),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        )

    # OpenAI 兼容 API 多轮
    elif model_info["type"] == "openai_compat":
        api_key = os.environ.get(model_info.get("api_key_env", ""), "")
        if not api_key:
            return jsonify({"error": f"缺少 API Key: {model_info.get('api_key_env', '')}"}), 400

        base_url = model_info["base_url"].rstrip("/")
        url = f"{base_url}/chat/completions"
        body = {
            "model": model_info["model_id"],
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "max_tokens": 1000,
        }
        body.update(model_info.get("extra_body", {}))
        payload = json.dumps(body).encode("utf-8")
        headers_dict = {
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {api_key}",
        }

        def stream_compat():
            try:
                req = urllib.request.Request(url, data=payload, headers=headers_dict)
                resp = urllib.request.urlopen(req, timeout=180)
                for raw_line in resp:
                    line = raw_line.decode("utf-8").strip()
                    if not line.startswith("data: "):
                        continue
                    data_str = line[6:]
                    if data_str == "[DONE]":
                        yield f"data: {json.dumps({'done': True})}\n\n"
                        break
                    try:
                        chunk = json.loads(data_str)
                        content = chunk.get("choices", [{}])[0].get("delta", {}).get("content", "")
                        if content:
                            yield f"data: {json.dumps({'text': content}, ensure_ascii=False)}\n\n"
                    except json.JSONDecodeError:
                        continue
            except Exception as e:
                yield f"data: {json.dumps({'error': str(e)})}\n\n"

        return Response(
            stream_with_context(stream_compat()),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        )

    return jsonify({"error": "不支持的模型类型"}), 400


@app.route("/compare", methods=["POST"])
def compare():
    """双模型并行流式对比"""
    data = request.json or {}
    topic = data.get("topic", "")
    question = data.get("question", "")
    mode = data.get("mode", "explain")
    level = max(1, min(7, data.get("level", 4)))
    knowledge = data.get("knowledge", "")
    model_a = data.get("model_a", "gemma4")
    model_b = data.get("model_b", "qwen")
    temperature = max(0.0, min(2.0, data.get("temperature", 0.7)))

    if not question and not topic:
        return jsonify({"error": "请输入主题或问题"}), 400

    system_prompt = build_system_prompt(mode, level)
    user_prompt = build_user_prompt(topic, question, knowledge)
    comparison_id = str(uuid.uuid4())[:8]

    result_queue = queue.Queue()

    # 启动两个模型线程
    _start_model_thread(model_a, system_prompt, user_prompt, result_queue, temperature)
    _start_model_thread(model_b, system_prompt, user_prompt, result_queue, temperature)

    def stream():
        done_count = 0
        results = {}
        while done_count < 2:
            try:
                model_key, chunk = result_queue.get(timeout=180)
                evt = {"model": model_key, **chunk}
                yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
                if chunk.get("done"):
                    done_count += 1
                    results[model_key] = chunk
            except queue.Empty:
                yield f"data: {json.dumps({'error': '超时'})}\n\n"
                break

        # 保存对比记录
        record = {
            "id": comparison_id,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "topic": topic,
            "question": question,
            "mode": mode,
            "level": level,
            "model_a": model_a,
            "model_b": model_b,
            "results": results,
        }
        try:
            (HISTORY_DIR / f"{comparison_id}.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

        yield f"data: {json.dumps({'all_done': True, 'comparison_id': comparison_id})}\n\n"

    return Response(
        stream_with_context(stream()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@app.route("/generate", methods=["POST"])
def generate():
    """单模型流式生成"""
    data = request.json or {}
    topic = data.get("topic", "")
    question = data.get("question", "")
    mode = data.get("mode", "explain")
    level = max(1, min(7, data.get("level", 4)))
    knowledge = data.get("knowledge", "")
    model_key = data.get("model", "gemma4")
    temperature = max(0.0, min(2.0, data.get("temperature", 0.7)))

    if not question and not topic:
        return jsonify({"error": "请输入主题或问题"}), 400

    system_prompt = build_system_prompt(mode, level)
    user_prompt = build_user_prompt(topic, question, knowledge)

    result_queue = queue.Queue()
    _start_model_thread(model_key, system_prompt, user_prompt, result_queue, temperature)

    def stream():
        while True:
            try:
                model_key_out, chunk = result_queue.get(timeout=180)
                evt = {"model": model_key_out, **chunk}
                yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
                if chunk.get("done"):
                    break
            except queue.Empty:
                yield f"data: {json.dumps({'error': '超时'})}\n\n"
                break

    return Response(
        stream_with_context(stream()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@app.route("/rate", methods=["POST"])
def rate():
    """保存评分"""
    data = request.json or {}
    comparison_id = data.get("comparison_id")
    if not comparison_id:
        return jsonify({"error": "缺少 comparison_id"}), 400

    filepath = HISTORY_DIR / f"{comparison_id}.json"
    if filepath.exists():
        record = json.loads(filepath.read_text(encoding="utf-8"))
    else:
        record = {"id": comparison_id}

    record["rating"] = {
        "winner": data.get("winner", ""),
        "scores": data.get("scores", {}),
        "rated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    filepath.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return jsonify({"ok": True})


@app.route("/history", methods=["GET"])
def history():
    """获取对比历史"""
    files = sorted(HISTORY_DIR.glob("*.json"), key=os.path.getmtime, reverse=True)
    page = max(1, request.args.get("page", 1, type=int))
    per_page = 20
    start = (page - 1) * per_page
    items = []
    for f in files[start:start + per_page]:
        try:
            record = json.loads(f.read_text(encoding="utf-8"))
            items.append({
                "id": record.get("id"),
                "timestamp": record.get("timestamp"),
                "topic": record.get("topic"),
                "question": record.get("question"),
                "mode": record.get("mode"),
                "model_a": record.get("model_a"),
                "model_b": record.get("model_b"),
                "winner": record.get("rating", {}).get("winner", ""),
            })
        except Exception:
            pass

    # 统计胜率
    stats = {}
    for f in files:
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
            winner = r.get("rating", {}).get("winner", "")
            if winner and winner != "tie":
                stats[winner] = stats.get(winner, 0) + 1
        except Exception:
            pass

    return jsonify({"items": items, "total": len(files), "stats": stats})


@app.route("/health", methods=["GET"])
def health():
    """健康检查"""
    status = {}

    # 检查 Ollama
    try:
        req = urllib.request.Request("http://localhost:11434/api/tags")
        resp = urllib.request.urlopen(req, timeout=5)
        tags = json.loads(resp.read().decode("utf-8"))
        available_models = [m["name"] for m in tags.get("models", [])]
        status["ollama"] = {"ok": True, "models": available_models}
    except Exception as e:
        status["ollama"] = {"ok": False, "error": str(e)}

    # 检查 ASR
    try:
        req = urllib.request.Request(f"{ASR_URL}/health")
        urllib.request.urlopen(req, timeout=3)
        status["asr"] = {"ok": True}
    except Exception:
        status["asr"] = {"ok": False}

    # 检查 TTS
    try:
        req = urllib.request.Request(f"{TTS_URL}/health")
        urllib.request.urlopen(req, timeout=3)
        status["tts"] = {"ok": True}
    except Exception:
        status["tts"] = {"ok": False}

    return jsonify(status)


@app.route("/models", methods=["GET"])
def list_models():
    """返回可用模型列表（内置 + Ollama 动态发现）"""
    result = dict(MODELS)

    # 动态发现 Ollama 模型
    try:
        req = urllib.request.Request("http://localhost:11434/api/tags")
        resp = urllib.request.urlopen(req, timeout=5)
        tags = json.loads(resp.read().decode("utf-8"))
        for m in tags.get("models", []):
            name = m["name"]
            # 跳过 embedding 和已注册的
            if "embed" in name.lower():
                continue
            key = name.replace(":", "_").replace("/", "_").replace(".", "_")
            if key not in result and not any(v["model_id"] == name for v in result.values()):
                result[key] = {"name": name, "type": "ollama", "model_id": name}
    except Exception:
        pass

    # Claude 始终可用
    if "claude" not in result:
        result["claude"] = {"name": "Claude Sonnet", "type": "claude", "model_id": CLAUDE_MODEL}

    return jsonify(result)


if __name__ == "__main__":
    print("=" * 50)
    print("  双模型教学对比助手")
    print(f"  http://localhost:8100")
    print("=" * 50)
    app.run(host="0.0.0.0", port=8100, debug=False, threaded=True)
