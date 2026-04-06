"""
自动化批量测试脚本
- 生成前沿概念测试题（由 Claude CLI 出题）
- 灌入多模型并行生成
- 双评委评判（Claude CLI + OpenAI Codex API）
- 输出 HTML 报告
"""
import json
import os
import platform
import subprocess
import time
import uuid
import urllib.request
import concurrent.futures
from pathlib import Path

# ===== 跨平台命令检测 =====
IS_WINDOWS = platform.system() == "Windows"

# ===== 配置 =====
SERVER_URL = "http://localhost:8100"
CLAUDE_CMD = "claude.cmd" if IS_WINDOWS else "claude"
CLAUDE_MODEL = "sonnet"
CODEX_CMD = "npx.cmd" if IS_WINDOWS else "npx"
CODEX_ARGS = ["@openai/codex", "exec", "--skip-git-repo-check"]
REPORT_DIR = Path(__file__).parent / "reports"
REPORT_DIR.mkdir(exist_ok=True)

# 测试模型列表（按需调整）
TEST_MODELS = ["gemma4", "qwen"]

# 测试模式
TEST_MODES = ["explain", "example", "quiz"]

# 测试难度
TEST_LEVELS = [3, 5, 7]


def call_claude_cli(system_prompt, user_prompt, model=None):
    """调用 Claude CLI"""
    m = model or CLAUDE_MODEL
    cmd = [CLAUDE_CMD, "-p", "--model", m, "--output-format", "text"]
    if system_prompt:
        cmd.extend(["--system-prompt", system_prompt])
    try:
        proc = subprocess.run(
            cmd, input=user_prompt.encode("utf-8"),
            capture_output=True, timeout=120
        )
        if proc.returncode != 0:
            return f"[Claude CLI 错误] {proc.stderr.decode('utf-8', errors='replace')}"
        return proc.stdout.decode("utf-8").strip()
    except Exception as e:
        return f"[异常] {e}"


def call_codex_cli(system_prompt, user_prompt):
    """调用 Codex CLI (GPT-5.4) 作为评委"""
    # 将 system_prompt 和 user_prompt 合并为一个 prompt
    full_prompt = ""
    if system_prompt:
        full_prompt += f"[系统指令]\n{system_prompt}\n\n"
    full_prompt += f"[任务]\n{user_prompt}"

    try:
        proc = subprocess.run(
            [CODEX_CMD, "@openai/codex", "exec", "--skip-git-repo-check", full_prompt],
            capture_output=True, timeout=120,
            cwd=str(Path(__file__).parent),
        )
        output = proc.stdout.decode("utf-8", errors="replace").strip()
        # 提取 codex 回复部分（最后一段有效内容）
        # Codex exec 输出包含 header 信息，我们需要提取实际回复
        lines = output.split("\n")
        # 找到 "codex" 标记后的内容
        result_lines = []
        in_result = False
        for line in lines:
            if line.strip() == "codex":
                in_result = True
                continue
            if in_result and line.startswith("tokens used"):
                break
            if in_result and not line.startswith("exec"):
                result_lines.append(line)

        result = "\n".join(result_lines).strip()
        return result if result else output
    except subprocess.TimeoutExpired:
        return "[Codex CLI 超时]"
    except Exception as e:
        return f"[Codex CLI 错误] {e}"


def generate_questions(count=10):
    """用 Claude CLI 生成前沿概念测试题"""
    print(f"\n[1/4] 正在生成 {count} 道前沿概念测试题...")

    system = "你是一个教育测试出题专家。输出纯 JSON 数组，不要 markdown。"
    prompt = f"""请生成 {count} 道涵盖最新前沿概念的教学测试题，每题包含一个较新的知识概念。

要求：
- 涵盖 AI、量子计算、生物科技、新能源、航天、新材料、Web3 等前沿领域
- 每道题是一个知识概念，需要模型去解释
- 题目难度从入门到专业不等
- 概念要尽量新（2024-2025 年热门话题）

输出格式（纯 JSON 数组）：
[
  {{"topic": "概念名称", "question": "用通俗易懂的方式解释这个概念", "domain": "领域"}},
  ...
]

只输出 JSON，不要其他内容。"""

    result = call_claude_cli(system, prompt)

    # 解析 JSON
    try:
        # 尝试提取 JSON 部分
        start = result.index("[")
        end = result.rindex("]") + 1
        questions = json.loads(result[start:end])
        print(f"  生成了 {len(questions)} 道题")
        return questions
    except (json.JSONDecodeError, ValueError) as e:
        print(f"  JSON 解析失败: {e}")
        print(f"  原始输出: {result[:500]}")
        # 降级使用预设题目
        return get_fallback_questions()


