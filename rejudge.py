# -*- coding: utf-8 -*-
"""重新评判：读取已有模型回答，重跑双评委，更新数据文件"""
import json
import sys
from pathlib import Path
from auto_test import judge_responses, generate_report, REPORT_DIR

data_path = Path(sys.argv[1]) if len(sys.argv) > 1 else sorted(REPORT_DIR.glob("data_*.json"), key=lambda f: f.stat().st_mtime, reverse=True)[0]
print(f"加载: {data_path}")
results = json.loads(data_path.read_text(encoding="utf-8"))

models = []
for r in results:
    for m in r.get("responses", {}).keys():
        if m not in models:
            models.append(m)

print(f"模型: {models}")
print(f"题数: {len(results)}")

for i, r in enumerate(results):
    if len(models) >= 2:
        print(f"\n[{i+1}/{len(results)}] {r['question']['topic']}")
        r["judges"] = judge_responses(r["question"], r["responses"])

# 保存更新后的数据
test_id = data_path.stem.replace("data_", "")
data_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"\n数据已更新: {data_path}")

# 重新生成报告
from auto_test import TEST_MODELS
TEST_MODELS_BAK = list(TEST_MODELS)
TEST_MODELS.clear()
TEST_MODELS.extend(models)
generate_report(results, test_id)
TEST_MODELS.clear()
TEST_MODELS.extend(TEST_MODELS_BAK)
print("完成!")
