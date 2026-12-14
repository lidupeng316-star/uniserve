"""会话业务逻辑。所有查询强制带 tenant_id，租户隔离在这一层收口，
路由层不直接拼查询，避免漏加隔离条件。阶段 2 的 Agent 引擎也从这里读写会话。

阶段 3：
- 待人工队列按紧急度排序（高风险意图优先 + 等待越久越靠前），
  权重与开关来自设置中心（services/settings.py），每行附可解释原因。
- 批量标记已解决；人工回复时按草稿哈希比对判定采纳/编辑后发送并埋点
  （阶段 4 起草稿原文不进审计，只存 SHA-256 哈希 + 脱敏预览）。
- stats 的 ai_resolved 改为真实统计（已解决且全程无人工消息）。
阶段 4：人工回复发送前过亚马逊沟通合规预检，违规拦截（422 + 原因）
且不落库，拦截写审计 compliance_blocked。
阶段 5：人工回复同时写渠道发送日志（模拟渠道如实标注 simulated，未真发）。
"""
import hashlib
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import AuditEvent, Conversation, Message, Order, User
from ..schemas import ConversationDetailOut, ConversationOut, MessageOut
from . import audit, compliance
from .intents import MEDIUM_RISK_INTENTS, intent_label, normalize_intent
from .settings import get_settings

# 状态排序档位：待人工永远视觉第一顺位（DESIGN.md 签名细节）
_STATUS_RANK = {"waiting_human": 0, "pending": 1, "ai_handling": 2, "resolved": 3}


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def urgency(
    conv: Conversation, settings: dict, now: datetime | None = None
) -> tuple[float, float, list[str]]:
    """紧急度分（可解释）：风险分 + 优先级分 + 等待分。

    返回 (分数, 等待分钟, 原因标签)。等待从 handoff_at 起算，
    老数据无 handoff_at 时用 updated_at 兜底；等待计分封顶防陈年压顶。
    """
    now = now or datetime.now(timezone.utc)
    intent = normalize_intent(conv.intent)
    reasons: list[str] = []
    score = 0.0
    if intent in settings["queue_high_risk_intents"]:
        score += settings["queue_risk_weight"]
        reasons.append(f"高风险意图：{intent_label(intent)}")
    elif intent in MEDIUM_RISK_INTENTS:
        score += settings["queue_medium_risk_weight"]
        reasons.append(f"待人工确认：{intent_label(intent)}")
    if conv.priority == "high":
        score += settings["queue_priority_weight"]
        reasons.append("高优先级")
    since = _aware(conv.handoff_at) or _aware(conv.updated_at) or now
    wait_minutes = max(0.0, (now - since).total_seconds() / 60)
    wait_hours = min(wait_minutes / 60, settings["queue_wait_cap_hours"])
    score += wait_hours * settings["queue_wait_weight_per_hour"]
    if conv.status == "waiting_human":
        if wait_minutes >= 60:
            reasons.append(f"已等待 {wait_minutes / 60:.1f} 小时")
        elif wait_minutes >= 1:
            reasons.append(f"已等待 {int(wait_minutes)} 分钟")
        else:
            reasons.append("刚刚转入")
    return round(score, 2), round(wait_minutes, 1), reasons


def _to_out(
    db: Session, conv: Conversation, settings: dict | None = None
) -> ConversationOut:
    last = conv.messages[-1].body if conv.messages else ""
    order_no = None
    if conv.order_id:
        order = db.get(Order, conv.order_id)
        order_no = order.order_no if order else None
    score = wait = None
    reasons: list[str] = []
    if settings is not None and conv.status == "waiting_human":
        score, wait, reasons = urgency(conv, settings)
    return ConversationOut(
        id=conv.id,
        subject=conv.subject,
        language=conv.language,
        intent=conv.intent,
        status=conv.status,
        priority=conv.priority,
        ai_confidence=conv.ai_confidence,
        customer_name=conv.customer.name,
        channel_kind=conv.channel.kind,
        order_no=order_no,
        last_message=last[:120],
        updated_at=conv.updated_at,
        urgency_score=score,
        wait_minutes=wait,
        urgency_reasons=reasons,
    )


