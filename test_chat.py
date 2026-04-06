# -*- coding: utf-8 -*-
"""多轮对话测试脚本"""
import json
import sys
import urllib.request

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

def chat(messages, model='gemma4'):
    payload = json.dumps({'messages': messages, 'model': model, 'temperature': 0.7}).encode()
    req = urllib.request.Request('http://localhost:8100/chat', data=payload, headers={'Content-Type': 'application/json'})
    resp = urllib.request.urlopen(req, timeout=60)
    text = ''
    for line in resp:
        s = line.decode().strip()
        if s.startswith('data: '):
            try:
                evt = json.loads(s[6:])
                text += evt.get('text', '')
            except:
                pass
    return text

# 测试用例4：上下文记忆压力测试
msgs = [{'role': 'user', 'content': '我有三只宠物：一只叫小白的猫，一只叫旺财的狗，一只叫翠花的鹦鹉。小白喜欢吃鱼，旺财喜欢骨头，翠花喜欢瓜子。'}]

r1 = chat(msgs)
print('=== 轮次1：介绍宠物 ===')
print(r1[:300])
msgs.append({'role': 'assistant', 'content': r1})

msgs.append({'role': 'user', 'content': '我要出差三天，请帮我列一个喂养计划'})
r2 = chat(msgs)
print('\n=== 轮次2：喂养计划 ===')
print(r2[:400])
msgs.append({'role': 'assistant', 'content': r2})

msgs.append({'role': 'user', 'content': '帮我回忆一下，我三只宠物分别叫什么，各自爱吃什么？'})
r3 = chat(msgs)
print('\n=== 轮次3：记忆测试 ===')
print(r3[:300])

# 检查记忆准确性
keywords = ['小白', '旺财', '翠花', '鱼', '骨头', '瓜子']
found = [k for k in keywords if k in r3]
print(f'\n--- 记忆检查: {len(found)}/{len(keywords)} 关键词命中 ---')
print(f'命中: {found}')
missed = [k for k in keywords if k not in r3]
if missed:
    print(f'遗漏: {missed}')
else:
    print('全部记住!')
