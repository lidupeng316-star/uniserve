"""商家自助 AI 模型 + 渠道凭据：加密/掩码/测试连接 mock/权限/状态驱动。"""
import json
import urllib.error

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import AiModelConfig, AuditEvent, ChannelCredential
from app.services import ai_config, channel_config
from sqlalchemy import select


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _login(client, email, password="demo123456"):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="module")
def admin(client):
    return _login(client, "admin@demo.uniserve")


@pytest.fixture(scope="module")
def agent(client):
    return _login(client, "agent@demo.uniserve")


FAKE_KEY = "sk-test-fake-key-1234567890abcd"


def test_ai_config_save_masked_and_encrypted(client, admin):
    r = client.put("/api/settings/ai-model", headers=admin, json={
        "preset": "deepseek", "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat", "api_key": FAKE_KEY, "enabled": True,
        "monthly_cap_enabled": True, "monthly_cap_usd": 5})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["configured"] and data["mode"] == "external"
    assert data["api_key_masked"] == "••••abcd"
    assert FAKE_KEY not in r.text
    with SessionLocal() as db:
        row = db.scalar(select(AiModelConfig))
        assert row.api_key_encrypted != FAKE_KEY
        assert ai_config.decrypt_key(row.api_key_encrypted) == FAKE_KEY
        # 审计不记 Key 值
        events = db.scalars(select(AuditEvent).where(
            AuditEvent.event_type == "ai_config_updated")).all()
        assert events and all(FAKE_KEY not in e.payload_json for e in events)
    # 保存后路由同步指向外部模型
    s = client.get("/api/settings", headers=admin).json()
    assert s["settings"]["model_route_default_provider"] == "openai_compatible"
    assert s["external_llm_configured"] is True


def test_ai_config_agent_cannot_edit(client, agent):
    r = client.put("/api/settings/ai-model", headers=agent, json={
        "preset": "deepseek", "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat", "api_key": FAKE_KEY})
    assert r.status_code == 403
    r = client.get("/api/settings/ai-model", headers=agent)
    assert r.status_code == 200 and FAKE_KEY not in r.text


def test_ai_test_connection_mock(client, admin, monkeypatch):
    def fake_chat(base_url, api_key, model, messages, timeout=20, max_tokens=None):
        assert api_key == FAKE_KEY
        return {"choices": [{"message": {"content": "OK"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1}}
    monkeypatch.setattr(ai_config, "_chat_completion", fake_chat)
    r = client.post("/api/settings/ai-model/test", headers=admin, json={
        "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat",
        "api_key": FAKE_KEY})
    assert r.status_code == 200 and r.json()["ok"] is True

    def bad_chat(*a, **k):
        raise urllib.error.HTTPError("url", 401, "unauthorized", {}, None)
    monkeypatch.setattr(ai_config, "_chat_completion", bad_chat)
    r = client.post("/api/settings/ai-model/test", headers=admin, json={
        "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat",
        "api_key": "sk-wrong-key-0000"})
    assert r.status_code == 200 and r.json()["ok"] is False
    assert "Key 无效" in r.json()["message"]


def test_ai_cap_blocked_falls_back(client, admin):
    with SessionLocal() as db:
        from app.services import audit
        audit.record(db, 1, "qa_ask", actor="test", payload={"usage": {
            "provider": "openai_compatible", "estimated_cost_usd": 99.0,
            "actual_input_tokens": 10, "actual_output_tokens": 5}}, commit=True)
        blocked, reason = ai_config.cap_blocked(db, 1)
        assert blocked and "上限" in reason
    data = client.get("/api/settings/ai-model", headers=admin).json()
    assert data["cap_blocked"] is True and data["mode"] == "local"
    assert data["usage"]["calls"] >= 1
    # 清理：删配置回到本地模式，并移除测试用量事件避免污染其他用例
    with SessionLocal() as db:
        for e in db.scalars(select(AuditEvent).where(
                AuditEvent.event_type == "qa_ask",
                AuditEvent.actor == "test")).all():
            db.delete(e)
        db.commit()
    r = client.delete("/api/settings/ai-model", headers=admin)
    assert r.status_code == 200 and r.json()["configured"] is False


def test_channel_config_save_masked_status(client, admin, agent):
    r = client.put("/api/channels/shopify/config", headers=admin, json={
        "shop_domain": "demo-store.myshopify.com",
        "access_token": "shpat_fake_token_9876"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "configured" and data["status_label"] == "待验证"
    token_field = [f for f in data["fields"] if f["name"] == "access_token"][0]
    assert token_field["masked"] == "••••9876" and token_field["value"] == ""
    assert "shpat_fake_token_9876" not in r.text
    with SessionLocal() as db:
        row = db.scalar(select(ChannelCredential).where(
            ChannelCredential.kind == "shopify"))
        secrets = json.loads(row.secrets_json)
        assert ai_config.decrypt_key(secrets["access_token"]) == "shpat_fake_token_9876"
    r = client.put("/api/channels/shopify/config", headers=agent, json={
        "shop_domain": "x.myshopify.com", "access_token": "shpat_x"})
    assert r.status_code == 403


def test_channel_test_connection_mock(client, admin, monkeypatch):
    monkeypatch.setitem(channel_config._TESTERS, "shopify",
                        lambda cfg: "Shopify 连接成功：已连上店铺「Demo」")
    r = client.post("/api/channels/shopify/config/test", headers=admin, json={})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert r.json()["status"]["status"] == "connected"

    def boom(cfg):
        raise urllib.error.HTTPError("url", 401, "unauthorized", {}, None)
    monkeypatch.setitem(channel_config._TESTERS, "shopify", boom)
    r = client.post("/api/channels/shopify/config/test", headers=admin, json={})
    assert r.json()["ok"] is False and "凭据无效" in r.json()["message"]
    assert r.json()["status"]["status"] == "configured"
    client.delete("/api/channels/shopify/config", headers=admin)


def test_channel_missing_required_422(client, admin):
    r = client.put("/api/channels/email/config", headers=admin, json={
        "email_address": "support@example.com"})
    assert r.status_code == 422 and "必填" in r.json()["detail"]


def test_whatsapp_verify_token_from_merchant_config(client, admin):
    r = client.put("/api/channels/whatsapp/config", headers=admin, json={
        "phone_number_id": "123456789", "access_token": "wa-fake-token-1111",
        "verify_token": "my-verify-2026"})
    assert r.status_code == 200, r.text
    r = client.get("/api/channels/whatsapp/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "my-verify-2026",
        "hub.challenge": "challenge-42"})
    assert r.status_code == 200 and r.text == "challenge-42"
    r = client.get("/api/channels/whatsapp/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "wrong",
        "hub.challenge": "x"})
    assert r.status_code == 403
    client.delete("/api/channels/whatsapp/config", headers=admin)
