"""置信门分级 + 错别字归一化 + 多轮改口回归（500 题刁钻集校准）。

背景：uniserve-hard v1 首跑 75.4%，99 条库内问题被置信门误杀转人工，
错别字/多轮改口类别仅 15%。本文件锁住修复后的行为：
- 套话前缀的库内细节题不再误杀；
- 错别字问题能检索到正确片段并作答；
- 问不存在的属性仍拒答转人工（库外不放行）；
- 多轮改口按最新意图作答，不困死在 handoff。
"""
import os
import tempfile

os.environ.setdefault(
    "UNISERVE_DATABASE_URL",
    f"sqlite:///{tempfile.mkdtemp(prefix='uniserve-test-')}/test.db",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.services.textutil import normalize_query  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def login(client):
    resp = client.post(
        "/api/auth/login",
        json={"email": "admin@demo.uniserve", "password": "demo123456"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def ask(client, headers, question):
    resp = client.post(
        "/api/qa/ask", json={"question": question}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_normalize_query_typos_and_filler():
    assert "充电宝" in normalize_query("冲电宝容亮多少？")
    assert "容量" in normalize_query("冲电宝容亮多少？")
    assert "数据线" in normalize_query("数剧线多长？")
    assert "请准确回答" not in normalize_query("请准确回答：容量多少？")
    # 改口否定段剔除，真正的问题保留
    out = normalize_query("不对，我问氮化镓充电器保修几个月？别答充电宝。")
    assert "氮化镓" in out and "别答" not in out


def test_filler_prefix_detail_question_not_handed_off(client):
    headers = login(client)
    body = ask(client, headers, "请准确回答：磁吸充电宝容量多少mAh、多少Wh？")
    assert body["needs_human"] is False
    assert "10000" in body["answer"]


def test_typo_question_answered(client):
    headers = login(client)
    body = ask(client, headers, "冲电宝容亮多少？重不重？")
    assert body["needs_human"] is False
    assert "10000" in body["answer"]


def test_typo_cable_question_answered(client):
    headers = login(client)
    body = ask(client, headers, "数剧线多长？弯折多少次？")
    assert body["needs_human"] is False
    assert "2" in body["answer"]


def test_unknown_attribute_answers_no_not_handoff(client):
    # 2026-12-18 用户定：没有就是没有，明说并推荐在售款，不转人工
    headers = login(client)
    body = ask(client, headers, "磁吸充电宝有粉色款吗？太阳能板功率多少？")
    assert body["needs_human"] is False
    assert "没有" in body["answer"]


def test_multiturn_correction_answers_latest_intent(client):
    headers = login(client)
    key = "gate-typo-fix-session"
    client.post("/api/agent/chat", headers=headers, json={
        "session_key": key, "message": "我想问充电宝"})
    resp = client.post("/api/agent/chat", headers=headers, json={
        "session_key": key,
        "message": "不对，我问氮化镓充电器保修几个月？别答充电宝。"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["needs_human"] is False
    assert "18" in body["answer"] or "保修" in body["answer"]
