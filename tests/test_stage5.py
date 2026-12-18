"""阶段 5 测试：渠道适配器/API Key/限流/影子模式/演示只读/开通向导。

口径：未配置真实渠道时状态必须如实标注模拟/未配置，模拟发送不真发；
widget 必须 API Key（公开演示开时可用演示 Key）。
"""
import hashlib
import hmac
import json
import os
import tempfile

os.environ.setdefault(
    "UNISERVE_DATABASE_URL",
    f"sqlite:///{tempfile.mkdtemp(prefix='uniserve-stage5-')}/test.db")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.services import auto_reply, channels as channels_svc  # noqa: E402

CHANNEL_ENV = [v for spec in channels_svc.CHANNEL_SPECS.values()
               for v in spec["env_vars"]]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def clean_channel_env(monkeypatch):
    for name in CHANNEL_ENV + ["UNISERVE_WHATSAPP_TENANT_ID"]:
        monkeypatch.delenv(name, raising=False)
    channels_svc.reset_rate_limits()
    yield
    channels_svc.reset_rate_limits()


def login(client, email="admin@demo.uniserve", password="demo123456"):
    resp = client.post("/api/auth/login",
                       json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def put_settings(client, headers, patch):
    resp = client.put("/api/settings", json=patch, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["settings"]


# ---------------------------------------------------------------- 渠道状态

def test_channel_statuses_honest(client, monkeypatch):
    headers = login(client)
    data = client.get("/api/channels", headers=headers).json()
    by_kind = {c["kind"]: c for c in data["channels"]}
    assert set(by_kind) == {"web", "email", "shopify", "whatsapp", "amazon"}
    # 未填凭据：未接入，不冒充已连接；自助表单字段齐全
    for kind in ("email", "shopify", "whatsapp", "amazon"):
        assert by_kind[kind]["status"] == "not_configured", by_kind[kind]
        assert by_kind[kind]["status_label"] == "未接入"
        assert by_kind[kind]["config"]["fields"]
    assert by_kind["web"]["status"] in ("configured", "connected")
    assert client.get("/api/channels").status_code == 401
    # 环境变量兜底齐全也只标「待验证」，不标已接入、不回显值
    for name in channels_svc.CHANNEL_SPECS["whatsapp"]["env_vars"]:
        monkeypatch.setenv(name, "secret-value-should-not-leak")
    data = client.get("/api/channels", headers=headers).json()
    wa = {c["kind"]: c for c in data["channels"]}["whatsapp"]
    assert wa["status"] == "configured"
    assert wa["status_label"] == "待验证"
    assert "secret-value-should-not-leak" not in json.dumps(data)


# ---------------------------------------------------------------- API Key

def test_api_key_lifecycle_and_widget_auth(client):
    headers = login(client)
    agent = login(client, "agent@demo.uniserve")
    assert client.post("/api/channels/web/api-keys", json={"name": "x"},
                       headers=agent).status_code == 403
    created = client.post("/api/channels/web/api-keys",
                          json={"name": "独立站主站"}, headers=headers)
    assert created.status_code == 200, created.text
    key = created.json()["api_key"]
    assert key.startswith("usk_live_")
    listed = client.get("/api/channels/web/api-keys", headers=headers).json()
    mine = [k for k in listed["api_keys"] if k["id"] == created.json()["id"]][0]
    assert mine["is_active"] is True
    assert key not in json.dumps(listed)  # 列表不回明文/哈希
    # 无 Key / 错 Key 401；店铺 Key 可用
    q = {"session_key": "s5-key", "message": "hello"}
    assert client.post("/api/widget/chat", json=q).status_code == 401
    assert client.post("/api/widget/chat", json=q,
                       headers={"X-API-Key": "usk_live_wrong"}).status_code == 401
    ok = client.post("/api/widget/chat", json=q, headers={"X-API-Key": key})
    assert ok.status_code == 200, ok.text
    # 吊销立即失效；跨租户吊销 404
    other = login(client, "admin@other.uniserve")
    assert client.delete(f"/api/channels/web/api-keys/{created.json()['id']}",
                         headers=other).status_code == 404
    revoked = client.delete(f"/api/channels/web/api-keys/{created.json()['id']}",
                            headers=headers)
    assert revoked.json()["is_active"] is False
    assert client.post("/api/widget/chat", json=q,
                       headers={"X-API-Key": key}).status_code == 401


def test_widget_rate_limit_429(client):
    headers = login(client)
    key = client.post("/api/channels/web/api-keys", json={"name": "限流测试"},
                      headers=headers).json()["api_key"]
    put_settings(client, headers, {"widget_rate_limit_per_minute": 2})
    try:
        channels_svc.reset_rate_limits()
        q = {"session_key": "s5-rate", "message": "hello"}
        # 限流按 IP 计（审计 M8）：访客上限 = 设置值 x4，换 session 绕不过
        codes = [client.post("/api/widget/chat",
                             json={"session_key": f"s5-rate-{i}",
                                   "message": "hello"},
                             headers={"X-API-Key": key}).status_code
                 for i in range(9)]
        assert codes[:8] == [200] * 8 and codes[8] == 429
    finally:
        put_settings(client, headers, {"widget_rate_limit_per_minute": 30})
        channels_svc.reset_rate_limits()


def test_public_demo_switch(client):
    headers = login(client)
    key = client.post("/api/channels/web/api-keys", json={"name": "演示开关测试"},
                      headers=headers).json()["api_key"]
    q = {"question": "How long is the cable warranty?"}
    demo = {"X-API-Key": "demo-widget-key"}
    assert client.post("/api/widget/ask", json=q, headers=demo).status_code == 200
    put_settings(client, headers, {"public_demo_enabled": False})
    try:
        # 公开演示关：演示 Key 拒绝，店铺 Key 仍可用
        assert client.post("/api/widget/ask", json=q,
                           headers=demo).status_code == 401
        assert client.post("/api/widget/ask", json=q,
                           headers={"X-API-Key": key}).status_code == 200
    finally:
        put_settings(client, headers, {"public_demo_enabled": True})


# ---------------------------------------------------------------- 模拟渠道

def test_email_simulate_inbound_shadow_mode(client):
    headers = login(client)
    put_settings(client, headers, {"auto_reply_shadow_mode": True,
                                   "auto_reply_enabled": False})
    resp = client.post("/api/channels/email/simulate-inbound", headers=headers,
                       json={"customer_name": "Sim Buyer",
                             "email": "sim5@example.com", "subject": "Compatibility",
                             "body": "Hi, does the magnetic power bank work "
                                     "with an iPhone 15?"})
    assert resp.status_code == 200, resp.text
    r = resp.json()
    assert r["simulated"] is True and r["conversation_id"]
    assert r["auto_reply"]["action"] == "draft_only"
    assert "影子模式" in r["auto_reply"]["reason"]
    assert r["draft_answer"]
    detail = client.get(f"/api/conversations/{r['conversation_id']}",
                        headers=headers).json()
    # 影子模式只拟草稿：会话里没有 AI 自动发送消息
    assert [m["sender"] for m in detail["messages"]] == ["customer"]
    assert detail["channel_kind"] == "email"
    logs = client.get("/api/channels/logs?kind=email", headers=headers).json()
    assert any(log["conversation_id"] == r["conversation_id"]
               and log["direction"] == "inbound"
               and log["status"] == "simulated" for log in logs)


def test_auto_reply_policy_and_auto_send(client):
    # 策略判定单元口径
    base = {"auto_reply_shadow_mode": False, "auto_reply_enabled": True,
            "auto_reply_allowed_intents": ["product_info"],
            "auto_reply_confidence_threshold": 0.8}
    assert auto_reply.decide(base, intent="product_info", confidence=0.9)["action"] == "auto_send"
    assert auto_reply.decide(base, intent="product_info", confidence=0.5)["action"] == "draft_only"
    assert auto_reply.decide(base, intent="general_qa", confidence=0.99)["action"] == "draft_only"
    assert auto_reply.decide(base, intent="refund", confidence=0.99)["action"] == "handoff"
    assert auto_reply.decide({**base, "auto_reply_shadow_mode": True},
                             intent="product_info", confidence=0.99)["action"] == "draft_only"
    # 放开后模拟邮件自动发送（渠道未配置，发送日志如实 simulated）
    headers = login(client)
    put_settings(client, headers, {
        "auto_reply_shadow_mode": False, "auto_reply_enabled": True,
        "auto_reply_allowed_intents": ["product_info", "general_qa"],
        "auto_reply_confidence_threshold": 0.3})
    try:
        r = client.post("/api/channels/email/simulate-inbound", headers=headers,
                        json={"customer_name": "Auto Buyer",
                              "email": "auto5@example.com", "subject": "Compatibility",
                              "body": "Does the magnetic power bank work "
                                      "with an iPhone 15?"}).json()
        assert r["auto_reply"]["action"] == "auto_send", r
        assert r["outbound"]["status"] == "simulated"  # 未真发
        detail = client.get(f"/api/conversations/{r['conversation_id']}",
                            headers=headers).json()
        assert [m["sender"] for m in detail["messages"]] == ["customer", "ai"]
    finally:
        put_settings(client, headers, {"auto_reply_shadow_mode": True,
                                       "auto_reply_enabled": False})


def test_shopify_simulation_sync_idempotent(client):
    other = login(client, "admin@other.uniserve")  # 用对照租户，不污染演示店
    r1 = client.post("/api/channels/shopify/sync", headers=other,
                     json={"mode": "simulation"}).json()
    assert r1["source"] == "shopify_simulation" and r1["simulated"] is True
    assert r1["products"]["created"] == 2 and r1["orders"]["created"] == 2
    r2 = client.post("/api/channels/shopify/sync", headers=other,
                     json={"mode": "simulation"}).json()
    assert r2["products"] == {"created": 0, "updated": 2}
    assert r2["orders"] == {"created": 0, "updated": 2}
    products = client.get("/api/products", headers=other).json()
    assert {p["sku"] for p in products} >= {"SHOPIFY-DEMO-PB", "SHOPIFY-DEMO-CABLE"}
    # 未配置时真实同步明确 409
    assert client.post("/api/channels/shopify/sync", headers=other,
                       json={"mode": "real"}).status_code == 409


def test_whatsapp_verify_signature_and_payload(client, monkeypatch):
    payload = {"entry": [{"changes": [{"value": {
        "contacts": [{"wa_id": "15550002222", "profile": {"name": "WA Buyer"}}],
        "messages": [{"from": "15550002222", "id": "wamid.1", "type": "text",
                      "text": {"body": "Does the charger support PPS?"}}],
        "statuses": [{"id": "wamid.old", "status": "delivered"}]}}]}]}
    parsed = channels_svc.parse_whatsapp_payload(payload)
    assert len(parsed) == 1 and parsed[0]["phone"] == "+15550002222"
    # verify token 校验
    monkeypatch.setenv("UNISERVE_WHATSAPP_VERIFY_TOKEN", "verify-me")
    ok = client.get("/api/channels/whatsapp/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "verify-me",
        "hub.challenge": "12345"})
    assert ok.status_code == 200 and ok.text == "12345"
    assert client.get("/api/channels/whatsapp/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "wrong",
        "hub.challenge": "12345"}).status_code == 403
    # 签名校验：错签名 403，对签名入会话
    monkeypatch.setenv("UNISERVE_WHATSAPP_APP_SECRET", "app-secret")
    raw = json.dumps(payload).encode()
    bad = client.post("/api/channels/whatsapp/webhook", content=raw,
                      headers={"Content-Type": "application/json",
                               "X-Hub-Signature-256": "sha256=deadbeef"})
    assert bad.status_code == 403
    sig = "sha256=" + hmac.new(b"app-secret", raw, hashlib.sha256).hexdigest()
    good = client.post("/api/channels/whatsapp/webhook", content=raw,
                       headers={"Content-Type": "application/json",
                                "X-Hub-Signature-256": sig})
    assert good.status_code == 200, good.text
    assert good.json()["received"] == 1
    # 管理员模拟 payload 走同一解析链路
    headers = login(client)
    sim = client.post("/api/channels/whatsapp/simulate-webhook",
                      headers=headers, json=payload)
    assert sim.status_code == 200 and sim.json()["simulated"] is True


