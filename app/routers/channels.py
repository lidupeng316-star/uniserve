"""渠道接入 API（阶段 5）：状态、API Key、模拟入站、Shopify 同步、
WhatsApp webhook、统一出站与发送日志。

权限：状态/日志需登录；API Key 生成/吊销、模拟、同步仅管理员
（模拟入站会生成真实会话与草稿，不能开放给只读/客服角色乱造数据）。
WhatsApp webhook 为渠道回调端点，靠 verify token + 签名校验，不靠登录。
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..db import get_db
from ..deps import current_user
from ..models import ChannelMessageLog, Conversation, User
from ..schemas import (
    ApiKeyCreateIn,
    ChannelSendIn,
    ShopifySyncIn,
    SimulateInboundIn,
)
from ..services import channel_config
from ..services import channels as svc

router = APIRouter(prefix="/api/channels", tags=["channels"])


def _require_admin(user: User) -> None:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以管理渠道接入")


@router.get("")
def channel_statuses(user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    return {"channels": svc.channel_statuses(db, user.tenant_id, user.role),
            "public_demo_enabled": svc.public_demo_effective(db),
            "simulation_enabled": svc.simulation_enabled()}


# ---- 商家自助渠道凭据（邮箱/Shopify/WhatsApp/亚马逊，加密存储） ----

@router.get("/{kind}/config")
def get_channel_config(kind: str, user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    if kind not in channel_config.FIELD_SPECS:
        raise HTTPException(status_code=404, detail="该渠道无自助配置表单")
    return channel_config.public_view(
        db, user.tenant_id, kind, can_edit=user.role == "admin")


@router.put("/{kind}/config")
def save_channel_config(kind: str, patch: dict,
                        user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    return channel_config.save_config(db, user, kind, patch)


@router.delete("/{kind}/config")
def delete_channel_config(kind: str, user: User = Depends(current_user),
                          db: Session = Depends(get_db)):
    return channel_config.delete_config(db, user, kind)


@router.post("/{kind}/config/test")
def test_channel_config(kind: str, patch: dict,
                        user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    return channel_config.test_connection(db, user, kind, patch)


# ---- 网页组件 API Key ----

@router.get("/web/api-keys")
def list_api_keys(user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    return {"api_keys": svc.list_api_keys(db, user.tenant_id)}


@router.post("/web/api-keys")
def create_api_key(body: ApiKeyCreateIn, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    _require_admin(user)
    return svc.create_api_key(db, user.tenant_id, body.name, user.email)


@router.delete("/web/api-keys/{key_id}")
def revoke_api_key(key_id: int, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    _require_admin(user)
    return svc.revoke_api_key(db, user.tenant_id, key_id, user.email)


# ---- 模拟入站（邮件 / 亚马逊 / WhatsApp 通用）----

def _simulate(kind: str, body: SimulateInboundIn, user: User, db: Session):
    _require_admin(user)
    svc.require_simulation()
    return svc.ingest_inbound(
        db, user.tenant_id, kind, customer_name=body.customer_name,
        body=body.body, subject=body.subject, email=body.email,
        phone=body.phone, language=body.language,
        external_id=body.external_id or f"sim-{kind}",
        actor=user.email, simulated=True)


@router.post("/email/simulate-inbound")
def email_simulate_inbound(body: SimulateInboundIn,
                           user: User = Depends(current_user),
                           db: Session = Depends(get_db)):
    """模拟一封买家邮件入站 -> 会话 + AI 草稿 + 策略判定（影子模式不发送）。"""
    return _simulate("email", body, user, db)


@router.post("/amazon/simulate-inbound")
def amazon_simulate_inbound(body: SimulateInboundIn,
                            user: User = Depends(current_user),
                            db: Session = Depends(get_db)):
    return _simulate("amazon", body, user, db)


@router.post("/email/fetch")
def email_fetch(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """IMAP 拉取未读邮件入站。未配置明确 409，不假装拉取。"""
    _require_admin(user)
    cfg = channel_config.effective_config(db, user.tenant_id, "email")
    if not cfg:
        raise HTTPException(
            status_code=409,
            detail="客服邮箱还没接入：在接入中心填邮箱与应用专用密码，"
                   "测试通过后即可拉取；也可以先模拟入站看流程")
    try:
        mails = svc.fetch_email_inbound(cfg)
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=f"邮箱拉取失败：{exc}") from exc
    results = []
    for mail in mails:
        results.append(svc.ingest_inbound(
            db, user.tenant_id, "email", customer_name=mail["from"] or "买家",
            email=mail.get("email", ""), body=mail["body"],
            subject=mail["subject"], actor=user.email, simulated=False))
    return {"fetched": len(results), "conversations": results}


# ---- Shopify 同步 ----

@router.post("/shopify/sync")
def shopify_sync(body: ShopifySyncIn, user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    _require_admin(user)
    if body.mode not in ("auto", "simulation", "real"):
        raise HTTPException(status_code=422, detail="mode 只支持 auto/simulation/real")
    return svc.sync_shopify(db, user.tenant_id, user.email, mode=body.mode)


# ---- 亚马逊 SP-API 预留 ----

@router.post("/amazon/sync")
def amazon_sync(user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    _require_admin(user)
    return svc.amazon_sync(db, user.tenant_id, user.email)


# ---- WhatsApp webhook ----

@router.get("/whatsapp/webhook")
def whatsapp_webhook_verify(
    hub_mode: str = Query(default="", alias="hub.mode"),
    hub_verify_token: str = Query(default="", alias="hub.verify_token"),
    hub_challenge: str = Query(default="", alias="hub.challenge"),
    db: Session = Depends(get_db),
):
    """Meta 订阅校验：verify token 与商家自助配置一致时原样回 challenge。"""
    if not svc.verify_whatsapp_token(db, hub_mode, hub_verify_token):
        raise HTTPException(
            status_code=403,
            detail="WhatsApp webhook 校验失败（verify token 未配置或不一致）")
    return PlainTextResponse(hub_challenge)


@router.post("/whatsapp/webhook")
async def whatsapp_webhook(request: Request, db: Session = Depends(get_db)):
    """真实 webhook 入站：签名校验通过才解析入会话模型。

    租户映射：UNISERVE_WHATSAPP_TENANT_ID（默认演示租户）；多店铺按
    phone_number_id 映射为后续工作，见 docs/channels.md 已知限制。
    """
    raw = await request.body()
    signature = request.headers.get("x-hub-signature-256", "")
    if not svc.verify_whatsapp_signature(db, raw, signature):
        raise HTTPException(status_code=403, detail="WhatsApp webhook 签名校验失败")
    import json as _json

    try:
        payload = _json.loads(raw.decode() or "{}")
    except (ValueError, UnicodeDecodeError) as e:
        raise HTTPException(status_code=422, detail="webhook payload 不是合法 JSON") from e
    # 按 payload 里的 phone_number_id 映射到商家租户
    phone_id = ""
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            phone_id = ((change.get("value") or {}).get("metadata") or {}).get(
                "phone_number_id", "") or phone_id
    tenant_id = config.WIDGET_TENANT_ID
    for tid, cfg in svc._whatsapp_configs(db):
        if phone_id and cfg.get("phone_number_id") == phone_id:
            tenant_id = tid
            break
    results = []
    for msg in svc.parse_whatsapp_payload(payload):
        r = svc.ingest_inbound(
            db, tenant_id, "whatsapp", customer_name=msg["customer_name"],
            body=msg["body"], phone=msg["phone"],
            external_id=msg["external_id"], actor="whatsapp_webhook",
            simulated=False)
        # 草稿不回给渠道回调方，只回会话标识与策略动作
        results.append({"conversation_id": r["conversation_id"],
                        "auto_reply_action": r["auto_reply"]["action"]})
    return {"received": len(results), "conversations": results}


@router.post("/whatsapp/simulate-webhook")
def whatsapp_simulate_webhook(payload: dict, user: User = Depends(current_user),
                              db: Session = Depends(get_db)):
    """用模拟 payload 走同一解析+入站链路（管理员，明确标注 simulated）。"""
    _require_admin(user)
    svc.require_simulation()
    messages = svc.parse_whatsapp_payload(payload)
    if not messages:
        raise HTTPException(
            status_code=422, detail="payload 中没有可解析的文本消息")
    results = [svc.ingest_inbound(
        db, user.tenant_id, "whatsapp", customer_name=m["customer_name"],
        body=m["body"], phone=m["phone"], external_id=m["external_id"],
        actor=user.email, simulated=True) for m in messages]
    return {"received": len(results), "simulated": True,
            "conversations": results}


# ---- 统一出站 + 发送日志 ----

@router.post("/{kind}/send")
def channel_send(kind: str, body: ChannelSendIn,
                 user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    """经渠道适配器出站（合规过检 + 发送日志）。亚马逊违规话术在此拦截。"""
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="只读角色不能发送")
    if kind not in svc.CHANNEL_SPECS:
        raise HTTPException(status_code=404, detail="渠道不存在")
    if not body.body.strip() or len(body.body) > 5000:
        raise HTTPException(status_code=422, detail="回复不能为空且不超过 5000 字")
    conv = db.scalar(select(Conversation).where(
        Conversation.id == body.conversation_id,
        Conversation.tenant_id == user.tenant_id))
    if not conv:
        raise HTTPException(status_code=404, detail="会话不存在")
    result = svc.send_outbound(db, user.tenant_id, kind, conv, body.body,
                               sender="agent", actor=user.email)
    if result["status"] == "blocked_compliance":
        raise HTTPException(status_code=422, detail=result["detail"])
    return result


@router.get("/logs")
def channel_logs(kind: str | None = Query(default=None),
                 limit: int = Query(default=50, le=200),
                 user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    stmt = (select(ChannelMessageLog)
            .where(ChannelMessageLog.tenant_id == user.tenant_id)
            .order_by(ChannelMessageLog.id.desc()).limit(limit))
    if kind:
        stmt = stmt.where(ChannelMessageLog.channel_kind == kind)
    return [{"id": r.id, "channel_kind": r.channel_kind,
             "conversation_id": r.conversation_id, "direction": r.direction,
             "status": r.status, "external_id": r.external_id,
             "payload": r.payload_json, "created_at": r.created_at}
            for r in db.scalars(stmt).all()]
