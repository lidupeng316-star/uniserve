"""种子数据：默认店铺「我的店铺」（商家可在设置中心改名）+ 一个对照租户（验证隔离）。

演示账号（仅本地演示，上线必须改）：
  admin@demo.uniserve / demo123456
"""
import json
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    AgentSession,
    AuditEvent,
    Channel,
    Conversation,
    Customer,
    Message,
    Order,
    ReturnRequest,
    Shipment,
    Tenant,
    ToolAuditLog,
    User,
)
from .catalog_seed import CATALOG_PRODUCTS, product_row
from .security import hash_password

DEMO_EMAIL = "admin@demo.uniserve"
DEMO_PASSWORD = "demo123456"


def _ago(hours: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)


def _ago_today(hours: float) -> datetime:
    """相对时间但不早于商家时区今日零点：凌晨种库时「今日会话」不落到昨天。"""
    tz = ZoneInfo("Asia/Shanghai")
    start = datetime.combine(
        datetime.now(tz).date(), time.min, tzinfo=tz
    ).astimezone(timezone.utc)
    return max(_ago(hours), start + timedelta(minutes=1))


LEGACY_SEED_TENANT_NAME = "深圳 3C 配件跨境卖家"


def seed_if_empty(db: Session) -> bool:
    if db.scalar(select(Tenant.id).limit(1)):
        # 存量库迁移：旧种子示例店铺名改为中性「我的店铺」（商家可再改名）
        legacy = db.scalars(
            select(Tenant).where(Tenant.name == LEGACY_SEED_TENANT_NAME)
        ).all()
        for t in legacy:
            t.name = "我的店铺"
        if legacy:
            db.commit()
        return False

    tenant = Tenant(name="我的店铺", plan="demo")
    other = Tenant(name="对照租户（隔离测试）", plan="demo")
    db.add_all([tenant, other])
    db.flush()

    db.add_all(
        [
            User(
                tenant_id=tenant.id,
                email=DEMO_EMAIL,
                password_hash=hash_password(DEMO_PASSWORD),
                display_name="演示管理员",
                role="admin",
            ),
            User(
                tenant_id=tenant.id,
                email="agent@demo.uniserve",
                password_hash=hash_password(DEMO_PASSWORD),
                display_name="客服小李",
                role="agent",
            ),
            User(
                tenant_id=other.id,
                email="admin@other.uniserve",
                password_hash=hash_password(DEMO_PASSWORD),
                display_name="对照租户管理员",
                role="admin",
            ),
        ]
    )

    channels = {
        kind: Channel(tenant_id=tenant.id, kind=kind, name=name)
        for kind, name in [
            ("amazon", "亚马逊美国站"),
            ("tiktok", "TikTok Shop"),
            ("web", "独立站网页客服"),
            ("whatsapp", "WhatsApp"),
            ("email", "邮件"),
        ]
    }
    db.add_all(channels.values())
    other_channel = Channel(tenant_id=other.id, kind="web", name="对照渠道")
    db.add(other_channel)
    db.flush()

    # 示例目录 8 个产品（单一事实源见 catalog_seed.CATALOG_PRODUCTS）
    products = [product_row(tenant.id, item) for item in CATALOG_PRODUCTS]
    db.add_all(products)
    db.flush()

    # 买家、订单、物流
    people = [
        ("Sarah Miller", "US", "en"), ("James Carter", "US", "en"),
        ("Lucía Fernández", "ES", "es"), ("Diego Ramírez", "MX", "es"),
        ("Emily Nguyen", "US", "en"), ("Mark Thompson", "GB", "en"),
        ("Ana Sofía Torres", "CO", "es"), ("Kevin O'Brien", "US", "en"),
        ("Priya Sharma", "US", "en"), ("Tom Becker", "DE", "en"),
    ]
    customers = [
        Customer(tenant_id=tenant.id, name=n, email=f"buyer{i+1}@example.com",
                 country=c, language=lang)
        for i, (n, c, lang) in enumerate(people)
    ]
    db.add_all(customers)
    db.flush()

    order_specs = [
        # (买家下标, 订单号, 状态, 金额, 商品, 物流状态, 物流事件, 预计送达)
        (1, "112-4839201-7738456", "shipped", 29.99, [("PB-MAG-10000", 1)],
         "in_transit", "Departed carrier facility, Los Angeles CA", "2026-12-18"),
        (3, "112-9203847-1102938", "shipped", 51.98, [("CH-GAN-65W", 2)],
         "exception", "Delivery attempted, recipient not available", "2026-12-16"),
        (4, "701-3847561-9928471", "delivered", 12.99, [("CB-BRAID-2M", 1)],
         "delivered", "Delivered, front door", "2026-12-10"),
        (7, "112-6657483-2210984", "shipped", 55.98,
         [("PB-MAG-10000", 1), ("CH-GAN-65W", 1)],
         "out_for_delivery", "Out for delivery, Austin TX", "2026-12-14"),
        (8, "112-1029384-5566778", "paid", 25.99, [("CH-GAN-65W", 1)],
         "label_created", "Shipping label created", "2026-12-20"),
    ]
    orders: dict[int, Order] = {}
    for idx, no, status, total, items, ship_status, event, eta in order_specs:
        order = Order(
            tenant_id=tenant.id, customer_id=customers[idx].id, order_no=no,
            channel_kind="amazon", status=status, total_usd=total,
            items=json.dumps(
                [{"sku": s, "qty": q} for s, q in items], ensure_ascii=False
            ),
            created_at=_ago(72),
        )
        db.add(order)
        db.flush()
        db.add(Shipment(
            tenant_id=tenant.id, order_id=order.id, carrier="Amazon Logistics",
            tracking_no=f"TBA{sum(no.encode()) * 7919 % 10**12:012d}", status=ship_status,
            last_event=event, estimated_delivery=eta,
        ))
        orders[idx] = order
    db.flush()

    # 会话：(买家下标, 渠道, 语言, 意图, 状态, 优先级, 置信度, 主题, 中文摘要, [(发送者, 内容)...])
    conv_specs = [
        (0, "web", "en", "pre_sale", "resolved", "normal", 0.94,
         "Compatibility with iPhone 15 Pro case",
         "买家问磁吸充电宝与 iPhone 15 Pro 手机壳兼容性，AI 已答复并解决。",
         [("customer", "Hi, does the magnetic power bank work with an iPhone 15 Pro in a MagSafe case?"),
          ("ai", "Hi Sarah! Yes — it is MagSafe-compatible and works through MagSafe cases, delivering up to 15W wireless charging. For the fastest charge, align it with the magnetic ring on the back of your case."),
          ("customer", "Perfect, just ordered one. Thanks!")]),
        (1, "amazon", "en", "logistics", "ai_handling", "normal", 0.91,
         "Where is my order?",
         "买家查订单物流，AI 已告知在途、预计 12 月 18 日送达。",
         [("customer", "Hello, I ordered the magnetic power bank 3 days ago. When will it arrive?"),
          ("ai", "Hi James, your order 112-4839201-7738456 has left our Los Angeles facility and is on its way. Estimated delivery is Dec 18. I will notify you if anything changes.")]),
        (2, "whatsapp", "es", "pre_sale", "resolved", "normal", 0.89,
         "¿El cargador sirve para un MacBook Air?",
         "西语买家问 65W 充电器能否充 MacBook Air，AI 已用西语答复。",
         [("customer", "Hola, ¿el cargador GaN de 65W sirve para cargar un MacBook Air M2?"),
          ("ai", "¡Hola Lucía! Sí, el puerto USB-C principal entrega hasta 65W con PD, suficiente para cargar un MacBook Air M2 a plena velocidad. El segundo puerto puede cargar tu teléfono al mismo tiempo.")]),
        (3, "amazon", "es", "complaint", "waiting_human", "high", 0.42,
         "Paquete no entregado, quiero reembolso",
         "买家称包裹投递失败并要求退款，涉及退款已转人工。物流状态：投递尝试失败。",
         [("customer", "Mi paquete nunca llegó y el rastreo dice que intentaron entregarlo. Quiero un reembolso completo ahora."),
          ("ai", "Lamento mucho el inconveniente, Diego. Estoy revisando el estado de tu envío con el transportista y un compañero de nuestro equipo te confirmará la solución en breve.")]),
        (4, "email", "en", "return", "waiting_human", "normal", 0.55,
         "Cable stopped working after 2 weeks",
         "数据线两周后失效，买家申请换货；保修期内，需人工确认换货流程。",
         [("customer", "The braided cable stopped charging after only two weeks. Can I get a replacement?"),
          ("ai", "I'm sorry about that, Emily. Your cable is covered by our 12-month warranty, so a replacement is possible. A teammate will confirm the next steps with you shortly.")]),
        (5, "web", "en", "wholesale", "pending", "normal", None,
         "Wholesale pricing for 500 units",
         "英国买家询 500 件批发价，待人工报价。",
         [("customer", "Hello, we run a small electronics shop in Manchester. Could you quote wholesale pricing for 500 units of the 65W GaN charger, shipped to the UK?")]),
        (6, "tiktok", "es", "pre_sale", "resolved", "low", 0.92,
         "¿Cuánto tarda el envío a Colombia?",
         "哥伦比亚买家问运费时效，AI 已答复标准时效。",
         [("customer", "¿Cuánto tiempo tarda el envío a Bogotá y cuánto cuesta?"),
          ("ai", "¡Hola Ana Sofía! El envío estándar a Bogotá tarda de 10 a 15 días hábiles y es gratuito en pedidos desde USD 35. Al finalizar la compra verás el costo exacto según tu dirección.")]),
        (7, "amazon", "en", "logistics", "ai_handling", "normal", 0.90,
         "Can I change the delivery address?",
         "买家想改地址，包裹已在派送中，AI 已说明无法更改并给出替代方案。",
         [("customer", "My package is out for delivery but I moved last week. Can you change the address?"),
          ("ai", "Hi Kevin, since your order 112-6657483-2210984 is already out for delivery today, the carrier can't reroute it. You can refuse the delivery and it will be returned to us for a full refund, or ask a neighbor to hold it for you.")]),
        (8, "web", "en", "order_query", "pending", "normal", None,
         "Order confirmation not received",
         "买家未收到订单确认邮件，待处理。",
         [("customer", "I placed an order for the GaN charger yesterday but never got a confirmation email. Did my order go through?")]),
        (9, "email", "en", "pre_sale", "resolved", "normal", 0.88,
         "EU plug version available?",
         "德国买家问是否有欧规插头版本，AI 已答复并推荐转接方案。",
         [("customer", "Do you sell the 65W charger with an EU plug for use in Germany?"),
          ("ai", "Hi Tom, this listing ships with a foldable US plug. An EU-plug version is planned for Q1; meanwhile it supports 100-240V, so a simple plug adapter works safely.")]),
        (5, "web", "en", "pre_sale", "resolved", "normal", 0.93,
         "Earbuds multipoint connection?",
         "买家问降噪耳机能否同时连笔记本和手机，AI 已答复只支持单设备连接。",
         [("customer", "Can the ANC earbuds connect to my laptop and phone at the same time?"),
          ("ai", "Hi Mark, the earbuds connect to one device at a time — multipoint is not supported. Switching is quick though: disconnect on one device and they will pair with the other from the Bluetooth menu.")]),
        (2, "whatsapp", "es", "pre_sale", "resolved", "normal", 0.90,
         "¿El reloj sirve para nadar?",
         "西语买家问智能手表能否游泳佩戴，AI 已答复 IP68 可泳池游泳、不可热水淋浴。",
         [("customer", "Hola, ¿puedo nadar con el reloj inteligente S2 puesto?"),
          ("ai", "¡Hola Lucía! Sí, el reloj es IP68 y puedes nadar con él en la piscina. Solo evita duchas calientes, saunas y buceo, porque el vapor y la presión pueden dañar los sellos.")]),
        (9, "email", "en", "pre_sale", "resolved", "normal", 0.91,
         "USB-C hub Ethernet port?",
         "买家问扩展坞是否有网线接口，AI 已答复没有并说明 4K@60Hz 与 85W 供电。",
         [("customer", "Does the 7-in-1 USB-C hub have an Ethernet port for a wired network connection?"),
          ("ai", "Hi Tom, this hub has no Ethernet port — it covers HDMI 4K@60Hz, USB-A/USB-C data, SD/microSD and 100W PD passthrough (85W to the laptop). If wired network is essential, a separate USB Ethernet adapter can plug into one of its USB-A ports.")]),
    ]
    for i, (idx, ch, lang, intent, status, prio, conf, subject, summary, msgs) in enumerate(conv_specs):
        conv = Conversation(
            tenant_id=tenant.id, channel_id=channels[ch].id,
            customer_id=customers[idx].id,
            order_id=orders[idx].id if idx in orders else None,
            subject=subject, language=lang, intent=intent, status=status,
            priority=prio, ai_confidence=conf, summary_zh=summary,
            created_at=_ago_today(0.3 + i * 0.4), updated_at=_ago_today(0.2 + i * 0.3),
        )
        db.add(conv)
        db.flush()
        for j, (sender, body) in enumerate(msgs):
            db.add(Message(
                tenant_id=tenant.id, conversation_id=conv.id, sender=sender,
                body=body, language=lang, created_at=_ago_today(0.3 + i * 0.4 - j * 0.05),
            ))

    # 对照租户一条会话，验证隔离（演示账号不应看到）
    oc = Customer(tenant_id=other.id, name="Other Buyer", language="en")
    db.add(oc)
    db.flush()
    oconv = Conversation(
        tenant_id=other.id, channel_id=other_channel.id, customer_id=oc.id,
        subject="Other tenant conversation", status="pending",
    )
    db.add(oconv)
    db.flush()
    db.add(Message(
        tenant_id=other.id, conversation_id=oconv.id, sender="customer",
        body="This belongs to another tenant.", language="en",
    ))

    db.commit()
    return True


