"""中文译文 API：买家外语消息 / AI 外语回复 → 中文（需登录）。"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..deps import current_user
from ..models import User
from ..services.translate import translate_to_zh

router = APIRouter(prefix="/api/translate", tags=["translate"])


class TranslateIn(BaseModel):
    text: str = Field(max_length=4000)


@router.post("")
def translate(body: TranslateIn, user: User = Depends(current_user)):
    return translate_to_zh(body.text)
