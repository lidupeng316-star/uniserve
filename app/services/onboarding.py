"""多租户开通向导状态机（阶段 5，蓝图第十节客户开通四步）。

步骤：tenant_admin（建租户+管理员）-> knowledge（导入知识，可跳过）
-> channels（选渠道）-> auto_reply（选自动回复策略）-> done。

- 建租户由已登录管理员发起（concierge onboarding 陪跑开通模型）；
  idempotency_key 幂等：重复提交返回同一租户，不重复建。
- 后续步骤用新租户管理员 token 操作，租户隔离：只能操作自己租户的向导。
- 每步状态可查（GET），重复提交同一步幂等（更新 detail，不报错）；
  跳步提交返回 409 并说明先完成哪一步。
"""
import json
import re
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import OnboardingState, Tenant, User
from ..security import create_token, hash_password
from . import audit, channels as channels_svc
from . import knowledge as knowledge_svc
from .settings import get_settings, update_settings

STEPS = ["tenant_admin", "knowledge", "channels", "auto_reply"]
STEP_LABELS = {
    "tenant_admin": "建租户与管理员账号",
    "knowledge": "导入知识",
    "channels": "选择渠道",
    "auto_reply": "选择自动回复策略",
    "done": "开通完成",
}
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _steps_of(state: OnboardingState) -> dict:
    try:
        return json.loads(state.steps_json or "{}")
    except json.JSONDecodeError:
        return {}


def _save_steps(db: Session, state: OnboardingState, steps: dict) -> None:
    state.steps_json = json.dumps(steps, ensure_ascii=False)
    pending = [s for s in STEPS if steps.get(s, {}).get("status") not in ("done", "skipped")]
    state.current_step = pending[0] if pending else "done"
    state.updated_at = datetime.now(timezone.utc)


def status_out(db: Session, state: OnboardingState) -> dict:
    tenant = db.get(Tenant, state.tenant_id)
    steps = _steps_of(state)
    return {
        "tenant_id": state.tenant_id,
        "tenant_name": tenant.name if tenant else "",
        "current_step": state.current_step,
        "completed": state.current_step == "done",
        "steps": [{
            "step": s, "label": STEP_LABELS[s],
            "status": steps.get(s, {}).get("status", "pending"),
            "detail": steps.get(s, {}).get("detail", {}),
            "updated_at": steps.get(s, {}).get("updated_at"),
        } for s in STEPS],
    }


def start_onboarding(db: Session, actor: User, *, tenant_name: str,
                     admin_email: str, admin_password: str,
                     admin_name: str = "", plan: str = "trial",
                     idempotency_key: str = "") -> dict:
    """第一步：建租户 + 管理员。幂等键重复提交返回已有租户与新 token。"""
    if actor.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以开通新租户")
    idempotency_key = (idempotency_key or "").strip()[:128]
    if idempotency_key:
        existing = db.scalar(select(OnboardingState).where(
            OnboardingState.idempotency_key == idempotency_key))
        if existing:
            admin = db.scalar(select(User).where(
                User.tenant_id == existing.tenant_id, User.role == "admin")
                .order_by(User.id))
            return {**status_out(db, existing), "idempotent_replay": True,
                    "admin_email": admin.email if admin else "",
                    "admin_token": create_token(admin.id, admin.tenant_id, "admin")
                    if admin else ""}
    tenant_name = tenant_name.strip()
    admin_email = admin_email.strip().lower()
    if not tenant_name or len(tenant_name) > 120:
        raise HTTPException(status_code=422, detail="租户名称不能为空且不超过 120 字")
    if not _EMAIL_RE.match(admin_email):
        raise HTTPException(status_code=422, detail="管理员邮箱格式不正确")
    if len(admin_password) < 8:
        raise HTTPException(status_code=422, detail="管理员初始密码至少 8 位")
    if db.scalar(select(User).where(User.email == admin_email)):
        raise HTTPException(status_code=409, detail="该邮箱已注册，请换一个管理员邮箱")
    tenant = Tenant(name=tenant_name, plan=(plan or "trial")[:32])
    db.add(tenant)
    db.flush()
    admin = User(tenant_id=tenant.id, email=admin_email,
                 password_hash=hash_password(admin_password),
                 display_name=(admin_name or "管理员")[:80], role="admin")
    db.add(admin)
    db.flush()
    for kind in channels_svc.CHANNEL_KINDS:
        channels_svc.ensure_channel(db, tenant.id, kind)
    state = OnboardingState(tenant_id=tenant.id,
                            idempotency_key=idempotency_key)
    db.add(state)
    db.flush()
    steps = {"tenant_admin": {
        "status": "done",
        "detail": {"tenant_name": tenant_name, "admin_email": admin_email,
                   "plan": tenant.plan},
        "updated_at": datetime.now(timezone.utc).isoformat()}}
    _save_steps(db, state, steps)
    audit.record(db, tenant.id, "onboarding_started", actor=actor.email,
                 payload={"tenant_name": tenant_name, "by_tenant": actor.tenant_id})
    db.commit()
    return {**status_out(db, state), "idempotent_replay": False,
            "admin_email": admin_email,
            "admin_token": create_token(admin.id, tenant.id, "admin")}


