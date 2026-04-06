# 模型对比助手

多模型并行对比 + 双考官 OAuth 评测 + 知识文件注入

支持 Ollama / LM Studio / Claude / GPT / Gemini / DeepSeek

## 界面预览

### 首页 — 模型选择与输入
![首页](docs/screenshot-home.png)

### 单轮对比 — 双模型并行生成
![对比结果](docs/screenshot-compare.png)

### 多轮对话 — 双面板独立会话
![多轮对话](docs/screenshot-chat.png)

### 设置面板 — 考官多选 + API Key 配置
![设置](docs/screenshot-settings.png)

### 移动端适配
![移动端](docs/screenshot-mobile.png)

---

## 架构总览

```mermaid
graph TB
    subgraph Frontend["前端 (static/)"]
        HTML[index.html]
        CSS[style.css]
        JS[app.js]
    end

    subgraph Backend["后端 (Flask)"]
        APP[app.py<br/>入口]
        ROUTES[routes.py<br/>核心路由]
        ADMIN[routes_admin.py<br/>管理路由]
        MODELS[models.py<br/>模型调用]
        JUDGES[judges.py<br/>考官系统]
        PARSERS[parsers.py<br/>文件解析]
        KNOW[knowledge.py<br/>知识管理]
        CONFIG[config.py<br/>配置中心]
    end

    subgraph LLM["LLM 后端"]
        OLLAMA[Ollama<br/>本地模型]
        LMS[LM Studio<br/>本地模型]
        CLAUDE[Claude CLI<br/>OAuth]
        CODEX[Codex CLI<br/>OAuth]
        API[HTTP API<br/>Gemini/DeepSeek]
    end

    HTML --> ROUTES
    ROUTES --> MODELS
    ADMIN --> JUDGES
    ADMIN --> PARSERS
    ADMIN --> KNOW
    MODELS --> OLLAMA
    MODELS --> LMS
    MODELS --> CLAUDE
    JUDGES --> CLAUDE
    JUDGES --> CODEX
    JUDGES --> API
    CONFIG --> ROUTES
    CONFIG --> ADMIN
```

## 数据流

```mermaid
sequenceDiagram
    participant U as 用户
    participant F as 前端
    participant R as 路由层
    participant M as 模型层
    participant L as LLM

    U->>F: 输入问题 + 选择模型
    F->>R: POST /compare
    R->>M: 启动双模型线程
    par 模型A
        M->>L: 流式请求
        L-->>M: SSE chunks
    and 模型B
        M->>L: 流式请求
        L-->>M: SSE chunks
    end
    M-->>R: 结果队列
    R-->>F: SSE 实时推送
    F-->>U: 双面板实时显示
```

## 考官评测流程

```mermaid
graph LR
    A[对比完成] --> B{选择考官}
    B -->|Claude| C[Claude CLI<br/>OAuth 零成本]
    B -->|GPT| D[Codex CLI<br/>OAuth 零成本]
    B -->|Gemini| E[Gemini API<br/>需 API Key]
    B -->|DeepSeek| F[DeepSeek API<br/>需 API Key]
    C --> G[并行评判]
    D --> G
    E --> G
    F --> G
    G --> H[多考官评分汇总]
```

## 模块说明

| 文件 | 行数 | 职责 |
|------|------|------|
| `app.py` | 21 | Flask 入口 |
| `config.py` | 88 | 配置常量、全局状态、线程锁 |
| `models.py` | 222 | 模型注册、Ollama/Claude/OpenAI 流式调用 |
| `judges.py` | 218 | 考官系统、通用 HTTP LLM 调用器 |
| `parsers.py` | 129 | 文件解析（md/txt/html/pdf/json/csv/xlsx/db） |
| `knowledge.py` | 28 | 知识文件管理（线程安全） |
| `routes.py` | 242 | 核心路由（对话/对比/生成/评分/历史） |
| `routes_admin.py` | 239 | 管理路由（考官/知识/导出/健康检查） |

## 快速开始

### Windows
```bat
start.bat
```

### macOS / Linux
```bash
chmod +x start.sh && ./start.sh
```

### Docker
```bash
docker-compose up -d
```

### 手动启动
```bash
pip install -r requirements.txt
python app.py
# 打开 http://localhost:8100
```

## 功能特性

- **多模型并行对比** — 选择任意两个模型，实时流式对比生成结果
- **多轮对话** — 双面板独立多轮对话，支持上下文记忆
- **零成本双考官** — Claude CLI + Codex CLI OAuth 登录，无需 API Key
- **考官多选** — Claude / GPT / Gemini / DeepSeek 可同时选中并行评测
- **自定义评分规则** — 上传 md/json/txt 评分标准，考官按规则打分
- **知识文件注入** — 上传文档自动提取文本注入 prompt，支持 8 种格式
- **跨平台** — Windows / macOS / Linux / Docker
- **LM Studio 自动发现** — 动态扫描 localhost:1234 模型列表
- **批量数据导出** — 一键导出全部历史对比数据

## 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `OLLAMA_URL` | `http://localhost:11434/api/chat` | Ollama API |
| `OLLAMA_BASE` | `http://localhost:11434` | Ollama 基础 URL |
| `LMSTUDIO_URL` | `http://localhost:1234` | LM Studio API |

## 测试

```bash
# 单元测试
python -m pytest tests/ -v

# E2E 浏览器测试
python tests/e2e/test_interactive.py

# 多轮对话测试
python test_chat.py

# 双考官测试
python test_judge.py
```

## 技术栈

- **后端**: Flask + threading（SSE 流式）
- **前端**: 原生 HTML/CSS/JS（建筑极简设计系统）
- **LLM**: Ollama / LM Studio / Claude CLI / Codex CLI / HTTP API
- **测试**: pytest + Playwright + mypy
- **部署**: Docker / docker-compose

## License

MIT
