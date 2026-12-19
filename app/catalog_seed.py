"""示例店铺产品目录（单一事实源）：8 个产品。

seed.py 新库初始化、seed_stage5 只读演示租户、老库目录补齐
（seed_catalog_v2_if_needed）共用这一份，避免规格/价格/保修期多处漂移。
知识文档在 knowledge_seed.DOCS，内容须与这里的规格、保修期保持一致；
价格/库存等动态数据不进知识库（走工具查询）。
"""
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AuditEvent, KnowledgeDoc, Product, Tenant
from .services import knowledge

CATALOG_PRODUCTS: list[dict] = [
    {
        "sku": "PB-MAG-10000", "name": "磁吸充电宝 10000mAh",
        "name_en": "Magnetic Power Bank 10000mAh", "price_usd": 29.99,
        "stock": 1240, "warranty_months": 18,
        "specs": {
            "capacity": "10000mAh", "wireless": "15W MagSafe-compatible",
            "wired": "USB-C 20W PD", "weight": "198g",
            "compatibility": "iPhone 12-16 series / MagSafe cases",
        },
    },
    {
        "sku": "CH-GAN-65W", "name": "氮化镓充电器 65W",
        "name_en": "GaN Charger 65W", "price_usd": 25.99,
        "stock": 860, "warranty_months": 24,
        "specs": {
            "output": "65W max, 2x USB-C + 1x USB-A",
            "protocol": "PD3.0/PPS/QC4+", "plug": "US foldable",
            "size": "50x50x28mm",
        },
    },
    {
        "sku": "CB-BRAID-2M", "name": "编织数据线 2m",
        "name_en": "Braided USB-C Cable 2m 100W", "price_usd": 12.99,
        "stock": 5320, "warranty_months": 12,
        "specs": {
            "length": "2m", "power": "100W PD", "material": "nylon braided",
            "bend_test": "30000+ bends",
        },
    },
    {
        "sku": "EB-ANC-PRO", "name": "无线降噪耳机",
        "name_en": "Wireless ANC Earbuds", "price_usd": 39.99,
        "stock": 2100, "warranty_months": 12,
        "specs": {
            "bluetooth": "5.3", "anc": "-35dB hybrid ANC",
            "playtime": "8h earbuds / 32h with case", "waterproof": "IPX5",
            "weight": "4.2g per earbud", "charging": "USB-C case",
        },
    },
    {
        "sku": "SW-FIT-S2", "name": "智能手表 S2",
        "name_en": "Smart Fitness Watch S2", "price_usd": 49.99,
        "stock": 640, "warranty_months": 12,
        "specs": {
            "display": "1.43-inch AMOLED", "battery": "up to 10 days typical use",
            "waterproof": "IP68", "gps": "built-in GPS",
            "strap": "22mm replaceable", "compatibility": "Android / iOS",
        },
    },
    {
        "sku": "ST-MAG-3IN1", "name": "三合一磁吸充电座",
        "name_en": "3-in-1 Magnetic Charging Station", "price_usd": 45.99,
        "stock": 980, "warranty_months": 18,
        "specs": {
            "phone": "15W MagSafe-compatible", "watch": "5W Apple Watch",
            "earbuds": "5W AirPods", "total": "25W max",
            "adapter": "30W+ PD adapter required, not included",
            "weight": "268g",
        },
    },
    {
        "sku": "HB-USBC-7IN1", "name": "USB-C 七合一扩展坞",
        "name_en": "7-in-1 USB-C Hub", "price_usd": 34.99,
        "stock": 1500, "warranty_months": 18,
        "specs": {
            "hdmi": "4K@60Hz", "usb": "2x USB-A 5Gbps + USB-C data 5Gbps",
            "card": "SD + microSD", "pd": "100W passthrough (85W to laptop)",
            "material": "aluminum", "cable": "15cm built-in",
        },
    },
    {
        "sku": "SP-BT-MINI", "name": "便携蓝牙音箱",
        "name_en": "Portable Bluetooth Speaker", "price_usd": 42.99,
        "stock": 760, "warranty_months": 12,
        "specs": {
            "output": "20W", "playtime": "24h at 50% volume",
            "waterproof": "IPX7", "bluetooth": "5.3, 30m range",
            "weight": "540g", "charging": "USB-C, about 3h",
        },
    },
]

