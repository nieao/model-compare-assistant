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
LMSTUDIO_URL = os.environ.get("LMSTUDIO_URL", "http://localhost:1234")  # LM Studio 默认端口
CLAUDE_CMD = "claude.cmd" if IS_WINDOWS else "claude"
CLAUDE_MODEL = "sonnet"
CODEX_CMD = "codex.cmd" if IS_WINDOWS else "codex"
HISTORY_DIR = Path(__file__).parent / "history"
HISTORY_DIR.mkdir(exist_ok=True)

# ===== 评测考官配置 =====
JUDGE_CONFIG = {
    "models": ["claude"],  # 多选: ["claude", "gpt", "gemini", "deepseek"]
    "temperature": 0.3,
    "api_keys": {},
    "custom_rules": "",  # 自定义评分规则
    "rules_filename": "",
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

def build_system_prompt(mode="explain", level=5):
    """构建系统提示词"""
    return "你是一个知识丰富的AI助手。请根据用户的问题给出清晰、准确、有深度的回答。输出纯中文。"


def build_user_prompt(topic, question, knowledge=""):
    """构建用户提示词，自动注入已上传的知识文件"""
    parts = []
    if topic:
        parts.append(f"【教学主题】：{topic}")
    if question:
        parts.append(f"【问题】：{question}")
    # 合并前端传入知识 + 后端已加载的知识文件
    all_knowledge = knowledge or ""
    if loaded_knowledge.get("text"):
        all_knowledge += f"\n\n[来源文件: {loaded_knowledge['filename']}]\n{loaded_knowledge['text']}"
    if all_knowledge.strip():
        parts.append(f"【参考知识】：\n{all_knowledge[:4000]}")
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
    return jsonify({
        "models": JUDGE_CONFIG["models"],
        "temperature": JUDGE_CONFIG["temperature"],
        "has_keys": {
            "claude": True,
            "gpt": True,  # Codex CLI 始终可用
            "gemini": bool(JUDGE_CONFIG["api_keys"].get("GEMINI_API_KEY")),
            "deepseek": bool(JUDGE_CONFIG["api_keys"].get("DEEPSEEK_API_KEY")),
        },
        "custom_rules": bool(JUDGE_CONFIG["custom_rules"]),
        "rules_filename": JUDGE_CONFIG["rules_filename"],
    })


@app.route("/judge_config", methods=["POST"])
def set_judge_config():
    """设置考官配置（支持多选）"""
    data = request.json or {}
    if "models" in data:
        valid = [m for m in data["models"] if m in ("claude", "gpt", "gemini", "deepseek")]
        if valid:
            JUDGE_CONFIG["models"] = valid
    # 兼容旧的单选 model 字段
    if "model" in data and data["model"] in ("claude", "gpt", "gemini", "deepseek"):
        JUDGE_CONFIG["models"] = [data["model"]]
    if "temperature" in data:
        JUDGE_CONFIG["temperature"] = max(0.0, min(2.0, float(data["temperature"])))
    if "api_keys" in data:
        for k, v in data["api_keys"].items():
            if k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY") and v:
                JUDGE_CONFIG["api_keys"][k] = v
    return jsonify({"ok": True, "config": {
        "models": JUDGE_CONFIG["models"],
        "temperature": JUDGE_CONFIG["temperature"],
    }})


def _call_judge_one(model, system_prompt, user_prompt):
    """调用单个考官模型（Claude/GPT 默认走 CLI OAuth 模式）"""
    temp = JUDGE_CONFIG["temperature"]
    if model == "claude":
        api_key = JUDGE_CONFIG["api_keys"].get("ANTHROPIC_API_KEY", "")
        if api_key:
            return _call_anthropic_api(system_prompt, user_prompt, api_key, temp)
        else:
            return _call_claude_cli_judge(system_prompt, user_prompt)
    elif model == "gpt":
        api_key = JUDGE_CONFIG["api_keys"].get("OPENAI_API_KEY", "")
        if api_key:
            return _call_openai_api(system_prompt, user_prompt, api_key, temp)
        else:
            # 默认走 Codex CLI（OAuth 登录）
            return _call_codex_cli_judge(system_prompt, user_prompt)
    elif model == "gemini":
        api_key = JUDGE_CONFIG["api_keys"].get("GEMINI_API_KEY", "")
        if not api_key:
            return "[错误] 未配置 Gemini API Key"
        return _call_gemini_api(system_prompt, user_prompt, api_key, temp)
    elif model == "deepseek":
        api_key = JUDGE_CONFIG["api_keys"].get("DEEPSEEK_API_KEY", "")
        if not api_key:
            return "[错误] 未配置 DeepSeek API Key"
        return _call_deepseek_api(system_prompt, user_prompt, api_key, temp)
    return "[错误] 未知考官模型"


def _call_all_judges(system_prompt, user_prompt):
    """并行调用所有已选考官，返回 {model: result_text}"""
    results = {}
    threads = []
    def _run(m):
        results[m] = _call_judge_one(m, system_prompt, user_prompt)
    for m in JUDGE_CONFIG["models"]:
        t = threading.Thread(target=_run, args=(m,))
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=130)
    return results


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


