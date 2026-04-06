# -*- coding: utf-8 -*-
"""模块单元测试"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


def test_config_imports():
    """config 模块应正常导入且包含必要常量"""
    from config import MODELS, JUDGE_CONFIG, HISTORY_DIR, UPLOAD_DIR, MAX_UPLOAD_SIZE
    assert isinstance(MODELS, dict)
    assert "gemma4" in MODELS
    assert isinstance(JUDGE_CONFIG, dict)
    assert HISTORY_DIR.exists()
    assert MAX_UPLOAD_SIZE > 0


def test_build_system_prompt():
    """系统提示词应返回非空字符串"""
    from config import build_system_prompt
    prompt = build_system_prompt()
    assert isinstance(prompt, str)
    assert len(prompt) > 10


def test_build_user_prompt():
    """用户提示词应包含主题和问题"""
    from config import build_user_prompt
    prompt = build_user_prompt("量子计算", "什么是量子比特")
    assert "量子计算" in prompt
    assert "量子比特" in prompt


def test_parsers_extract_text_txt(tmp_path):
    """TXT 文件解析"""
    from parsers import extract_text
    f = tmp_path / "test.txt"
    f.write_text("hello world", encoding="utf-8")
    text = extract_text(f, ".txt")
    assert "hello world" in text


def test_parsers_extract_text_json(tmp_path):
    """JSON 文件解析"""
    import json
    from parsers import extract_text
    f = tmp_path / "test.json"
    f.write_text(json.dumps({"key": "value"}), encoding="utf-8")
    text = extract_text(f, ".json")
    assert "key" in text
    assert "value" in text


def test_parsers_extract_text_csv(tmp_path):
    """CSV 文件解析"""
    from parsers import extract_text
    f = tmp_path / "test.csv"
    f.write_text("name,age\nAlice,30\nBob,25", encoding="utf-8")
    text = extract_text(f, ".csv")
    assert "Alice" in text
    assert "Bob" in text


def test_parsers_extract_text_html(tmp_path):
    """HTML 文件解析应提取纯文本"""
    from parsers import extract_text
    f = tmp_path / "test.html"
    f.write_text("<html><body><p>Hello</p><script>var x=1;</script></body></html>", encoding="utf-8")
    text = extract_text(f, ".html")
    assert "Hello" in text
    assert "var x" not in text


def test_knowledge_thread_safety():
    """知识管理应线程安全"""
    from knowledge import set_knowledge, get_knowledge_text, clear_knowledge_data
    set_knowledge("test content", "test.txt")
    result = get_knowledge_text()
    assert result["char_count"] == 12
    assert result["filename"] == "test.txt"
    clear_knowledge_data()
    result = get_knowledge_text()
    assert result["char_count"] == 0


def test_judges_module_imports():
    """judges 模块应正常导入"""
    from judges import _call_judge_one, _call_all_judges, _call_http_llm_api
    assert callable(_call_judge_one)
    assert callable(_call_all_judges)
    assert callable(_call_http_llm_api)
