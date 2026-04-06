"""
模型注册表、流式调用函数
"""
import json
import os
import subprocess
import time
import threading
import urllib.request

from config import (
    OLLAMA_URL, LMSTUDIO_URL, CLAUDE_CMD, CLAUDE_MODEL, MODELS,
)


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
                "api_key_env": "",
                "extra_body": {},
                "_lmstudio": True,
            }
        return models
    except Exception:
        return {}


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
    extra = model_info.get("extra_body", {})
    body.update(extra)

    payload = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    # 修复：无 API Key 时不加 Authorization header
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