def _call_codex_cli_judge(system_prompt, user_prompt):
    """Codex CLI 考官（GPT，OAuth 登录模式，通过 stdin 管道）"""
    full_prompt = f"你是AI评测专家。{user_prompt}"
    try:
        proc = subprocess.run(
            [CODEX_CMD, "exec", "--full-auto", "--skip-git-repo-check", "-"],
            input=full_prompt.encode("utf-8"),
            capture_output=True, timeout=120,
            cwd=str(Path(__file__).parent),
        )
        output = proc.stdout.decode("utf-8", errors="replace").strip()
        # Codex exec 输出格式：header... \ncodex\n<actual response>\ntokens used\n...
        # 提取 codex 标记后的有效内容
        lines = output.split("\n")
        result_lines = []
        in_result = False
        for line in lines:
            if line.strip() == "codex":
                in_result = True
                continue
            if in_result and line.strip().startswith("tokens used"):
                break
            if in_result:
                result_lines.append(line)
        result = "\n".join(result_lines).strip()
        return result if result else (output if output else "[Codex CLI 无输出]")
    except subprocess.TimeoutExpired:
        return "[Codex CLI 超时]"
    except Exception as e:
        return f"[Codex CLI 错误] {e}"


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


def _call_deepseek_api(system_prompt, user_prompt, api_key, temperature):
    """DeepSeek API 考官"""
    url = "https://api.deepseek.com/chat/completions"
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_prompt})
    body = {
        "model": "deepseek-chat",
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
        return f"[DeepSeek API 错误] {e}"


# ===== 考官评分规则上传 =====

@app.route("/upload_judge_rules", methods=["POST"])
def upload_judge_rules():
    """上传自定义评分规则（md/json）"""
    if "file" not in request.files:
        return jsonify({"error": "未选择文件"}), 400

    f = request.files["file"]
    ext = Path(f.filename).suffix.lower()
    if ext not in (".md", ".json", ".txt"):
        return jsonify({"error": f"仅支持 md/json/txt 格式"}), 400

    content = f.read().decode("utf-8", errors="replace")

    # JSON 格式提取规则文本
    if ext == ".json":
        try:
            data = json.loads(content)
            if isinstance(data, dict):
                content = json.dumps(data, ensure_ascii=False, indent=2)
            elif isinstance(data, list):
                content = "\n".join(json.dumps(item, ensure_ascii=False) for item in data)
        except json.JSONDecodeError:
            pass

    JUDGE_CONFIG["custom_rules"] = content
    JUDGE_CONFIG["rules_filename"] = f.filename

    return jsonify({
        "ok": True,
        "filename": f.filename,
        "char_count": len(content),
        "preview": content[:300],
    })


@app.route("/judge_rules/clear", methods=["POST"])
def clear_judge_rules():
    """清除自定义评分规则"""
    JUDGE_CONFIG["custom_rules"] = ""
    JUDGE_CONFIG["rules_filename"] = ""
    return jsonify({"ok": True})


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
    # 注入自定义评分规则
    if JUDGE_CONFIG["custom_rules"]:
        system_prompt += f"\n\n【自定义评分规则】\n{JUDGE_CONFIG['custom_rules'][:2000]}"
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

    all_results = _call_all_judges(system_prompt, user_prompt)

    parsed_results = {}
    for judge_model, raw_result in all_results.items():
        try:
            s = raw_result.index("{")
            e = raw_result.rindex("}") + 1
            parsed_results[judge_model] = json.loads(raw_result[s:e])
        except (ValueError, json.JSONDecodeError):
            parsed_results[judge_model] = {"raw": raw_result, "error": True}

    return jsonify({
        "ok": True,
        "judges": parsed_results,
        "judge_models": JUDGE_CONFIG["models"],
    })


# ===== 批量导出测试数据 =====

@app.route("/export_data", methods=["GET"])
def export_data():
    """批量导出所有历史对比数据为 JSON"""
    files = sorted(HISTORY_DIR.glob("*.json"), key=os.path.getmtime, reverse=True)
    all_records = []
    for f in files:
        try:
            record = json.loads(f.read_text(encoding="utf-8"))
            all_records.append(record)
        except Exception:
            pass

    export = {
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(all_records),
        "records": all_records,
    }
    return Response(
        json.dumps(export, ensure_ascii=False, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": f"attachment; filename=export_{time.strftime('%Y%m%d_%H%M%S')}.json"}
    )


# ===== 知识文件上传 =====
import html as html_mod
import re

UPLOAD_DIR = Path(__file__).parent / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

# 当前加载的知识文本（内存缓存）
loaded_knowledge = {"text": "", "filename": ""}


def _extract_text_from_html(content):
    """从 HTML 提取纯文本"""
    text = re.sub(r'<script[^>]*>.*?</script>', '', content, flags=re.DOTALL)
    text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = html_mod.unescape(text)
    return re.sub(r'\s+', ' ', text).strip()


def _extract_text_from_pdf(filepath):
    """从 PDF 提取文本（需要 PyPDF2 或 pdfplumber）"""
    try:
        import pdfplumber
        text_parts = []
        with pdfplumber.open(filepath) as pdf:
            for page in pdf.pages:
                t = page.extract_text()
                if t:
                    text_parts.append(t)
        return "\n".join(text_parts)
    except ImportError:
        try:
            from PyPDF2 import PdfReader
            reader = PdfReader(filepath)
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        except ImportError:
            return "[PDF 解析需要安装 pdfplumber 或 PyPDF2: pip install pdfplumber]"


def _extract_text_from_csv(filepath):
    """从 CSV 提取文本"""
    import csv
    rows = []
    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f)
        for i, row in enumerate(reader):
            rows.append(" | ".join(row))
            if i > 500:
                rows.append(f"... (共 {i}+ 行，已截断)")
                break
    return "\n".join(rows)


def _extract_text_from_excel(filepath):
    """从 Excel 提取文本（需要 openpyxl）"""
    try:
        import openpyxl
        wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
        parts = []
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            parts.append(f"=== {sheet_name} ===")
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                parts.append(" | ".join(str(c) if c is not None else "" for c in row))
                if i > 500:
                    parts.append("... (已截断)")
                    break
        wb.close()
        return "\n".join(parts)
    except ImportError:
        return "[Excel 解析需要安装 openpyxl: pip install openpyxl]"


def _extract_text_from_sqlite(filepath):
    """从 SQLite 数据库提取表结构和数据摘要"""
    import sqlite3
    try:
        conn = sqlite3.connect(filepath)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cursor.fetchall()]
        parts = [f"数据库包含 {len(tables)} 张表: {', '.join(tables)}"]
        for table in tables[:10]:
            cursor.execute(f"SELECT COUNT(*) FROM [{table}]")
            count = cursor.fetchone()[0]
            cursor.execute(f"PRAGMA table_info([{table}])")
            columns = [row[1] for row in cursor.fetchall()]
            parts.append(f"\n=== {table} ({count} 行) ===")
            parts.append(f"字段: {', '.join(columns)}")
            cursor.execute(f"SELECT * FROM [{table}] LIMIT 20")
            rows = cursor.fetchall()
            for row in rows:
                parts.append(" | ".join(str(c) if c is not None else "" for c in row))
            if count > 20:
                parts.append(f"... (仅显示前 20 行，共 {count} 行)")
        conn.close()
        return "\n".join(parts)
    except Exception as e:
        return f"[数据库解析错误] {e}"