def list_conversations(
    db: Session, user: User, status: str | None, channel: str | None
) -> list[ConversationOut]:
    settings = get_settings(db, user.tenant_id)
    stmt = select(Conversation).where(Conversation.tenant_id == user.tenant_id)
    if status:
        stmt = stmt.where(Conversation.status == status)
    convs = db.scalars(stmt).all()
    if channel:
        convs = [c for c in convs if c.channel.kind == channel]
    if settings["queue_sort_enabled"]:
        # 待人工按紧急度降序；其余状态按档位 + 更新时间倒序
        def sort_key(c: Conversation):
            score = urgency(c, settings)[0] if c.status == "waiting_human" else 0.0
            updated = _aware(c.updated_at) or datetime.min.replace(
                tzinfo=timezone.utc
            )
            return (_STATUS_RANK.get(c.status, 9), -score, -updated.timestamp())

        convs.sort(key=sort_key)
    else:
        convs.sort(
            key=lambda c: _aware(c.updated_at)
            or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
    return [_to_out(db, c, settings) for c in convs]


def get_conversation(db: Session, user: User, conv_id: int) -> Conversation:
    conv = db.scalar(
        select(Conversation).where(
            Conversation.id == conv_id, Conversation.tenant_id == user.tenant_id
        )
    )
    if not conv:
        # 跨租户访问与不存在统一返回 404，不泄露其他租户数据存在性
        raise HTTPException(status_code=404, detail="会话不存在")
    return conv


def conversation_detail(db: Session, user: User, conv_id: int) -> ConversationDetailOut:
    conv = get_conversation(db, user, conv_id)
    settings = get_settings(db, user.tenant_id)
    base = _to_out(db, conv, settings)
    return ConversationDetailOut(
        **base.model_dump(),
        summary_zh=conv.summary_zh,
        messages=[MessageOut.model_validate(m) for m in conv.messages],
    )


def _judge_draft_adoption(
    db: Session, user: User, conv: Conversation,
    draft_event_id: int | None, sent_body: str,
) -> None:
    """草稿采纳判定：服务端比对发送正文与草稿原文（不信任前端自报）。

    原样发送 = draft_adopted；改动后发送 = draft_edited_sent。
    草稿事件必须属于本租户、本会话且未判定过，否则忽略（防重复计数）。
    """
    if not draft_event_id:
        return
    if not get_settings(db, user.tenant_id)["draft_adoption_tracking"]:
        return
    event = db.scalar(
        select(AuditEvent).where(
            AuditEvent.id == draft_event_id,
            AuditEvent.tenant_id == user.tenant_id,
            AuditEvent.event_type == "draft_generated",
            AuditEvent.conversation_id == conv.id,
        )
    )
    if not event:
        return
    # 同一草稿只判定一次（查本会话已有的判定事件）
    rows = db.scalars(
        select(AuditEvent).where(
            AuditEvent.tenant_id == user.tenant_id,
            AuditEvent.conversation_id == conv.id,
            AuditEvent.event_type.in_(
                ["draft_adopted", "draft_edited_sent", "draft_discarded"]
            ),
        )
    ).all()
    if any(audit.payload_of(r).get("draft_event_id") == draft_event_id for r in rows):
        return
    payload = audit.payload_of(event)
    draft_hash = payload.get("draft_body_hash") or ""
    if draft_hash:
        sent_hash = hashlib.sha256(sent_body.strip().encode()).hexdigest()
        kind = "draft_adopted" if sent_hash == draft_hash else "draft_edited_sent"
    else:  # 阶段 3 历史事件只有 draft_body 原文
        draft_body = (payload.get("draft_body") or "").strip()
        kind = "draft_adopted" if sent_body.strip() == draft_body else "draft_edited_sent"
    audit.record(
        db, user.tenant_id, kind, actor=user.email, conversation_id=conv.id,
        payload={"draft_event_id": draft_event_id},
    )


def send_agent_reply(
    db: Session, user: User, conv_id: int, body: str,
    draft_event_id: int | None = None,
) -> MessageOut:
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="只读角色不能回复")
    conv = get_conversation(db, user, conv_id)
    # 阶段 4 合规预检：违规话术发送前拦截，不落库，原因回给客服修改
    settings = get_settings(db, user.tenant_id)
    check = compliance.check_outbound(
        body, settings, channel=conv.channel.kind)
    if not check["allowed"]:
        audit.record(
            db, user.tenant_id, "compliance_blocked", actor=user.email,
            conversation_id=conv.id,
            payload={"source": "agent_reply", "channel": conv.channel.kind,
                     "violations": check["violations"]},
            commit=True,
        )
        reasons = "；".join(
            f"{v['label']}：{v['reason']}" for v in check["violations"])
        raise HTTPException(
            status_code=422,
            detail=f"合规预检拦截，未发送。{reasons}")
    msg = Message(
        tenant_id=user.tenant_id,
        conversation_id=conv.id,
        sender="agent",
        body=body.strip(),
        language=conv.language,
    )
    db.add(msg)
    if conv.status in ("pending", "waiting_human"):
        conv.status = "ai_handling"  # 人工已接手，等待买家回复
    # 阶段 5：渠道发送日志。真实渠道未配置时 status=simulated，
    # 明确这条回复只落库、未真正发到买家渠道（不假装已送达）。
    from . import channels as channels_svc

    _, missing_env = channels_svc.env_configured(conv.channel.kind) \
        if conv.channel.kind in channels_svc.CHANNEL_SPECS else ([], ["n/a"])
    delivery_status = (
        "delivered_local" if conv.channel.kind == "web"
        else "simulated" if missing_env else "simulated")
    channels_svc.log_channel_message(
        db, user.tenant_id, conv.channel.kind, conversation_id=conv.id,
        direction="outbound", status=delivery_status,
        payload={"sender": "agent", "source": "workbench_reply",
                 "detail": "工作台人工回复；真实渠道未接通时为模拟发送"})
    _judge_draft_adoption(db, user, conv, draft_event_id, body)
    audit.record(
        db, user.tenant_id, "reply_sent", actor=user.email,
        conversation_id=conv.id, payload={"chars": len(body.strip())},
    )
    db.commit()
    db.refresh(msg)
    return MessageOut.model_validate(msg)