def get_fallback_questions():
    """预设的前沿概念测试题"""
    return [
        {"topic": "Gemma 4 模型", "question": "Google 最新发布的 Gemma 4 模型有什么特点和创新之处", "domain": "AI"},
        {"topic": "Mixture of Experts", "question": "什么是 MoE 混合专家架构，它如何提升大模型效率", "domain": "AI"},
        {"topic": "量子纠错", "question": "什么是量子纠错码，为什么它对量子计算至关重要", "domain": "量子计算"},
        {"topic": "室温超导", "question": "解释室温超导体的原理和目前的研究进展", "domain": "新材料"},
        {"topic": "合成生物学", "question": "什么是合成生物学，它在医药和能源领域有哪些应用", "domain": "生物科技"},
        {"topic": "固态电池", "question": "固态电池相比锂离子电池有什么优势，目前发展到什么阶段", "domain": "新能源"},
        {"topic": "具身智能", "question": "什么是具身智能，它和传统AI有什么区别", "domain": "AI"},
        {"topic": "脑机接口 BCI", "question": "Neuralink 等脑机接口技术的最新进展和挑战", "domain": "生物科技"},
        {"topic": "World Model", "question": "什么是世界模型，它在AI领域的意义是什么", "domain": "AI"},
        {"topic": "可控核聚变", "question": "可控核聚变的最新进展，离商业化还有多远", "domain": "新能源"},
    ]


def run_model(question, model_key, mode="explain", level=5):
    """调用后端 /generate 接口获取模型回答"""
    url = f"{SERVER_URL}/generate"
    payload = json.dumps({
        "topic": question["topic"],
        "question": question["question"],
        "mode": mode,
        "level": level,
        "model": model_key,
        "temperature": 0.7,
    }).encode("utf-8")

    try:
        req = urllib.request.Request(
            url, data=payload,
            headers={"Content-Type": "application/json; charset=utf-8"}
        )
        resp = urllib.request.urlopen(req, timeout=180)
        full_text = ""
        time_ms = 0
        for line in resp:
            line_str = line.decode("utf-8").strip()
            if not line_str.startswith("data: "):
                continue
            try:
                evt = json.loads(line_str[6:])
                if evt.get("text"):
                    full_text += evt["text"]
                if evt.get("done"):
                    time_ms = evt.get("time_ms", 0)
            except json.JSONDecodeError:
                continue
        return {"text": full_text, "time_ms": time_ms, "char_count": len(full_text)}
    except Exception as e:
        return {"text": f"[错误] {e}", "time_ms": 0, "char_count": 0}


def judge_responses(question, responses):
    """双评委评判"""
    judge_system = """你是一个严格的教学内容评审专家。根据题目和两个模型的回答，给出评分和评价。

评分维度（每项 1-10 分）：
1. 准确性：内容是否正确，有无事实错误
2. 清晰度：解释是否通俗易懂
3. 深度：是否有足够的深度和见解
4. 实用性：是否对学习者有实际帮助

输出格式（纯 JSON，不要 markdown）：
{
  "model_a": {"accuracy": 8, "clarity": 7, "depth": 6, "usefulness": 7, "total": 28, "comment": "简短评语"},
  "model_b": {"accuracy": 9, "clarity": 8, "depth": 8, "usefulness": 8, "total": 33, "comment": "简短评语"},
  "winner": "model_b",
  "reason": "一句话总结为什么这个更好"
}"""

    model_names = list(responses.keys())
    judge_prompt = f"""【题目】{question['topic']} - {question['question']}

【模型 A ({model_names[0]}) 的回答】：
{responses[model_names[0]]['text'][:1000]}

【模型 B ({model_names[1]}) 的回答】：
{responses[model_names[1]]['text'][:1000]}

请评判并输出 JSON。"""

    results = {}

    # 评委1：Claude CLI
    print("    评委1 (Claude) 评判中...")
    claude_result = call_claude_cli(judge_system, judge_prompt)
    results["claude"] = parse_judge_result(claude_result, model_names)

    # 评委2：Codex CLI (GPT-5.4)
    print("    评委2 (Codex/GPT-5.4) 评判中...")
    codex_result = call_codex_cli(judge_system, judge_prompt)
    results["codex"] = parse_judge_result(codex_result, model_names)

    return results


