"""阶段 5 种子：只读演示租户 + 五渠道行补齐（幂等）。

演示租户与商家演示租户（tenant 1，管理员可写）分开：
- demo@demo.uniserve / demo123456，viewer 角色，租户 is_demo+is_readonly，
  登录后全部写操作 403（main.py 中间件收口），适合公开演示站访客。
- 演示数据一键重置见 services/demo.py（仅管理员 + 演示开关控制）。
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .catalog_seed import CATALOG_PRODUCTS, product_row
from .models import Channel, Conversation, Customer, Message, Tenant, User
from .security import hash_password
from .services.channels import CHANNEL_KINDS, CHANNEL_SPECS, ensure_channel

DEMO_VIEWER_EMAIL = "demo@demo.uniserve"
DEMO_VIEWER_PASSWORD = "demo123456"
DEMO_TENANT_NAME = "演示店铺（只读）"


def seed_demo_tenant_data(db: Session, tenant: Tenant) -> None:
    """给只读演示租户写入一份最小演示快照（重置时复用）。"""
    for kind in CHANNEL_KINDS:
        ensure_channel(db, tenant.id, kind)
    db.flush()
    channels = {c.kind: c for c in db.scalars(select(Channel).where(
        Channel.tenant_id == tenant.id)).all()}
    for item in CATALOG_PRODUCTS:
        row = product_row(tenant.id, item, sku_prefix="DEMO-", stock=100)
        row.name = f"{item['name']}（演示）"
        row.name_en = f"{item['name_en']} (demo)"
        db.add(row)
    customer = Customer(tenant_id=tenant.id, name="Demo Buyer",
                        email="demo-buyer@example.com", country="US",
                        language="en")
    db.add(customer)
    db.flush()
    specs = [
        ("web", "Does it work with iPhone 15?", "product_info", "resolved",
         [("customer", "Hi, does the magnetic power bank work with an iPhone 15?"),
          ("ai", "Yes — it is MagSafe-compatible with iPhone 12-16 series and "
                 "delivers up to 15W wireless charging.")]),
        ("email", "Where is my package?", "logistics_tracking", "waiting_human",
         [("customer", "Where is my package? It has been a week."),
          ("ai", "I could not verify the order yet, so a human agent will follow up.")]),
        ("whatsapp", "¿Cuánto tarda el envío?", "general_qa", "pending",
         [("customer", "¿Cuánto tarda el envío a Bogotá?")]),
    ]
    for kind, subject, intent, status, messages in specs:
        conv = Conversation(
            tenant_id=tenant.id, channel_id=channels[kind].id,
            customer_id=customer.id, subject=subject, language="en",
            intent=intent, status=status, ai_confidence=0.9,
            summary_zh="只读演示会话：登录演示账号只能查看，不能回复或修改。")
        db.add(conv)
        db.flush()
        for sender, body in messages:
            db.add(Message(tenant_id=tenant.id, conversation_id=conv.id,
                           sender=sender, body=body, language="en"))
    db.commit()


def seed_stage5_if_needed(db: Session) -> bool:
    changed = False
    # 既有租户补齐五渠道行（如 Shopify），不改已有会话/产品数据
    for tenant in db.scalars(select(Tenant)).all():
        existing = {c.kind for c in db.scalars(select(Channel).where(
            Channel.tenant_id == tenant.id)).all()}
        for kind in CHANNEL_KINDS:
            if kind not in existing:
                db.add(Channel(tenant_id=tenant.id, kind=kind,
                               name=CHANNEL_SPECS[kind]["label"]))
                changed = True
    if changed:
        db.commit()
    demo = db.scalar(select(Tenant).where(Tenant.is_demo.is_(True)))
    if demo is None:
        demo = Tenant(name=DEMO_TENANT_NAME, plan="demo",
                      is_demo=True, is_readonly=True)
        db.add(demo)
        db.flush()
        db.add(User(tenant_id=demo.id, email=DEMO_VIEWER_EMAIL,
                    password_hash=hash_password(DEMO_VIEWER_PASSWORD),
                    display_name="演示访客（只读）", role="viewer"))
        db.commit()
        seed_demo_tenant_data(db, demo)
        changed = True
    return changed
