"""问答 API：工作台 AI 拟回复 + 网页客服组件公开问答（仅演示租户）。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import config
from ..db import get_db
from ..deps import current_user
from ..models import User
from ..schemas import AskIn
from ..services import conversations as conv_svc
from ..services import qa as qa_svc

router = APIRouter(prefix="/api", tags=["qa"])


@router.post("/qa/ask")
def ask(body: AskIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not body.question.strip():
        raise HTTPException(status_code=422, detail="问题不能为空")
    return qa_svc.answer_question(db, user.tenant_id, body.question)


@router.post("/conversations/{conv_id}/ai-draft")
def ai_draft(
    conv_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """用会话中买家最后一条消息生成 AI 回复草稿（不落库，人工确认后发送）。"""
    conv = conv_svc.get_conversation(db, user, conv_id)
    last_buyer = next(
        (m for m in reversed(conv.messages) if m.sender == "customer"), None
    )
    if not last_buyer:
        raise HTTPException(status_code=422, detail="会话中没有买家消息")
    result = qa_svc.answer_question(db, user.tenant_id, last_buyer.body)
    result["question"] = last_buyer.body
    return result


@router.post("/widget/ask")
def widget_ask(body: AskIn, db: Session = Depends(get_db)):
    """公开演示端点：只服务配置的演示租户，问题长度受限。

    生产环境应改为按店铺 API Key 鉴权 + 限流（阶段 5 渠道扩展时做）。
    """
    if config.WIDGET_TENANT_ID <= 0:
        raise HTTPException(status_code=404, detail="客服组件未启用")
    if not body.question.strip() or len(body.question) > 500:
        raise HTTPException(status_code=422, detail="问题不能为空且不超过 500 字")
    return qa_svc.answer_question(db, config.WIDGET_TENANT_ID, body.question)
