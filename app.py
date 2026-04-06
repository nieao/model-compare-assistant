"""
双模型教学对比助手 — 后端服务
- 支持 Gemma 4 / Qwen 3.5 27B (Ollama) / Claude (CLI)
- 双模型并行流式对比 + 单模型流式生成
- 评分 + 历史记录
"""
import json
import os
import platform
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

# ===== 跨平台命令检测 =====
IS_WINDOWS = platform.system() == "Windows"

# ===== 配置（支持环境变量覆盖，便于 Docker / 远程部署） =====
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/chat")
OLLAMA_BASE = os.environ.get("OLLAMA_BASE", "http://localhost:11434")  # 用于 /api/tags 等
ASR_URL = os.environ.get("ASR_URL", "http://localhost:8099")
TTS_URL = os.environ.get("TTS_URL", "http://localhost:8097")
LMSTUDIO_URL = os.environ.get("LMSTUDIO_URL", "http://localhost:1234")  # LM Studio 默认端口
CLAUDE_CMD = "claude.cmd" if IS_WINDOWS else "claude"
CLAUDE_MODEL = "sonnet"
HISTORY_DIR = Path(__file__).parent / "history"
HISTORY_DIR.mkdir(exist_ok=True)

# ===== 评测考官配置 =====
JUDGE_CONFIG = {
    "model": "claude",  # claude / gpt / gemini
    "temperature": 0.3,
    "api_keys": {},  # {"OPENAI_API_KEY": "...", "GEMINI_API_KEY": "...", "ANTHROPIC_API_KEY": "..."}
}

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

# LM Studio 动态模型（启动时检测）
def _discover_lmstudio_models():
    """发现 LM Studio 加载的模型"""
    try:
        req = urllib.request.Request(f"{LMSTUDIO_URL}/v1/models")
        resp = urllib.request.urlopen(req, timeout=3)
        data = json.loads(resp.read().decode("utf-8"))
        models = {}
        for m in data.get("data", []):
            mid = m.get("id", "")
            if not mid:
                continue
            key = "lms_" + mid.replace("/", "_").replace(":", "_").replace(".", "_").replace("-", "_")
            models[key] = {
                "name": f"LM Studio: {mid}",
                "type": "openai_compat",
                "model_id": mid,
                "base_url": f"{LMSTUDIO_URL}/v1",
                "api_key_env": "",  # LM Studio 不需要 Key
                "extra_body": {},
                "_lmstudio": True,
            }
        return models
    except Exception:
        return {}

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
    api_key_env = model_info.get("api_key_env", "")
    api_key = os.environ.get(api_key_env, "") if api_key_env else ""
    if not api_key and api_key_env:
        result_queue.put((model_key, {"error": f"缺少 API Key: 请设置环境变量 {api_key_env}", "done": True}))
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
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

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
        headers_dict = {"Content-Type": "application/json; charset=utf-8"}
        if api_key:
            headers_dict["Authorization"] = f"Bearer {api_key}"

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


# ===== 评测考官 API =====

@app.route("/judge_config", methods=["GET"])
def get_judge_config():
    """获取考官配置"""
    safe = {
        "model": JUDGE_CONFIG["model"],
        "temperature": JUDGE_CONFIG["temperature"],
        "has_keys": {
            "claude": bool(JUDGE_CONFIG["api_keys"].get("ANTHROPIC_API_KEY") or
                          subprocess.run([CLAUDE_CMD, "--version"], capture_output=True, timeout=5).returncode == 0
                          if JUDGE_CONFIG["model"] == "claude" else
                          JUDGE_CONFIG["api_keys"].get("ANTHROPIC_API_KEY")),
            "gpt": bool(JUDGE_CONFIG["api_keys"].get("OPENAI_API_KEY")),
            "gemini": bool(JUDGE_CONFIG["api_keys"].get("GEMINI_API_KEY")),
        },
    }
    return jsonify(safe)


@app.route("/judge_config", methods=["POST"])
def set_judge_config():
    """设置考官配置"""
    data = request.json or {}
    if "model" in data and data["model"] in ("claude", "gpt", "gemini"):
        JUDGE_CONFIG["model"] = data["model"]
    if "temperature" in data:
        JUDGE_CONFIG["temperature"] = max(0.0, min(2.0, float(data["temperature"])))
    if "api_keys" in data:
        for k, v in data["api_keys"].items():
            if k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY") and v:
                JUDGE_CONFIG["api_keys"][k] = v
    return jsonify({"ok": True, "config": {
        "model": JUDGE_CONFIG["model"],
        "temperature": JUDGE_CONFIG["temperature"],
    }})


