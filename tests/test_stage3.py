"""阶段 3 冒烟测试：队列紧急度排序、转人工摘要、分析 API、草稿采纳埋点、
批量解决、设置中心、知识缺口聚类、租户隔离。

与其它测试共用同一临时库（种子含阶段 3 历史数据）。
"""
import os
import tempfile

os.environ.setdefault(
    "UNISERVE_DATABASE_URL",
    f"sqlite:///{tempfile.mkdtemp(prefix='uniserve-test3-')}/test.db",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def login(client, email="admin@demo.uniserve", password="demo123456"):
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def test_queue_urgency_sort_and_reasons(client):
    headers = login(client)
    waiting = client.get(
        "/api/conversations", params={"status": "waiting_human"}, headers=headers
    ).json()
    assert len(waiting) >= 3
    scores = [c["urgency_score"] for c in waiting]
    assert scores == sorted(scores, reverse=True)
    # 原因可解释：每条都有等待标签，队列中存在高风险意图标签
    # （注：test_smoke 已解决掉紧急度第一的投诉会话，故不断言具体第一名）
    assert all(
        any("等待" in r or "刚刚" in r for r in c["urgency_reasons"])
        for c in waiting
    )
    assert any(
        any("高风险" in r for r in c["urgency_reasons"]) for c in waiting
    )
    assert waiting[0]["wait_minutes"] > 60
    # 全部会话列表里待人工排在最前（视觉第一顺位）
    all_convs = client.get("/api/conversations", headers=headers).json()
    first_statuses = [c["status"] for c in all_convs[: len(waiting)]]
    assert all(s == "waiting_human" for s in first_statuses)


def test_queue_sort_setting_toggle_and_weights(client):
    headers = login(client)
    # 关闭排序开关 -> 按更新时间倒序，紧急度字段仍返回但顺序变化
    resp = client.put(
        "/api/settings", json={"queue_sort_enabled": False}, headers=headers
    )
    assert resp.status_code == 200
    waiting_off = client.get(
        "/api/conversations", params={"status": "waiting_human"}, headers=headers
    ).json()
    updated = [c["updated_at"] for c in waiting_off]
    assert updated == sorted(updated, reverse=True)
    # 恢复开关，并把等待权重拉满：等待最久的应冲到第一
    client.put(
        "/api/settings",
        json={"queue_sort_enabled": True, "queue_wait_weight_per_hour": 24},
        headers=headers,
    )
    waiting = client.get(
        "/api/conversations", params={"status": "waiting_human"}, headers=headers
    ).json()
    assert waiting[0]["wait_minutes"] == max(c["wait_minutes"] for c in waiting)
    # 恢复默认权重，避免影响后续测试
    client.put(
        "/api/settings", json={"queue_wait_weight_per_hour": 1.0}, headers=headers
    )


def test_settings_validation_and_roles(client):
    headers = login(client)
    assert client.get("/api/settings").status_code == 401
    data = client.get("/api/settings", headers=headers).json()
    assert data["can_edit"] is True
    assert data["settings"]["canned_replies"]
    # 越界与未知字段 422
    assert client.put(
        "/api/settings", json={"queue_risk_weight": 999}, headers=headers
    ).status_code == 422
    assert client.put(
        "/api/settings", json={"no_such_field": 1}, headers=headers
    ).status_code == 422
    assert client.put(
        "/api/settings",
        json={"queue_high_risk_intents": ["not_an_intent"]},
        headers=headers,
    ).status_code == 422
    # 客服角色只读
    agent = login(client, "agent@demo.uniserve")
    assert client.get("/api/settings", headers=agent).json()["can_edit"] is False
    assert client.put(
        "/api/settings", json={"queue_risk_weight": 5}, headers=agent
    ).status_code == 403


def test_handoff_summary_auto_generated(client):
    headers = login(client)
    convs = client.get("/api/conversations", headers=headers).json()
    wholesale = next(
        c for c in convs if c["subject"].startswith("Wholesale pricing")
    )
    draft = client.post(
        f"/api/conversations/{wholesale['id']}/ai-draft", headers=headers
    ).json()
    assert draft["intent"] == "wholesale"
    assert draft["needs_human"] is True
    assert draft["draft_event_id"]
    summary = draft["summary_zh"]
    for section in ("买家诉求：", "已查信息：", "卡点：", "建议动作："):
        assert section in summary
    assert "500 units" in summary  # 买家原文进摘要
    detail = client.get(
        f"/api/conversations/{wholesale['id']}", headers=headers
    ).json()
    assert detail["status"] == "waiting_human"  # 真正进入待人工队列
    assert detail["summary_zh"] == summary
    # 手动重新生成
    regen = client.post(
        f"/api/conversations/{wholesale['id']}/summary", headers=headers
    ).json()
    assert "买家诉求：" in regen["summary_zh"]


def test_draft_adoption_tracking(client):
    headers = login(client)
    before = client.get("/api/analytics/overview", headers=headers).json()[
        "draft_adoption"
    ]
    convs = client.get("/api/conversations", headers=headers).json()
    target = next(c for c in convs if c["subject"] == "Where is my order?")

    # 原样采纳
    d1 = client.post(
        f"/api/conversations/{target['id']}/ai-draft", headers=headers
    ).json()
    client.post(
        f"/api/conversations/{target['id']}/reply",
        json={"body": d1["answer"], "draft_event_id": d1["draft_event_id"]},
        headers=headers,
    )
    # 编辑后发送
    d2 = client.post(
        f"/api/conversations/{target['id']}/ai-draft", headers=headers
    ).json()
    client.post(
        f"/api/conversations/{target['id']}/reply",
        json={"body": d2["answer"] + " Thanks for your patience!",
              "draft_event_id": d2["draft_event_id"]},
        headers=headers,
    )
    # 弃用
    d3 = client.post(
        f"/api/conversations/{target['id']}/ai-draft", headers=headers
    ).json()
    r = client.post(
        f"/api/conversations/{target['id']}/draft-discard",
        json={"draft_event_id": d3["draft_event_id"]},
        headers=headers,
    )
    assert r.json()["recorded"] is True
    # 重复弃用不重复计数
    r = client.post(
        f"/api/conversations/{target['id']}/draft-discard",
        json={"draft_event_id": d3["draft_event_id"]},
        headers=headers,
    )
    assert r.json()["recorded"] is False

    after = client.get("/api/analytics/overview", headers=headers).json()[
        "draft_adoption"
    ]
    assert after["generated"] == before["generated"] + 3
    assert after["adopted"] == before["adopted"] + 1
    assert after["edited"] == before["edited"] + 1
    assert after["discarded"] == before["discarded"] + 1
    assert 0 < after["adoption_rate"] <= 1


def test_bulk_resolve_and_tenant_isolation(client):
    headers = login(client)
    other = login(client, "admin@other.uniserve")
    pending = client.get(
        "/api/conversations", params={"status": "pending"}, headers=headers
    ).json()
    assert len(pending) >= 2
    ids = [c["id"] for c in pending[:2]]
    # 对照租户批量操作演示租户会话：全部跳过，不泄露存在性
    r = client.post(
        "/api/conversations/bulk-resolve",
        json={"conversation_ids": ids}, headers=other,
    ).json()
    assert r["resolved_count"] == 0 and r["skipped_count"] == 2
    # 本租户批量解决
    r = client.post(
        "/api/conversations/bulk-resolve",
        json={"conversation_ids": ids}, headers=headers,
    ).json()
    assert r["resolved_count"] == 2
    for conv_id in ids:
        detail = client.get(f"/api/conversations/{conv_id}", headers=headers).json()
        assert detail["status"] == "resolved"
    # 空选择 422
    assert client.post(
        "/api/conversations/bulk-resolve",
        json={"conversation_ids": []}, headers=headers,
    ).status_code == 422


def test_analytics_overview_and_isolation(client):
    headers = login(client)
    assert client.get("/api/analytics/overview").status_code == 401
    ov = client.get("/api/analytics/overview?days=30", headers=headers).json()
    assert ov["total_conversations"] >= 44
    assert 0 < ov["ai_resolution_rate"] <= 1
    assert 0 < ov["handoff_rate"] < 1
    assert ov["avg_first_response_minutes"] is not None
    assert ov["avg_resolution_minutes"] is not None
    intents = {i["intent"] for i in ov["intent_distribution"]}
    # 旧种子意图已归一化，不出现 pre_sale/logistics 等旧名
    assert "product_info" in intents
    assert not ({"pre_sale", "logistics", "return", "order_query"} & intents)
    assert len(ov["daily_trend"]) == 30
    assert ov["tool_stats"] and ov["handoff_reasons"]
    # 对照租户只有自己的 1 条会话，分析不串租户
    other = login(client, "admin@other.uniserve")
    ov_other = client.get("/api/analytics/overview", headers=other).json()
    assert ov_other["total_conversations"] == 1
    gaps_other = client.get("/api/analytics/knowledge-gaps", headers=other).json()
    assert gaps_other["refused_total"] == 0 and gaps_other["gaps"] == []


def test_knowledge_gaps_clustering(client):
    headers = login(client)
    gaps = client.get("/api/analytics/knowledge-gaps", headers=headers).json()
    assert gaps["refused_total"] >= 20
    assert len(gaps["gaps"]) >= 5
    top = gaps["gaps"][0]
    assert "pink" in top["representative_question"].lower()
    assert top["count"] >= 4  # 英文 3 条 + 西语 rosa 1 条跨语言聚类
    assert top["suggested_topic"]
    assert all(g["count"] >= gaps["min_count"] for g in gaps["gaps"])
    # 阈值调高后上榜变少
    strict = client.get(
        "/api/analytics/knowledge-gaps?min_count=4", headers=headers
    ).json()
    assert len(strict["gaps"]) < len(gaps["gaps"])
    assert all(g["count"] >= 4 for g in strict["gaps"])