CATALOG_MARKER = "seed_catalog_v2"


def product_row(tenant_id: int, item: dict, sku_prefix: str = "",
                stock: int | None = None) -> Product:
    return Product(
        tenant_id=tenant_id, sku=f"{sku_prefix}{item['sku']}",
        name=item["name"], name_en=item["name_en"],
        price_usd=item["price_usd"],
        stock=item["stock"] if stock is None else stock,
        specs=json.dumps(item["specs"], ensure_ascii=False),
        warranty_months=item["warranty_months"],
    )


def seed_catalog_v2_if_needed(db: Session) -> bool:
    """老库目录补齐（幂等，一次性）：示例店铺从 3 个产品扩到 8 个。

    - 缺失的产品行按 SKU 补入，已有的不改（商家改过的价格/库存不动）。
    - 缺失的知识文档按标题补入；保修/FAQ 两份政策文档若仍是旧版
      （不含新产品），以新版本导入一次，之后标记防重复，商家后续
      修改不会被启动流程覆盖。
    """
    tenant = db.scalar(select(Tenant).order_by(Tenant.id).limit(1))
    if not tenant:
        return False
    if db.scalar(select(AuditEvent.id).where(
            AuditEvent.tenant_id == tenant.id,
            AuditEvent.event_type == CATALOG_MARKER)):
        return False

    existing_skus = set(db.scalars(select(Product.sku).where(
        Product.tenant_id == tenant.id)).all())
    for item in CATALOG_PRODUCTS:
        if item["sku"] not in existing_skus:
            db.add(product_row(tenant.id, item))
    db.commit()

    from .knowledge_seed import DOCS  # 延迟导入，避免模块级循环

    docs_by_title = {
        d.title: d for d in db.scalars(select(KnowledgeDoc).where(
            KnowledgeDoc.tenant_id == tenant.id,
            KnowledgeDoc.is_active.is_(True))).all()
    }

    stale_markers = {"保修政策": "EB-ANC-PRO", "常见问题 FAQ": "ST-MAG-3IN1"}
    for doc in DOCS:
        current = docs_by_title.get(doc["title"])
        marker = stale_markers.get(doc["title"])
        if current is None or (marker and marker not in (current.content or "")):
            knowledge.import_document(
                db, tenant.id, doc["title"], doc["content"],
                source_type=doc["source_type"], language="multi",
                fmt="markdown",
            )

    db.add(AuditEvent(
        tenant_id=tenant.id, event_type=CATALOG_MARKER, actor="system",
        payload_json=json.dumps(
            {"note": "示例目录扩至 8 个产品 / 13 份知识文档"},
            ensure_ascii=False)))
    db.commit()
    return True


def seed_csv_products_if_needed(db):
    """演示目录扩充：app/data/products.csv 200 款产品幂等导入。"""
    import csv as _csv
    from pathlib import Path as _P
    from .models import Product as _Product
    path = _P(__file__).parent / "data" / "products.csv"
    if not path.exists():
        return
    existing = {pr.sku for pr in db.query(_Product).filter(
        _Product.tenant_id == 1).all()}
    added = 0
    with path.open(encoding="utf-8") as f:
        for row in _csv.DictReader(f):
            if row["sku"] in existing:
                continue
            db.add(_Product(
                tenant_id=1, sku=row["sku"], name=row["name"],
                name_en=row["name_en"], price_usd=float(row["price_usd"]),
                stock=int(row["stock"]),
                warranty_months=int(row["warranty_months"]),
                specs=row["specs"], source="csv_import"))
            added += 1
    if added:
        db.commit()