def _call_judge(system_prompt, user_prompt):
    """统一调用评测考官（根据 JUDGE_CONFIG 选择模型）"""
    model = JUDGE_CONFIG["model"]
    temp = JUDGE_CONFIG["temperature"]

    if model == "claude":
        # 优先用 CLI，有 API Key 则用 API
        api_key = JUDGE_CONFIG["api_keys"].get("ANTHROPIC_API_KEY", "")
        if api_key:
            return _call_anthropic_api(system_prompt, user_prompt, api_key, temp)
        else:
            return _call_claude_cli_judge(system_prompt, user_prompt)

    elif model == "gpt":
        api_key = JUDGE_CONFIG["api_keys"].get("OPENAI_API_KEY", "")
        if not api_key:
            return "[错误] 未配置 OpenAI API Key"
        return _call_openai_api(system_prompt, user_prompt, api_key, temp)

    elif model == "gemini":
        api_key = JUDGE_CONFIG["api_keys"].get("GEMINI_API_KEY", "")
        if not api_key:
            return "[错误] 未配置 Gemini API Key"
        return _call_gemini_api(system_prompt, user_prompt, api_key, temp)

    return "[错误] 未知考官模型"


def _call_claude_cli_judge(system_prompt, user_prompt):
    """Claude CLI 考官"""
    cmd = [CLAUDE_CMD, "-p", "--model", CLAUDE_MODEL, "--output-format", "text"]
    if system_prompt:
        cmd.extend(["--system-prompt", system_prompt])
    try:
        proc = subprocess.run(cmd, input=user_prompt.encode("utf-8"), capture_output=True, timeout=120)
        if proc.returncode != 0:
            return f"[Claude CLI 错误] {proc.stderr.decode('utf-8', errors='replace')}"
        return proc.stdout.decode("utf-8").strip()
    except Exception as e:
        return f"[异常] {e}"


def _call_anthropic_api(system_prompt, user_prompt, api_key, temperature):
    """Anthropic API 考官"""
    url = "https://api.anthropic.com/v1/messages"
    body = {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 1024,
        "temperature": temperature,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    if system_prompt:
        body["system"] = system_prompt
    payload = json.dumps(body).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    try:
        req = urllib.request.Request(url, data=payload, headers=headers)
        resp = urllib.request.urlopen(req, timeout=120)
        data = json.loads(resp.read().decode("utf-8"))
        return data.get("content", [{}])[0].get("text", "")
    except Exception as e:
        return f"[Anthropic API 错误] {e}"


def _call_openai_api(system_prompt, user_prompt, api_key, temperature):
    """OpenAI API 考官"""
    url = "https://api.openai.com/v1/chat/completions"
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_prompt})
    body = {
        "model": "gpt-4o",
        "messages": messages,
        "temperature": temperature,
        "max_tokens": 1024,
    }
    payload = json.dumps(body).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    try:
        req = urllib.request.Request(url, data=payload, headers=headers)
        resp = urllib.request.urlopen(req, timeout=120)
        data = json.loads(resp.read().decode("utf-8"))
        return data.get("choices", [{}])[0].get("message", {}).get("content", "")
    except Exception as e:
        return f"[OpenAI API 错误] {e}"


def _call_gemini_api(system_prompt, user_prompt, api_key, temperature):
    """Google Gemini API 考官"""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    contents = [{"parts": [{"text": user_prompt}]}]
    body = {
        "contents": contents,
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 1024},
    }
    if system_prompt:
        body["systemInstruction"] = {"parts": [{"text": system_prompt}]}
    payload = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    try:
        req = urllib.request.Request(url, data=payload, headers=headers)
        resp = urllib.request.urlopen(req, timeout=120)
        data = json.loads(resp.read().decode("utf-8"))
        candidates = data.get("candidates", [{}])
        if candidates:
            parts = candidates[0].get("content", {}).get("parts", [{}])
            return parts[0].get("text", "") if parts else ""
        return ""
    except Exception as e:
        return f"[Gemini API 错误] {e}"


@app.route("/judge", methods=["POST"])
def judge():
    """用考官模型评判两个回答"""
    data = request.json or {}
    topic = data.get("topic", "")
    question = data.get("question", "")
    response_a = data.get("response_a", "")
    response_b = data.get("response_b", "")
    model_a_name = data.get("model_a_name", "模型A")
    model_b_name = data.get("model_b_name", "模型B")

    system_prompt = "你是专业的AI模型评测专家。比较两个模型的回答质量，给出客观评判。"
    user_prompt = f"""【题目】{topic} - {question}

【{model_a_name} 的回答】：
{response_a[:1200]}

【{model_b_name} 的回答】：
{response_b[:1200]}

请按以下3个子维度各打1-10分：
- quality（内容质量）
- relevance（切题程度）
- presentation（表达呈现）

只输出JSON：
{{"a_quality":8,"a_relevance":7,"a_presentation":6,"b_quality":9,"b_relevance":8,"b_presentation":8,"winner":"{model_a_name}或{model_b_name}","reason":"一句话理由"}}"""

    result = _call_judge(system_prompt, user_prompt)

    try:
        start = result.index("{")
        end = result.rindex("}") + 1
        parsed = json.loads(result[start:end])
        return jsonify({"ok": True, "judge": parsed, "judge_model": JUDGE_CONFIG["model"]})
    except (ValueError, json.JSONDecodeError):
        return jsonify({"ok": False, "raw": result, "judge_model": JUDGE_CONFIG["model"]})


