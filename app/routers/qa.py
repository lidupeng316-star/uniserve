"""问答 API：工作台 AI 拟回复 + 网页客服组件公开问答（仅演示租户）。

阶段 3 闭环：AI 草稿判定需转人工时，会话真正进入待人工队列
（status=waiting_human + handoff_at），自动生成中文摘要，
草稿生成/采纳/弃用全程埋点进分析面板。
阶段 4：问答审计带用量/路由决策；AI 草稿生成后过合规预检，违规
草稿不作为可发送草稿呈现（拦截原因回给客服，写审计）；草稿审计
只存哈希 + 脱敏预览，不存原文。
"""
import hashlib
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from .. import config
from ..db import get_db
from ..deps import current_user
from ..models import Order, User
from ..schemas import AskIn
from ..services import agent as agent_svc
from ..services import audit, auto_reply, compliance
from ..services import channels as channels_svc
from ..services import conversations as conv_svc
from ..services import qa as qa_svc
from ..services import summary as summary_svc
from ..services.settings import get_settings

router = APIRouter(prefix="/api", tags=["qa"])


def _record_qa_ask(db: Session, tenant_id: int, actor: str,
                   question: str, result: dict) -> None:
    audit.record(
        db, tenant_id, "qa_ask", actor=actor,
        payload={
            "question": question[:300],
            "language": result.get("language") or "en",
            "confidence": result.get("confidence"),
            "needs_human": bool(result.get("needs_human")),
            "reason": result.get("reason") or "",
            "refused": bool(
                result.get("reason") and "无可靠依据" in result["reason"]
            ),
            "intent": result.get("intent") or "",
            "usage": result.get("usage") or {},
            "security_blocked": bool(
                (result.get("security") or {}).get("blocked")),
        },
        commit=True,
    )


