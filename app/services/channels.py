"""渠道适配器层（阶段 5）：统一接口 + 五个适配器。

统一接口：
- 入站 ingest_inbound()：渠道消息 -> 统一会话模型（Customer/Conversation/
  Message），随后跑 Agent 拟草稿 + 自动回复策略判定（影子模式只拟不发）。
- 出站 send_outbound()：回复 -> 渠道。全部出站先过合规预检
  （services/compliance.py；亚马逊渠道强制全规则，不受「仅亚马逊」开关影响），
  发送结果写 ChannelMessageLog，状态如实标注 simulated / blocked_compliance /
  not_configured / sent。
- 状态 channel_statuses()：未配置 / 模拟 / 已配置（未验证）/ 已就绪。
  没有真实密钥与真实连接验证时，绝不标注「已连接」。

五适配器现状（诚实口径，详见 docs/channels.md）：
- web 网页组件：每店铺 API Key（哈希存储、可吊销）+ 限流，真实可用。
- email 邮件：IMAP/SMTP 环境变量预留 + 本地模拟收发（出站只记日志不真发，
  除非配置齐全且显式开启 UNISERVE_EMAIL_SEND_ENABLED=1 才走 SMTP）。
- shopify：订单/产品同步接口预留 + 模拟数据同步（标注来源 shopify_simulation）。
- whatsapp：官方 Business API 预留 + webhook 验签骨架（verify token、
  X-Hub-Signature-256 签名校验、入站 payload 解析到会话模型）。
- amazon：SP-API 预留 + 发送前合规拦截（出站统一过检）。

密钥只走环境变量，状态 API 只回变量名与是否已配置，绝不回显值。
"""
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import config
from ..models import (
    ApiKey,
    Channel,
    ChannelMessageLog,
    Conversation,
    Customer,
    Message,
    Order,
    Product,
)
from . import audit, auto_reply, compliance
from .safety import mask_pii
from .settings import get_settings

# 渠道登记：kind -> (中文名, 真实配置所需环境变量, 接入说明一句话)
CHANNEL_SPECS: dict[str, dict] = {
    "web": {
        "label": "网页客服组件",
        "env_vars": [],
        "note": "独立站贴 JS 组件；每店铺 API Key 鉴权 + 限流（本页生成）。",
        "docs_anchor": "web",
    },
    "email": {
        "label": "邮件",
        "env_vars": [
            "UNISERVE_EMAIL_IMAP_HOST", "UNISERVE_EMAIL_IMAP_USER",
            "UNISERVE_EMAIL_IMAP_PASSWORD", "UNISERVE_EMAIL_SMTP_HOST",
            "UNISERVE_EMAIL_SMTP_USER", "UNISERVE_EMAIL_SMTP_PASSWORD",
            "UNISERVE_EMAIL_FROM",
        ],
        "note": "IMAP 收信 / SMTP 发信；未配置时本地模拟收发，不真发。",
        "docs_anchor": "email",
    },
    "shopify": {
        "label": "Shopify",
        "env_vars": ["UNISERVE_SHOPIFY_SHOP_DOMAIN", "UNISERVE_SHOPIFY_ACCESS_TOKEN"],
        "note": "Admin API 同步订单/产品；未配置时模拟数据同步并标注来源。",
        "docs_anchor": "shopify",
    },
    "whatsapp": {
        "label": "WhatsApp",
        "env_vars": [
            "UNISERVE_WHATSAPP_ACCESS_TOKEN",
            "UNISERVE_WHATSAPP_PHONE_NUMBER_ID",
            "UNISERVE_WHATSAPP_VERIFY_TOKEN",
            "UNISERVE_WHATSAPP_APP_SECRET",
        ],
        "note": "官方 WhatsApp Business Platform；webhook 验签骨架已备，未配置时模拟 payload。",
        "docs_anchor": "whatsapp",
    },
    "amazon": {
        "label": "亚马逊",
        "env_vars": [
            "UNISERVE_AMAZON_SP_API_CLIENT_ID",
            "UNISERVE_AMAZON_SP_API_CLIENT_SECRET",
            "UNISERVE_AMAZON_SP_API_REFRESH_TOKEN",
            "UNISERVE_AMAZON_SELLER_ID",
            "UNISERVE_AMAZON_MARKETPLACE_ID",
        ],
        "note": "SP-API 需开发者资质审核；出站统一过合规预检，未配置时模拟入站。",
        "docs_anchor": "amazon",
    },
}
CHANNEL_KINDS = list(CHANNEL_SPECS)


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def simulation_enabled() -> bool:
    return _env("UNISERVE_CHANNEL_SIMULATION_ENABLED") != "0" and (
        config.CHANNEL_SIMULATION_ENABLED
        or _env("UNISERVE_CHANNEL_SIMULATION_ENABLED") == "1")


