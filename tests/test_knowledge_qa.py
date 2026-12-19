"""阶段 1 冒烟测试：知识入库/检索/问答带引用/无依据转人工/租户隔离。

与 test_smoke 共用同一临时库（种子知识随 lifespan 写入）。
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


def login(client, email="admin@demo.uniserve", password="demo123456"):
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def test_seed_knowledge_and_search(client):
    headers = login(client)
    docs = client.get("/api/knowledge/docs", headers=headers).json()
    assert len(docs) >= 13
    assert all(d["chunk_count"] > 0 for d in docs)

    resp = client.post(
        "/api/knowledge/search",
        json={"query": "MacBook Air 65W charger", "top_k": 3},
        headers=headers,
    )
    results = resp.json()["results"]
    assert results and "氮化镓" in results[0]["doc_title"]
    assert results[0]["bm25"] > 0 and results[0]["cosine"] > 0


def test_import_versioning_and_chunks(client):
    headers = login(client)
    body = {
        "title": "测试导入文档",
        "content": "# 测试产品\n## 规格\n测试产品重量 100g，支持快速充电。\n\n## 保修\n保修期 6 个月。",
        "source_type": "product",
        "format": "markdown",
    }
    doc = client.post("/api/knowledge/import", json=body, headers=headers).json()
    assert doc["version"] == 1 and doc["chunk_count"] >= 2

    body["content"] = "# 测试产品\n## 规格\n测试产品重量 120g，支持快速充电。"
    doc2 = client.post("/api/knowledge/import", json=body, headers=headers).json()
    assert doc2["version"] == 2

    chunks = client.get(
        f"/api/knowledge/docs/{doc2['id']}/chunks", headers=headers
    ).json()
    assert "120g" in chunks["chunks"][0]["content"]

    csv_doc = client.post(
        "/api/knowledge/import",
        json={
            "title": "CSV 产品表", "format": "csv", "source_type": "product",
            "content": "sku,name,weight\nXX-1,测试配件,50g\n",
        },
        headers=headers,
    ).json()
    assert csv_doc["chunk_count"] == 1


def test_qa_with_citations_multilingual(client):
    headers = login(client)
    en = client.post(
        "/api/qa/ask",
        json={"question": "Does the magnetic power bank work with iPhone 15?"},
        headers=headers,
    ).json()
    assert en["language"] == "en" and not en["needs_human"]
    assert en["citations"] and "[1]" in en["answer"]
    assert en["provider"] == "local_extractive"

    zh = client.post(
        "/api/qa/ask", json={"question": "氮化镓充电器保修多久？"}, headers=headers
    ).json()
    assert zh["language"] == "zh" and "24" in zh["answer"]

    es = client.post(
        "/api/qa/ask",
        json={"question": "¿Cuánto tarda el envío a América Latina?"},
        headers=headers,
    ).json()
    assert es["language"] == "es" and "10-15" in es["answer"]


def test_qa_refusal_and_risk_transfer(client):
    headers = login(client)
    unknown = client.post(
        "/api/qa/ask",
        json={"question": "What will the weather be in Shenzhen tomorrow?"},
        headers=headers,
    ).json()
    assert unknown["needs_human"] is True

    risk = client.post(
        "/api/qa/ask",
        json={"question": "My package never arrived. I want a full refund right now."},
        headers=headers,
    ).json()
    assert risk["needs_human"] is True and risk["reason"]


def test_ai_draft_and_widget(client):
    headers = login(client)
    convs = client.get("/api/conversations", headers=headers).json()
    draft = client.post(
        f"/api/conversations/{convs[0]['id']}/ai-draft", headers=headers
    ).json()
    assert draft["answer"] and "confidence" in draft and "citations" in draft

    widget = client.post(
        "/api/widget/ask",
        json={"question": "How long is the cable warranty?"},
        headers={"X-API-Key": "demo-widget-key"},  # 阶段5：widget 需 Key
    ).json()
    assert "12" in widget["answer"]


def test_knowledge_tenant_isolation(client):
    demo = login(client)
    other = login(client, "admin@other.uniserve")
    demo_docs = client.get("/api/knowledge/docs", headers=demo).json()
    other_docs = client.get("/api/knowledge/docs", headers=other).json()
    assert demo_docs and other_docs == []
    resp = client.get(
        f"/api/knowledge/docs/{demo_docs[0]['id']}/chunks", headers=other
    )
    assert resp.status_code == 404
    assert client.get("/api/knowledge/docs").status_code == 401


def test_catalog_v2_new_products_qa_and_idempotent_upgrade(client):
    """目录 v2：8 产品/13 文档，新品三语问答带引用，老库补齐幂等。"""
    headers = login(client)
    docs = client.get("/api/knowledge/docs", headers=headers).json()
    titles = [d["title"] for d in docs]
    for name in ["降噪耳机", "智能手表", "充电座", "扩展坞", "蓝牙音箱"]:
        assert any(name in t for t in titles), name

    en = client.post(
        "/api/qa/ask",
        json={"question": "Does the 7-in-1 USB-C hub support 4K@60Hz HDMI?"},
        headers=headers,
    ).json()
    assert not en["needs_human"] and "4k@60hz" in en["answer"].lower()
    assert any("扩展坞" in c["doc_title"] for c in en["citations"])

    zh = client.post(
        "/api/qa/ask",
        json={"question": "三合一磁吸充电座是充电宝吗？能不插电用吗？"},
        headers=headers,
    ).json()
    assert not zh["needs_human"] and "没有内置电池" in zh["answer"]

    es = client.post(
        "/api/qa/ask",
        json={"question": "¿El altavoz Bluetooth portátil es IPX7?"},
        headers=headers,
    ).json()
    assert not es["needs_human"] and "ipx7" in es["answer"].lower()

    # 补齐函数重复调用不重复种产品/文档（标记防重入）
    from app.catalog_seed import seed_catalog_v2_if_needed
    from app.db import SessionLocal

    with SessionLocal() as db:
        assert seed_catalog_v2_if_needed(db) is False
    products = client.get("/api/products", headers=headers).json()
    assert len(products) >= 208