# ===== 预设测试数据 =====
DEMO_DATA = [
    {
        "topic": "光合作用",
        "question": "请解释光合作用的基本过程",
        "mode": "explain",
        "level": 3,
        "results": {
            "gemma4": {
                "full_text": "光合作用就像植物在做饭。太阳光是火，叶子是锅，二氧化碳和水是食材。植物用叶子里的叶绿素捕捉阳光的能量，把空气中的二氧化碳和从根吸收的水变成葡萄糖，这就是植物的食物。同时还会释放出氧气，就是我们呼吸需要的空气。整个过程就像一个小工厂：进去的是阳光、二氧化碳、水，出来的是糖和氧气。",
                "time_ms": 2800, "char_count": 130, "tokens_per_second": 46.4,
            },
            "qwen": {
                "full_text": "光合作用是植物利用阳光制造食物的过程。叶子里有一种叫叶绿素的绿色物质，它能吸收太阳光。植物通过叶子上的小孔吸入二氧化碳，通过根部吸收水分。在阳光的帮助下，叶绿素把二氧化碳和水转化成葡萄糖和氧气。葡萄糖是植物生长的能量来源，氧气则释放到空气中。这就是为什么森林被称为地球的肺。",
                "time_ms": 3200, "char_count": 135, "tokens_per_second": 42.2,
            },
        },
    },
    {
        "topic": "相对论",
        "question": "用通俗的语言解释爱因斯坦的相对论",
        "mode": "explain",
        "level": 5,
        "results": {
            "gemma4": {
                "full_text": "相对论的核心思想是：时间和空间不是绝对不变的，它们会随着速度和引力而变化。狭义相对论告诉我们，当你移动得越快，时间就过得越慢，而且没有什么能超过光速。广义相对论进一步说明，质量会弯曲周围的时空，就像把一个重球放在弹性布上会产生凹陷。行星绕太阳转，其实是沿着弯曲时空中的最短路径运动。GPS卫星就需要考虑相对论效应来保证定位精度。",
                "time_ms": 3500, "char_count": 162, "tokens_per_second": 46.3,
            },
            "qwen": {
                "full_text": "爱因斯坦的相对论分两部分。狭义相对论说：光速是宇宙速度上限，无论你怎么运动，测到的光速都一样。由此推导出时间膨胀——高速运动的钟走得更慢，以及质能等价E=mc²。广义相对论则把引力解释为时空的弯曲：大质量天体会让周围的时空变形，物体沿弯曲时空运动就表现为引力效应。这个理论预测了黑洞、引力波等现象，都已被观测证实。",
                "time_ms": 3800, "char_count": 158, "tokens_per_second": 41.6,
            },
        },
    },
    {
        "topic": "机器学习中的过拟合",
        "question": "用做蛋糕的比喻来解释过拟合",
        "mode": "example",
        "level": 4,
        "results": {
            "gemma4": {
                "full_text": "想象你在学做蛋糕，练习时只用了3个配方。你把每个配方的每个细节都背得滚瓜烂熟，包括面粉品牌、烤箱温度的微小波动。但当你拿到第4个新配方时，却完全不会变通。这就是过拟合——模型把训练数据的噪声和偶然特征也当成了规律来学习，反而失去了泛化能力。好的学习应该是掌握做蛋糕的通用原理，而不是死记每个配方的细枝末节。",
                "time_ms": 3100, "char_count": 150, "tokens_per_second": 48.4,
            },
            "qwen": {
                "full_text": "过拟合就像一个只会做生日蛋糕的烘焙师。他记住了生日蛋糕的一切：三层、奶油花、蜡烛位置。但当客户要求做婚礼蛋糕时，他还是按生日蛋糕的样子做，因为他只记住了特定的模式，没学会烘焙的本质。在机器学习中，模型过度记忆了训练数据的具体模式，遇到新数据就表现很差。解决方法是增加训练数据的多样性，就像让烘焙师多学几种蛋糕一样。",
                "time_ms": 3400, "char_count": 155, "tokens_per_second": 45.6,
            },
        },
    },
    {
        "topic": "量子纠缠",
        "question": "量子纠缠是什么，为什么爱因斯坦称之为鬼魅般的超距作用",
        "mode": "explain",
        "level": 6,
        "results": {
            "gemma4": {
                "full_text": "量子纠缠是两个粒子之间的一种量子关联：当两个粒子处于纠缠态时，对其中一个粒子的测量会瞬间确定另一个粒子的状态，无论它们相距多远。爱因斯坦称之为'鬼魅般的超距作用'，因为这似乎违反了信息不能超光速传递的原则。但后来贝尔不等式的实验验证表明，量子纠缠是真实存在的。关键在于：纠缠并不能用来传递信息，它只是一种统计关联。量子纠缠是量子计算和量子通信的基础资源。",
                "time_ms": 4200, "char_count": 180, "tokens_per_second": 42.9,
            },
            "qwen": {
                "full_text": "量子纠缠描述的是两个量子系统之间的非经典关联。当两个粒子纠缠后，它们的量子态无法独立描述，只能作为整体来描述。测量一个粒子会立即'影响'另一个粒子的状态，这与距离无关。爱因斯坦在EPR论文中质疑这种现象，认为量子力学不完备。但1982年阿斯佩实验以及后续更严格的实验都证实了纠缠的真实性，违反贝尔不等式。需要强调的是，纠缠不能超光速通信，因为单次测量结果是随机的。",
                "time_ms": 4500, "char_count": 185, "tokens_per_second": 41.1,
            },
        },
    },
    {
        "topic": "区块链",
        "question": "向完全没有编程背景的人解释区块链的核心思想",
        "mode": "explain",
        "level": 2,
        "results": {
            "gemma4": {
                "full_text": "区块链就像一本大家一起记的账本。以前记账只有银行一个人管，如果银行搞错了或者作弊，大家都没办法。区块链让每个人都有一本一模一样的账本，每次有人转账，所有人的账本都会同时更新。而且写上去的字是用特殊的密码锁住的，谁也改不了。这样就没人能作弊了，因为你改了自己的账本，其他人的账本不一样，一对比就发现了。",
                "time_ms": 2500, "char_count": 140, "tokens_per_second": 56.0,
            },
            "qwen": {
                "full_text": "区块链就像一串用链子连起来的盒子。每个盒子里装着一些记录，比如谁给谁转了多少钱。每个新盒子都有前一个盒子的密码，所以你不能偷偷换掉中间的盒子。最厉害的是，这串盒子不是放在一个人家里，而是每个参与的人都有一份完整的复印件。要想作弊，你得同时改所有人的复印件，这基本不可能。所以大家可以安全地交易，不需要银行在中间帮忙。",
                "time_ms": 2900, "char_count": 148, "tokens_per_second": 51.0,
            },
        },
    },
]