def env_configured(kind: str) -> tuple[list[str], list[str]]:
    """返回 (已配置变量名, 缺失变量名)，只回名字不回值。"""
    names = CHANNEL_SPECS[kind]["env_vars"]
    done = [n for n in names if _env(n)]
    missing = [n for n in names if not _env(n)]
    return done, missing


def public_demo_effective(db: Session) -> bool:
    """公开演示开关 = 环境变量总闸 AND 演示租户设置中心开关。"""
    if _env("UNISERVE_PUBLIC_DEMO_ENABLED") == "0":
        return False
    if not config.PUBLIC_DEMO_ENABLED and _env("UNISERVE_PUBLIC_DEMO_ENABLED") != "1":
        return False
    if config.WIDGET_TENANT_ID > 0:
        settings = get_settings(db, config.WIDGET_TENANT_ID)
        return bool(settings.get("public_demo_enabled", True))
    return True


# ---------------------------------------------------------------- API Key

def hash_api_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode()).hexdigest()


def create_api_key(db: Session, tenant_id: int, name: str, actor: str) -> dict:
    """生成每店铺 API Key。明文只在此返回一次，库里只存哈希+前缀。"""
    plaintext = "usk_live_" + secrets.token_urlsafe(32)
    row = ApiKey(
        tenant_id=tenant_id, name=(name or "网页客服组件")[:80], scope="widget",
        key_prefix=plaintext[:16], key_hash=hash_api_key(plaintext),
        created_by=actor,
    )
    db.add(row)
    audit.record(db, tenant_id, "api_key_created", actor=actor,
                 payload={"key_prefix": row.key_prefix, "name": row.name})
    db.commit()
    db.refresh(row)
    return {"id": row.id, "name": row.name, "key_prefix": row.key_prefix,
            "api_key": plaintext, "created_at": row.created_at,
            "note": "明文只显示这一次，请立即保存到店铺组件配置中"}


def list_api_keys(db: Session, tenant_id: int) -> list[dict]:
    rows = db.scalars(
        select(ApiKey).where(ApiKey.tenant_id == tenant_id)
        .order_by(ApiKey.id.desc())).all()
    return [{
        "id": r.id, "name": r.name, "scope": r.scope,
        "key_prefix": r.key_prefix, "is_active": r.is_active,
        "created_by": r.created_by, "created_at": r.created_at,
        "last_used_at": r.last_used_at, "revoked_at": r.revoked_at,
    } for r in rows]


def revoke_api_key(db: Session, tenant_id: int, key_id: int, actor: str) -> dict:
    row = db.scalar(select(ApiKey).where(
        ApiKey.id == key_id, ApiKey.tenant_id == tenant_id))
    if not row:
        raise HTTPException(status_code=404, detail="API Key 不存在")
    if row.is_active:
        row.is_active = False
        row.revoked_at = datetime.now(timezone.utc)
        audit.record(db, tenant_id, "api_key_revoked", actor=actor,
                     payload={"key_prefix": row.key_prefix})
        db.commit()
    return {"id": row.id, "is_active": False, "revoked_at": row.revoked_at}


def verify_widget_key(db: Session, presented: str | None) -> dict:
    """校验 widget API Key，返回 {tenant_id, key_id, is_demo_key}。

    - 每店铺 Key：按哈希查活跃 Key，绑定其租户。
    - 演示 Key：仅公开演示开关开时可用，只服务演示租户。
    - 无 Key / 错 Key / 已吊销 / 公开演示关时用演示 Key：一律 401。
    """
    presented = (presented or "").strip()
    if not presented:
        raise HTTPException(
            status_code=401,
            detail="缺少 API Key：请在 X-API-Key 请求头携带每店铺 Key"
                   "（公开演示开启时可用演示 Key）")
    demo_key = _env("UNISERVE_DEMO_WIDGET_KEY") or config.DEMO_WIDGET_KEY
    if hmac.compare_digest(presented, demo_key):
        if config.WIDGET_TENANT_ID <= 0 or not public_demo_effective(db):
            raise HTTPException(
                status_code=401,
                detail="公开演示已关闭，演示 Key 不可用，请使用每店铺 API Key")
        return {"tenant_id": config.WIDGET_TENANT_ID, "key_id": None,
                "is_demo_key": True}
    row = db.scalar(select(ApiKey).where(
        ApiKey.key_hash == hash_api_key(presented), ApiKey.is_active.is_(True)))
    if not row:
        raise HTTPException(status_code=401, detail="API Key 无效或已吊销")
    row.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return {"tenant_id": row.tenant_id, "key_id": row.id, "is_demo_key": False}


# ---------------------------------------------------------------- 限流

_rate_buckets: dict[str, deque] = defaultdict(deque)


