"""
考官系统：通用 HTTP LLM API 调用器 + CLI 调用
"""
import json
import subprocess
import threading
import urllib.request
from pathlib import Path

from config import CLAUDE_CMD, CLAUDE_MODEL, CODEX_CMD, JUDGE_CONFIG


def _call_http_llm_api(url, api_key, model_id, messages, temperature,
                       auth_header_name="Authorization", auth_prefix="Bearer",
                       response_path=None, extra_headers=None, extra_body=None):
    """
    通用 HTTP LLM API 调用器，替代重复的 _call_anthropic/_call_openai/_call_deepseek。

    参数:
        url: API 端点
        api_key: API 密钥
        model_id: 模型 ID
        messages: [{"role": ..., "content": ...}] 消息列表
        temperature: 温度
        auth_header_name: 认证 header 名（默认 "Authorization"，Anthropic 用 "x-api-key"）
        auth_prefix: 认证前缀（默认 "Bearer"，Anthropic 用 ""）
        response_path: 自定义响应提取路径（None 则走 OpenAI 格式）
        extra_headers: 额外请求头
        extra_body: 额外请求体字段
    """
    body = {
        "model": model_id,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": 1024,
    }
    if extra_body:
        body.update(extra_body)

    payload = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        if auth_prefix:
            headers[auth_header_name] = f"{auth_prefix} {api_key}"
        else:
            headers[auth_header_name] = api_key
    if extra_headers:
        headers.update(extra_headers)

    try:
        req = urllib.request.Request(url, data=payload, headers=headers)
        resp = urllib.request.urlopen(req, timeout=120)
        data = json.loads(resp.read().decode("utf-8"))

        if response_path == "anthropic":
            # Anthropic 格式：data.content[0].text
            return data.get("content", [{}])[0].get("text", "")
        else:
            # OpenAI 兼容格式：data.choices[0].message.content
            return data.get("choices", [{}])[0].get("message", {}).get("content", "")
    except Exception as e:
        return f"[API 错误] {e}"


def _call_gemini_api(system_prompt, user_prompt, api_key, temperature):
    """Google Gemini API 考官（请求格式完全不同，单独处理）"""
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


def _call_judge_one(model, system_prompt, user_prompt):
    """调用单个考官模型（Claude/GPT 默认走 CLI OAuth 模式）"""
    temp = JUDGE_CONFIG["temperature"]

    if model == "claude":
        api_key = JUDGE_CONFIG["api_keys"].get("ANTHROPIC_API_KEY", "")
        if api_key:
            # Anthropic API：特殊 header + 特殊请求体
            messages = [{"role": "user", "content": user_prompt}]
            extra_body = {}
            if system_prompt:
                extra_body["system"] = system_prompt
            return _call_http_llm_api(
                url="https://api.anthropic.com/v1/messages",
                api_key=api_key,
                model_id="claude-sonnet-4-20250514",
                messages=messages,
                temperature=temp,
                auth_header_name="x-api-key",
                auth_prefix="",
                response_path="anthropic",
                extra_headers={"anthropic-version": "2023-06-01"},
                extra_body=extra_body,
            )
        else:
            return _call_claude_cli_judge(system_prompt, user_prompt)

    elif model == "gpt":
        api_key = JUDGE_CONFIG["api_keys"].get("OPENAI_API_KEY", "")
        if api_key:
            messages = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": user_prompt})
            return _call_http_llm_api(
                url="https://api.openai.com/v1/chat/completions",
                api_key=api_key,
                model_id="gpt-4o",
                messages=messages,
                temperature=temp,
            )
        else:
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
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})
        return _call_http_llm_api(
            url="https://api.deepseek.com/chat/completions",
            api_key=api_key,
            model_id="deepseek-chat",
            messages=messages,
            temperature=temp,
        )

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
