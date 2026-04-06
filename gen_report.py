# -*- coding: utf-8 -*-
"""
从 auto_test 的原始 JSON 数据生成详细 HTML 图表报告 + 飞书多维表格导入
用法：python gen_report.py reports/data_XXXXX.json
"""
import json
import sys
import time
from pathlib import Path

REPORT_DIR = Path(__file__).parent / "reports"


def load_data(json_path):
    return json.loads(Path(json_path).read_text(encoding="utf-8"))


def extract_stats(results, models):
    """提取统计数据"""
    # 每题每模型的四维度分数（两位评委取平均）
    dim_keys = ["accuracy", "clarity", "depth", "usefulness"]
    per_question = []  # [{topic, domain, model_scores: {model: {dim: avg, total, time_ms, chars}}, winners: []}]
    model_wins = {m: 0 for m in models}
    model_dims = {m: {d: [] for d in dim_keys} for m in models}
    model_totals = {m: [] for m in models}
    model_times = {m: [] for m in models}
    model_chars = {m: [] for m in models}
    judge_agreement = 0
    judge_total = 0

    for r in results:
        q = r["question"]
        resps = r.get("responses", {})
        judges = r.get("judges", {})
        entry = {
            "topic": q.get("topic", ""),
            "domain": q.get("domain", ""),
            "question": q.get("question", ""),
            "model_scores": {},
            "winners": [],
            "reasons": [],
        }

        for m in models:
            resp = resps.get(m, {})
            model_times[m].append(resp.get("time_ms", 0))
            model_chars[m].append(resp.get("char_count", 0))
            entry["model_scores"][m] = {
                "text": resp.get("text", "")[:500],
                "time_ms": resp.get("time_ms", 0),
                "chars": resp.get("char_count", 0),
            }

            # 从评委获取分数
            dim_totals = {d: [] for d in dim_keys}
            for jname, jdata in judges.items():
                if m in jdata and isinstance(jdata[m], dict):
                    for d in dim_keys:
                        v = jdata[m].get(d, 0)
                        if v:
                            dim_totals[d].append(v)

            for d in dim_keys:
                avg = sum(dim_totals[d]) / len(dim_totals[d]) if dim_totals[d] else 0
                entry["model_scores"][m][d] = round(avg, 1)
                model_dims[m][d].append(avg)

            total = sum(entry["model_scores"][m].get(d, 0) for d in dim_keys)
            entry["model_scores"][m]["total"] = round(total, 1)
            model_totals[m].append(total)

        # 统计胜负
        judge_winners = []
        for jname, jdata in judges.items():
            w = jdata.get("winner", "")
            reason = jdata.get("reason", "")
            if w and w != "unknown":
                judge_winners.append(w)
                model_wins[w] = model_wins.get(w, 0) + 1
                entry["winners"].append(f"{jname}: {w}")
            entry["reasons"].append(f"{jname}: {reason}")

        # 评委一致性
        if len(judge_winners) >= 2:
            judge_total += 1
            if judge_winners[0] == judge_winners[1]:
                judge_agreement += 1

        per_question.append(entry)

    # 汇总
    summary = {
        "models": models,
        "total_questions": len(results),
        "model_wins": model_wins,
        "model_avg_total": {m: round(sum(v)/len(v), 1) if v else 0 for m, v in model_totals.items()},
        "model_avg_dims": {m: {d: round(sum(v)/len(v), 1) if v else 0 for d, v in dims.items()} for m, dims in model_dims.items()},
        "model_avg_time": {m: round(sum(v)/len(v)/1000, 1) if v else 0 for m, v in model_times.items()},
        "model_avg_chars": {m: round(sum(v)/len(v)) if v else 0 for m, v in model_chars.items()},
        "judge_agreement": f"{judge_agreement}/{judge_total}" if judge_total else "N/A",
        "per_question": per_question,
    }
    return summary


