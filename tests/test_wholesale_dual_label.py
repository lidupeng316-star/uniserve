"""批发「答+转」双标回归（2026-12-17 用户拍板）。

批发问题先实质作答（引用批发政策）同时标转人工销售跟进；
退款等其余高风险仍只给转人工话术，不附政策草稿。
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


def test_wholesale_qa_answer_and_handoff(client):
    headers = login(client)
    resp = client.post(
        "/api/qa/ask",
        json={"question": "批发采购磁吸充电宝，起订量多少？有什么阶梯价？"},
        headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["needs_human"] is True
    assert body["answer_and_handoff"] is True
    assert body["citations"], body
    # 实质作答：不是纯转人工话术
    assert "已转交人工客服，会尽快跟进回复您" not in body["answer"]


def test_wholesale_agent_answer_and_handoff(client):
    headers = login(client)
    resp = client.post(
        "/api/agent/chat",
        json={"message": "我们想批发采购编织数据线，起订量和阶梯价怎么算？",
              "session_key": "test-dual-label-1"},
        headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["needs_human"] is True
    assert body["answer_and_handoff"] is True
    assert "销售" in body["answer"]


def test_refund_still_handoff_only(client):
    headers = login(client)
    resp = client.post(
        "/api/agent/chat",
        json={"message": "我要全额退款，马上退钱给我",
              "session_key": "test-dual-label-2"},
        headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["needs_human"] is True
    assert body["answer_and_handoff"] is False