def parse_judge_result(raw, model_names):
    """解析评委 JSON 结果"""
    try:
        start = raw.index("{")
        end = raw.rindex("}") + 1
        data = json.loads(raw[start:end])
        # 将 model_a/model_b 映射回实际模型名
        mapped = {}
        if "model_a" in data:
            mapped[model_names[0]] = data["model_a"]
        if "model_b" in data:
            mapped[model_names[1]] = data["model_b"]
        winner_key = data.get("winner", "")
        if winner_key == "model_a":
            mapped["winner"] = model_names[0]
        elif winner_key == "model_b":
            mapped["winner"] = model_names[1]
        else:
            mapped["winner"] = winner_key
        mapped["reason"] = data.get("reason", "")
        return mapped
    except (json.JSONDecodeError, ValueError):
        return {"raw": raw, "winner": "unknown", "reason": "解析失败"}


def generate_report(all_results, test_id):
    """生成 HTML 报告"""
    print("\n[4/4] 生成报告...")

    # 统计
    model_wins = {}
    model_scores = {}
    for r in all_results:
        for judge_name, judge_data in r.get("judges", {}).items():
            winner = judge_data.get("winner", "")
            if winner and winner != "unknown":
                model_wins[winner] = model_wins.get(winner, 0) + 1
            for model_key in TEST_MODELS:
                if model_key in judge_data and isinstance(judge_data[model_key], dict):
                    total = judge_data[model_key].get("total", 0)
                    if model_key not in model_scores:
                        model_scores[model_key] = []
                    model_scores[model_key].append(total)

    avg_scores = {k: round(sum(v) / len(v), 1) if v else 0 for k, v in model_scores.items()}

    # 生成 HTML
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>模型对比测试报告 - {test_id}</title>
<style>
:root {{ --warm: #c8a882; --cool: #82a8c8; --black: #1a1a1a; --white: #fafafa; --gray: #e8e8e8; }}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{ font-family: "Noto Sans SC", system-ui, sans-serif; background: var(--white); color: var(--black); padding: 48px 24px; max-width: 1000px; margin: 0 auto; }}
h1 {{ font-family: "Noto Serif SC", serif; font-size: 1.8rem; font-weight: 400; margin-bottom: 8px; }}
.tag {{ font-size: 0.68rem; letter-spacing: 0.35em; color: var(--warm); margin-bottom: 32px; display: block; }}
.stats {{ display: flex; gap: 24px; margin-bottom: 40px; }}
.stat {{ padding: 20px; border: 1px solid var(--gray); border-radius: 6px; text-align: center; flex: 1; }}
.stat-val {{ font-family: "Noto Serif SC", serif; font-size: 2rem; }}
.stat-label {{ font-size: 0.72rem; color: #888; letter-spacing: 0.15em; margin-top: 4px; }}
.result {{ border: 1px solid var(--gray); border-radius: 6px; margin-bottom: 16px; overflow: hidden; }}
.result-header {{ padding: 14px 20px; border-bottom: 1px solid var(--gray); display: flex; justify-content: space-between; align-items: center; }}
.result-topic {{ font-family: "Noto Serif SC", serif; font-size: 0.95rem; }}
.result-domain {{ font-size: 0.68rem; color: var(--warm); letter-spacing: 0.15em; }}
.result-body {{ display: grid; grid-template-columns: 1fr 1fr; }}
.result-col {{ padding: 16px 20px; }}
.result-col:first-child {{ border-right: 1px solid var(--gray); }}
.result-col h4 {{ font-size: 0.75rem; color: #888; letter-spacing: 0.1em; margin-bottom: 8px; }}
.result-text {{ font-size: 0.85rem; line-height: 1.7; color: #2d2d2d; }}
.result-meta {{ font-size: 0.7rem; color: #bbb; margin-top: 8px; }}
.result-judge {{ padding: 12px 20px; border-top: 1px solid var(--gray); background: rgba(0,0,0,0.01); font-size: 0.78rem; color: #555; }}
.winner {{ color: var(--warm); font-weight: 500; }}
</style>
</head>
<body>
<span class="tag">AUTO TEST REPORT</span>
<h1>模型对比测试报告</h1>
<p style="color:#888;font-size:0.82rem;margin-bottom:32px;">测试 ID: {test_id} | 时间: {time.strftime('%Y-%m-%d %H:%M')} | 题数: {len(all_results)}</p>

<div class="stats">"""

    for model_key in TEST_MODELS:
        wins = model_wins.get(model_key, 0)
        avg = avg_scores.get(model_key, 0)
        html += f"""
  <div class="stat">
    <div class="stat-val">{wins}</div>
    <div class="stat-label">{model_key.upper()} 胜场</div>
  </div>
  <div class="stat">
    <div class="stat-val">{avg}</div>
    <div class="stat-label">{model_key.upper()} 平均分</div>
  </div>"""

    html += "\n</div>\n"

    for i, r in enumerate(all_results):
        q = r["question"]
        resps = r["responses"]
        judges = r.get("judges", {})
        winner_text = ""
        for jname, jdata in judges.items():
            w = jdata.get("winner", "")
            if w:
                winner_text += f"{jname}: <span class='winner'>{w}</span> | "

        html += f"""
<div class="result">
  <div class="result-header">
    <span class="result-topic">#{i+1} {q['topic']}</span>
    <span class="result-domain">{q.get('domain', '')}</span>
  </div>
  <div class="result-body">"""

        for model_key in TEST_MODELS:
            resp = resps.get(model_key, {})
            text = resp.get("text", "-")[:500]
            ms = resp.get("time_ms", 0)
            chars = resp.get("char_count", 0)
            html += f"""
    <div class="result-col">
      <h4>{model_key.upper()}</h4>
      <div class="result-text">{text}</div>
      <div class="result-meta">耗时 {ms/1000:.1f}s | {chars} 字</div>
    </div>"""

        html += f"""
  </div>
  <div class="result-judge">评判: {winner_text}</div>
</div>"""

    html += """
</body>
</html>"""

    report_path = REPORT_DIR / f"report_{test_id}.html"
    report_path.write_text(html, encoding="utf-8")
    print(f"  报告已保存: {report_path}")
    return report_path


def run_auto_test(question_count=10, models=None):
    """主流程"""
    test_id = time.strftime("%Y%m%d_%H%M%S")
    models_to_test = models or TEST_MODELS

    print("=" * 50)
    print("  自动化模型对比测试")
    print(f"  模型: {', '.join(models_to_test)}")
    print(f"  题数: {question_count}")
    print("=" * 50)

    # 1. 生成题目
    questions = generate_questions(question_count)

    # 2. 跑模型
    print(f"\n[2/4] 运行模型测试（{len(questions)} 题 x {len(models_to_test)} 模型）...")
    all_results = []

    for i, q in enumerate(questions):
        print(f"\n  [{i+1}/{len(questions)}] {q['topic']}")
        responses = {}
        for model_key in models_to_test:
            print(f"    {model_key} 生成中...")
            resp = run_model(q, model_key, mode="explain", level=5)
            responses[model_key] = resp
            print(f"    {model_key}: {resp['char_count']} 字, {resp['time_ms']/1000:.1f}s")

        result = {"question": q, "responses": responses}
        all_results.append(result)

    # 3. 评委评判
    print(f"\n[3/4] 双评委评判中...")
    for i, r in enumerate(all_results):
        if len(models_to_test) >= 2:
            print(f"  [{i+1}/{len(all_results)}] {r['question']['topic']}")
            r["judges"] = judge_responses(r["question"], r["responses"])

    # 4. 生成报告
    report_path = generate_report(all_results, test_id)

    # 保存原始数据
    data_path = REPORT_DIR / f"data_{test_id}.json"
    data_path.write_text(json.dumps(all_results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  原始数据: {data_path}")

    print("\n" + "=" * 50)
    print("  测试完成！")
    print(f"  报告: {report_path}")
    print("=" * 50)

    return report_path


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="自动化模型对比测试")
    parser.add_argument("-n", "--count", type=int, default=10, help="题目数量")
    parser.add_argument("-m", "--models", nargs="+", default=None, help="测试模型列表")
    args = parser.parse_args()
    run_auto_test(args.count, args.models)