def seed_stage2_if_needed(db: Session) -> bool:
    """阶段 2 种子扩充（幂等）：买家手机号（身份校验）、更多订单状态、
    一张待确认退货申请单样例。老库升级与新库初始化都可安全调用。"""
    tenant = db.scalar(select(Tenant).order_by(Tenant.id).limit(1))
    if not tenant:
        return False
    customers = db.scalars(
        select(Customer).where(Customer.tenant_id == tenant.id).order_by(Customer.id)
    ).all()
    for i, c in enumerate(customers):
        if not c.phone:
            c.phone = f"+1-415-555-{100 + i:04d}"
    by_email = {c.email: c for c in customers}
    extra_orders = [
        # (买家邮箱, 订单号, 状态, 金额, 商品, 物流状态, 事件, ETA)
        ("buyer1@example.com", "112-7741209-3384751", "delivered", 29.99,
         [("PB-MAG-10000", 1)], "delivered", "Delivered, mailbox", "2026-12-08"),
        ("buyer3@example.com", "701-5566778-1029384", "shipped", 25.99,
         [("CH-GAN-65W", 1)], "in_transit", "Arrived at regional hub, Madrid", "2026-12-19"),
        ("buyer6@example.com", "112-3344556-7788990", "paid", 51.98,
         [("CH-GAN-65W", 2)], None, "", ""),
        ("buyer10@example.com", "112-9988776-5544332", "refunded", 12.99,
         [("CB-BRAID-2M", 1)], "delivered", "Returned to seller, refund issued", "2026-12-05"),
        ("buyer2@example.com", "112-6655443-2211009", "delivered", 39.99,
         [("EB-ANC-PRO", 1)], "delivered", "Delivered, front door", "2026-12-11"),
        ("buyer5@example.com", "701-9988776-5544332", "shipped", 49.99,
         [("SW-FIT-S2", 1)], "in_transit", "Departed carrier facility, Shenzhen", "2026-12-19"),
        ("buyer7@example.com", "112-4433221-0099887", "shipped", 80.98,
         [("ST-MAG-3IN1", 1), ("HB-USBC-7IN1", 1)],
         "out_for_delivery", "Out for delivery, Bogotá", "2026-12-17"),
        ("buyer9@example.com", "112-2211009-8877665", "paid", 42.99,
         [("SP-BT-MINI", 1)], "label_created", "Shipping label created", "2026-12-21"),
    ]
    for email, no, status, total, items, ship_status, event, eta in extra_orders:
        if db.scalar(select(Order.id).where(Order.order_no == no)):
            continue
        cust = by_email.get(email)
        order = Order(
            tenant_id=tenant.id, customer_id=cust.id if cust else None,
            order_no=no, channel_kind="amazon", status=status, total_usd=total,
            items=json.dumps([{"sku": s_, "qty": q} for s_, q in items],
                             ensure_ascii=False),
            created_at=_ago(120),
        )
        db.add(order)
        db.flush()
        if ship_status:
            db.add(Shipment(
                tenant_id=tenant.id, order_id=order.id,
                carrier="Amazon Logistics",
                tracking_no=f"TBA{sum(no.encode()) * 7919 % 10**12:012d}",
                status=ship_status, last_event=event, estimated_delivery=eta,
            ))
    db.flush()
    # 待确认退货申请单样例（Emily 数据线失效，与会话 5 对应）
    if not db.scalar(select(ReturnRequest.id).limit(1)):
        cable_order = db.scalar(
            select(Order).where(Order.order_no == "701-3847561-9928471")
        )
        if cable_order:
            db.add(ReturnRequest(
                tenant_id=tenant.id, order_id=cable_order.id,
                customer_email="buyer5@example.com",
                reason="The braided cable stopped charging after only two weeks.",
                status="pending", requested_by="buyer",
            ))
    db.commit()
    return True
