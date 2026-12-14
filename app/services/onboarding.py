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
