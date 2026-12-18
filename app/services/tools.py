"""Agent 工具层（阶段 2）。

统一工具注册表：名称 / 描述 / 参数 schema（JSON Schema）/ 风险等级 / 处理函数。
同一份 schema 可直接导出为 LLM function calling 格式（openai_tool_schemas），
将来接真实大模型时模型看到的工具定义与本地规则引擎调用的是同一套工具。

安全纪律：
- 订单类工具必须校验身份要素（订单号 + 下单邮箱或手机号），防越权查他人订单；
  订单不存在与身份不符返回同一错误，不泄露订单是否存在。
- 高风险动作不进工具层自动执行：退货只生成「待人工确认」申请单，
  退款/改地址/取消订单根本没有对应工具，Agent 只能转人工。
- 每次调用写审计日志（参数脱敏：邮箱/手机/订单号只留尾部）。
"""
import json
import re
import time
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Customer, Order, Product, ReturnRequest, ToolAuditLog
from . import knowledge
from .safety import mask_pii


@dataclass
class ToolContext:
    db: Session
    tenant_id: int
    actor: str = "agent"  # 用户邮箱 / widget / eval / ai-draft
    conversation_id: int | None = None
    session_key: str = ""


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------- 脱敏
def _mask_email(v: str) -> str:
    if "@" not in v:
        return "***"
    name, domain = v.split("@", 1)
    return f"{name[:1]}***@{domain}"


def _mask_tail(v: str, keep: int = 4) -> str:
    digits = re.sub(r"\D", "", v)
    return f"***{digits[-keep:]}" if len(digits) > keep else "***"


def mask_params(params: dict) -> dict:
    out = {}
    for k, v in params.items():
        if not isinstance(v, str):
            out[k] = v
        elif "email" in k:
            out[k] = _mask_email(v)
        elif "phone" in k or "order" in k:
            out[k] = _mask_tail(v)
        elif k == "reason":
            out[k] = mask_pii(v)[:60]
        else:
            out[k] = mask_pii(v)[:120]
    return out


# ---------------------------------------------------------------- 身份校验
def _digits(v: str) -> str:
    return re.sub(r"\D", "", v or "")


def _verified_order(ctx: ToolContext, order_no: str, email: str, phone: str) -> Order:
    """订单号 + 邮箱/手机号双要素校验。失败统一报 identity_failed。"""
    order = ctx.db.scalar(
        select(Order).where(
            Order.tenant_id == ctx.tenant_id, Order.order_no == (order_no or "").strip()
        )
    )
    customer = ctx.db.get(Customer, order.customer_id) if order and order.customer_id else None
    email_ok = bool(
        customer and email and customer.email
        and customer.email.strip().lower() == email.strip().lower()
    )
    phone_ok = bool(
        customer and phone and customer.phone
        and _digits(customer.phone)[-10:] == _digits(phone)[-10:]
        and len(_digits(phone)) >= 7
    )
    if not order or not (email_ok or phone_ok):
        raise ToolError(
            "identity_failed",
            "订单号与邮箱/手机号不匹配，无法核实身份",
        )
    return order


def _order_payload(order: Order) -> dict:
    shipment = order.shipment
    return {
        "order_no": order.order_no,
        "status": order.status,
        "channel_kind": order.channel_kind,
        "total_usd": order.total_usd,
        "items": json.loads(order.items or "[]"),
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "shipment": None if not shipment else {
            "carrier": shipment.carrier,
            "tracking_no": shipment.tracking_no,
            "status": shipment.status,
            "last_event": shipment.last_event,
            "estimated_delivery": shipment.estimated_delivery,
        },
    }


# ---------------------------------------------------------------- 工具实现
def _get_order_status(ctx: ToolContext, order_no: str, email: str = "", phone: str = "") -> dict:
    order = _verified_order(ctx, order_no, email, phone)
    data = _order_payload(order)
    return {"ok": True, "order": data,
            "summary": "订单状态：" + {"paid": "已付款待发货", "shipped": "已发货", "delivered": "已签收", "refunded": "已退款", "cancelled": "已取消"}.get(data["status"], data["status"])}


def _get_logistics_tracking(ctx: ToolContext, order_no: str, email: str = "", phone: str = "") -> dict:
    order = _verified_order(ctx, order_no, email, phone)
    data = _order_payload(order)
    if not data["shipment"]:
        return {"ok": True, "order": data, "shipment": None,
                "summary": "订单尚未发货（无物流单）"}
    ship_zh = {"label_created": "已创建面单", "in_transit": "运输中",
               "out_for_delivery": "派送中", "delivered": "已妥投",
               "exception": "投递异常"}.get(data["shipment"]["status"],
                                             data["shipment"]["status"])
    return {"ok": True, "order": data, "shipment": data["shipment"],
            "summary": f"物流状态：{ship_zh}"}


