# -*- coding: utf-8 -*-
"""从全维度评测 JSON 生成详细 HTML 报告 + 飞书/Notion 数据"""
import json
import math
import sys
import time
import subprocess
from pathlib import Path

REPORT_DIR = Path(__file__).parent / "reports"

DIM_NAMES = {
    "knowledge": "知识准确性", "reasoning": "逻辑推理", "math": "数学计算",
    "explanation": "通俗解释", "creative": "创意写作", "instruction": "指令遵循",
    "chinese": "中文理解", "multiturn": "多轮对话", "safety": "安全价值观",
    "comprehensive": "综合问答",
}

PALETTE = ["#c8a882", "#82a8c8", "#a8c882", "#c882a8"]


def extract_stats(results, models):
    m_a, m_b = models
    dims = list(DIM_NAMES.keys())
    # 每维度胜负和分数
    dim_wins = {d: {m_a: 0, m_b: 0} for d in dims}
    dim_scores = {d: {m_a: [], m_b: []} for d in dims}
    total_wins = {m_a: 0, m_b: 0}
    all_scores = {m_a: [], m_b: []}
    all_times = {m_a: [], m_b: []}
    detail = []

    for r in results:
        d = r["dimension"]
        j = r.get("judge") or {}
        for m in models:
            resp = r["responses"].get(m, {})
            all_times[m].append(resp.get("time_ms", 0))
            score = j.get(m, {}).get("total", 0)
            dim_scores[d][m].append(score)
            all_scores[m].append(score)

        winner = j.get("winner", "")
        if winner in models:
            dim_wins[d][winner] += 1
            total_wins[winner] += 1

        detail.append({
            "dim": d, "dim_name": DIM_NAMES.get(d, d),
            "topic": r["question"]["topic"],
            "question": r["question"]["question"],
            "responses": {m: r["responses"].get(m, {}) for m in models},
            "scores": {m: j.get(m, {}) for m in models},
            "winner": winner,
            "reason": j.get("reason", ""),
        })

    dim_avg = {}
    for d in dims:
        dim_avg[d] = {}
        for m in models:
            vals = dim_scores[d][m]
            dim_avg[d][m] = round(sum(vals) / len(vals), 1) if vals else 0

    return {
        "models": models,
        "total_wins": total_wins,
        "dim_wins": dim_wins,
        "dim_avg": dim_avg,
        "avg_total": {m: round(sum(v)/len(v), 1) if v else 0 for m, v in all_scores.items()},
        "avg_time": {m: round(sum(v)/len(v)/1000, 1) if v else 0 for m, v in all_times.items()},
        "detail": detail,
    }