@app.route("/import_demo", methods=["POST"])
def import_demo():
    """一键导入预设测试数据"""
    imported = []
    for item in DEMO_DATA:
        cid = str(uuid.uuid4())[:8]
        record = {
            "id": cid,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "topic": item["topic"],
            "question": item["question"],
            "mode": item["mode"],
            "level": item["level"],
            "model_a": list(item["results"].keys())[0] if item["results"] else "",
            "model_b": list(item["results"].keys())[1] if len(item["results"]) > 1 else "",
            "results": {k: {**v, "done": True} for k, v in item["results"].items()},
            "demo": True,
        }
        (HISTORY_DIR / f"{cid}.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        imported.append({"id": cid, "topic": item["topic"]})

    return jsonify({"ok": True, "count": len(imported), "items": imported})


@app.route("/health", methods=["GET"])
def health():
    """健康检查"""
    status = {}

    # 检查 Ollama
    try:
        req = urllib.request.Request(f"{OLLAMA_BASE}/api/tags")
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

    # 检查 LM Studio
    try:
        req = urllib.request.Request(f"{LMSTUDIO_URL}/v1/models")
        resp = urllib.request.urlopen(req, timeout=3)
        data = json.loads(resp.read().decode("utf-8"))
        lms_models = [m["id"] for m in data.get("data", [])]
        status["lmstudio"] = {"ok": True, "models": lms_models}
    except Exception:
        status["lmstudio"] = {"ok": False}

    return jsonify(status)


@app.route("/models", methods=["GET"])
def list_models():
    """返回可用模型列表（内置 + Ollama 动态发现）"""
    result = dict(MODELS)

    # 动态发现 Ollama 模型
    try:
        req = urllib.request.Request(f"{OLLAMA_BASE}/api/tags")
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

    # 动态发现 LM Studio 模型
    lms_models = _discover_lmstudio_models()
    for k, v in lms_models.items():
        if k not in result:
            result[k] = v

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
