"""会话业务逻辑。所有查询强制带 tenant_id，租户隔离在这一层收口，
路由层不直接拼查询，避免漏加隔离条件。阶段 2 的 Agent 引擎也从这里读写会话。
"""
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Conversation, Message, Order, User
from ..schemas import ConversationDetailOut, ConversationOut, MessageOut


def _to_out(db: Session, conv: Conversation) -> ConversationOut:
    last = conv.messages[-1].body if conv.messages else ""
    order_no = None
    if conv.order_id:
        order = db.get(Order, conv.order_id)
        order_no = order.order_no if order else None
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
    )


def list_conversations(
    db: Session, user: User, status: str | None, channel: str | None
) -> list[ConversationOut]:
    stmt = (
        select(Conversation)
        .where(Conversation.tenant_id == user.tenant_id)
        .order_by(Conversation.updated_at.desc())
    )
    if status:
        stmt = stmt.where(Conversation.status == status)
    convs = db.scalars(stmt).all()
    if channel:
        convs = [c for c in convs if c.channel.kind == channel]
    return [_to_out(db, c) for c in convs]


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
    base = _to_out(db, conv)
    return ConversationDetailOut(
        **base.model_dump(),
        summary_zh=conv.summary_zh,
        messages=[MessageOut.model_validate(m) for m in conv.messages],
    )


def send_agent_reply(db: Session, user: User, conv_id: int, body: str) -> MessageOut:
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="只读角色不能回复")
    conv = get_conversation(db, user, conv_id)
    msg = Message(
        tenant_id=user.tenant_id,
        conversation_id=conv.id,
        sender="agent",
        body=body.strip(),
        language=conv.language,
    )
    db.add(msg)
    if conv.status in ("pending", "waiting_human"):
        conv.status = "ai_handling"  # 人工已接手，等待买家回复（阶段3细化状态机）
    db.commit()
    db.refresh(msg)
    return MessageOut.model_validate(msg)


def resolve_conversation(db: Session, user: User, conv_id: int) -> ConversationOut:
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="只读角色不能操作")
    conv = get_conversation(db, user, conv_id)
    conv.status = "resolved"
    db.commit()
    db.refresh(conv)
    return _to_out(db, conv)


def stats(db: Session, user: User) -> dict:
    # 「今日」按商家时区（Asia/Shanghai）算，库里存 UTC，换算成 UTC 区间查询
    from datetime import datetime, time, timedelta, timezone
    from zoneinfo import ZoneInfo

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
    return {
        "today_conversations": db.scalar(base.where(today)) or 0,
        "waiting_human": db.scalar(
            base.where(Conversation.status == "waiting_human")
        )
        or 0,
        "pending": db.scalar(base.where(Conversation.status == "pending")) or 0,
        "resolved": db.scalar(base.where(Conversation.status == "resolved")) or 0,
        # 阶段 2 Agent 上线后改为真实统计（AI 独立解决且未转人工的会话数）
        "ai_resolved": 0,
    }