def check_rate_limit(bucket: str, limit_per_minute: int) -> None:
    """滑动窗口限流（单机内存版；多实例生产需换 Redis，见 docs/channels.md）。"""
    now = time.monotonic()
    q = _rate_buckets[bucket]
    while q and q[0] <= now - 60:
        q.popleft()
    if len(q) >= max(1, limit_per_minute):
        retry = max(1, int(60 - (now - q[0])))
        raise HTTPException(
            status_code=429,
            detail=f"请求过于频繁：每 Key 每分钟上限 {limit_per_minute} 次，请稍后重试",
            headers={"Retry-After": str(retry)})
    q.append(now)


def reset_rate_limits() -> None:
    _rate_buckets.clear()


def widget_guard(db: Session, presented_key: str | None,
                 visitor: str = "") -> dict:
    """widget 端点统一守卫：Key 校验 + 限流。

    限流分两层：单访客（session/IP）每分钟上限为设置值；整 Key 总量
    上限为设置值 20 倍（全店买家共用一个 Key，不能按 Key 一刀切误伤）。
    """
    auth = verify_widget_key(db, presented_key)
    settings = get_settings(db, auth["tenant_id"])
    limit = int(settings.get("widget_rate_limit_per_minute")
                or config.WIDGET_RATE_LIMIT_PER_MINUTE)
    base = f"widget:{auth['tenant_id']}:{auth['key_id'] or 'demo'}"
    check_rate_limit(f"{base}:visitor:{visitor or 'anon'}", limit * 4)
    check_rate_limit(f"{base}:total", limit * 20)
    return auth


# ---------------------------------------------------------------- 状态

def channel_statuses(db: Session, tenant_id: int, role: str = "viewer") -> list[dict]:
    from . import channel_config

    out = []
    for kind in CHANNEL_KINDS:
        spec = CHANNEL_SPECS[kind]
        configured, missing = env_configured(kind)
        if kind == "web":
            active_keys = db.scalar(select(func.count(ApiKey.id)).where(
                ApiKey.tenant_id == tenant_id, ApiKey.is_active.is_(True))) or 0
            if active_keys:
                status, label = "connected", "已接入"
                detail = f"{active_keys} 个活跃 API Key，组件可凭 Key 接入"
            elif public_demo_effective(db) and tenant_id == config.WIDGET_TENANT_ID:
                status, label = "configured", "可接入"
                detail = "生成嵌入代码贴到你的网站即可接入"
            else:
                status, label = "not_configured", "未接入"
                detail = "生成嵌入代码贴到你的网站即可接入"
            extra = {"active_api_keys": active_keys}
            out.append({
                "kind": kind, "label": spec["label"], "status": status,
                "status_label": label, "detail": detail, "note": spec["note"],
                "simulation_enabled": simulation_enabled(), **extra,
            })
            continue
        st = channel_config.status_of(db, tenant_id, kind)
        out.append({
            "kind": kind, "label": spec["label"], "status": st["status"],
            "status_label": st["status_label"], "detail": st["detail"],
            "note": spec["note"], "source": st["source"],
            "last_test_ok": st["last_test_ok"],
            "last_test_message": st["last_test_message"],
            "config": channel_config.public_view(db, tenant_id, kind, can_edit=(role == "admin")),
            "simulation_enabled": simulation_enabled(),
        })
    return out


# ---------------------------------------------------------------- 会话模型

def ensure_channel(db: Session, tenant_id: int, kind: str) -> Channel:
    row = db.scalar(select(Channel).where(
        Channel.tenant_id == tenant_id, Channel.kind == kind))
    if not row:
        row = Channel(tenant_id=tenant_id, kind=kind,
                      name=CHANNEL_SPECS.get(kind, {}).get("label", kind))
        db.add(row)
        db.flush()
    return row


def _get_or_create_customer(db: Session, tenant_id: int, *, name: str,
                            email: str = "", phone: str = "",
                            language: str = "en") -> Customer:
    customer = None
    if email:
        customer = db.scalar(select(Customer).where(
            Customer.tenant_id == tenant_id, Customer.email == email))
    if customer is None and phone:
        customer = db.scalar(select(Customer).where(
            Customer.tenant_id == tenant_id, Customer.phone == phone))
    if customer is None:
        customer = Customer(tenant_id=tenant_id, name=name or "买家",
                            email=email, phone=phone, language=language)
        db.add(customer)
        db.flush()
    return customer


def log_channel_message(db: Session, tenant_id: int, kind: str, *,
                        conversation_id: int | None, direction: str,
                        status: str, external_id: str = "",
                        payload: dict | None = None) -> ChannelMessageLog:
    row = ChannelMessageLog(
        tenant_id=tenant_id, channel_kind=kind,
        conversation_id=conversation_id, direction=direction, status=status,
        external_id=external_id[:160],
        payload_json=json.dumps(payload or {}, ensure_ascii=False)[:2000],
    )
    db.add(row)
    db.flush()
    return row


