# -*- coding: utf-8 -*-
"""快速重评：只用 Claude CLI，严格 JSON 输出"""
import json
import platform
import subprocess
import sys
import time
from pathlib import Path

IS_WINDOWS = platform.system() == "Windows"
REPORT_DIR = Path(__file__).parent / "reports"
CLAUDE_CMD = "claude.cmd" if IS_WINDOWS else "claude"


def judge_one(question, resp_a, resp_b, model_a, model_b):
    """Claude CLI 评判单题"""
    prompt = f"""你是教学内容评审专家。请评判以下两个模型的回答质量。

【题目】{question['topic']} - {question['question']}

【{model_a} 的回答】：
{resp_a[:800]}

【{model_b} 的回答】：
{resp_b[:800]}

请按以下4个维度各打1-10分，并选出获胜者。
只输出JSON，不要代码块标记，不要其他文字。
格式必须严格如下（所有key用英文）：
{{"a_accuracy":8,"a_clarity":7,"a_depth":6,"a_usefulness":7,"b_accuracy":9,"b_clarity":8,"b_depth":8,"b_usefulness":8,"winner":"{model_a}或{model_b}","reason":"一句话理由"}}"""

    try:
        proc = subprocess.run(
            [CLAUDE_CMD, "-p", "--model", "sonnet", "--output-format", "text"],
            input=prompt.encode("utf-8"),
            capture_output=True, timeout=60
        )
        raw = proc.stdout.decode("utf-8").strip()
        # 提取 JSON
        start = raw.index("{")
        end = raw.rindex("}") + 1
        data = json.loads(raw[start:end])
        return data
    except Exception as e:
        print(f"    [错误] {e}")
        return None


def main():
    data_path = Path(sys.argv[1]) if len(sys.argv) > 1 else sorted(REPORT_DIR.glob("data_*.json"), key=lambda f: f.stat().st_mtime, reverse=True)[0]
    print(f"加载: {data_path}")
    results = json.loads(data_path.read_text(encoding="utf-8"))

    models = []
    for r in results:
        for m in r.get("responses", {}).keys():
            if m not in models:
                models.append(m)

    print(f"模型: {models}, 题数: {len(results)}")
    m_a, m_b = models[0], models[1]

    for i, r in enumerate(results):
        q = r["question"]
        resp_a = r["responses"].get(m_a, {}).get("text", "")
        resp_b = r["responses"].get(m_b, {}).get("text", "")
        print(f"[{i+1}/{len(results)}] {q['topic']}...")

        data = judge_one(q, resp_a, resp_b, m_a, m_b)
        if data:
            r["judges"] = {
                "claude": {
                    m_a: {
                        "accuracy": data.get("a_accuracy", 0),
                        "clarity": data.get("a_clarity", 0),
                        "depth": data.get("a_depth", 0),
                        "usefulness": data.get("a_usefulness", 0),
                        "total": data.get("a_accuracy", 0) + data.get("a_clarity", 0) + data.get("a_depth", 0) + data.get("a_usefulness", 0),
                    },
                    m_b: {
                        "accuracy": data.get("b_accuracy", 0),
                        "clarity": data.get("b_clarity", 0),
                        "depth": data.get("b_depth", 0),
                        "usefulness": data.get("b_usefulness", 0),
                        "total": data.get("b_accuracy", 0) + data.get("b_clarity", 0) + data.get("b_depth", 0) + data.get("b_usefulness", 0),
                    },
                    "winner": data.get("winner", ""),
                    "reason": data.get("reason", ""),
                }
            }
            w = data.get("winner", "?")
            print(f"  -> {w} ({data.get('reason', '')[:50]})")
        else:
            r["judges"] = {}

    # 保存
    data_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n数据已更新: {data_path}")


if __name__ == "__main__":
    main()