@router.post("/qa/ask")
def ask(body: AskIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not body.question.strip():
        raise HTTPException(status_code=422, detail="问题不能为空")
    result = qa_svc.answer_question(db, user.tenant_id, body.question)
    _record_qa_ask(db, user.tenant_id, user.email, body.question, result)
    return result


@router.post("/conversations/{conv_id}/ai-draft")
def ai_draft(
    conv_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """用会话中买家最后一条消息生成 AI 回复草稿（人工确认后发送）。

    阶段 3：判定需转人工时会话进入待人工队列并自动生成中文摘要；
    草稿生成事件落审计，发送时服务端比对原文判定采纳/编辑。
    """
    conv = conv_svc.get_conversation(db, user, conv_id)
    last_buyer = next(
        (m for m in reversed(conv.messages) if m.sender == "customer"), None
    )
    if not last_buyer:
        raise HTTPException(status_code=422, detail="会话中没有买家消息")
    # 阶段 2：Agent 模式。会话已绑定买家与订单，身份要素预填（工具层仍校验匹配）；
    # 每次生成草稿重置会话状态，避免重复点击累积追问计数。
    prefill = {}
    if conv.order_id:
        order = db.get(Order, conv.order_id)
        if order:
            prefill["order_no"] = order.order_no
    if conv.customer and conv.customer.email:
        prefill["email"] = conv.customer.email
    result = agent_svc.handle_message(
        db, user.tenant_id, f"conv:{conv_id}:draft", last_buyer.body,
        actor=user.email, conversation_id=conv_id, channel=conv.channel.kind,
        prefill_slots=prefill, reset=True,
    )
    result["question"] = last_buyer.body

    # 阶段 4：草稿合规预检。违规草稿拦截：不建采纳埋点、不可填入发送，
    # 原因明确回给客服；会话按需转人工处理（下方逻辑）。
    settings_for_check = get_settings(db, user.tenant_id)
    check = compliance.check_outbound(
        result["answer"], settings_for_check, channel=conv.channel.kind)
    result["compliance"] = check
    if not check["allowed"]:
        audit.record(
            db, user.tenant_id, "compliance_blocked", actor=user.email,
            conversation_id=conv.id,
            payload={"source": "ai_draft", "channel": conv.channel.kind,
                     "violations": check["violations"]},
        )
        labels = "、".join(v["label"] for v in check["violations"])
        result["needs_human"] = True
        result["reason"] = f"AI 草稿被合规预检拦截（{labels}），请人工撰写合规回复"
        result["answer"] = (
            "（AI 草稿已被合规预检拦截，未呈现可发送文本。"
            + "；".join(v["reason"] for v in check["violations"])
            + "）")
        result["compliance_blocked"] = True

    # 阶段 5：自动回复策略判定（影子模式只拟草稿）。工作台草稿本身不自动
    # 发送，判定结果回给客服并写审计，商家能看到放开自动回复后这条会不会直发。
    policy_settings = get_settings(db, user.tenant_id)
    decision = auto_reply.decide(
        policy_settings, intent=result["intent"],
        confidence=result["confidence"],
        needs_human=bool(result["needs_human"]))
    if not check["allowed"] and decision["action"] == "auto_send":
        decision = {**decision, "action": "handoff",
                    "reason": "AI 草稿被合规预检拦截，转人工撰写"}
    result["auto_reply"] = decision
    audit.record(
        db, user.tenant_id, "auto_reply_decision", actor=user.email,
        conversation_id=conv.id,
        payload={**decision, "channel": conv.channel.kind,
                 "source": "ai_draft"})

    # 会话元信息跟随本轮判定（队列排序/分析面板口径）
    conv.intent = result["intent"]
    conv.ai_confidence = result["confidence"]
    settings = get_settings(db, user.tenant_id)
    draft_event_id = None
    if settings["draft_adoption_tracking"] and check["allowed"]:
        event = audit.record(
            db, user.tenant_id, "draft_generated", actor=user.email,
            conversation_id=conv.id,
            payload={
                # 阶段 4：只存哈希（采纳判定）+ 脱敏预览，不存草稿原文
                "draft_body_hash": hashlib.sha256(
                    result["answer"].strip().encode()).hexdigest(),
                "draft_preview": result["answer"][:200],
                "intent": result["intent"],
                "needs_human": bool(result["needs_human"]),
                "confidence": result["confidence"],
            },
        )
        draft_event_id = event.id
    if result["needs_human"] and conv.status != "resolved":
        first_handoff = conv.status != "waiting_human"
        conv.status = "waiting_human"
        if conv.handoff_at is None:
            conv.handoff_at = datetime.now(timezone.utc)
        conv.summary_zh = summary_svc.build_summary(db, conv, result)
        if first_handoff:
            audit.record(
                db, user.tenant_id, "handoff", actor=user.email,
                conversation_id=conv.id,
                payload={
                    "reason": result.get("reason") or "需人工处理",
                    "intent": result["intent"],
                },
            )
        audit.record(
            db, user.tenant_id, "summary_generated", actor=user.email,
            conversation_id=conv.id, payload={"trigger": "handoff"},
        )
        result["summary_zh"] = conv.summary_zh
    db.commit()
    result["draft_event_id"] = draft_event_id
    return result


@router.post("/widget/ask")
def widget_ask(body: AskIn, request: Request, db: Session = Depends(get_db),
               x_api_key: str | None = Header(default=None)):
    """网页组件问答（阶段 5）：每店铺 API Key 鉴权 + 限流。

    公开演示开关开时可用演示 Key（仅演示租户）；关时必须店铺 Key。
    """
    if not body.question.strip() or len(body.question) > 500:
        raise HTTPException(status_code=422, detail="问题不能为空且不超过 500 字")
    auth = channels_svc.widget_guard(
        db, x_api_key,
        visitor=request.client.host if request.client else "anon")
    result = qa_svc.answer_question(db, auth["tenant_id"], body.question)
    _record_qa_ask(db, auth["tenant_id"], "widget", body.question, result)
    return result
