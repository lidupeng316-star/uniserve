"""阶段 0 冒烟测试：登录、401、会话列表/详情、人工回复、租户隔离、订单查询。

用临时 SQLite 库跑，不碰开发库。
"""
import os
import tempfile

os.environ["UNISERVE_DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/test.db"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    # 用上下文管理器触发 lifespan（建表 + 种子数据）
    with TestClient(app) as c:
        yield c


def login(client, email="admin@demo.uniserve", password="demo123456"):
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def test_health_and_index(client):
    assert client.get("/api/health").json()["ok"] is True
    assert "UniServe" in client.get("/").text


def test_unauthorized_returns_401(client):
    assert client.get("/api/conversations").status_code == 401
    assert client.get(
        "/api/conversations", headers={"Authorization": "Bearer garbage"}
    ).status_code == 401
    resp = client.post(
        "/api/auth/login",
        json={"email": "admin@demo.uniserve", "password": "wrong"},
    )
    assert resp.status_code == 401


def test_login_list_detail_reply_resolve_flow(client):
    headers = login(client)
    me = client.get("/api/auth/me", headers=headers).json()
    assert me["tenant_name"] == "我的店铺"
    assert me["role"] == "admin"

    convs = client.get("/api/conversations", headers=headers).json()
    # 阶段 0 种子 13 条 + 阶段 3 历史种子 34 条
    assert len(convs) == 47
    # 对照租户的会话不可见
    assert all("Other tenant" not in c["subject"] for c in convs)

    waiting = client.get(
        "/api/conversations", params={"status": "waiting_human"}, headers=headers
    ).json()
    assert len(waiting) == 5
    # 阶段 3：待人工按紧急度排序，投诉（高风险+高优先+等待最久）排第一
    assert waiting[0]["intent"] == "complaint"
    assert waiting[0]["urgency_score"] >= waiting[-1]["urgency_score"]
    assert waiting[0]["urgency_reasons"]
    amazon = client.get(
        "/api/conversations", params={"channel": "amazon"}, headers=headers
    ).json()
    assert amazon and all(c["channel_kind"] == "amazon" for c in amazon)

    detail = client.get(f"/api/conversations/{waiting[0]['id']}", headers=headers).json()
    assert detail["messages"]
    assert detail["summary_zh"]

    reply = client.post(
        f"/api/conversations/{waiting[0]['id']}/reply",
        json={"body": "您好，我们正在为您处理，请稍等。"},
        headers=headers,
    )
    assert reply.status_code == 200
    assert reply.json()["sender"] == "agent"

    resolved = client.post(
        f"/api/conversations/{waiting[0]['id']}/resolve", headers=headers
    )
    assert resolved.json()["status"] == "resolved"


def test_tenant_isolation(client):
    demo = login(client)
    other = login(client, "admin@other.uniserve")
    demo_convs = client.get("/api/conversations", headers=demo).json()
    other_convs = client.get("/api/conversations", headers=other).json()
    assert len(other_convs) == 1
    # 跨租户读详情 → 404
    resp = client.get(f"/api/conversations/{demo_convs[0]['id']}", headers=other)
    assert resp.status_code == 404
    # 跨租户订单查询 → 404
    resp = client.get("/api/orders/112-4839201-7738456", headers=other)
    assert resp.status_code == 404


def test_products_orders_stats(client):
    headers = login(client)
    products = client.get("/api/products", headers=headers).json()
    assert [p["sku"] for p in products[:8]] == [
        "PB-MAG-10000", "CH-GAN-65W", "CB-BRAID-2M", "EB-ANC-PRO",
        "SW-FIT-S2", "ST-MAG-3IN1", "HB-USBC-7IN1", "SP-BT-MINI",
    ]
    assert len(products) >= 208  # CSV 扩充 200 款

    order = client.get("/api/orders/112-4839201-7738456", headers=headers).json()
    assert order["status"] == "shipped"
    assert order["shipment"]["status"] == "in_transit"

    stats = client.get("/api/stats", headers=headers).json()
    # 阶段 0 种子 13 条在今日 + 阶段 3 待人工演示 1 条（等待 8 小时）
    assert stats["today_conversations"] >= 10
    # 前一个测试已把 1 条待人工会话标记解决，5 - 1 = 4
    assert stats["waiting_human"] == 4
    # 阶段 3：AI 独立解决为真实统计（种子中已解决且无人工消息的会话）
    assert stats["ai_resolved"] >= 17


def test_shop_name_editable_by_admin_only(client):
    headers = login(client)
    assert client.get("/api/settings", headers=headers).json()["shop_name"] == "我的店铺"
    r = client.put("/api/settings/shop-name", headers=headers,
                   json={"shop_name": "鹏哥的店"})
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/me", headers=headers).json()["tenant_name"] == "鹏哥的店"
    # 空名拒绝；客服角色无权改
    assert client.put("/api/settings/shop-name", headers=headers,
                      json={"shop_name": "  "}).status_code == 422
    agent = login(client, email="agent@demo.uniserve")
    assert client.put("/api/settings/shop-name", headers=agent,
                      json={"shop_name": "乱改"}).status_code == 403
    # 还原，避免影响其他用例顺序
    client.put("/api/settings/shop-name", headers=headers,
               json={"shop_name": "我的店铺"})
