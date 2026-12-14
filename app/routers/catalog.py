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
