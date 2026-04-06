# -*- coding: utf-8 -*-
"""测试考官 OAuth CLI 模式（Claude CLI + Codex CLI）"""
import json
import sys
import urllib.request
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

API = 'http://localhost:8100'

# 1. 设置考官为 Claude + GPT 双考官（不传 API Key，走 CLI OAuth）
print('=== 1. 设置考官: Claude + GPT (CLI OAuth) ===')
config_payload = json.dumps({
    'models': ['claude', 'gpt'],
    'temperature': 0.3,
    'api_keys': {},
}).encode()
req = urllib.request.Request(f'{API}/judge_config', data=config_payload, headers={'Content-Type': 'application/json'}, method='POST')
resp = urllib.request.urlopen(req, timeout=10)
config_result = json.loads(resp.read().decode())
print(f"  配置结果: {config_result}")

# 2. 确认配置
req = urllib.request.Request(f'{API}/judge_config')
resp = urllib.request.urlopen(req, timeout=10)
current = json.loads(resp.read().decode())
print(f"  当前考官: {current['models']}")
print(f"  温度: {current['temperature']}")

# 3. 发送评判请求
print('\n=== 2. 发送评判请求 ===')
judge_payload = json.dumps({
    'topic': '光合作用',
    'question': '请解释光合作用的基本过程',
    'response_a': '光合作用就像植物在做饭。太阳光是火，叶子是锅，二氧化碳和水是食材。植物用叶绿素捕捉阳光能量，把二氧化碳和水变成葡萄糖和氧气。',
    'response_b': '光合作用是植物利用光能将二氧化碳和水转化为有机物的过程。分为光反应和暗反应两个阶段，光反应在类囊体膜上进行水的光解和ATP合成，暗反应在基质中进行碳固定。',
    'model_a_name': 'Gemma4',
    'model_b_name': 'Qwen3.5',
}).encode()

print('  等待 Claude CLI + Codex CLI 并行评判...')
start = time.time()
req = urllib.request.Request(f'{API}/judge', data=judge_payload, headers={'Content-Type': 'application/json'}, method='POST')
resp = urllib.request.urlopen(req, timeout=180)
result = json.loads(resp.read().decode())
elapsed = time.time() - start

print(f'  耗时: {elapsed:.1f}s')
print(f'  成功: {result.get("ok")}')
print(f'  考官列表: {result.get("judge_models")}')

# 4. 解析各考官结果
print('\n=== 3. 评判结果 ===')
for judge_name, judge_data in result.get('judges', {}).items():
    if 'error' in judge_data:
        print(f'\n  [{judge_name}] 错误: {judge_data.get("raw", "")[:200]}')
    else:
        print(f'\n  [{judge_name}] 考官评判:')
        print(f'    Gemma4  - 质量:{judge_data.get("a_quality")} 切题:{judge_data.get("a_relevance")} 表达:{judge_data.get("a_presentation")}')
        print(f'    Qwen3.5 - 质量:{judge_data.get("b_quality")} 切题:{judge_data.get("b_relevance")} 表达:{judge_data.get("b_presentation")}')
        print(f'    胜者: {judge_data.get("winner")}')
        print(f'    理由: {judge_data.get("reason")}')
