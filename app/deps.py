from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from .db import get_db
from .models import User
from .security import decode_token


def current_user(
    authorization: str = Header(default=""), db: Session = Depends(get_db)
) -> User:
    """从 Authorization: Bearer <token> 解析当前用户；无/无效 token 一律 401。"""
    token = authorization.removeprefix("Bearer ").strip()
    payload = decode_token(token) if token else None
    if not payload:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    user = db.get(User, payload["sub"])
    if not user or not user.is_active or user.tenant_id != payload["tenant_id"]:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    return user
