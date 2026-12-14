"""中文译文：种子句精确译、句式模板保留变量、词典兜底、中文直通、API 鉴权。"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.translate import translate_local, translate_to_zh


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth_headers(client):
    r = client.post("/api/auth/login", json={
        "email": "admin@demo.uniserve", "password": "demo123456"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_seed_buyer_message_exact():
    r = translate_local(
        "The braided cable stopped charging after only two weeks. "
        "Can I get a replacement?")
    assert "编织数据线" in r["translation"]
    assert "换" in r["translation"]
    assert r["provider"] == "local_rules"
    assert r["coverage"] == 1.0


def test_seed_spanish_refund():
    r = translate_local(
        "Mi paquete nunca llegó y el rastreo dice que intentaron "
        "entregarlo. Quiero un reembolso completo ahora.")
    assert "包裹" in r["translation"] and "全额退款" in r["translation"]


def test_template_keeps_order_no():
    r = translate_local(
        "Hi James, your order 112-4839201-7738456 has left our Los Angeles "
        "facility and is on its way. Estimated delivery is Dec 18.")
    assert "112-4839201-7738456" in r["translation"]
    assert "预计送达" in r["translation"]


def test_phrase_fallback_and_coverage_note():
    # 词典碎片不再展示：译不全明示暂无完整译文（防中英混杂）
    r = translate_local("Hello, the charger is broken and I want a refund please.")
    assert r["provider"] == "none" and "暂无完整译文" in r["translation"]


def test_chinese_passthrough():
    r = translate_to_zh("您好，订单已发货，预计三天送达。")
    assert r["translation"].startswith("您好")
    assert r["coverage"] == 1.0


def test_translate_api_requires_auth(client):
    r = client.post("/api/translate", json={"text": "Where is my order?"})
    assert r.status_code == 401


def test_translate_api_ok(client, auth_headers):
    r = client.post("/api/translate", json={"text": "Where is my order?"},
                    headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert "订单" in body["translation"]
    assert body["provider"] == "local_rules"


def test_screenshot_complaint_full_chinese():
    """用户截图两条：必须整句中文，不许半英半中。"""
    r = translate_to_zh(
        "This is the second time delivery failed. "
        "I want to file a complaint and will report you.")
    assert r["translation"] == "这已经是第二次配送失败了。我要投诉，还要举报你们。"
    r2 = translate_to_zh(
        "I'm truly sorry for the repeated trouble. "
        "A teammate is taking over your case right away.")
    assert "深表歉意" in r2["translation"] and "repeated" not in r2["translation"]


def test_all_seed_templates_covered():
    """seed_stage3 全部模板外语消息整句覆盖。"""
    from app.seed_stage3 import _TEMPLATES
    from app.services.translate import _is_mixed
    for intent, lang, subject, buyer, ai_reply, agent_reply in _TEMPLATES:
        for text in (buyer, ai_reply, agent_reply):
            if not text or lang == "zh":
                continue
            r = translate_local(text)
            assert r["coverage"] == 1.0, (text, r)
            assert not _is_mixed(r["translation"]), (text, r)


def test_unknown_sentence_no_mixed_output(monkeypatch):
    """译不全宁可明示暂无完整译文，禁止中英混杂。"""
    monkeypatch.setenv("UNISERVE_TRANSLATE_PROVIDER", "local_rules")
    r = translate_to_zh("Quantum bananas are flying over Mars tonight.")
    assert r["provider"] == "none" and r["coverage"] == 0.0
    assert "暂无完整译文" in r["translation"]
    assert "Quantum" not in r["translation"]


def test_machine_translation_masks_pii(monkeypatch):
    """免费机翻外发前脱敏订单号/邮箱，译后还原。"""
    import app.services.translate as tr
    seen = {}

    def fake_mymemory(text, src):
        seen["sent"] = text
        return "您的订单 ZXORDER1ZX 已发货，请查收邮箱 ZXEMAIL0ZX。"

    monkeypatch.setattr(tr, "_mt_mymemory", fake_mymemory)
    monkeypatch.setattr(tr, "_mt_libretranslate", lambda t, s: None)
    monkeypatch.setenv("UNISERVE_TRANSLATE_PROVIDER", "auto")
    tr._cache.clear()
    r = tr.translate_to_zh(
        "Your order 112-4839201-7738456 has shipped, "
        "details sent to buyer1@example.com for confirmation.")
    assert "112-4839201-7738456" not in seen["sent"]
    assert "buyer1@example.com" not in seen["sent"]
    assert "112-4839201-7738456" in r["translation"]
    assert "buyer1@example.com" in r["translation"]
    assert r["provider"] == "machine"


def test_machine_failure_falls_back_to_none(monkeypatch):
    import app.services.translate as tr
    monkeypatch.setattr(tr, "_mt_mymemory", lambda t, s: None)
    monkeypatch.setattr(tr, "_mt_libretranslate", lambda t, s: None)
    monkeypatch.setenv("UNISERVE_TRANSLATE_PROVIDER", "auto")
    tr._cache.clear()
    r = tr.translate_to_zh("An entirely novel sentence about purple elephants.")
    assert r["provider"] == "none"
    assert "暂无完整译文" in r["translation"]