def test_amazon_compliance_block_on_outbound(client):
    headers = login(client)
    r = client.post("/api/channels/amazon/simulate-inbound", headers=headers,
                    json={"customer_name": "Amazon Buyer",
                          "email": "amz5@example.com", "subject": "Question",
                          "body": "Does the cable support 100W charging?"}).json()
    conv_id = r["conversation_id"]
    blocked = client.post("/api/channels/amazon/send", headers=headers, json={
        "conversation_id": conv_id,
        "body": "Please leave a 5-star review and we will send a gift card."})
    assert blocked.status_code == 422
    assert "合规" in blocked.json()["detail"]
    logs = client.get("/api/channels/logs?kind=amazon", headers=headers).json()
    assert any(log["status"] == "blocked_compliance" for log in logs)
    ok = client.post("/api/channels/amazon/send", headers=headers, json={
        "conversation_id": conv_id,
        "body": "Yes, the braided cable supports up to 100W PD charging."})
    assert ok.status_code == 200 and ok.json()["status"] == "simulated"
    # SP-API 未配置同步 409；邮件未配置拉取 409
    assert client.post("/api/channels/amazon/sync",
                       headers=headers).status_code == 409
    assert client.post("/api/channels/email/fetch",
                       headers=headers).status_code == 409


# ---------------------------------------------------------------- 演示站

