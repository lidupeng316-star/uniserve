"""中文译文 API：买家外语消息 / AI 外语回复 → 中文（需登录）。"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import User
from ..services import audit
from ..services.translate import translate_to_zh

router = APIRouter(prefix="/api/translate", tags=["translate"])


class TranslateIn(BaseModel):
    text: str = Field(max_length=4000)


@router.post("")
def translate(body: TranslateIn, user: User = Depends(current_user),
              db: Session = Depends(get_db)):
    result = translate_to_zh(body.text, db=db, tenant_id=user.tenant_id)
    if result.get("provider") == "llm":
        usage = result.get("usage") or {}
        audit.record(
            db, user.tenant_id, "translate", actor=user.email,
            payload={"usage": {
                "provider": "llm",
                "actual_input_tokens": usage.get("prompt_tokens"),
                "actual_output_tokens": usage.get("completion_tokens"),
                "estimated_cost_usd": 0,
            }}, commit=True)
    return result
