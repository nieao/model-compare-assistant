"""
知识管理状态
"""
from config import loaded_knowledge, knowledge_lock


def get_knowledge_text():
    """获取当前加载的知识信息（线程安全）"""
    with knowledge_lock:
        return {
            "filename": loaded_knowledge["filename"],
            "char_count": len(loaded_knowledge["text"]),
            "text": loaded_knowledge["text"][:500],
        }


def set_knowledge(text, filename):
    """设置知识内容（线程安全）"""
    with knowledge_lock:
        loaded_knowledge["text"] = text
        loaded_knowledge["filename"] = filename


def clear_knowledge_data():
    """清除已加载的知识（线程安全）"""
    with knowledge_lock:
        loaded_knowledge["text"] = ""
        loaded_knowledge["filename"] = ""
