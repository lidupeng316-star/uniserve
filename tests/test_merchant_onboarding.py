"""商家接入引导测试：四步进度自动检测、测试消息入队、嵌入代码生成。

口径：进度不靠商家自报勾选——知识看文档数、渠道看选定/就绪状态、
测试看审计事件、影子模式看确认标记；测试消息真实进会话队列。
每个用例建独立新商家租户，不污染种子租户计数。
"""
import os
import tempfile
import uuid

os.environ.setdefault(
    "UNISERVE_DATABASE_URL",
    f"sqlite:///{tempfile.mkdtemp(prefix='uniserve-merchant-')}/test.db")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def login(client, email="admin@demo.uniserve", password="demo123456"):
    resp = client.post("/api/auth/login",
                       json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def new_merchant(client):
    """开通一个全新空商家租户，返回其管理员 headers。"""
    suffix = uuid.uuid4().hex[:8]
    resp = client.post("/api/onboarding/start", headers=login(client), json={
        "tenant_name": f"接入引导测试商家{suffix}",
        "admin_email": f"merchant-{suffix}@example.com",
        "admin_password": "merchant-pass-1",
        "idempotency_key": f"merchant-{suffix}"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['admin_token']}"}


def progress(client, headers):
    resp = client.get("/api/onboarding/merchant-progress", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def steps_of(p):
    return {s["step"]: s for s in p["steps"]}


def test_progress_detection_and_full_flow(client):
    headers = new_merchant(client)
    assert client.get("/api/onboarding/merchant-progress").status_code == 401
    p = progress(client, headers)
    assert p["total"] == 4 and p["done_count"] == 0 and p["show_guide"]
    assert len(p["test_presets"]) == 3

    # 第 1 步：导入知识后自动检测完成
    imp = client.post("/api/knowledge/import", headers=headers, json={
        "title": "Magnetic Power Bank",
        "content": "The magnetic power bank works with iPhone 15 and other "
                   "MagSafe phones. It charges through the USB-C port.",
        "language": "en"})
    assert imp.status_code == 200, imp.text
    assert steps_of(progress(client, headers))["knowledge"]["done"] is True

    # 第 2 步：选渠道后自动完成；未知渠道 422
    assert client.post("/api/onboarding/merchant/select-channel",
                       json={"kind": "nope"},
                       headers=headers).status_code == 422
    p = client.post("/api/onboarding/merchant/select-channel",
                    json={"kind": "web"}, headers=headers).json()
    assert steps_of(p)["channel"]["done"] is True
    assert p["selected_channel"] == "web"

    # 第 3 步：模拟买家测试消息真实入队，带 AI 草稿与中文译文
    r = client.post("/api/onboarding/merchant/test-message",
                    json={"preset_id": "product_en"}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["draft_answer"]
    assert body["draft_zh"]["translation"]
    convs = client.get("/api/conversations", headers=headers).json()
    assert [c["id"] for c in convs] == [body["conversation_id"]]
    detail = client.get(f"/api/conversations/{body['conversation_id']}",
                        headers=headers).json()
    assert detail["messages"][0]["sender"] == "customer"
    assert steps_of(body["progress"])["test_message"]["done"] is True
    assert client.post("/api/onboarding/merchant/test-message",
                       json={"preset_id": "nope"},
                       headers=headers).status_code == 422

    # 第 4 步：开启影子模式后四步全完成，可关闭清单且不再显示
    p = client.post("/api/onboarding/merchant/enable-shadow",
                    headers=headers).json()
    assert p["completed"] is True and p["done_count"] == 4
    assert p["shadow_mode"] is True and p["show_guide"] is True
    p = client.post("/api/onboarding/merchant/dismiss-guide",
                    headers=headers).json()
    assert p["dismissed"] is True and p["show_guide"] is False


def test_embed_code_generates_real_key(client):
    headers = new_merchant(client)
    r = client.post("/api/onboarding/merchant/embed-code", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["api_key"].startswith("usk_live_")
    assert "/static/embed.js" in body["embed_code"]
    assert body["api_key"] in body["embed_code"]
    assert "data-uniserve-key" in body["embed_code"]
    # 生成嵌入代码同时完成第 2 步（选定独立站渠道）
    assert steps_of(body["progress"])["channel"]["done"] is True
    # 生成的 Key 真实可用：凭它调 widget 接口成功
    ok = client.post(
        "/api/widget/chat",
        json={"session_key": "merchant-embed-test", "message": "hello"},
        headers={"X-API-Key": body["api_key"]})
    assert ok.status_code == 200, ok.text
    # 嵌入脚本静态文件可访问且含按钮逻辑
    js = client.get("/static/embed.js")
    assert js.status_code == 200
    assert "uniserve-widget-btn" in js.text
    # 客服角色不能生成嵌入代码/选渠道
    agent = login(client, "agent@demo.uniserve")
    assert client.post("/api/onboarding/merchant/embed-code",
                       headers=agent).status_code == 403
    assert client.post("/api/onboarding/merchant/select-channel",
                       json={"kind": "email"},
                       headers=agent).status_code == 403
