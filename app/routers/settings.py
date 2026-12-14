"""设置中心 API（阶段 3/4）：队列排序、分析窗口、知识缺口、快捷回复、
模型路由、合规预检规则。

读取需登录（全角色）；修改仅管理员，字段校验见 services/settings.py。
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import Tenant, User
from ..services import audit
from ..services import settings as settings_svc
from ..services import ai_config as ai_config_svc
from ..services import routing as routing_svc
from ..services.compliance import RULES as COMPLIANCE_RULES
from ..services.intents import INTENT_ZH

router = APIRouter(prefix="/api", tags=["settings"])


@router.get("/settings")
def get_settings(user: User = Depends(current_user), db: Session = Depends(get_db)):
    tenant = db.get(Tenant, user.tenant_id)
    return {
        "shop_name": tenant.name if tenant else "我的店铺",
        "settings": settings_svc.get_settings(db, user.tenant_id),
        "intent_options": [
            {"intent": k, "label": v} for k, v in INTENT_ZH.items()
        ],
        "can_edit": user.role == "admin",
        # 阶段 4：路由/合规 UI 元数据。只回「是否已配置外部密钥」，
        # 绝不回显密钥本身；未配置时外部路由落本地（审计标注）。
        "model_provider_options": routing_svc.PROVIDER_OPTIONS,
        "external_llm_configured": ai_config_svc.effective_config(db, user.tenant_id) is not None,
        "compliance_rules": [
            {"rule": rule, "label": label, "toggle": toggle, "reason": reason}
            for rule, (label, toggle, reason) in COMPLIANCE_RULES.items()
            if toggle
        ],
    }


@router.put("/settings")
def update_settings(
    patch: dict, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    updated = settings_svc.update_settings(db, user, patch)
    audit.record(
        db, user.tenant_id, "settings_updated", actor=user.email,
        payload={"fields": sorted(patch.keys())}, commit=True,
    )
    return {"settings": updated, "can_edit": True}


class ShopNameIn(BaseModel):
    shop_name: str


@router.put("/settings/shop-name")
def update_shop_name(
    body: ShopNameIn, user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """商家自助修改店铺名（工作台左上角显示）。仅管理员。"""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以修改店铺名")
    name = body.shop_name.strip()
    if not name or len(name) > 120:
        raise HTTPException(status_code=422, detail="店铺名不能为空且不超过 120 字")
    tenant = db.get(Tenant, user.tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="店铺不存在")
    tenant.name = name
    db.commit()
    audit.record(
        db, user.tenant_id, "shop_name_updated", actor=user.email,
        payload={"shop_name": name}, commit=True,
    )
    return {"shop_name": name}