def get_state(db: Session, user: User) -> OnboardingState:
    state = db.scalar(select(OnboardingState).where(
        OnboardingState.tenant_id == user.tenant_id))
    if not state:
        raise HTTPException(status_code=404, detail="本租户没有开通向导记录")
    return state


def _require_order(steps: dict, step: str) -> None:
    idx = STEPS.index(step)
    for prev in STEPS[:idx]:
        if steps.get(prev, {}).get("status") not in ("done", "skipped"):
            raise HTTPException(
                status_code=409,
                detail=f"请先完成上一步：{STEP_LABELS[prev]}")


def _mark(db: Session, state: OnboardingState, step: str, status: str,
          detail: dict, actor: User) -> dict:
    steps = _steps_of(state)
    _require_order(steps, step)
    steps[step] = {"status": status, "detail": detail,
                   "updated_at": datetime.now(timezone.utc).isoformat()}
    _save_steps(db, state, steps)
    audit.record(db, state.tenant_id, "onboarding_step", actor=actor.email,
                 payload={"step": step, "status": status})
    db.commit()
    return status_out(db, state)


def step_knowledge(db: Session, user: User, *, title: str = "",
                   content: str = "", source_type: str = "faq",
                   skip: bool = False) -> dict:
    """第二步：导入首份知识（走知识库入库流水线），或显式跳过。"""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以执行开通向导")
    state = get_state(db, user)
    if skip:
        return _mark(db, state, "knowledge", "skipped",
                     {"note": "已跳过，稍后在知识库页导入"}, user)
    if not title.strip() or not content.strip():
        raise HTTPException(
            status_code=422, detail="请填写知识标题与内容，或选择跳过")
    try:
        doc = knowledge_svc.import_document(
            db, user.tenant_id, title.strip()[:200], content,
            source_type=source_type or "faq", language="multi", fmt="markdown")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return _mark(db, state, "knowledge", "done",
                 {"doc_id": doc.id, "title": doc.title}, user)


def step_channels(db: Session, user: User, kinds: list[str]) -> dict:
    """第三步：选择要开通的渠道（建渠道行；真实密钥仍走环境变量）。"""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以执行开通向导")
    state = get_state(db, user)
    kinds = [k for k in dict.fromkeys(kinds or [])]
    bad = [k for k in kinds if k not in channels_svc.CHANNEL_SPECS]
    if bad or not kinds:
        raise HTTPException(
            status_code=422,
            detail=f"请选择至少一个渠道，可选：{channels_svc.CHANNEL_KINDS}")
    for kind in kinds:
        channels_svc.ensure_channel(db, user.tenant_id, kind)
    db.flush()
    return _mark(db, state, "channels", "done", {"kinds": kinds}, user)


def step_auto_reply(db: Session, user: User, *, shadow_mode: bool = True,
                    auto_reply_enabled: bool = False,
                    allowed_intents: list[str] | None = None,
                    confidence_threshold: float = 0.8) -> dict:
    """第四步：选自动回复策略，写入设置中心（默认影子模式）。"""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以执行开通向导")
    state = get_state(db, user)
    patch = {
        "auto_reply_shadow_mode": bool(shadow_mode),
        "auto_reply_enabled": bool(auto_reply_enabled),
        "auto_reply_confidence_threshold": float(confidence_threshold),
    }
    if allowed_intents is not None:
        patch["auto_reply_allowed_intents"] = allowed_intents
    update_settings(db, user, patch)  # 字段校验与角色校验复用设置中心
    settings = get_settings(db, user.tenant_id)
    return _mark(db, state, "auto_reply", "done", {
        "shadow_mode": settings["auto_reply_shadow_mode"],
        "auto_reply_enabled": settings["auto_reply_enabled"],
        "allowed_intents": settings["auto_reply_allowed_intents"],
        "confidence_threshold": settings["auto_reply_confidence_threshold"],
    }, user)