def discard_draft(db: Session, user: User, conv_id: int, draft_event_id: int) -> dict:
    """草稿弃用埋点（前端关闭草稿时调用）。已判定的草稿不重复计数。"""
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="只读角色不能操作")
    conv = get_conversation(db, user, conv_id)
    if not get_settings(db, user.tenant_id)["draft_adoption_tracking"]:
        return {"ok": True, "recorded": False}
    event = db.scalar(
        select(AuditEvent).where(
            AuditEvent.id == draft_event_id,
            AuditEvent.tenant_id == user.tenant_id,
            AuditEvent.event_type == "draft_generated",
            AuditEvent.conversation_id == conv.id,
        )
    )
    if not event:
        raise HTTPException(status_code=404, detail="草稿不存在")
    rows = db.scalars(
        select(AuditEvent).where(
            AuditEvent.tenant_id == user.tenant_id,
            AuditEvent.conversation_id == conv.id,
            AuditEvent.event_type.in_(
                ["draft_adopted", "draft_edited_sent", "draft_discarded"]
            ),
        )
    ).all()
    if any(audit.payload_of(r).get("draft_event_id") == draft_event_id for r in rows):
        return {"ok": True, "recorded": False}
    audit.record(
        db, user.tenant_id, "draft_discarded", actor=user.email,
        conversation_id=conv.id, payload={"draft_event_id": draft_event_id},
    )
    db.commit()
    return {"ok": True, "recorded": True}


def _mark_resolved(db: Session, user: User, conv: Conversation, by: str) -> None:
    conv.status = "resolved"
    conv.resolved_at = datetime.now(timezone.utc)
    audit.record(
        db, user.tenant_id, "conversation_resolved", actor=user.email,
        conversation_id=conv.id, payload={"by": by},
    )


def resolve_conversation(db: Session, user: User, conv_id: int) -> ConversationOut:
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="只读角色不能操作")
    conv = get_conversation(db, user, conv_id)
    _mark_resolved(db, user, conv, by="agent")
    db.commit()
    db.refresh(conv)
    return _to_out(db, conv, get_settings(db, user.tenant_id))


def bulk_resolve(db: Session, user: User, conv_ids: list[int]) -> dict:
    """批量标记已解决。跨租户/不存在的 id 计入 skipped，不泄露存在性。"""
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="只读角色不能操作")
    if not conv_ids or len(conv_ids) > 200:
        raise HTTPException(status_code=422, detail="请选择 1–200 条会话")
    unique_ids = list(dict.fromkeys(conv_ids))
    convs = db.scalars(
        select(Conversation).where(
            Conversation.tenant_id == user.tenant_id,
            Conversation.id.in_(unique_ids),
        )
    ).all()
    resolved_ids = []
    for conv in convs:
        if conv.status != "resolved":
            _mark_resolved(db, user, conv, by="bulk")
            resolved_ids.append(conv.id)
    db.commit()
    return {
        "resolved_ids": resolved_ids,
        "resolved_count": len(resolved_ids),
        "skipped_count": len(unique_ids) - len(resolved_ids),
    }


def stats(db: Session, user: User) -> dict:
    # 「今日」按商家时区（Asia/Shanghai）算，库里存 UTC，换算成 UTC 区间查询
    tz = ZoneInfo("Asia/Shanghai")
    start_local = datetime.combine(datetime.now(tz).date(), time.min, tzinfo=tz)
    start_utc = start_local.astimezone(timezone.utc)
    end_utc = start_utc + timedelta(days=1)
    today = (Conversation.created_at >= start_utc) & (
        Conversation.created_at < end_utc
    )
    base = select(func.count(Conversation.id)).where(
        Conversation.tenant_id == user.tenant_id
    )
    # AI 独立解决：已解决且全程无人工消息（阶段 3 真实统计）
    agent_msg_convs = select(Message.conversation_id).where(
        Message.tenant_id == user.tenant_id, Message.sender == "agent"
    )
    ai_resolved = db.scalar(
        base.where(
            Conversation.status == "resolved",
            Conversation.id.not_in(agent_msg_convs),
        )
    ) or 0
    return {
        "today_conversations": db.scalar(base.where(today)) or 0,
        "waiting_human": db.scalar(
            base.where(Conversation.status == "waiting_human")
        )
        or 0,
        "pending": db.scalar(base.where(Conversation.status == "pending")) or 0,
        "resolved": db.scalar(base.where(Conversation.status == "resolved")) or 0,
        "ai_resolved": ai_resolved,
    }
