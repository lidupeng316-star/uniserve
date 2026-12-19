import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import Order, Product, User
from ..schemas import ProductOut

router = APIRouter(prefix="/api", tags=["catalog"])


@router.get("/products", response_model=list[ProductOut])
def list_products(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(
        select(Product).where(Product.tenant_id == user.tenant_id).order_by(Product.id)
    ).all()


@router.get("/orders/{order_no}")
def get_order(
    order_no: str, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    order = db.scalar(
        select(Order).where(
            Order.order_no == order_no, Order.tenant_id == user.tenant_id
        )
    )
    if not order:
        raise HTTPException(status_code=404, detail="订单不存在")
    shipment = order.shipment
    return {
        "order_no": order.order_no,
        "channel_kind": order.channel_kind,
        "status": order.status,
        "total_usd": order.total_usd,
        "items": json.loads(order.items or "[]"),
        "created_at": order.created_at,
        "shipment": None
        if not shipment
        else {
            "carrier": shipment.carrier,
            "tracking_no": shipment.tracking_no,
            "status": shipment.status,
            "last_event": shipment.last_event,
            "estimated_delivery": shipment.estimated_delivery,
        },
    }


@router.post("/products/import")
def import_products_csv(
    body: dict,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """商家 CSV 产品导入：sku,name,name_en,price_usd,stock,warranty_months,specs"""
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="只读角色不能导入产品")
    import csv as _csv
    import io as _io
    content = (body or {}).get("content") or ""
    if len(content) > 1_000_000:
        raise HTTPException(status_code=413, detail="CSV 过大（上限 1MB）")
    existing = {pr.sku: pr for pr in db.scalars(
        select(Product).where(Product.tenant_id == user.tenant_id)).all()}
    added = updated = 0
    for row in _csv.DictReader(_io.StringIO(content)):
        sku = (row.get("sku") or "").strip()
        name = (row.get("name") or "").strip()
        if not sku or not name:
            continue
        pr = existing.get(sku)
        if pr is None:
            pr = Product(tenant_id=user.tenant_id, sku=sku, source="csv_import")
            db.add(pr); added += 1
        else:
            updated += 1
        pr.name = name
        pr.name_en = (row.get("name_en") or "").strip()
        try:
            pr.price_usd = float(row.get("price_usd") or 0)
            pr.stock = int(float(row.get("stock") or 0))
            pr.warranty_months = int(float(row.get("warranty_months") or 12))
        except ValueError:
            raise HTTPException(status_code=422, detail=f"数值列格式错误：{sku}")
        pr.specs = (row.get("specs") or "").strip()
    db.commit()
    return {"added": added, "updated": updated}
