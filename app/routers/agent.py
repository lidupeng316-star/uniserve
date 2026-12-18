"""Agent API（阶段 2）：对话、工具清单、审计日志、退货申请单人工确认。

- 工作台接口全部需登录，租户隔离在查询层收口，跨租户 404。
- widget 对话需每店铺 API Key + 限流（阶段 5）；公开演示开时可用演示 Key。
- 退货申请单批准/驳回只能人工操作（viewer 只读角色禁止）。
"""
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..db import get_db
from ..deps import current_user
from ..models import Order, ReturnRequest, ToolAuditLog, User
from ..schemas import AgentChatIn, ReturnReviewIn, WidgetChatIn
from ..services import agent as agent_svc
from ..services import channels as channels_svc
from ..services import conversations as conv_svc
from ..services import tools as tools_svc

router = APIRouter(prefix="/api", tags=["agent"])


@router.post("/agent/chat")
def agent_chat(body: AgentChatIn, user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    if not body.message.strip() or len(body.message) > 1000:
        raise HTTPException(status_code=422, detail="消息不能为空且不超过 1000 字")
    if body.conversation_id is not None:
        conv_svc.get_conversation(db, user, body.conversation_id)  # 跨租户 404
    return agent_svc.handle_message(
        db, user.tenant_id, body.session_key, body.message,
        actor=user.email, conversation_id=body.conversation_id, channel="workbench",
    )


@router.post("/widget/chat")
def widget_chat(body: WidgetChatIn, request: Request,
                db: Session = Depends(get_db),
                x_api_key: str | None = Header(default=None)):
    """买家视角多轮 Agent 对话：API Key 绑定租户 + 限流（阶段 5）。"""
    if not body.message.strip() or len(body.message) > 500:
        raise HTTPException(status_code=422, detail="消息不能为空且不超过 500 字")
    if not body.session_key.strip() or len(body.session_key) > 128:
        raise HTTPException(status_code=422, detail="session_key 不合法")
    auth = channels_svc.widget_guard(
        db, x_api_key,
        visitor=request.client.host if request.client else "anon")
    return agent_svc.handle_message(
        db, auth["tenant_id"], f"widget:{body.session_key}", body.message,
        actor="widget", channel="web",
    )


@router.get("/agent/tools")
def list_tools(user: User = Depends(current_user)):
    return {"tools": tools_svc.tool_catalog(),
            "openai_schemas": tools_svc.openai_tool_schemas()}


@router.get("/agent/audit-logs")
def audit_logs(limit: int = Query(default=50, le=200),
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(ToolAuditLog)
        .where(ToolAuditLog.tenant_id == user.tenant_id)
        .order_by(ToolAuditLog.id.desc())
        .limit(limit)
    ).all()
    return [
        {"id": r.id, "actor": r.actor, "tool_name": r.tool_name,
         "params_masked": r.params_masked, "result_status": r.result_status,
         "result_summary": r.result_summary, "duration_ms": r.duration_ms,
         "conversation_id": r.conversation_id, "session_key": r.session_key,
         "created_at": r.created_at}
        for r in rows
    ]


def _mask_email(email: str) -> str:
    if "@" not in (email or ""):
        return "***" if email else ""
    name, domain = email.split("@", 1)
    return (name[:1] + "***@" + domain) if name else "***@" + domain


def _return_out(db: Session, req: ReturnRequest, role: str = "admin") -> dict:
    order = db.get(Order, req.order_id)
    # PII 最小化（审计 P0）：viewer 只见脱敏邮箱与原因摘要
    email = req.customer_email if role in ("admin", "agent") else _mask_email(req.customer_email)
    reason = req.reason if role in ("admin", "agent") else (req.reason[:20] + "…" if len(req.reason) > 20 else req.reason)
    return {
        "id": req.id, "order_no": order.order_no if order else "",
        "conversation_id": req.conversation_id,
        "customer_email": email, "reason": reason,
        "status": req.status, "requested_by": req.requested_by,
        "reviewed_by": req.reviewed_by, "review_note": req.review_note,
        "created_at": req.created_at, "updated_at": req.updated_at,
    }


@router.get("/return-requests")
def list_return_requests(status: str | None = Query(default=None),
                         user: User = Depends(current_user),
                         db: Session = Depends(get_db)):
    stmt = (select(ReturnRequest)
            .where(ReturnRequest.tenant_id == user.tenant_id)
            .order_by(ReturnRequest.id.desc()))
    if status:
        stmt = stmt.where(ReturnRequest.status == status)
    return [_return_out(db, r, user.role) for r in db.scalars(stmt).all()]


def _review(req_id: int, user: User, db: Session, status: str, note: str) -> dict:
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="只读角色不能审核申请单")
    req = db.scalar(
        select(ReturnRequest).where(
            ReturnRequest.id == req_id,
            ReturnRequest.tenant_id == user.tenant_id,
        )
    )
    if not req:
        raise HTTPException(status_code=404, detail="申请单不存在")
    if req.status != "pending":
        raise HTTPException(status_code=409, detail="申请单已处理，不能重复审核")
    req.status = status
    req.reviewed_by = user.email
    req.review_note = note
    db.commit()
    db.refresh(req)
    return _return_out(db, req, user.role)


@router.post("/return-requests/{req_id}/approve")
def approve_return(req_id: int, body: ReturnReviewIn,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _review(req_id, user, db, "approved", body.note)


@router.post("/return-requests/{req_id}/reject")
def reject_return(req_id: int, body: ReturnReviewIn,
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _review(req_id, user, db, "rejected", body.note)