def generate_html(summary, test_id):
    """生成带图表的详细 HTML 报告"""
    models = summary["models"]
    m_colors = {}
    palette = ["#c8a882", "#82a8c8", "#a8c882", "#c882a8", "#82c8c8"]
    for i, m in enumerate(models):
        m_colors[m] = palette[i % len(palette)]

    dims = ["accuracy", "clarity", "depth", "usefulness"]
    dim_names = {"accuracy": "准确性", "clarity": "清晰度", "depth": "深度", "usefulness": "实用性"}

    # 雷达图数据（SVG）
    def radar_points(scores, cx, cy, r):
        pts = []
        n = len(dims)
        import math
        for i, d in enumerate(dims):
            angle = (2 * math.pi * i / n) - math.pi / 2
            val = scores.get(d, 0) / 10
            x = cx + r * val * math.cos(angle)
            y = cy + r * val * math.sin(angle)
            pts.append(f"{x:.1f},{y:.1f}")
        return " ".join(pts)

    import math
    radar_svg = f'<svg viewBox="0 0 300 300" style="width:300px;height:300px">'
    cx, cy, r = 150, 150, 120
    # 网格
    for lv in [0.25, 0.5, 0.75, 1.0]:
        pts = []
        for i in range(4):
            angle = (2 * math.pi * i / 4) - math.pi / 2
            pts.append(f"{cx + r*lv*math.cos(angle):.1f},{cy + r*lv*math.sin(angle):.1f}")
        radar_svg += f'<polygon points="{" ".join(pts)}" fill="none" stroke="#e8e8e8" stroke-width="1"/>'
    # 轴线
    for i in range(4):
        angle = (2 * math.pi * i / 4) - math.pi / 2
        x2 = cx + r * math.cos(angle)
        y2 = cy + r * math.sin(angle)
        radar_svg += f'<line x1="{cx}" y1="{cy}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#e8e8e8"/>'
    # 标签
    label_offsets = [(-20, -10), (10, 0), (-20, 15), (-50, 0)]
    for i, d in enumerate(dims):
        angle = (2 * math.pi * i / 4) - math.pi / 2
        lx = cx + (r + 20) * math.cos(angle) + label_offsets[i][0]
        ly = cy + (r + 20) * math.sin(angle) + label_offsets[i][1]
        radar_svg += f'<text x="{lx:.0f}" y="{ly:.0f}" font-size="11" fill="#888">{dim_names[d]}</text>'
    # 数据
    for m in models:
        scores = summary["model_avg_dims"][m]
        pts = radar_points(scores, cx, cy, r)
        c = m_colors[m]
        radar_svg += f'<polygon points="{pts}" fill="{c}" fill-opacity="0.15" stroke="{c}" stroke-width="2"/>'
    radar_svg += '</svg>'

    # 柱状图（总分）
    bar_max = max(summary["model_avg_total"].values()) if summary["model_avg_total"] else 40
    bar_html = '<div class="bar-chart">'
    for m in models:
        val = summary["model_avg_total"][m]
        pct = val / 40 * 100  # 满分40
        c = m_colors[m]
        bar_html += f'''<div class="bar-row">
            <span class="bar-label">{m}</span>
            <div class="bar-track"><div class="bar-fill" style="width:{pct:.0f}%;background:{c}"></div></div>
            <span class="bar-val">{val}</span>
        </div>'''
    bar_html += '</div>'

    # 胜率饼图（纯CSS）
    total_wins = sum(summary["model_wins"].values()) or 1
    pie_items = ""
    cum = 0
    for m in models:
        w = summary["model_wins"].get(m, 0)
        pct = w / total_wins * 100
        c = m_colors[m]
        pie_items += f'<div style="display:flex;align-items:center;gap:8px;margin-bottom:6px"><div style="width:12px;height:12px;border-radius:50%;background:{c}"></div><span style="font-size:0.82rem">{m}: {w} 胜 ({pct:.0f}%)</span></div>'
        cum += pct

    # 速度对比
    speed_html = '<div class="bar-chart">'
    for m in models:
        t = summary["model_avg_time"][m]
        chars = summary["model_avg_chars"][m]
        c = m_colors[m]
        speed_html += f'''<div class="bar-row">
            <span class="bar-label">{m}</span>
            <div class="bar-track"><div class="bar-fill" style="width:{min(t*5, 100):.0f}%;background:{c}"></div></div>
            <span class="bar-val">{t}s / {chars}字</span>
        </div>'''
    speed_html += '</div>'

    # 每题详情
    detail_html = ""
    for i, q in enumerate(summary["per_question"]):
        cols = ""
        for m in models:
            s = q["model_scores"].get(m, {})
            text = s.get("text", "-")[:400]
            dims_str = " | ".join([f"{dim_names[d]} {s.get(d, 0)}" for d in dims])
            cols += f'''<div class="result-col">
                <h4>{m} <span style="color:{m_colors[m]}">({s.get('total', 0)}分)</span></h4>
                <div class="result-text">{text}</div>
                <div class="result-meta">{s.get('time_ms',0)/1000:.1f}s | {s.get('chars',0)}字 | {dims_str}</div>
            </div>'''

        winners = " | ".join(q.get("winners", []))
        reasons = " | ".join(q.get("reasons", []))
        detail_html += f'''<div class="result">
            <div class="result-header">
                <span class="result-topic">#{i+1} {q["topic"]}</span>
                <span class="result-domain">{q["domain"]}</span>
            </div>
            <div class="result-body">{cols}</div>
            <div class="result-judge">评判: {winners}<br><span style="color:#aaa">{reasons}</span></div>
        </div>'''

    # 模型图例
    legend = " ".join([f'<span style="display:inline-flex;align-items:center;gap:4px;margin-right:16px"><span style="width:10px;height:10px;border-radius:50%;background:{m_colors[m]}"></span>{m}</span>' for m in models])

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>模型对比评测报告 - {test_id}</title>
<link href="https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@400;700&family=Noto+Sans+SC:wght@300;400;500;700&display=swap" rel="stylesheet">
<style>
:root {{ --warm: #c8a882; --cool: #82a8c8; --black: #1a1a1a; --white: #fafafa; --gray: #e8e8e8; }}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{ font-family: "Noto Sans SC", system-ui, sans-serif; background: var(--white); color: var(--black); }}
.container {{ max-width: 1000px; margin: 0 auto; padding: 48px 24px 80px; }}
h1 {{ font-family: "Noto Serif SC", serif; font-size: 2rem; font-weight: 400; margin-bottom: 8px; }}
h2 {{ font-family: "Noto Serif SC", serif; font-size: 1.2rem; font-weight: 400; margin: 40px 0 16px; color: var(--black); }}
h2::before {{ content: ''; display: inline-block; width: 3px; height: 16px; background: var(--warm); margin-right: 10px; vertical-align: middle; }}
.tag {{ font-size: 0.68rem; letter-spacing: 0.35em; color: var(--warm); margin-bottom: 24px; display: block; }}
.meta {{ color: #888; font-size: 0.82rem; margin-bottom: 40px; }}
.legend {{ margin-bottom: 24px; font-size: 0.82rem; color: #555; }}

/* 概览卡片 */
.overview {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px; margin-bottom: 40px; }}
.ov-card {{ padding: 24px; border: 1px solid var(--gray); border-radius: 6px; text-align: center; position: relative; overflow: hidden; }}
.ov-card::before {{ content: ''; position: absolute; top: 0; left: 0; width: 100%; height: 2px; background: var(--warm); }}
.ov-val {{ font-family: "Noto Serif SC", serif; font-size: 2.2rem; color: var(--black); }}
.ov-label {{ font-size: 0.68rem; color: #888; letter-spacing: 0.15em; margin-top: 4px; }}

/* 图表区 */
.charts {{ display: grid; grid-template-columns: 1fr 1fr; gap: 24px; margin-bottom: 40px; }}
.chart-box {{ padding: 24px; border: 1px solid var(--gray); border-radius: 6px; }}
.chart-title {{ font-size: 0.72rem; letter-spacing: 0.2em; color: #bbb; margin-bottom: 16px; text-transform: uppercase; }}

/* 柱状图 */
.bar-chart {{ display: flex; flex-direction: column; gap: 10px; }}
.bar-row {{ display: flex; align-items: center; gap: 10px; }}
.bar-label {{ font-size: 0.78rem; min-width: 80px; color: #555; text-align: right; }}
.bar-track {{ flex: 1; height: 20px; background: #f0f0f0; border-radius: 3px; overflow: hidden; }}
.bar-fill {{ height: 100%; border-radius: 3px; transition: width 1s ease; }}
.bar-val {{ font-size: 0.78rem; min-width: 60px; color: #888; }}

/* 详情 */
.result {{ border: 1px solid var(--gray); border-radius: 6px; margin-bottom: 16px; overflow: hidden; transition: box-shadow 0.3s; }}
.result:hover {{ box-shadow: 0 4px 20px rgba(0,0,0,0.05); }}
.result-header {{ padding: 14px 20px; border-bottom: 1px solid var(--gray); display: flex; justify-content: space-between; align-items: center; }}
.result-topic {{ font-family: "Noto Serif SC", serif; font-size: 0.95rem; }}
.result-domain {{ font-size: 0.65rem; color: var(--warm); letter-spacing: 0.15em; }}
.result-body {{ display: grid; grid-template-columns: 1fr 1fr; }}
.result-col {{ padding: 16px 20px; }}
.result-col:first-child {{ border-right: 1px solid var(--gray); }}
.result-col h4 {{ font-size: 0.78rem; color: #555; letter-spacing: 0.05em; margin-bottom: 8px; }}
.result-text {{ font-size: 0.82rem; line-height: 1.7; color: #2d2d2d; }}
.result-meta {{ font-size: 0.68rem; color: #bbb; margin-top: 10px; }}
.result-judge {{ padding: 12px 20px; border-top: 1px solid var(--gray); background: rgba(0,0,0,0.01); font-size: 0.75rem; color: #555; line-height: 1.6; }}

/* 结论 */
.conclusion {{ background: var(--black); color: var(--white); padding: 40px; border-radius: 6px; margin-top: 40px; }}
.conclusion h2 {{ color: var(--white); }}
.conclusion h2::before {{ background: var(--warm); }}
.conclusion p {{ font-size: 0.88rem; line-height: 1.8; color: #bbb; margin-top: 12px; }}
.conclusion .highlight {{ color: var(--warm); font-weight: 500; }}
</style>
</head>
<body>
<div class="container">
<span class="tag">DUAL MODEL ARENA / AUTO TEST REPORT</span>
<h1>模型对比评测报告</h1>
<p class="meta">测试 ID: {test_id} | 时间: {time.strftime('%Y-%m-%d %H:%M')} | 题数: {summary['total_questions']} | 评委: Claude + Codex(GPT-5.4) | 评委一致性: {summary['judge_agreement']}</p>
<div class="legend">{legend}</div>

<div class="overview">
    <div class="ov-card"><div class="ov-val">{summary['total_questions']}</div><div class="ov-label">测试题数</div></div>
    {"".join([f'<div class="ov-card"><div class="ov-val" style="color:{m_colors[m]}">{summary["model_wins"].get(m,0)}</div><div class="ov-label">{m} 胜场</div></div>' for m in models])}
    {"".join([f'<div class="ov-card"><div class="ov-val" style="color:{m_colors[m]}">{summary["model_avg_total"][m]}</div><div class="ov-label">{m} 平均总分/40</div></div>' for m in models])}
</div>

<h2>能力雷达图</h2>
<div class="charts">
    <div class="chart-box">
        <div class="chart-title">四维度对比</div>
        {radar_svg}
    </div>
    <div class="chart-box">
        <div class="chart-title">胜率分布</div>
        {pie_items}
        <div style="margin-top:16px;padding-top:12px;border-top:1px solid var(--gray)">
            <div style="font-size:0.72rem;color:#bbb;margin-bottom:8px">评委一致性: {summary['judge_agreement']}</div>
        </div>
    </div>
</div>

<h2>综合评分对比</h2>
{bar_html}

<h2>生成速度与字数</h2>
{speed_html}

<h2>逐题详情</h2>
{detail_html}

<div class="conclusion">
<h2>评测结论</h2>
<p id="conclusionText">
{"".join([f'<span class="highlight">{m}</span> 平均得分 {summary["model_avg_total"][m]}/40，胜场 {summary["model_wins"].get(m,0)}。' for m in models])}
评委一致性 {summary['judge_agreement']}。
{"<br><br>" + "综合来看，" + max(models, key=lambda m: summary["model_avg_total"][m]) + " 在本轮测试中表现更优。" if len(models) >= 2 and len(set(summary["model_avg_total"].values())) > 1 else ""}
</p>
</div>

</div>
</body>
</html>"""

    out = REPORT_DIR / f"report_{test_id}.html"
    out.write_text(html, encoding="utf-8")
    print(f"HTML 报告: {out}")
    return out


def generate_feishu_data(summary, test_id):
    """生成飞书多维表格导入所需的结构化数据"""
    dims = ["accuracy", "clarity", "depth", "usefulness"]
    dim_names = {"accuracy": "准确性", "clarity": "清晰度", "depth": "深度", "usefulness": "实用性"}
    models = summary["models"]

    # 表1：逐题评分明细
    detail_rows = []
    for i, q in enumerate(summary["per_question"]):
        for m in models:
            s = q["model_scores"].get(m, {})
            row = {
                "题号": i + 1,
                "题目": q["topic"],
                "领域": q["domain"],
                "模型": m,
                "准确性": s.get("accuracy", 0),
                "清晰度": s.get("clarity", 0),
                "深度": s.get("depth", 0),
                "实用性": s.get("usefulness", 0),
                "总分": s.get("total", 0),
                "耗时(秒)": round(s.get("time_ms", 0) / 1000, 1),
                "字数": s.get("chars", 0),
                "回答": s.get("text", "")[:500],
            }
            detail_rows.append(row)

    # 表2：汇总统计
    summary_rows = []
    for m in models:
        row = {
            "模型": m,
            "胜场": summary["model_wins"].get(m, 0),
            "平均总分": summary["model_avg_total"][m],
            "平均准确性": summary["model_avg_dims"][m].get("accuracy", 0),
            "平均清晰度": summary["model_avg_dims"][m].get("clarity", 0),
            "平均深度": summary["model_avg_dims"][m].get("depth", 0),
            "平均实用性": summary["model_avg_dims"][m].get("usefulness", 0),
            "平均耗时(秒)": summary["model_avg_time"][m],
            "平均字数": summary["model_avg_chars"][m],
        }
        summary_rows.append(row)

    data = {
        "test_id": test_id,
        "detail_rows": detail_rows,
        "summary_rows": summary_rows,
    }

    out = REPORT_DIR / f"feishu_data_{test_id}.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"飞书数据: {out}")
    return data


if __name__ == "__main__":
    if len(sys.argv) < 2:
        # 找最新的 data 文件
        files = sorted(REPORT_DIR.glob("data_*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
        if not files:
            print("未找到测试数据文件。请先运行 auto_test.py")
            sys.exit(1)
        json_path = files[0]
    else:
        json_path = sys.argv[1]

    print(f"加载数据: {json_path}")
    results = load_data(json_path)

    # 提取模型列表
    models = []
    for r in results:
        for m in r.get("responses", {}).keys():
            if m not in models:
                models.append(m)

    test_id = Path(json_path).stem.replace("data_", "")
    summary = extract_stats(results, models)
    generate_html(summary, test_id)
    generate_feishu_data(summary, test_id)