def test_demo_readonly_and_reset(client):
    demo = login(client, "demo@demo.uniserve")
    me = client.get("/api/auth/me", headers=demo).json()
    assert me["tenant_is_readonly"] is True and me["role"] == "viewer"
    convs = client.get("/api/conversations", headers=demo)
    assert convs.status_code == 200 and len(convs.json()) >= 3
    conv_id = convs.json()[0]["id"]
    # 全部写操作 403 只读提示
    for resp in [
        client.post(f"/api/conversations/{conv_id}/reply", headers=demo,
                    json={"body": "hi"}),
        client.put("/api/settings", headers=demo,
                   json={"public_demo_enabled": False}),
        client.post("/api/knowledge/import", headers=demo,
                    json={"title": "x", "content": "y"}),
        client.post("/api/demo/reset", headers=demo),
    ]:
        assert resp.status_code == 403, resp.text
        assert "只读" in resp.json()["detail"]
    # 管理员重置：演示数据回种子快照
    headers = login(client)
    status = client.get("/api/demo/status", headers=headers).json()
    assert status["can_reset"] is True and status["reset_enabled"] is True
    reset = client.post("/api/demo/reset", headers=headers)
    assert reset.status_code == 200 and reset.json()["reseeded"] is True
    convs = client.get("/api/conversations", headers=demo).json()
    assert len(convs) == 3
    assert client.get("/demo").status_code == 200


