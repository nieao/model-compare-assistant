"""
管理类路由：考官配置、评分规则、知识管理、数据导出、健康检查、模型列表
"""
import json
import os
import time
import urllib.request
from pathlib import Path

from flask import request, jsonify, Response

from config import (
    OLLAMA_BASE, LMSTUDIO_URL, CLAUDE_MODEL,
    HISTORY_DIR, UPLOAD_DIR, MODELS, JUDGE_CONFIG, judge_lock,
)
from models import _discover_lmstudio_models
from judges import _call_all_judges
from parsers import extract_text
from knowledge import get_knowledge_text, set_knowledge, clear_knowledge_data


def register_admin_routes(app):
    """注册管理类路由"""

    # ===== 考官配置 =====

    @app.route("/judge_config", methods=["GET"])
    def get_judge_config():
        return jsonify({
            "models": JUDGE_CONFIG["models"],
            "temperature": JUDGE_CONFIG["temperature"],
            "has_keys": {
                "claude": True,
                "gpt": True,
                "gemini": bool(JUDGE_CONFIG["api_keys"].get("GEMINI_API_KEY")),
                "deepseek": bool(JUDGE_CONFIG["api_keys"].get("DEEPSEEK_API_KEY")),
            },
            "custom_rules": bool(JUDGE_CONFIG["custom_rules"]),
            "rules_filename": JUDGE_CONFIG["rules_filename"],
        })

    @app.route("/judge_config", methods=["POST"])
    def set_judge_config():
        data = request.json or {}
        with judge_lock:
            if "models" in data:
                valid = [m for m in data["models"] if m in ("claude", "gpt", "gemini", "deepseek")]
                if valid:
                    JUDGE_CONFIG["models"] = valid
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

    # ===== 评分规则 =====

    @app.route("/upload_judge_rules", methods=["POST"])
    def upload_judge_rules():
        if "file" not in request.files:
            return jsonify({"error": "未选择文件"}), 400
        f = request.files["file"]
        ext = Path(f.filename).suffix.lower()
        if ext not in (".md", ".json", ".txt"):
            return jsonify({"error": "仅支持 md/json/txt 格式"}), 400

        content = f.read().decode("utf-8", errors="replace")
        if ext == ".json":
            try:
                data = json.loads(content)
                if isinstance(data, dict):
                    content = json.dumps(data, ensure_ascii=False, indent=2)
                elif isinstance(data, list):
                    content = "\n".join(json.dumps(item, ensure_ascii=False) for item in data)
            except json.JSONDecodeError:
                pass

        with judge_lock:
            JUDGE_CONFIG["custom_rules"] = content
            JUDGE_CONFIG["rules_filename"] = f.filename

        return jsonify({"ok": True, "filename": f.filename, "char_count": len(content), "preview": content[:300]})

    @app.route("/judge_rules/clear", methods=["POST"])
    def clear_judge_rules():
        with judge_lock:
            JUDGE_CONFIG["custom_rules"] = ""
            JUDGE_CONFIG["rules_filename"] = ""
        return jsonify({"ok": True})

    # ===== 考官评判 =====

    @app.route("/judge", methods=["POST"])
    def judge():
        data = request.json or {}
        topic = data.get("topic", "")
        question = data.get("question", "")
        response_a = data.get("response_a", "")
        response_b = data.get("response_b", "")
        model_a_name = data.get("model_a_name", "模型A")
        model_b_name = data.get("model_b_name", "模型B")

        system_prompt = "你是专业的AI模型评测专家。比较两个模型的回答质量，给出客观评判。"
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

        return jsonify({"ok": True, "judges": parsed_results, "judge_models": JUDGE_CONFIG["models"]})

    # ===== 数据导出 =====

    @app.route("/export_data", methods=["GET"])
    def export_data():
        files = sorted(HISTORY_DIR.glob("*.json"), key=os.path.getmtime, reverse=True)
        all_records = []
        for f in files:
            try:
                all_records.append(json.loads(f.read_text(encoding="utf-8")))
            except Exception:
                pass
        export = {"exported_at": time.strftime("%Y-%m-%d %H:%M:%S"), "total": len(all_records), "records": all_records}
        return Response(
            json.dumps(export, ensure_ascii=False, indent=2),
            mimetype="application/json",
            headers={"Content-Disposition": f"attachment; filename=export_{time.strftime('%Y%m%d_%H%M%S')}.json"},
        )

    # ===== 知识文件 =====

    @app.route("/upload_knowledge", methods=["POST"])
    def upload_knowledge():
        if "file" not in request.files:
            return jsonify({"error": "未选择文件"}), 400
        f = request.files["file"]
        if not f.filename:
            return jsonify({"error": "文件名为空"}), 400

        ext = Path(f.filename).suffix.lower()
        allowed = {".md", ".txt", ".html", ".htm", ".pdf", ".json", ".csv", ".xlsx", ".xls", ".db", ".sqlite", ".sqlite3"}
        if ext not in allowed:
            return jsonify({"error": f"不支持的格式: {ext}"}), 400

        safe_name = f"{int(time.time())}_{f.filename}"
        filepath = UPLOAD_DIR / safe_name
        f.save(str(filepath))

        try:
            text = extract_text(filepath, ext)
        except Exception as e:
            return jsonify({"error": f"文件解析失败: {e}"}), 500

        set_knowledge(text, f.filename)
        return jsonify({"ok": True, "filename": f.filename, "char_count": len(text),
                        "preview": text[:300] + ("..." if len(text) > 300 else "")})

    @app.route("/knowledge", methods=["GET"])
    def get_knowledge():
        return jsonify(get_knowledge_text())

    @app.route("/knowledge/clear", methods=["POST"])
    def clear_knowledge():
        clear_knowledge_data()
        return jsonify({"ok": True})

    # ===== 健康检查与模型列表 =====

    @app.route("/health", methods=["GET"])
    def health():
        status = {}
        try:
            req = urllib.request.Request(f"{OLLAMA_BASE}/api/tags")
            resp = urllib.request.urlopen(req, timeout=5)
            tags = json.loads(resp.read().decode("utf-8"))
            status["ollama"] = {"ok": True, "models": [m["name"] for m in tags.get("models", [])]}
        except Exception as e:
            status["ollama"] = {"ok": False, "error": str(e)}
        try:
            req = urllib.request.Request(f"{LMSTUDIO_URL}/v1/models")
            resp = urllib.request.urlopen(req, timeout=3)
            data = json.loads(resp.read().decode("utf-8"))
            status["lmstudio"] = {"ok": True, "models": [m["id"] for m in data.get("data", [])]}
        except Exception:
            status["lmstudio"] = {"ok": False}
        return jsonify(status)

    @app.route("/models", methods=["GET"])
    def list_models():
        result = dict(MODELS)
        try:
            req = urllib.request.Request(f"{OLLAMA_BASE}/api/tags")
            resp = urllib.request.urlopen(req, timeout=5)
            tags = json.loads(resp.read().decode("utf-8"))
            for m in tags.get("models", []):
                name = m["name"]
                if "embed" in name.lower():
                    continue
                key = name.replace(":", "_").replace("/", "_").replace(".", "_")
                if key not in result and not any(v["model_id"] == name for v in result.values()):
                    result[key] = {"name": name, "type": "ollama", "model_id": name}
        except Exception:
            pass
        for k, v in _discover_lmstudio_models().items():
            if k not in result:
                result[k] = v
        if "claude" not in result:
            result["claude"] = {"name": "Claude Sonnet", "type": "claude", "model_id": CLAUDE_MODEL}
        return jsonify(result)
