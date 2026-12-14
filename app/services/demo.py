"""演示站模式（阶段 5）：只读演示租户状态 + 演示数据一键重置。

- 只读：演示租户 is_readonly，写操作由 main.py 中间件统一 403。
- 重置：仅非演示租户的管理员可调用，且受演示开关控制
  （UNISERVE_DEMO_RESET_ENABLED 环境变量 + 公开演示开关任一关即拒绝，
  防止生产环境误清数据）。重置只清演示租户业务数据并重写种子快照，
  不动商家租户、不动演示账号本身。
"""
import os

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import config
from ..models import (
    AgentSession,
    ApiKey,
    AuditEvent,
    ChannelMessageLog,
    Conversation,
    Customer,
    KnowledgeChunk,
    KnowledgeDoc,
    Message,
    Order,
    Product,
    ReturnRequest,
    Shipment,
    Tenant,
    TenantSettings,
    ToolAuditLog,
    User,
)
from . import audit
from .channels import public_demo_effective

_BUSINESS_TABLES = [
    ChannelMessageLog, Message, ReturnRequest, AgentSession, ToolAuditLog,
    AuditEvent, Conversation, Shipment, Order, KnowledgeChunk, KnowledgeDoc,
    Product, Customer, ApiKey, TenantSettings,
]


def demo_tenant(db: Session) -> Tenant | None:
    return db.scalar(select(Tenant).where(Tenant.is_demo.is_(True)))


def demo_status(db: Session, user: User) -> dict:
    tenant = demo_tenant(db)
    reset_env = os.environ.get("UNISERVE_DEMO_RESET_ENABLED", "")
    reset_enabled = reset_env != "0" and (
        config.DEMO_RESET_ENABLED or reset_env == "1")
    return {
        "public_demo_enabled": public_demo_effective(db),
        "demo_tenant_id": tenant.id if tenant else None,
        "demo_tenant_name": tenant.name if tenant else "",
        "is_demo_tenant": bool(tenant and user.tenant_id == tenant.id),
        "is_readonly": bool(tenant and tenant.is_readonly
                            and user.tenant_id == tenant.id),
        "demo_account": "demo@demo.uniserve",
        "reset_enabled": bool(reset_enabled and public_demo_effective(db)),
        "can_reset": bool(user.role == "admin" and tenant
                          and user.tenant_id != tenant.id),
    }


def reset_demo_data(db: Session, user: User) -> dict:
    tenant = demo_tenant(db)
    if tenant is None:
        raise HTTPException(status_code=404, detail="演示租户不存在")
    if user.role != "admin" or user.tenant_id == tenant.id:
        raise HTTPException(
            status_code=403, detail="只有商家管理员可以重置演示数据（演示账号只读）")
    status = demo_status(db, user)
    if not status["reset_enabled"]:
        raise HTTPException(
            status_code=403,
            detail="演示重置已关闭（公开演示开关或 UNISERVE_DEMO_RESET_ENABLED）")
    deleted: dict[str, int] = {}
    for model in _BUSINESS_TABLES:
        result = db.execute(delete(model).where(model.tenant_id == tenant.id))
        deleted[model.__tablename__] = result.rowcount or 0
    db.commit()
    from ..seed_stage5 import seed_demo_tenant_data

    seed_demo_tenant_data(db, tenant)
    audit.record(db, user.tenant_id, "demo_data_reset", actor=user.email,
                 payload={"demo_tenant_id": tenant.id, "deleted": deleted},
                 commit=True)
    conv_count = db.scalar(select(Conversation.id).where(
        Conversation.tenant_id == tenant.id).limit(1))
    return {"ok": True, "demo_tenant_id": tenant.id, "deleted": deleted,
            "reseeded": conv_count is not None,
            "detail": "演示数据已重置为种子快照，商家租户数据未受影响"}