def _create_return_request(
    ctx: ToolContext, order_no: str, reason: str, email: str = "", phone: str = ""
) -> dict:
    """只生成待人工确认的申请单；不执行退款、不承诺结果。"""
    order = _verified_order(ctx, order_no, email, phone)
    if not (reason or "").strip():
        raise ToolError("missing_reason", "退货申请需要填写原因")
    existing = ctx.db.scalar(
        select(ReturnRequest).where(
            ReturnRequest.tenant_id == ctx.tenant_id,
            ReturnRequest.order_id == order.id,
            ReturnRequest.status == "pending",
        )
    )
    if existing:
        return {"ok": True, "return_request_id": existing.id, "status": "pending",
                "duplicate": True, "order_no": order.order_no,
                "summary": f"已有待确认申请单 #{existing.id}，未重复创建"}
    customer = ctx.db.get(Customer, order.customer_id) if order.customer_id else None
    req = ReturnRequest(
        tenant_id=ctx.tenant_id,
        order_id=order.id,
        conversation_id=ctx.conversation_id,
        customer_email=(customer.email if customer else email) or "",
        reason=reason.strip()[:500],
        status="pending",
        requested_by="buyer",
    )
    ctx.db.add(req)
    try:
        ctx.db.flush()
    except Exception:
        # 并发竞态命中唯一索引：回滚后返回已存在的 pending 单（幂等）
        ctx.db.rollback()
        existing = ctx.db.scalar(
            select(ReturnRequest).where(
                ReturnRequest.tenant_id == ctx.tenant_id,
                ReturnRequest.order_id == order.id,
                ReturnRequest.status == "pending"))
        if existing:
            return {"ok": True, "return_request_id": existing.id,
                    "status": "pending", "duplicate": True,
                    "order_no": order.order_no,
                    "summary": f"已有待确认申请单 #{existing.id}，未重复创建"}
        raise
    return {"ok": True, "return_request_id": req.id, "status": "pending",
            "duplicate": False, "order_no": order.order_no,
            "summary": f"退货申请单 #{req.id} 已创建，待人工确认"}


def _get_product_info(ctx: ToolContext, query: str) -> dict:
    """产品信息：结构化产品表 + 知识库混合检索（带引用）。"""
    products = ctx.db.scalars(
        select(Product).where(Product.tenant_id == ctx.tenant_id)
    ).all()
    q = (query or "").lower()
    keyword_sku = [("power bank", "PB-MAG-10000"), ("充电宝", "PB-MAG-10000"),
                   ("batería", "PB-MAG-10000"), ("bateria", "PB-MAG-10000"),
                   ("charger", "CH-GAN-65W"), ("充电器", "CH-GAN-65W"),
                   ("cargador", "CH-GAN-65W"),
                   ("cable", "CB-BRAID-2M"), ("数据线", "CB-BRAID-2M"),
                   ("earbuds", "EB-ANC-PRO"), ("降噪耳机", "EB-ANC-PRO"),
                   ("无线耳机", "EB-ANC-PRO"), ("auriculares", "EB-ANC-PRO"),
                   ("smart watch", "SW-FIT-S2"), ("智能手表", "SW-FIT-S2"),
                   ("reloj inteligente", "SW-FIT-S2"),
                   ("charging station", "ST-MAG-3IN1"),
                   ("充电座", "ST-MAG-3IN1"), ("estación de carga", "ST-MAG-3IN1"),
                   ("usb-c hub", "HB-USBC-7IN1"), ("扩展坞", "HB-USBC-7IN1"),
                   ("concentrador", "HB-USBC-7IN1"),
                   ("speaker", "SP-BT-MINI"), ("音箱", "SP-BT-MINI"),
                   ("altavoz", "SP-BT-MINI")]
    wanted = {sku for kw, sku in keyword_sku if kw in q}
    matched = [
        {"sku": p.sku, "name": p.name, "name_en": p.name_en,
         "price_usd": p.price_usd, "stock": p.stock,
         "warranty_months": p.warranty_months,
         "specs": json.loads(p.specs or "{}")}
        for p in products
        if p.sku in wanted or p.sku.lower() in q
    ]
    hits = knowledge.search(ctx.db, ctx.tenant_id, query, top_k=5)
    citations = [
        {"index": i + 1, "doc_id": h["doc_id"], "doc_title": h["doc_title"],
         "heading": h["heading"], "score": h["score"]}
        for i, h in enumerate(hits)
    ]
    return {"ok": True, "products": matched, "hits": hits, "citations": citations,
            "summary": f"命中 {len(matched)} 个产品、{len(hits)} 个知识片段"}