# ---------------------------------------------------------------- 开通向导

def test_onboarding_wizard_flow_and_isolation(client):
    headers = login(client)
    body = {"tenant_name": "东莞耳机卖家（向导测试）",
            "admin_email": "wizard-shop@example.com",
            "admin_password": "wizard-pass-1",
            "idempotency_key": "wiz-test-1"}
    started = client.post("/api/onboarding/start", headers=headers, json=body)
    assert started.status_code == 200, started.text
    r = started.json()
    assert r["current_step"] == "knowledge" and r["admin_token"]
    # 幂等重放：同键不重复建租户
    replay = client.post("/api/onboarding/start", headers=headers, json=body).json()
    assert replay["tenant_id"] == r["tenant_id"]
    assert replay["idempotent_replay"] is True
    new_admin = {"Authorization": f"Bearer {r['admin_token']}"}
    # 跳步 409
    assert client.post("/api/onboarding/steps/channels", headers=new_admin,
                       json={"kinds": ["web"]}).status_code == 409
    # 导入知识 -> 选渠道 -> 策略（影子模式）
    step = client.post("/api/onboarding/steps/knowledge", headers=new_admin, json={
        "title": "退换货政策", "content": "签收后 30 天内可退换货，需保留原包装。"})
    assert step.status_code == 200 and step.json()["current_step"] == "channels"
    step = client.post("/api/onboarding/steps/channels", headers=new_admin,
                       json={"kinds": ["web", "email"]})
    assert step.json()["current_step"] == "auto_reply"
    step = client.post("/api/onboarding/steps/auto-reply", headers=new_admin, json={
        "shadow_mode": True, "auto_reply_enabled": False,
        "confidence_threshold": 0.85})
    assert step.json()["completed"] is True
    # 重复提交同一步幂等
    again = client.post("/api/onboarding/steps/auto-reply", headers=new_admin, json={
        "shadow_mode": True, "auto_reply_enabled": False,
        "confidence_threshold": 0.85})
    assert again.status_code == 200 and again.json()["completed"] is True
    status = client.get("/api/onboarding/status", headers=new_admin).json()
    assert [s["status"] for s in status["steps"]] == ["done"] * 4
    # 新管理员可登录，策略已进设置中心，租户隔离
    logged = login(client, "wizard-shop@example.com", "wizard-pass-1")
    settings = client.get("/api/settings", headers=logged).json()["settings"]
    assert settings["auto_reply_shadow_mode"] is True
    assert settings["auto_reply_confidence_threshold"] == 0.85
    assert client.get("/api/conversations", headers=logged).json() == []
    demo_conv = client.get("/api/conversations", headers=headers).json()[0]["id"]
    assert client.get(f"/api/conversations/{demo_conv}",
                      headers=logged).status_code == 404
    # 无向导记录的租户查状态 404；客服角色不能开通
    assert client.get("/api/onboarding/status", headers=headers).status_code == 404
    agent = login(client, "agent@demo.uniserve")
    assert client.post("/api/onboarding/start", headers=agent, json={
        **body, "admin_email": "another@example.com",
        "idempotency_key": "wiz-test-2"}).status_code == 403


def test_settings_stage5_validation(client):
    headers = login(client)
    assert client.put("/api/settings", headers=headers, json={
        "auto_reply_allowed_intents": ["nope"]}).status_code == 422
    assert client.put("/api/settings", headers=headers, json={
        "auto_reply_confidence_threshold": 1.5}).status_code == 422
    assert client.put("/api/settings", headers=headers, json={
        "widget_rate_limit_per_minute": 0}).status_code == 422
    settings = client.get("/api/settings", headers=headers).json()["settings"]
    assert settings["auto_reply_shadow_mode"] is True  # 出厂默认影子模式
