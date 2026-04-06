"""
配置常量和全局状态
"""
import os
import platform
import threading
from pathlib import Path

# ===== 跨平台命令检测 =====
IS_WINDOWS = platform.system() == "Windows"

# ===== 配置（支持环境变量覆盖，便于 Docker / 远程部署） =====
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/chat")
OLLAMA_BASE = os.environ.get("OLLAMA_BASE", "http://localhost:11434")
LMSTUDIO_URL = os.environ.get("LMSTUDIO_URL", "http://localhost:1234")
CLAUDE_CMD = "claude.cmd" if IS_WINDOWS else "claude"
CLAUDE_MODEL = "sonnet"
CODEX_CMD = "codex.cmd" if IS_WINDOWS else "codex"

HISTORY_DIR = Path(__file__).parent / "history"
HISTORY_DIR.mkdir(exist_ok=True)

UPLOAD_DIR = Path(__file__).parent / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 50MB

# ===== 模型注册表 =====
MODELS = {
    "gemma4": {"name": "Gemma 4 8B", "type": "ollama", "model_id": "gemma4"},
    "gemma4_31b": {"name": "Gemma 4 31B", "type": "ollama", "model_id": "gemma4:31b"},
    "gemma4_26b": {"name": "Gemma 4 26B MoE", "type": "ollama", "model_id": "gemma4:26b"},
    "qwen": {"name": "Qwen 3.5 27B", "type": "ollama", "model_id": "qwen3.5:27b"},
    "qwopus": {"name": "Qwopus 3.5 27B", "type": "ollama", "model_id": "qwopus:27b"},
    "claude": {"name": "Claude Sonnet", "type": "claude", "model_id": CLAUDE_MODEL},
    "qwen_coder": {
        "name": "Qwen3-Coder",
        "type": "openai_compat",
        "model_id": "qwen3-coder-plus",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "api_key_env": "DASHSCOPE_API_KEY",
        "extra_body": {"enable_thinking": True, "thinking_budget": 2048},
    },
    "minimax": {
        "name": "MiniMax 2.7",
        "type": "openai_compat",
        "model_id": "MiniMax-M2.7",
        "base_url": "https://api.minimax.io/v1",
        "api_key_env": "MINIMAX_API_KEY",
        "extra_body": {},
    },
}

# ===== 评测考官配置 =====
JUDGE_CONFIG = {
    "models": ["claude"],
    "temperature": 0.3,
    "api_keys": {},
    "custom_rules": "",
    "rules_filename": "",
}
judge_lock = threading.Lock()

# ===== 知识管理状态 =====
loaded_knowledge = {"text": "", "filename": ""}
knowledge_lock = threading.Lock()


def build_system_prompt(mode="explain", level=5):
    """构建系统提示词"""
    return "你是一个知识丰富的AI助手。请根据用户的问题给出清晰、准确、有深度的回答。输出纯中文。"


def build_user_prompt(topic, question, knowledge=""):
    """构建用户提示词，自动注入已上传的知识文件"""
    parts = []
    if topic:
        parts.append(f"【教学主题】：{topic}")
    if question:
        parts.append(f"【问题】：{question}")
    # 合并前端传入知识 + 后端已加载的知识文件
    all_knowledge = knowledge or ""
    with knowledge_lock:
        if loaded_knowledge.get("text"):
            all_knowledge += f"\n\n[来源文件: {loaded_knowledge['filename']}]\n{loaded_knowledge['text']}"
    if all_knowledge.strip():
        parts.append(f"【参考知识】：\n{all_knowledge[:4000]}")
    return "\n".join(parts)