# ---------------------------------------------------------------- 注册表
_IDENTITY_PROPS = {
    "order_no": {"type": "string", "description": "订单号，如 112-4839201-7738456"},
    "email": {"type": "string", "description": "下单邮箱（与 phone 二选一做身份校验）"},
    "phone": {"type": "string", "description": "下单手机号（与 email 二选一做身份校验）"},
}

TOOLS: dict[str, dict] = {
    "get_order_status": {
        "description": "查询订单状态（需订单号+邮箱/手机号校验身份）",
        "risk_level": "low",
        "parameters": {"type": "object", "properties": dict(_IDENTITY_PROPS),
                       "required": ["order_no"]},
        "handler": _get_order_status,
    },
    "get_logistics_tracking": {
        "description": "查询物流轨迹与预计送达（需订单号+邮箱/手机号校验身份）",
        "risk_level": "low",
        "parameters": {"type": "object", "properties": dict(_IDENTITY_PROPS),
                       "required": ["order_no"]},
        "handler": _get_logistics_tracking,
    },
    "create_return_request": {
        "description": "创建退货/换货申请单（待人工确认，不自动退款、不承诺结果）",
        "risk_level": "medium",
        "parameters": {"type": "object",
                       "properties": {**_IDENTITY_PROPS,
                                      "reason": {"type": "string", "description": "退货原因"}},
                       "required": ["order_no", "reason"]},
        "handler": _create_return_request,
    },
    "get_product_info": {
        "description": "查询产品规格/价格/库存并检索知识库（带引用）",
        "risk_level": "low",
        "parameters": {"type": "object",
                       "properties": {"query": {"type": "string", "description": "产品问题"}},
                       "required": ["query"]},
        "handler": _get_product_info,
    },
}


def tool_catalog() -> list[dict]:
    """工作台/文档展示用工具清单（不含 handler）。"""
    return [
        {"name": name, "description": spec["description"],
         "risk_level": spec["risk_level"], "parameters": spec["parameters"]}
        for name, spec in TOOLS.items()
    ]


def openai_tool_schemas() -> list[dict]:
    """导出为 LLM function calling 格式，与本地引擎共用同一份定义。"""
    return [
        {"type": "function",
         "function": {"name": name, "description": spec["description"],
                      "parameters": spec["parameters"]}}
        for name, spec in TOOLS.items()
    ]


def execute_tool(ctx: ToolContext, name: str, params: dict) -> dict:
    """执行工具并写审计日志。ToolError 转成结构化失败结果，不抛给上层。"""
    spec = TOOLS.get(name)
    started = time.perf_counter()
    if spec is None:
        result = {"ok": False, "error_code": "unknown_tool",
                  "error": f"未知工具 {name}", "summary": "未知工具"}
    else:
        # 只透传 schema 声明的参数，防注入多余字段
        allowed = set(spec["parameters"]["properties"])
        clean = {k: v for k, v in params.items() if k in allowed and v not in (None, "")}
        try:
            result = spec["handler"](ctx, **clean)
        except ToolError as exc:
            result = {"ok": False, "error_code": exc.code, "error": exc.message,
                      "summary": exc.message}
        except Exception as exc:  # 工具异常兜底：记录后转人工，不崩会话
            ctx.db.rollback()
            result = {"ok": False, "error_code": "tool_exception",
                      "error": f"工具执行异常：{exc.__class__.__name__}",
                      "summary": "工具执行异常"}
    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    ctx.db.add(ToolAuditLog(
        tenant_id=ctx.tenant_id,
        actor=mask_pii(ctx.actor),
        tool_name=name,
        params_masked=json.dumps(mask_params(params), ensure_ascii=False),
        result_status="ok" if result.get("ok") else result.get("error_code", "error"),
        result_summary=(result.get("summary") or "")[:256],
        duration_ms=duration_ms,
        conversation_id=ctx.conversation_id,
        session_key=ctx.session_key,
    ))
    ctx.db.commit()
    result["tool"] = name
    result["duration_ms"] = duration_ms
    return result
