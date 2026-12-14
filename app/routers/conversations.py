from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import User
from ..schemas import (
    BulkResolveIn,
    ConversationDetailOut,
    ConversationOut,
    DraftDiscardIn,
    MessageOut,
    ReplyIn,
)
from ..services import audit
from ..services import conversations as svc
from ..services import summary as summary_svc

router = APIRouter(prefix="/api", tags=["conversations"])


@router.get("/conversations", response_model=list[ConversationOut])
def list_conversations(
    status: str | None = Query(default=None),
    channel: str | None = Query(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return svc.list_conversations(db, user, status, channel)


@router.get("/conversations/{conv_id}", response_model=ConversationDetailOut)
def conversation_detail(
    conv_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    return svc.conversation_detail(db, user, conv_id)


@router.post("/conversations/{conv_id}/reply", response_model=MessageOut)
def reply(
    conv_id: int,
    body: ReplyIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return svc.send_agent_reply(
        db, user, conv_id, body.body, draft_event_id=body.draft_event_id
    )


@router.post("/conversations/{conv_id}/resolve", response_model=ConversationOut)
def resolve(
    conv_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    return svc.resolve_conversation(db, user, conv_id)


@router.post("/conversations/bulk-resolve")
def bulk_resolve(
    body: BulkResolveIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """批量标记已解决（阶段 3 工作台效率）。注意路由顺序：
    必须注册在 /conversations/{conv_id} 之后也不冲突（路径段数不同）。"""
    return svc.bulk_resolve(db, user, body.conversation_ids)


@router.post("/conversations/{conv_id}/draft-discard")
def draft_discard(
    conv_id: int,
    body: DraftDiscardIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return svc.discard_draft(db, user, conv_id, body.draft_event_id)


@router.post("/conversations/{conv_id}/summary")
def regenerate_summary(
    conv_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """按当前会话信息重新生成中文摘要（不调工具、无副作用）。"""
    conv = svc.get_conversation(db, user, conv_id)
    conv.summary_zh = summary_svc.build_summary(db, conv)
    audit.record(
        db, user.tenant_id, "summary_generated", actor=user.email,
        conversation_id=conv.id, payload={"trigger": "manual"},
    )
    db.commit()
    return {"summary_zh": conv.summary_zh}


@router.get("/stats")
def stats(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return svc.stats(db, user)
