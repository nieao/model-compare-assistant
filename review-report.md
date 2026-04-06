# 模型对比助手 — 技术评审报告

> 项目: Gemma 4 | 审查范围: 全量代码 | 审查日期: 2026-04-06

## 概览

| 项目 | 值 |
|------|-----|
| 源文件数 | 11 |
| 超限文件数 | 2 |
| API 端点数 | 18 |
| 函数定义数 | 37 |
| 测试脚本数 | 2 |
| 门控结果 | **FAIL — Design Impact** |
| 总分 | 69.0 / 100 |

## 文件大小审计

| 文件 | 有效行数 | 硬限制(500) | 关注点分离 |
|------|----------|------------|-----------|
| app.py | 1065 | FAIL | FAIL |
| test_full.html | 1956 | FAIL | FAIL |
| gen_report.py | 372 | Pass | Pass |
| auto_test.py | 367 | Pass | FAIL |
| gen_full_report.py | 290 | Pass | Pass |
| full_eval.py | 238 | Pass | Pass |
| rejudge_v2.py | 85 | Pass | Pass |
| test_judge.py | 55 | Pass | Pass |
| test_chat.py | 45 | Pass | Pass |
| rejudge.py | 33 | Pass | Pass |
| pcm_processor.js | 16 | Pass | FAIL(死代码) |

## 结构完整性检查 (13/22 Pass)

| # | 检查项 | 结果 |
|---|--------|------|
| 1 | 数据流 Spine 清单清晰度 | Pass |
| 2 | 所有权边界保持 | **Fail** — app.py 拥有 6 个不相关关注点 |
| 3 | 离线关注点清晰度 | **Fail** — 文件解析/考官API/知识管理全部内联 |
| 4 | 现有能力复用检查 | Pass |
| 5 | 可复用自有结构检查 | **Fail** — 三个API考官函数高度重复 |
| 6 | 共享结构紧凑性 | Pass |
| 7 | 重复协调所有权检查 | **Fail** — auto_test和full_eval重复实现run_model |
| 8 | 空间接层检查 | Pass |
| 9 | 关注点分离与文件职责 | **Fail** — app.py 37个函数/6个领域 |
| 10 | 所有权驱动的依赖检查 | Pass |
| 11 | 权威边界规则检查 | Pass |
| 12 | 文件放置检查 | **Fail** — 全部堆在根目录 |
| 13 | 扁平与过度拆分判断 | **Fail** — 过于扁平 |
| 14 | 接口/API 边界清晰度 | Pass |
| 15 | 命名质量 | Pass |
| 16 | 变更范围内代码重复 | **Fail** |
| 17 | 补丁叠补丁复杂度 | Pass |
| 18 | 死代码清理 | **Fail** — pcm_processor.js 未删除 |
| 19 | 测试质量 | Pass |
| 20 | 测试可维护性 | **Fail** — 无pytest框架 |
| 21 | 验证证据充分性 | Pass |
| 22 | 无向后兼容/无遗留保留 | Pass |

## 评分卡

| 优先级 | 类别 | 评分 | 弱点 |
|--------|------|------|------|
| 1 | 数据流 Spine 清单与清晰度 | 9.0 | LM Studio Spine 未文档化 |
| 2 | 所有权清晰度与边界封装 | **4.5** | app.py 单文件巨石 |
| 3 | API / 接口清晰度 | 9.0 | - |
| 4 | 关注点分离与文件放置 | **3.5** | 零目录结构 |
| 5 | 共享结构 / 可复用结构 | **6.5** | 考官API重复、评测脚本重复 |
| 6 | 命名质量 | 9.0 | - |
| 7 | 验证强度 | **5.0** | 无测试框架、无CI |
| 8 | 边界情况运行时正确性 | **7.0** | 全局可变状态无锁 |
| 9 | 禁止向后兼容/禁止遗留保留 | 9.5 | - |
| 10 | 清理完整性 | **7.0** | 死文件残留、缺requirements.txt |

**总分: 69.0 / 100 — 6 个类别低于 9.0 门槛**

## 关键发现 (Blockers)

### CR-001 app.py 巨石文件 (Blocker)
app.py 包含 1065 有效行、37 个函数、18 个路由，覆盖 6 个不相关关注点。
- 修复: 拆分为 routes.py + models.py + judges.py + parsers.py + knowledge.py

### CR-002 test_full.html 巨石前端 (Blocker)
1956 有效行，混合 CSS(750行) + HTML(350行) + JS(850行)。
- 修复: 拆分为 index.html + style.css + app.js

### CR-003 考官 API 函数重复 (Major)
_call_anthropic_api / _call_openai_api / _call_deepseek_api 结构高度重复。
- 修复: 提取为通用 _call_openai_compatible_api()

### CR-005 全局可变状态线程不安全 (Major)
loaded_knowledge 和 JUDGE_CONFIG 无同步保护，多线程环境下可能不一致。
- 修复: 使用 threading.Lock 保护

### CR-006 无测试框架 (Major)
test_chat.py / test_judge.py 是裸 Python 脚本，无法被 CI 发现。
- 修复: 迁移到 pytest + 创建 requirements.txt

## 修复路径

1. 拆分 app.py → 5 个文件（200-250 行/文件）
2. 拆分 test_full.html → 3 个文件
3. 提取重复代码 → 通用 HTTP LLM 调用器 + 共享评测引擎
4. 补充基础设施 → requirements.txt + pytest + 上传限制 + 线程锁
5. 清理死代码 → 删除 pcm_processor.js

## 亮点

- 跨平台兼容设计 — platform.system() 自动检测，CLI 命令无缝切换
- 零成本 OAuth 考官 — Claude CLI + Codex CLI 双考官并行，无需 API Key
- LM Studio 自动发现 — 动态扫描 localhost:1234 模型列表
- 多格式知识导入 — 支持 md/txt/html/pdf/json/csv/xlsx/db 八种格式
- API 端点设计 — 18 个端点职责清晰、命名一致
- ASR/TTS 干净移除 — 前后端同步清理，无遗留

---
*由 SWE Technical Review / Claude Opus 4.6 自动生成*