# ---------------------------------------------------------------- 商家接入引导
# 商家拿到网页后零基础自助接入：进度由真实数据自动检测，不靠商家自报勾选。
# 四步：导入产品知识 -> 选择客户渠道 -> 发送测试消息 -> 开启影子模式。

MERCHANT_TEST_PRESETS = [
    {
        "id": "product_en",
        "label": "英文问产品兼容性",
        "customer_name": "Test Buyer (Emma)",
        "body": "Hi, does the magnetic power bank work with an iPhone 15?",
        "language": "en",
        "subject": "测试消息：产品兼容性",
    },
    {
        "id": "logistics_en",
        "label": "英文查物流",
        "customer_name": "Test Buyer (Liam)",
        "body": "Where is my package?",
        "language": "en",
        "subject": "测试消息：查物流",
    },
    {
        "id": "shipping_es",
        "label": "西语问运费时效",
        "customer_name": "Test Buyer (Sofía)",
        "body": "¿Cuánto tiempo tarda el envío a Bogotá y cuánto cuesta?",
        "language": "es",
        "subject": "测试消息：运费时效",
    },
]


def merchant_progress(db: Session, user: User) -> dict:
    """商家接入进度：每步状态由真实数据检测。

    ① 知识库有生效文档；② 已选主渠道或任一渠道已就绪/已配置；
    ③ 发过模拟买家测试消息（审计事件）；④ 已确认影子模式。
    """
    from sqlalchemy import func as _func

    from ..models import AuditEvent, KnowledgeDoc

    settings = get_settings(db, user.tenant_id)
    doc_count = db.scalar(select(_func.count(KnowledgeDoc.id)).where(
        KnowledgeDoc.tenant_id == user.tenant_id,
        KnowledgeDoc.is_active.is_(True))) or 0
    statuses = {c["kind"]: c for c in channels_svc.channel_statuses(
        db, user.tenant_id)}
    selected = settings.get("merchant_selected_channel") or ""
    ready = [k for k, c in statuses.items()
             if c["status"] in ("connected", "configured")]
    channel_done = bool(selected or ready)
    test_count = db.scalar(select(_func.count(AuditEvent.id)).where(
        AuditEvent.tenant_id == user.tenant_id,
        AuditEvent.event_type == "merchant_test_message")) or 0
    shadow_done = bool(settings.get("merchant_shadow_confirmed"))
    steps = [
        {
            "step": "knowledge", "label": "导入产品知识",
            "hint": "把产品规格、退换货和物流政策告诉 AI，它才答得准",
            "done": doc_count > 0,
            "detail": f"已导入 {doc_count} 份文档" if doc_count else "还没有文档",
            "action": "去导入知识", "view": "kb",
        },
        {
            "step": "channel", "label": "选择客户渠道",
            "hint": "客户从哪里来，就先接哪里：独立站、邮箱、Shopify 等",
            "done": channel_done,
            "detail": (f"已选：{statuses[selected]['label']}"
                       if selected in statuses else
                       ("已就绪：" + "、".join(
                           statuses[k]["label"] for k in ready)
                        if ready else "还没选渠道")),
            "action": "去选渠道", "view": "channels",
        },
        {
            "step": "test_message", "label": "发送测试消息",
            "hint": "模拟一位买家提问，亲眼看看 AI 怎么拟回复",
            "done": test_count > 0,
            "detail": f"已发送 {test_count} 条测试消息" if test_count else "还没测试过",
            "action": "发送测试消息", "view": "channels",
        },
        {
            "step": "shadow_mode", "label": "开启影子模式",
            "hint": "先让 AI 只拟草稿、人工确认发送，跑顺了再放开自动回复",
            "done": shadow_done,
            "detail": "影子模式已开启" if shadow_done else "还没开启",
            "action": "开启影子模式", "view": "channels",
        },
    ]
    done_count = sum(1 for s in steps if s["done"])
    completed = done_count == len(steps)
    dismissed = bool(settings.get("merchant_guide_dismissed"))
    return {
        "steps": steps,
        "done_count": done_count,
        "total": len(steps),
        "completed": completed,
        "dismissed": dismissed,
        "show_guide": not dismissed,
        "selected_channel": selected,
        "shadow_mode": bool(settings.get("auto_reply_shadow_mode")),
        "test_presets": [
            {"id": p["id"], "label": p["label"], "body": p["body"]}
            for p in MERCHANT_TEST_PRESETS],
    }