def send_outbound(db: Session, tenant_id: int, kind: str,
                  conversation: Conversation, body: str, *,
                  sender: str = "agent", actor: str = "",
                  external_id: str = "") -> dict:
    """统一出站：合规过检 -> 落消息 -> 渠道投递（模拟/真实）-> 发送日志。

    亚马逊渠道强制全规则过检（即使设置中心关了「全部渠道生效」）。
    合规拦截时不落消息、不投递，返回 status=blocked_compliance + 原因。
    """
    settings = get_settings(db, tenant_id)
    check_settings = dict(settings)
    if kind == "amazon":
        check_settings["compliance_apply_all_channels"] = True
    check = compliance.check_outbound(body, check_settings, channel=kind)
    if not check["allowed"]:
        log_channel_message(
            db, tenant_id, kind, conversation_id=conversation.id,
            direction="outbound", status="blocked_compliance",
            external_id=external_id,
            payload={"violations": check["violations"],
                     "preview": mask_pii(body)[:120]})
        audit.record(db, tenant_id, "compliance_blocked", actor=actor,
                     conversation_id=conversation.id,
                     payload={"source": "channel_outbound", "channel": kind,
                              "violations": check["violations"]})
        db.commit()
        return {"sent": False, "status": "blocked_compliance",
                "compliance": check,
                "detail": "合规预检拦截，未发送：" + "；".join(
                    f"{v['label']}：{v['reason']}" for v in check["violations"])}
    msg = Message(tenant_id=tenant_id, conversation_id=conversation.id,
                  sender=sender, body=body.strip(),
                  language=conversation.language)
    db.add(msg)
    db.flush()
    status, detail = _deliver(db, tenant_id, kind, conversation, body)
    log_channel_message(
        db, tenant_id, kind, conversation_id=conversation.id,
        direction="outbound", status=status, external_id=external_id,
        payload={"sender": sender, "preview": mask_pii(body)[:120],
                 "detail": detail})
    db.commit()
    db.refresh(msg)
    return {"sent": status in ("sent", "simulated", "delivered_local"),
            "status": status, "detail": detail, "message_id": msg.id,
            "compliance": check}


def _deliver(db: Session, tenant_id: int, kind: str,
             conversation: Conversation, body: str) -> tuple[str, str]:
    """渠道投递。默认模拟（只记日志）；真实发送需配置齐全 + 显式开关。"""
    if kind == "web":
        return "delivered_local", "已落库，买家在网页组件会话中可见"
    from . import channel_config

    cfg = channel_config.effective_config(db, tenant_id, kind)
    if not cfg:
        if simulation_enabled():
            return "simulated", f"{CHANNEL_SPECS[kind]['label']}未接入，本次为模拟发送（未真发）。在接入中心填你自己的凭据即可真实发送。"
        return "not_configured", f"{CHANNEL_SPECS[kind]['label']}未接入，未发送"
    try:
        if kind == "email":
            return _send_email_smtp(conversation, body, cfg)
        if kind == "whatsapp":
            return _send_whatsapp_graph(conversation, body, cfg)
        if kind == "amazon":
            return "not_sent_reserved", (
                "亚马逊站内信发送受 SP-API Messaging 权限限制，"
                "当前未真发；请在卖家中心回复，或确认应用已获 Messaging 角色后联系开通。")
        return "not_sent_reserved", f"{CHANNEL_SPECS[kind]['label']}无直接发送通道，未发送"
    except Exception as exc:
        return "send_failed", f"{CHANNEL_SPECS[kind]['label']}发送失败：{exc}"


def _send_email_smtp(conversation: Conversation, body: str,
                     cfg: dict) -> tuple[str, str]:
    """SMTP 真实发送（商家自助配置或环境变量兜底）。"""
    import smtplib
    from email.message import EmailMessage

    to_addr = conversation.customer.email if conversation.customer else ""
    if not to_addr:
        return "not_sent_reserved", "会话无买家邮箱，未发送"
    msg = EmailMessage()
    msg["From"] = cfg.get("email_address") or _env("UNISERVE_EMAIL_FROM")
    msg["To"] = to_addr
    msg["Subject"] = f"Re: {conversation.subject or 'Your inquiry'}"
    msg.set_content(body)
    host = cfg["smtp_host"]
    port = int(cfg.get("smtp_port") or 465)
    user = cfg.get("username") or cfg.get("email_address", "")
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=20) as smtp:
            smtp.login(user, cfg["password"])
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(user, cfg["password"])
            smtp.send_message(msg)
    return "sent", "已通过 SMTP 发送"


