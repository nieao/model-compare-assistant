"""
核心路由：首页、对话、对比、生成、评分、历史
"""
import json
import os
import queue
import time
import uuid
import urllib.request

from flask import request, jsonify, Response, stream_with_context, send_from_directory

from config import OLLAMA_URL, HISTORY_DIR, MODELS, build_system_prompt, build_user_prompt
from models import _start_model_thread


def register_routes(app):
    """注册核心路由"""

    @app.route("/")
    def index():
        return send_from_directory("static", "index.html")

    @app.route("/set_keys", methods=["POST"])
    def set_keys():
        data = request.json or {}
        for key, value in data.items():
            if value and key in ("DASHSCOPE_API_KEY", "MINIMAX_API_KEY"):
                os.environ[key] = value
        return jsonify({"ok": True})

    @app.route("/chat", methods=["POST"])
    def chat():
        data = request.json or {}
        messages = data.get("messages", [])
        model_key = data.get("model", "gemma4")
        temperature = max(0.0, min(2.0, data.get("temperature", 0.7)))

        if not messages:
            return jsonify({"error": "缺少 messages"}), 400
        model_info = MODELS.get(model_key)
        if not model_info:
            return jsonify({"error": f"未知模型: {model_key}"}), 400

        if model_info["type"] == "ollama":
            payload = json.dumps({
                "model": model_info["model_id"], "messages": messages,
                "stream": True, "think": False,
                "options": {"num_predict": 1000, "temperature": temperature},
            }).encode("utf-8")

            def gen():
                try:
                    req = urllib.request.Request(OLLAMA_URL, data=payload, headers={"Content-Type": "application/json; charset=utf-8"})
                    resp = urllib.request.urlopen(req, timeout=180)
                    for line in resp:
                        chunk = json.loads(line.decode("utf-8"))
                        c = chunk.get("message", {}).get("content", "")
                        if c:
                            yield f"data: {json.dumps({'text': c}, ensure_ascii=False)}\n\n"
                        if chunk.get("done"):
                            yield f"data: {json.dumps({'done': True})}\n\n"
                            break
                except Exception as e:
                    yield f"data: {json.dumps({'error': str(e)})}\n\n"

            return Response(stream_with_context(gen()), mimetype="text/event-stream",
                            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

        elif model_info["type"] == "claude":
            sys_msg, user_text = "", ""
            for msg in messages:
                if msg["role"] == "system":
                    sys_msg = msg["content"]
                else:
                    prefix = "用户" if msg["role"] == "user" else "助手"
                    user_text += f"【{prefix}】：{msg['content']}\n\n"
            rq = queue.Queue()
            _start_model_thread(model_key, sys_msg, user_text, rq, temperature)

            def gen():
                while True:
                    try:
                        _, chunk = rq.get(timeout=180)
                        yield f"data: {json.dumps({k: v for k, v in chunk.items() if k != 'full_text'}, ensure_ascii=False)}\n\n"
                        if chunk.get("done"):
                            break
                    except queue.Empty:
                        yield f"data: {json.dumps({'error': '超时'})}\n\n"
                        break

            return Response(stream_with_context(gen()), mimetype="text/event-stream",
                            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

        elif model_info["type"] == "openai_compat":
            api_key_env = model_info.get("api_key_env", "")
            api_key = os.environ.get(api_key_env, "") if api_key_env else ""
            if not api_key and api_key_env:
                return jsonify({"error": f"缺少 API Key: {api_key_env}"}), 400
            base_url = model_info["base_url"].rstrip("/")
            url = f"{base_url}/chat/completions"
            body = {"model": model_info["model_id"], "messages": messages, "stream": True, "temperature": temperature, "max_tokens": 1000}
            body.update(model_info.get("extra_body", {}))
            payload = json.dumps(body).encode("utf-8")
            hdrs = {"Content-Type": "application/json; charset=utf-8"}
            if api_key:
                hdrs["Authorization"] = f"Bearer {api_key}"

            def gen():
                try:
                    req = urllib.request.Request(url, data=payload, headers=hdrs)
                    resp = urllib.request.urlopen(req, timeout=180)
                    for raw in resp:
                        line = raw.decode("utf-8").strip()
                        if not line.startswith("data: "):
                            continue
                        ds = line[6:]
                        if ds == "[DONE]":
                            yield f"data: {json.dumps({'done': True})}\n\n"
                            break
                        try:
                            c = json.loads(ds).get("choices", [{}])[0].get("delta", {}).get("content", "")
                            if c:
                                yield f"data: {json.dumps({'text': c}, ensure_ascii=False)}\n\n"
                        except json.JSONDecodeError:
                            continue
                except Exception as e:
                    yield f"data: {json.dumps({'error': str(e)})}\n\n"

            return Response(stream_with_context(gen()), mimetype="text/event-stream",
                            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

        return jsonify({"error": "不支持的模型类型"}), 400

    @app.route("/compare", methods=["POST"])
    def compare():
        data = request.json or {}
        topic, question = data.get("topic", ""), data.get("question", "")
        mode, level = data.get("mode", "explain"), max(1, min(7, data.get("level", 4)))
        knowledge = data.get("knowledge", "")
        model_a, model_b = data.get("model_a", "gemma4"), data.get("model_b", "qwen")
        temperature = max(0.0, min(2.0, data.get("temperature", 0.7)))

        if not question and not topic:
            return jsonify({"error": "请输入主题或问题"}), 400

        system_prompt = build_system_prompt(mode, level)
        user_prompt = build_user_prompt(topic, question, knowledge)
        cid = str(uuid.uuid4())[:8]
        rq = queue.Queue()
        _start_model_thread(model_a, system_prompt, user_prompt, rq, temperature)
        _start_model_thread(model_b, system_prompt, user_prompt, rq, temperature)

        def gen():
            done_count, results = 0, {}
            while done_count < 2:
                try:
                    mk, chunk = rq.get(timeout=180)
                    yield f"data: {json.dumps({'model': mk, **chunk}, ensure_ascii=False)}\n\n"
                    if chunk.get("done"):
                        done_count += 1
                        results[mk] = chunk
                except queue.Empty:
                    yield f"data: {json.dumps({'error': '超时'})}\n\n"
                    break
            record = {"id": cid, "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                      "topic": topic, "question": question, "mode": mode, "level": level,
                      "model_a": model_a, "model_b": model_b, "results": results}
            try:
                (HISTORY_DIR / f"{cid}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass
            yield f"data: {json.dumps({'all_done': True, 'comparison_id': cid})}\n\n"

        return Response(stream_with_context(gen()), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.route("/generate", methods=["POST"])
    def generate():
        data = request.json or {}
        topic, question = data.get("topic", ""), data.get("question", "")
        mode, level = data.get("mode", "explain"), max(1, min(7, data.get("level", 4)))
        knowledge, model_key = data.get("knowledge", ""), data.get("model", "gemma4")
        temperature = max(0.0, min(2.0, data.get("temperature", 0.7)))

        if not question and not topic:
            return jsonify({"error": "请输入主题或问题"}), 400

        system_prompt = build_system_prompt(mode, level)
        user_prompt = build_user_prompt(topic, question, knowledge)
        rq = queue.Queue()
        _start_model_thread(model_key, system_prompt, user_prompt, rq, temperature)

        def gen():
            while True:
                try:
                    mk, chunk = rq.get(timeout=180)
                    yield f"data: {json.dumps({'model': mk, **chunk}, ensure_ascii=False)}\n\n"
                    if chunk.get("done"):
                        break
                except queue.Empty:
                    yield f"data: {json.dumps({'error': '超时'})}\n\n"
                    break

        return Response(stream_with_context(gen()), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.route("/rate", methods=["POST"])
    def rate():
        data = request.json or {}
        cid = data.get("comparison_id")
        if not cid:
            return jsonify({"error": "缺少 comparison_id"}), 400
        fp = HISTORY_DIR / f"{cid}.json"
        record = json.loads(fp.read_text(encoding="utf-8")) if fp.exists() else {"id": cid}
        record["rating"] = {"winner": data.get("winner", ""), "scores": data.get("scores", {}),
                            "rated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        fp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify({"ok": True})

    @app.route("/history", methods=["GET"])
    def history():
        files = sorted(HISTORY_DIR.glob("*.json"), key=os.path.getmtime, reverse=True)
        page, per_page = max(1, request.args.get("page", 1, type=int)), 20
        start = (page - 1) * per_page
        items = []
        for f in files[start:start + per_page]:
            try:
                r = json.loads(f.read_text(encoding="utf-8"))
                items.append({k: r.get(k) for k in ("id", "timestamp", "topic", "question", "mode", "model_a", "model_b")})
                items[-1]["winner"] = r.get("rating", {}).get("winner", "")
            except Exception:
                pass
        stats = {}
        for f in files:
            try:
                w = json.loads(f.read_text(encoding="utf-8")).get("rating", {}).get("winner", "")
                if w and w != "tie":
                    stats[w] = stats.get(w, 0) + 1
            except Exception:
                pass
        return jsonify({"items": items, "total": len(files), "stats": stats})
