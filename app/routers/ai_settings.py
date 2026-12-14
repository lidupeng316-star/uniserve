"""商家自助 AI 模型接入 API（设置中心「AI 模型」区）。

GET 全角色可看状态（Key 只回掩码）；PUT/DELETE/测试仅管理员。
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import User
from ..services import ai_config

router = APIRouter(prefix="/api/settings/ai-model", tags=["ai-settings"])


@router.get("")
def get_ai_model(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return ai_config.public_view(db, user.tenant_id, can_edit=user.role == "admin")


@router.put("")
def save_ai_model(patch: dict, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    return ai_config.save_config(db, user, patch)


@router.delete("")
def delete_ai_model(user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    return ai_config.delete_config(db, user)


@router.post("/test")
def test_ai_model(patch: dict, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    return ai_config.test_connection(db, user, patch)