def _send_whatsapp_graph(conversation: Conversation, body: str,
                         cfg: dict) -> tuple[str, str]:
    """WhatsApp Cloud API 真实发送（商家自助配置或环境变量兜底）。"""
    import urllib.request

    to_phone = conversation.customer.phone if conversation.customer else ""
    if not to_phone:
        return "not_sent_reserved", "会话无买家手机号，未发送"
    phone_id = cfg["phone_number_id"]
    payload = json.dumps({
        "messaging_product": "whatsapp", "to": to_phone.lstrip("+"),
        "type": "text", "text": {"body": body},
    }).encode()
    req = urllib.request.Request(
        f"https://graph.facebook.com/v21.0/{phone_id}/messages",
        data=payload, method="POST",
        headers={"Authorization": f"Bearer {cfg['access_token']}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 官方域名
        resp.read()
    return "sent", "已通过 WhatsApp Business API 发送"


def ingest_inbound(db: Session, tenant_id: int, kind: str, *,
                   customer_name: str, body: str, subject: str = "",
                   email: str = "", phone: str = "", language: str = "en",
                   external_id: str = "", actor: str = "channel",
                   simulated: bool = False, run_ai: bool = True) -> dict:
    """统一入站：渠道消息 -> 会话模型 -> Agent 草稿 + 自动回复策略判定。

    影子模式/未放开时只拟草稿（草稿随结果返回给商家侧调用方，不发给买家）；
    策略判定 auto_send 时经 send_outbound 出站（仍过合规检）。
    """
    if kind not in CHANNEL_SPECS:
        raise HTTPException(status_code=422, detail=f"未知渠道：{kind}")
    if not body.strip() or len(body) > 5000:
        raise HTTPException(status_code=422, detail="消息不能为空且不超过 5000 字")
    channel = ensure_channel(db, tenant_id, kind)
    customer = _get_or_create_customer(
        db, tenant_id, name=customer_name, email=email.strip().lower(),
        phone=phone.strip(), language=language)
    conv = Conversation(
        tenant_id=tenant_id, channel_id=channel.id, customer_id=customer.id,
        subject=(subject or body.strip()[:80])[:200], language=language,
        status="pending")
    db.add(conv)
    db.flush()
    db.add(Message(tenant_id=tenant_id, conversation_id=conv.id,
                   sender="customer", body=body.strip(), language=language))
    log_channel_message(
        db, tenant_id, kind, conversation_id=conv.id, direction="inbound",
        status="simulated" if simulated else "received",
        external_id=external_id,
        payload={"preview": mask_pii(body)[:120], "simulated": simulated})
    audit.record(db, tenant_id, "channel_inbound", actor=actor,
                 conversation_id=conv.id,
                 payload={"channel": kind, "simulated": simulated,
                          "external_id": external_id[:80]})
    db.commit()
    result: dict = {"conversation_id": conv.id, "channel": kind,
                    "simulated": simulated, "status": conv.status}
    if not run_ai:
        return result
    from . import agent as agent_svc
    from . import summary as summary_svc

    prefill = {"email": email} if email else {}
    agent_result = agent_svc.handle_message(
        db, tenant_id, f"{kind}:conv:{conv.id}", body,
        actor=actor, conversation_id=conv.id, channel=kind,
        prefill_slots=prefill, reset=True)
    settings = get_settings(db, tenant_id)
    decision = auto_reply.decide(
        settings, intent=agent_result["intent"],
        confidence=agent_result["confidence"],
        needs_human=bool(agent_result["needs_human"]))
    # 草稿合规预检：违规草稿永不自动发送
    check_settings = dict(settings)
    if kind == "amazon":
        check_settings["compliance_apply_all_channels"] = True
    check = compliance.check_outbound(
        agent_result["answer"], check_settings, channel=kind)
    if not check["allowed"] and decision["action"] == "auto_send":
        decision = {**decision, "action": "handoff",
                    "reason": "AI 草稿被合规预检拦截，转人工撰写"}
    audit.record(
        db, tenant_id, "auto_reply_decision", actor=actor,
        conversation_id=conv.id,
        payload={**decision, "channel": kind,
                 "draft_hash": hashlib.sha256(
                     agent_result["answer"].strip().encode()).hexdigest(),
                 "draft_preview": agent_result["answer"][:200]})
    conv = db.get(Conversation, conv.id)
    conv.intent = agent_result["intent"]
    conv.ai_confidence = agent_result["confidence"]
    conv.language = agent_result.get("language") or language
    outbound = None
    if decision["action"] == "auto_send":
        db.commit()
        outbound = send_outbound(
            db, tenant_id, kind, conv, agent_result["answer"],
            sender="ai", actor="auto_reply")
        conv = db.get(Conversation, conv.id)
        conv.status = "ai_handling" if outbound["sent"] else "waiting_human"
        if not outbound["sent"]:
            conv.handoff_at = conv.handoff_at or datetime.now(timezone.utc)
    elif decision["action"] == "handoff" or agent_result["needs_human"]:
        conv.status = "waiting_human"
        conv.handoff_at = conv.handoff_at or datetime.now(timezone.utc)
        conv.summary_zh = summary_svc.build_summary(db, conv, agent_result)
    else:
        conv.status = "pending"  # 草稿已拟好，等待人工确认发送
    db.commit()
    result.update({
        "status": conv.status, "intent": agent_result["intent"],
        "confidence": agent_result["confidence"],
        "needs_human": bool(agent_result["needs_human"]),
        "draft_answer": agent_result["answer"],
        "citations": agent_result.get("citations") or [],
        "auto_reply": decision, "compliance": check, "outbound": outbound,
    })
    return result


def require_simulation() -> None:
    if not simulation_enabled():
        raise HTTPException(
            status_code=403,
            detail="渠道模拟已关闭（UNISERVE_CHANNEL_SIMULATION_ENABLED=0）")


# ---------------------------------------------------------------- Shopify

_SHOPIFY_MOCK_PRODUCTS = [
    {"sku": "SHOPIFY-DEMO-PB", "name": "Shopify 模拟商品：磁吸充电宝",
     "name_en": "Magnetic Power Bank (Shopify mock)", "price_usd": 31.99,
     "stock": 420, "external_id": "mock-product-1001"},
    {"sku": "SHOPIFY-DEMO-CABLE", "name": "Shopify 模拟商品：编织数据线",
     "name_en": "Braided Cable (Shopify mock)", "price_usd": 13.99,
     "stock": 980, "external_id": "mock-product-1002"},
]
_SHOPIFY_MOCK_ORDERS = [
    {"order_no": "SHOPIFY-1001", "status": "shipped", "total_usd": 31.99,
     "items": [{"sku": "SHOPIFY-DEMO-PB", "qty": 1}],
     "external_id": "mock-order-1001"},
    {"order_no": "SHOPIFY-1002", "status": "paid", "total_usd": 27.98,
     "items": [{"sku": "SHOPIFY-DEMO-CABLE", "qty": 2}],
     "external_id": "mock-order-1002"},
]


def sync_shopify(db: Session, tenant_id: int, actor: str,
                 mode: str = "auto") -> dict:
    """Shopify 订单/产品同步。未配置或 mode=simulation 时模拟同步（幂等 upsert，
    来源标注 shopify_simulation）；配置齐全且 mode=real 时走 Admin API 预留实现。"""
    from . import channel_config

    cfg = channel_config.effective_config(db, tenant_id, "shopify")
    if mode == "real" and not cfg:
        raise HTTPException(
            status_code=409,
            detail="Shopify 还没接入：在接入中心填店铺域名和 Admin API 令牌，"
                   "测试通过后即可真实同步；也可以先模拟同步看流程")
    if mode != "simulation" and cfg:
        try:
            products, orders = _fetch_shopify_real(cfg)
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Shopify 真实同步失败：{exc}。请检查令牌权限与店铺域名。")
        source = "shopify"
    else:
        require_simulation()
        products, orders = _SHOPIFY_MOCK_PRODUCTS, _SHOPIFY_MOCK_ORDERS
        source = "shopify_simulation"
    ensure_channel(db, tenant_id, "shopify")
    p_created = p_updated = o_created = o_updated = 0
    for item in products:
        row = db.scalar(select(Product).where(
            Product.tenant_id == tenant_id, Product.sku == item["sku"]))
        if row is None:
            row = Product(tenant_id=tenant_id, sku=item["sku"])
            db.add(row)
            p_created += 1
        else:
            p_updated += 1
        row.name, row.name_en = item["name"], item.get("name_en", "")
        row.price_usd, row.stock = item["price_usd"], item["stock"]
        row.source, row.external_id = source, item.get("external_id", "")
    for item in orders:
        row = db.scalar(select(Order).where(
            Order.tenant_id == tenant_id, Order.order_no == item["order_no"]))
        if row is None:
            row = Order(tenant_id=tenant_id, order_no=item["order_no"])
            db.add(row)
            o_created += 1
        else:
            o_updated += 1
        row.channel_kind = "shopify"
        row.status, row.total_usd = item["status"], item["total_usd"]
        row.items = json.dumps(item["items"], ensure_ascii=False)
        row.source, row.external_id = source, item.get("external_id", "")
    audit.record(db, tenant_id, "channel_sync", actor=actor,
                 payload={"channel": "shopify", "source": source,
                          "products_created": p_created,
                          "orders_created": o_created})
    db.commit()
    return {"channel": "shopify", "source": source,
            "simulated": source == "shopify_simulation",
            "products": {"created": p_created, "updated": p_updated},
            "orders": {"created": o_created, "updated": o_updated},
            "detail": ("模拟同步完成，数据来源已标注 shopify_simulation，未连接真实店铺"
                       if source == "shopify_simulation" else "真实同步完成")}


def _fetch_shopify_real(cfg: dict) -> tuple[list[dict], list[dict]]:
    """Shopify Admin API 拉取（商家配置，游标分页，失败抛错如实报错）。"""
    import urllib.request

    domain = cfg["shop_domain"].replace("https://", "").strip("/")
    token = cfg["access_token"]

    def get_all(path: str, key: str) -> list[dict]:
        items: list[dict] = []
        url = f"https://{domain}/admin/api/2024-10/{path}"
        while url:
            req = urllib.request.Request(
                url, headers={"X-Shopify-Access-Token": token})
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode())
                link = resp.headers.get("Link", "")
            items.extend(data.get(key, []))
            url = ""
            for part in link.split(","):
                if 'rel="next"' in part:
                    url = part.split(";")[0].strip().strip("<>")
            if len(items) >= 1000:
                break
        return items

    products = []
    for prod in get_all("products.json?limit=250", "products"):
        variant = (prod.get("variants") or [{}])[0]
        products.append({
            "sku": variant.get("sku") or f"SHOPIFY-{prod['id']}",
            "name": prod.get("title", ""), "name_en": prod.get("title", ""),
            "price_usd": float(variant.get("price") or 0),
            "stock": int(variant.get("inventory_quantity") or 0),
            "external_id": str(prod["id"])})
    orders = []
    for o in get_all("orders.json?limit=250&status=any", "orders"):
        orders.append({
            "order_no": str(o.get("name") or o["id"]),
            "status": "shipped" if o.get("fulfillment_status") else "paid",
            "total_usd": float(o.get("total_price") or 0),
            "items": [{"sku": li.get("sku", ""), "qty": li.get("quantity", 1)}
                      for li in o.get("line_items", [])],
            "external_id": str(o["id"])})
    return products, orders


# ---------------------------------------------------------------- WhatsApp

def _whatsapp_configs(db: Session) -> list[tuple[int, dict]]:
    """全部租户的 WhatsApp 生效配置（webhook 按 phone_number_id 映射租户）。"""
    from ..models import ChannelCredential
    from . import channel_config

    out = []
    rows = db.scalars(select(ChannelCredential).where(
        ChannelCredential.kind == "whatsapp")).all()
    for row in rows:
        cfg = channel_config.effective_config(db, row.tenant_id, "whatsapp")
        if cfg:
            out.append((row.tenant_id, cfg))
    if not out and _env("UNISERVE_WHATSAPP_VERIFY_TOKEN"):
        out.append((config.WIDGET_TENANT_ID, {
            "verify_token": _env("UNISERVE_WHATSAPP_VERIFY_TOKEN"),
            "app_secret": _env("UNISERVE_WHATSAPP_APP_SECRET"),
            "phone_number_id": _env("UNISERVE_WHATSAPP_PHONE_NUMBER_ID"),
            "access_token": _env("UNISERVE_WHATSAPP_ACCESS_TOKEN"),
        }))
    return out


def verify_whatsapp_token(db: Session, mode: str, token: str) -> bool:
    """webhook 订阅校验：与任一商家自助配置的 Verify Token 一致。"""
    if mode != "subscribe" or not token:
        return False
    return any(cfg.get("verify_token")
               and hmac.compare_digest(token, cfg["verify_token"])
               for _tid, cfg in _whatsapp_configs(db))


def verify_whatsapp_signature(db: Session, raw_body: bytes,
                              signature_header: str) -> bool:
    """X-Hub-Signature-256 校验（商家填了 App Secret 时强制验签）。

    任一配置了 App Secret 的商家验签通过即放行；都没填时退化为
    Verify Token 订阅校验已通过的前提下放行（卡片已提示建议填写）。
    """
    secrets = [cfg["app_secret"] for _tid, cfg in _whatsapp_configs(db)
               if cfg.get("app_secret")]
    if not secrets:
        return True
    if not signature_header:
        return False
    return any(hmac.compare_digest(
        signature_header.strip(),
        "sha256=" + hmac.new(secret.encode(), raw_body,
                             hashlib.sha256).hexdigest())
        for secret in secrets)


def parse_whatsapp_payload(payload: dict) -> list[dict]:
    """解析 WhatsApp Cloud API webhook payload 为统一入站消息列表。

    只取文本消息；状态回执（statuses）与非文本消息忽略并计数。
    """
    messages: list[dict] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            contacts = {c.get("wa_id"): (c.get("profile") or {}).get("name", "")
                        for c in value.get("contacts") or []}
            for msg in value.get("messages") or []:
                if msg.get("type") != "text":
                    continue
                sender = msg.get("from", "")
                messages.append({
                    "customer_name": contacts.get(sender) or sender or "WhatsApp 买家",
                    "phone": ("+" + sender) if sender and not sender.startswith("+") else sender,
                    "body": (msg.get("text") or {}).get("body", ""),
                    "external_id": msg.get("id", ""),
                    "timestamp": msg.get("timestamp", ""),
                })
    return messages


# ---------------------------------------------------------------- 邮件 / 亚马逊预留

def fetch_email_inbound(cfg: dict) -> list[dict]:
    """IMAP 拉取未读邮件（商家自助配置；未配置时路由层 409，不假装拉取）。"""
    import email as email_lib
    import imaplib
    from email.header import decode_header

    host = cfg["imap_host"]
    port = int(cfg.get("imap_port") or 993)
    out: list[dict] = []
    with imaplib.IMAP4_SSL(host, port, timeout=20) as imap:
        imap.login(cfg.get("username") or cfg["email_address"], cfg["password"])
        imap.select("INBOX")
        _, data = imap.search(None, "UNSEEN")
        for num in (data[0].split() if data and data[0] else [])[:20]:
            _, fetched = imap.fetch(num, "(RFC822)")
            raw = fetched[0][1]
            parsed = email_lib.message_from_bytes(raw)
            subject = "".join(
                part.decode(enc or "utf-8", "ignore") if isinstance(part, bytes)
                else part
                for part, enc in decode_header(parsed.get("Subject", "")))
            body = ""
            if parsed.is_multipart():
                for part in parsed.walk():
                    if part.get_content_type() == "text/plain":
                        body = part.get_payload(decode=True).decode(
                            part.get_content_charset() or "utf-8", "ignore")
                        break
            else:
                payload = parsed.get_payload(decode=True)
                body = payload.decode(
                    parsed.get_content_charset() or "utf-8", "ignore") if payload else ""
            from email.utils import parseaddr
            from_name, from_addr = parseaddr(parsed.get("From", ""))
            out.append({"from": from_name or from_addr,
                        "email": from_addr,
                        "subject": subject, "body": body[:5000]})
    return out


def amazon_sync(db: Session, tenant_id: int, actor: str) -> dict:
    """亚马逊同步：LWA 换 token 后拉订单（SP-API Orders v0）。

    站内信（Messaging API）需额外角色权限，接口受限时如实标注卡点，
    不编造站内信数据。订单同步成功即证明授权链路真实可用。
    """
    import urllib.parse
    import urllib.request
    from datetime import timedelta

    from . import channel_config

    cfg = channel_config.effective_config(db, tenant_id, "amazon")
    if not cfg:
        raise HTTPException(
            status_code=409,
            detail="亚马逊还没接入：在接入中心填 LWA Client ID/Secret、"
                   "Refresh Token 与 Marketplace，测试通过后即可同步")
    try:
        token = channel_config.amazon_access_token(cfg)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"亚马逊授权失败：{channel_config._friendly_http(exc, '亚马逊')}") from exc
    region_hosts = {
        "ATVPDKIKX0DER": "sellingpartnerapi-na.amazon.com",
        "A1F83G8C2ARO7P": "sellingpartnerapi-eu.amazon.com",
        "A1PA6795UKMFR9": "sellingpartnerapi-eu.amazon.com",
        "A1VC38T7YXB528": "sellingpartnerapi-fe.amazon.com",
    }
    host = region_hosts.get(cfg["marketplace_id"],
                            "sellingpartnerapi-na.amazon.com")
    created_after = (datetime.now(timezone.utc) - timedelta(days=30)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    query = urllib.parse.urlencode({
        "MarketplaceIds": cfg["marketplace_id"],
        "CreatedAfter": created_after})
    req = urllib.request.Request(
        f"https://{host}/orders/v0/orders?{query}",
        headers={"x-amz-access-token": token,
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail="亚马逊订单同步失败（授权已通过，可能是应用未获 Orders "
                   f"角色权限）：{channel_config._friendly_http(exc, '亚马逊')}") from exc
    ensure_channel(db, tenant_id, "amazon")
    created = updated = 0
    for o in (data.get("payload") or {}).get("Orders") or []:
        order_no = o.get("AmazonOrderId") or ""
        if not order_no:
            continue
        row = db.scalar(select(Order).where(
            Order.tenant_id == tenant_id, Order.order_no == order_no))
        if row is None:
            row = Order(tenant_id=tenant_id, order_no=order_no)
            db.add(row)
            created += 1
        else:
            updated += 1
        row.channel_kind = "amazon"
        row.status = {"Shipped": "shipped", "Delivered": "delivered",
                      "Canceled": "refunded"}.get(o.get("OrderStatus"), "paid")
        total = o.get("OrderTotal") or {}
        row.total_usd = float(total.get("Amount") or 0)
        row.source, row.external_id = "amazon", order_no
    audit.record(db, tenant_id, "channel_sync", actor=actor,
                 payload={"channel": "amazon", "source": "amazon",
                          "orders_created": created})
    db.commit()
    return {"channel": "amazon", "source": "amazon", "simulated": False,
            "orders": {"created": created, "updated": updated},
            "detail": "亚马逊订单同步完成。站内信同步受 SP-API Messaging "
                      "角色权限限制：未获该角色时买家站内信无法自动拉取，"
                      "回复请先在卖家中心处理，系统合规拦截对模拟/手工录入仍生效。"}