@app.route("/upload_knowledge", methods=["POST"])
def upload_knowledge():
    """上传知识文件（md/txt/html/pdf/json），提取文本作为教学参考"""
    if "file" not in request.files:
        return jsonify({"error": "未选择文件"}), 400

    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "文件名为空"}), 400

    ext = Path(f.filename).suffix.lower()
    allowed = {".md", ".txt", ".html", ".htm", ".pdf", ".json", ".csv", ".xlsx", ".xls", ".db", ".sqlite", ".sqlite3"}
    if ext not in allowed:
        return jsonify({"error": f"不支持的格式: {ext}，支持 md/txt/html/pdf/json/csv/xlsx/db"}), 400

    # 保存文件
    safe_name = f"{int(time.time())}_{f.filename}"
    filepath = UPLOAD_DIR / safe_name
    f.save(str(filepath))

    # 提取文本
    try:
        if ext == ".pdf":
            text = _extract_text_from_pdf(str(filepath))
        elif ext in (".html", ".htm"):
            raw = filepath.read_text(encoding="utf-8", errors="replace")
            text = _extract_text_from_html(raw)
        elif ext == ".json":
            raw = filepath.read_text(encoding="utf-8", errors="replace")
            data = json.loads(raw)
            if isinstance(data, list):
                text = "\n\n".join(json.dumps(item, ensure_ascii=False, indent=1) if isinstance(item, dict) else str(item) for item in data)
            elif isinstance(data, dict):
                text = json.dumps(data, ensure_ascii=False, indent=2)
            else:
                text = str(data)
        elif ext == ".csv":
            text = _extract_text_from_csv(str(filepath))
        elif ext in (".xlsx", ".xls"):
            text = _extract_text_from_excel(str(filepath))
        elif ext in (".db", ".sqlite", ".sqlite3"):
            text = _extract_text_from_sqlite(str(filepath))
        else:
            text = filepath.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return jsonify({"error": f"文件解析失败: {e}"}), 500

    # 缓存到内存
    loaded_knowledge["text"] = text
    loaded_knowledge["filename"] = f.filename

    return jsonify({
        "ok": True,
        "filename": f.filename,
        "char_count": len(text),
        "preview": text[:300] + ("..." if len(text) > 300 else ""),
    })


@app.route("/knowledge", methods=["GET"])
def get_knowledge():
    """获取当前加载的知识文本"""
    return jsonify({
        "filename": loaded_knowledge["filename"],
        "char_count": len(loaded_knowledge["text"]),
        "text": loaded_knowledge["text"][:500],
    })


@app.route("/knowledge/clear", methods=["POST"])
def clear_knowledge():
    """清除已加载的知识"""
    loaded_knowledge["text"] = ""
    loaded_knowledge["filename"] = ""
    return jsonify({"ok": True})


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
