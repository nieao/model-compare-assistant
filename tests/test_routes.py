# -*- coding: utf-8 -*-
"""核心路由测试"""
import json


def test_index(client):
    """首页应返回 HTML"""
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"<!DOCTYPE html>" in resp.data or b"<html" in resp.data


def test_health(client):
    """健康检查应返回 JSON"""
    resp = client.get("/health")
    assert resp.status_code == 200
    data = json.loads(resp.data)
    assert "ollama" in data
    assert "lmstudio" in data


def test_models(client):
    """模型列表应包含内置模型"""
    resp = client.get("/models")
    assert resp.status_code == 200
    data = json.loads(resp.data)
    assert "gemma4" in data
    assert "claude" in data


def test_set_keys(client):
    """API Key 设置应成功"""
    resp = client.post("/set_keys", json={"DASHSCOPE_API_KEY": "test-key"})
    assert resp.status_code == 200
    assert json.loads(resp.data)["ok"] is True


def test_judge_config_get(client):
    """获取考官配置"""
    resp = client.get("/judge_config")
    assert resp.status_code == 200
    data = json.loads(resp.data)
    assert "models" in data
    assert "temperature" in data
    assert "has_keys" in data


def test_judge_config_post(client):
    """设置考官配置（多选）"""
    resp = client.post("/judge_config", json={
        "models": ["claude", "gpt"],
        "temperature": 0.5,
    })
    assert resp.status_code == 200
    data = json.loads(resp.data)
    assert data["ok"] is True
    assert data["config"]["models"] == ["claude", "gpt"]


def test_knowledge_lifecycle(client):
    """知识管理完整生命周期"""
    # 初始为空
    resp = client.get("/knowledge")
    data = json.loads(resp.data)
    assert data["char_count"] == 0

    # 清除（幂等）
    resp = client.post("/knowledge/clear")
    assert json.loads(resp.data)["ok"] is True


def test_export_data(client):
    """批量导出应返回 JSON"""
    resp = client.get("/export_data")
    assert resp.status_code == 200
    data = json.loads(resp.data)
    assert "exported_at" in data
    assert "records" in data


def test_generate_missing_input(client):
    """缺少输入应返回 400"""
    resp = client.post("/generate", json={"model": "gemma4"})
    assert resp.status_code == 400


def test_compare_missing_input(client):
    """缺少输入应返回 400"""
    resp = client.post("/compare", json={})
    assert resp.status_code == 400


def test_rate_missing_id(client):
    """评分缺少 comparison_id 应返回 400"""
    resp = client.post("/rate", json={})
    assert resp.status_code == 400


def test_upload_knowledge_no_file(client):
    """上传知识没有文件应返回 400"""
    resp = client.post("/upload_knowledge")
    assert resp.status_code == 400


def test_upload_judge_rules_no_file(client):
    """上传规则没有文件应返回 400"""
    resp = client.post("/upload_judge_rules")
    assert resp.status_code == 400