def _require_merchant_admin(user: User) -> None:
    if user.role != "admin":
        raise HTTPException(
            status_code=403, detail="只有管理员可以完成接入设置，客服账号请联系管理员")


def merchant_select_channel(db: Session, user: User, kind: str) -> dict:
    _require_merchant_admin(user)
    if kind not in channels_svc.CHANNEL_SPECS:
        raise HTTPException(status_code=422, detail="未知渠道")
    channels_svc.ensure_channel(db, user.tenant_id, kind)
    db.commit()
    update_settings(db, user, {"merchant_selected_channel": kind})
    audit.record(db, user.tenant_id, "merchant_channel_selected",
                 actor=user.email, payload={"kind": kind}, commit=True)
    return merchant_progress(db, user)


def merchant_test_message(db: Session, user: User, preset_id: str) -> dict:
    """模拟买家测试：真实走统一入站链路，消息进工作台队列。"""
    _require_merchant_admin(user)
    preset = next((p for p in MERCHANT_TEST_PRESETS if p["id"] == preset_id),
                  None)
    if preset is None:
        raise HTTPException(status_code=422, detail="未知测试问题")
    import secrets as _secrets

    result = channels_svc.ingest_inbound(
        db, user.tenant_id, "web",
        customer_name=preset["customer_name"],
        email="test-buyer@example.com",
        body=preset["body"], subject=preset["subject"],
        language=preset["language"],
        external_id=f"merchant-test-{preset['id']}-{_secrets.token_hex(4)}",
        actor=user.email, simulated=True)
    audit.record(db, user.tenant_id, "merchant_test_message",
                 actor=user.email,
                 conversation_id=result["conversation_id"],
                 payload={"preset_id": preset["id"]}, commit=True)
    from .translate import translate_to_zh

    draft = result.get("draft_answer") or ""
    return {
        **result,
        "preset": {"id": preset["id"], "label": preset["label"],
                   "body": preset["body"]},
        "buyer_zh": translate_to_zh(preset["body"]),
        "draft_zh": translate_to_zh(draft) if draft else None,
        "progress": merchant_progress(db, user),
    }


def merchant_enable_shadow(db: Session, user: User) -> dict:
    _require_merchant_admin(user)
    update_settings(db, user, {
        "auto_reply_shadow_mode": True,
        "auto_reply_enabled": False,
        "merchant_shadow_confirmed": True,
    })
    audit.record(db, user.tenant_id, "merchant_shadow_enabled",
                 actor=user.email, payload={}, commit=True)
    return merchant_progress(db, user)


def merchant_dismiss_guide(db: Session, user: User) -> dict:
    _require_merchant_admin(user)
    update_settings(db, user, {"merchant_guide_dismissed": True})
    return merchant_progress(db, user)


def merchant_embed_code(db: Session, user: User, origin: str) -> dict:
    """生成真实可用的独立站嵌入代码（新建店铺 API Key，明文只回一次）。"""
    _require_merchant_admin(user)
    origin = (origin or "").rstrip("/")
    if not origin.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="服务地址不合法")
    created = channels_svc.create_api_key(
        db, user.tenant_id, "独立站客服组件", user.email)
    snippet = (
        "<!-- UniServe 客服组件：贴到网站每个页面 </body> 之前 -->\n"
        f'<script src="{origin}/static/embed.js" '
        f'data-uniserve-key="{created["api_key"]}" '
        f'data-uniserve-origin="{origin}" async></script>'
    )
    channels_svc.ensure_channel(db, user.tenant_id, "web")
    db.commit()
    if not get_settings(db, user.tenant_id).get("merchant_selected_channel"):
        update_settings(db, user, {"merchant_selected_channel": "web"})
    return {
        "api_key": created["api_key"],
        "key_prefix": created["key_prefix"],
        "embed_code": snippet,
        "note": "API Key 明文只显示这一次；嵌入代码里已包含它，请勿公开分享",
        "progress": merchant_progress(db, user),
    }
