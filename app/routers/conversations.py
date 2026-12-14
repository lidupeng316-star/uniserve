from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import User
from ..schemas import ConversationDetailOut, ConversationOut, MessageOut, ReplyIn
from ..services import conversations as svc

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
    return svc.send_agent_reply(db, user, conv_id, body.body)


@router.post("/conversations/{conv_id}/resolve", response_model=ConversationOut)
def resolve(
    conv_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    return svc.resolve_conversation(db, user, conv_id)


@router.get("/stats")
def stats(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return svc.stats(db, user)
