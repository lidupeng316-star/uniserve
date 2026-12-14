"""设置中心 API（阶段 3/4）：队列排序、分析窗口、知识缺口、快捷回复、
模型路由、合规预检规则。

读取需登录（全角色）；修改仅管理员，字段校验见 services/settings.py。
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import User
from ..services import audit
from ..services import settings as settings_svc
from ..services import ai_config as ai_config_svc
from ..services import routing as routing_svc
from ..services.compliance import RULES as COMPLIANCE_RULES
from ..services.intents import INTENT_ZH

router = APIRouter(prefix="/api", tags=["settings"])


@router.get("/settings")
def get_settings(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {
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