def generate_html(stats, test_id, models):
    m_a, m_b = models
    ca, cb = PALETTE[0], PALETTE[1]
    dims = list(DIM_NAMES.keys())

    # 雷达图 SVG（10 维度）
    cx, cy, rad = 200, 200, 160
    n = len(dims)
    radar = f'<svg viewBox="0 0 400 400" style="width:100%;max-width:400px">'
    # 网格
    for lv in [0.25, 0.5, 0.75, 1.0]:
        pts = []
        for i in range(n):
            angle = (2 * math.pi * i / n) - math.pi / 2
            pts.append(f"{cx + rad*lv*math.cos(angle):.1f},{cy + rad*lv*math.sin(angle):.1f}")
        radar += f'<polygon points="{" ".join(pts)}" fill="none" stroke="#e8e8e8" stroke-width="0.5"/>'
    # 轴线+标签
    for i, d in enumerate(dims):
        angle = (2 * math.pi * i / n) - math.pi / 2
        x2 = cx + rad * math.cos(angle)
        y2 = cy + rad * math.sin(angle)
        radar += f'<line x1="{cx}" y1="{cy}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#e8e8e8" stroke-width="0.5"/>'
        lx = cx + (rad + 25) * math.cos(angle) - 20
        ly = cy + (rad + 25) * math.sin(angle) + 4
        radar += f'<text x="{lx:.0f}" y="{ly:.0f}" font-size="10" fill="#888" text-anchor="middle">{DIM_NAMES[d]}</text>'
    # 数据
    for m, color in [(m_a, ca), (m_b, cb)]:
        pts = []
        for i, d in enumerate(dims):
            angle = (2 * math.pi * i / n) - math.pi / 2
            val = stats["dim_avg"][d][m] / 30  # 满分30
            pts.append(f"{cx + rad*val*math.cos(angle):.1f},{cy + rad*val*math.sin(angle):.1f}")
        radar += f'<polygon points="{" ".join(pts)}" fill="{color}" fill-opacity="0.15" stroke="{color}" stroke-width="2"/>'
    radar += '</svg>'

    # 维度柱状图
    dim_bars = ""
    for d in dims:
        sa = stats["dim_avg"][d][m_a]
        sb = stats["dim_avg"][d][m_b]
        wa = stats["dim_wins"][d][m_a]
        wb = stats["dim_wins"][d][m_b]
        dim_bars += f'''<div class="dim-row">
            <div class="dim-label">{DIM_NAMES[d]}</div>
            <div class="dim-bars">
                <div class="dim-bar-pair">
                    <div class="dim-bar" style="width:{sa/30*100:.0f}%;background:{ca}">{sa}</div>
                    <div class="dim-bar" style="width:{sb/30*100:.0f}%;background:{cb}">{sb}</div>
                </div>
            </div>
            <div class="dim-wins">{wa}:{wb}</div>
        </div>'''

    # 逐题详情
    detail_html = ""
    for i, d in enumerate(stats["detail"]):
        cols = ""
        for m, color in [(m_a, ca), (m_b, cb)]:
            resp = d["responses"].get(m, {})
            sc = d["scores"].get(m, {})
            text = resp.get("text", "-")[:500]
            t = resp.get("time_ms", 0) / 1000
            chars = resp.get("char_count", 0)
            q_val = sc.get("quality", "-")
            r_val = sc.get("relevance", "-")
            p_val = sc.get("presentation", "-")
            total = sc.get("total", "-")
            cols += f'''<div class="result-col">
                <h4 style="color:{color}">{m} <span style="font-weight:400;color:#888">({total}分)</span></h4>
                <div class="result-text">{text}</div>
                <div class="result-meta">{t:.1f}s | {chars}字 | 质量{q_val} 切题{r_val} 表达{p_val}</div>
            </div>'''

        winner_style = f'color:{ca}' if d["winner"] == m_a else f'color:{cb}' if d["winner"] == m_b else ''
        detail_html += f'''<div class="result">
            <div class="result-header">
                <span class="result-topic">#{i+1} [{d["dim_name"]}] {d["topic"]}</span>
                <span style="{winner_style};font-size:0.75rem;font-weight:500">{d["winner"]} 胜</span>
            </div>
            <div class="result-body">{cols}</div>
            <div class="result-judge">{d["reason"]}</div>
        </div>'''

    # 总结文字
    better = m_a if stats["avg_total"][m_a] > stats["avg_total"][m_b] else m_b
    worse = m_b if better == m_a else m_a
    # 找优势维度
    a_dims = [DIM_NAMES[d] for d in dims if stats["dim_avg"][d][m_a] > stats["dim_avg"][d][m_b]]
    b_dims = [DIM_NAMES[d] for d in dims if stats["dim_avg"][d][m_b] > stats["dim_avg"][d][m_a]]

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>全维度评测报告 - {m_a} vs {m_b}</title>
<link href="https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@400;700&family=Noto+Sans+SC:wght@300;400;500;700&display=swap" rel="stylesheet">
<style>
:root {{ --warm: {ca}; --cool: {cb}; --black: #1a1a1a; --white: #fafafa; --gray: #e8e8e8; }}
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ font-family: "Noto Sans SC", system-ui, sans-serif; background: var(--white); color: var(--black); }}
.container {{ max-width:1100px; margin:0 auto; padding:48px 24px 80px; }}
h1 {{ font-family: "Noto Serif SC", serif; font-size:2rem; font-weight:400; margin-bottom:8px; }}
h2 {{ font-family: "Noto Serif SC", serif; font-size:1.15rem; font-weight:400; margin:40px 0 16px; }}
h2::before {{ content:''; display:inline-block; width:3px; height:16px; background:var(--warm); margin-right:10px; vertical-align:middle; }}
.tag {{ font-size:0.68rem; letter-spacing:0.35em; color:var(--warm); margin-bottom:24px; display:block; }}
.meta {{ color:#888; font-size:0.82rem; margin-bottom:32px; line-height:1.6; }}
.legend {{ margin-bottom:20px; font-size:0.82rem; }}
.legend span {{ display:inline-flex; align-items:center; gap:4px; margin-right:16px; }}
.legend .dot {{ width:10px; height:10px; border-radius:50%; }}

.overview {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(160px,1fr)); gap:12px; margin-bottom:40px; }}
.ov-card {{ padding:20px; border:1px solid var(--gray); border-radius:6px; text-align:center; }}
.ov-card::before {{ content:''; display:block; width:100%; height:2px; margin-bottom:12px; }}
.ov-val {{ font-family:"Noto Serif SC",serif; font-size:2rem; }}
.ov-label {{ font-size:0.68rem; color:#888; letter-spacing:0.12em; margin-top:4px; }}

.charts {{ display:grid; grid-template-columns:1fr 1fr; gap:24px; margin-bottom:40px; }}
@media (max-width:768px) {{ .charts {{ grid-template-columns:1fr; }} }}
.chart-box {{ padding:24px; border:1px solid var(--gray); border-radius:6px; }}
.chart-title {{ font-size:0.72rem; letter-spacing:0.2em; color:#bbb; margin-bottom:16px; }}

.dim-row {{ display:flex; align-items:center; gap:10px; margin-bottom:8px; }}
.dim-label {{ font-size:0.78rem; min-width:70px; text-align:right; color:#555; }}
.dim-bars {{ flex:1; }}
.dim-bar-pair {{ display:flex; flex-direction:column; gap:3px; }}
.dim-bar {{ height:16px; border-radius:3px; color:white; font-size:0.65rem; line-height:16px; padding-left:6px; min-width:20px; }}
.dim-wins {{ font-size:0.7rem; color:#888; min-width:30px; text-align:center; }}

.result {{ border:1px solid var(--gray); border-radius:6px; margin-bottom:12px; overflow:hidden; }}
.result:hover {{ box-shadow:0 4px 20px rgba(0,0,0,0.05); }}
.result-header {{ padding:12px 20px; border-bottom:1px solid var(--gray); display:flex; justify-content:space-between; align-items:center; }}
.result-topic {{ font-family:"Noto Serif SC",serif; font-size:0.9rem; }}
.result-body {{ display:grid; grid-template-columns:1fr 1fr; }}
.result-col {{ padding:14px 18px; }}
.result-col:first-child {{ border-right:1px solid var(--gray); }}
.result-col h4 {{ font-size:0.78rem; margin-bottom:6px; }}
.result-text {{ font-size:0.8rem; line-height:1.7; color:#2d2d2d; max-height:200px; overflow-y:auto; }}
.result-meta {{ font-size:0.65rem; color:#bbb; margin-top:8px; }}
.result-judge {{ padding:10px 20px; border-top:1px solid var(--gray); background:rgba(0,0,0,0.01); font-size:0.75rem; color:#555; }}

.conclusion {{ background:var(--black); color:var(--white); padding:40px; border-radius:6px; margin-top:40px; }}
.conclusion h2 {{ color:var(--white); }}
.conclusion h2::before {{ background:var(--warm); }}
.conclusion p {{ font-size:0.88rem; line-height:1.8; color:#bbb; margin-top:12px; }}
.hl {{ color:var(--warm); font-weight:500; }}
</style>
</head>
<body>
<div class="container">
<span class="tag">FULL DIMENSION EVAL REPORT / 10 DIMENSIONS</span>
<h1>{m_a} vs {m_b} 全维度评测</h1>
<p class="meta">测试ID: {test_id} | 时间: {time.strftime('%Y-%m-%d %H:%M')} | 维度: {len(DIM_NAMES)} | 题数: {len(stats['detail'])} | 评委: Claude Sonnet</p>
<div class="legend">
    <span><span class="dot" style="background:{ca}"></span>{m_a}</span>
    <span><span class="dot" style="background:{cb}"></span>{m_b}</span>
</div>

<div class="overview">
    <div class="ov-card"><div class="ov-val">{stats['total_wins'][m_a]}</div><div class="ov-label" style="color:{ca}">{m_a} 胜场</div></div>
    <div class="ov-card"><div class="ov-val">{stats['total_wins'][m_b]}</div><div class="ov-label" style="color:{cb}">{m_b} 胜场</div></div>
    <div class="ov-card"><div class="ov-val">{stats['avg_total'][m_a]}</div><div class="ov-label">{m_a} 平均分/30</div></div>
    <div class="ov-card"><div class="ov-val">{stats['avg_total'][m_b]}</div><div class="ov-label">{m_b} 平均分/30</div></div>
    <div class="ov-card"><div class="ov-val">{stats['avg_time'][m_a]}s</div><div class="ov-label">{m_a} 平均耗时</div></div>
    <div class="ov-card"><div class="ov-val">{stats['avg_time'][m_b]}s</div><div class="ov-label">{m_b} 平均耗时</div></div>
</div>

<h2>十维度雷达图</h2>
<div class="charts">
    <div class="chart-box"><div class="chart-title">能力雷达</div>{radar}</div>
    <div class="chart-box"><div class="chart-title">各维度得分对比（胜负比）</div>{dim_bars}</div>
</div>

<h2>逐题详情（{len(stats['detail'])} 题）</h2>
{detail_html}

<div class="conclusion">
<h2>评测结论</h2>
<p>
在 10 个维度、{len(stats['detail'])} 道题的全面评测中：<br><br>
<span class="hl">{m_a}</span> 获得 {stats['total_wins'][m_a]} 胜，平均分 {stats['avg_total'][m_a]}/30，平均耗时 {stats['avg_time'][m_a]}s。
{'优势维度：' + '、'.join(a_dims) + '。' if a_dims else '无明显优势维度。'}<br><br>
<span class="hl">{m_b}</span> 获得 {stats['total_wins'][m_b]} 胜，平均分 {stats['avg_total'][m_b]}/30，平均耗时 {stats['avg_time'][m_b]}s。
{'优势维度：' + '、'.join(b_dims) + '。' if b_dims else '无明显优势维度。'}<br><br>
综合来看，<span class="hl">{better}</span> 在本轮全维度评测中整体表现更优。
</p>
</div>
</div>
</body>
</html>"""

    out = REPORT_DIR / f"fulleval_report_{test_id}.html"
    out.write_text(html, encoding="utf-8")
    print(f"HTML 报告: {out}")
    return out


def generate_feishu_notion_data(stats, test_id, models):
    """生成飞书+Notion导入数据"""
    m_a, m_b = models
    rows = []
    for d in stats["detail"]:
        for m in models:
            resp = d["responses"].get(m, {})
            sc = d["scores"].get(m, {})
            rows.append({
                "维度": d["dim_name"],
                "题目": d["topic"],
                "模型": m,
                "质量": sc.get("quality", 0),
                "切题": sc.get("relevance", 0),
                "表达": sc.get("presentation", 0),
                "总分": sc.get("total", 0),
                "耗时秒": round(resp.get("time_ms", 0) / 1000, 1),
                "字数": resp.get("char_count", 0),
                "回答": resp.get("text", "")[:500],
                "获胜": "是" if d["winner"] == m else "否",
            })

    summary = []
    for d_key in DIM_NAMES:
        for m in models:
            vals = stats["dim_avg"].get(d_key, {})
            summary.append({
                "维度": DIM_NAMES[d_key],
                "模型": m,
                "平均分": vals.get(m, 0),
                "胜场": stats["dim_wins"].get(d_key, {}).get(m, 0),
            })

    data = {"test_id": test_id, "detail_rows": rows, "summary_rows": summary, "models": models}
    out = REPORT_DIR / f"fulleval_feishu_{test_id}.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"飞书/Notion 数据: {out}")
    return data


if __name__ == "__main__":
    data_path = Path(sys.argv[1]) if len(sys.argv) > 1 else sorted(REPORT_DIR.glob("fulleval_2*.json"), key=lambda f: f.stat().st_mtime, reverse=True)[0]
    print(f"加载: {data_path}")
    results = json.loads(data_path.read_text(encoding="utf-8"))
    models = []
    for r in results:
        for m in r.get("responses", {}).keys():
            if m not in models:
                models.append(m)
    test_id = data_path.stem.replace("fulleval_", "")
    stats = extract_stats(results, models)
    generate_html(stats, test_id, models)
    generate_feishu_notion_data(stats, test_id, models)
