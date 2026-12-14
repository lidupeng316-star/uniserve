from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import Tenant, User
from ..schemas import LoginIn, TokenOut
from ..security import create_token, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _user_dict(db: Session, user: User) -> dict:
    tenant = db.get(Tenant, user.tenant_id)
    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "role": user.role,
        "tenant_id": user.tenant_id,
        "tenant_name": tenant.name if tenant else "",
        "tenant_is_demo": bool(tenant and tenant.is_demo),
        "tenant_is_readonly": bool(tenant and tenant.is_readonly),
    }


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="邮箱或密码不正确")
    return TokenOut(
        token=create_token(user.id, user.tenant_id, user.role),
        user=_user_dict(db, user),
    )


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _user_dict(db, user)
