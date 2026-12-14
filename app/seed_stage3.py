"""阶段 3 种子扩充：近 28 天历史会话 + 审计事件，撑起分析面板演示。

幂等（audit_events 里的 seed_stage3 标记）。全部为演示数据：
- 34 条历史会话（AI 独立解决/人工解决/转人工/待人工队列演示排序）
- 草稿采纳埋点（采纳/编辑/弃用）、转人工原因、拒答问题（知识缺口聚类）
- 工具调用审计与 Agent 会话状态存量
时间全部落在今天之前，不影响「今日会话」口径。
"""
import json
import random
from datetime import datetime, timedelta, timezone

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
    Tenant,
    ToolAuditLog,
)

# (意图, 语言, 主题, 买家消息, AI 回复, 人工回复或 None)
_TEMPLATES = [
    ("product_info", "en", "Does it charge iPhone 16?",
     "Hi, does the magnetic power bank charge the iPhone 16 Pro?",
     "Hi! Yes, it is MagSafe-compatible with iPhone 12–16 series and delivers up to 15W wireless charging.", None),
    ("product_info", "en", "Charger for MacBook + phone",
     "Can the 65W charger charge my MacBook Air and phone at the same time?",
     "Yes — the main USB-C port delivers up to 65W for your MacBook Air, and the second port can charge your phone simultaneously.", None),
    ("product_info", "es", "¿Cuánto dura la batería?",
     "¿Cuántas cargas completas da la batería magnética a un iPhone?",
     "¡Hola! Con 10000mAh obtienes aproximadamente 1.8 cargas completas de un iPhone, según el uso.", None),
    ("product_info", "zh", "充电宝能带上飞机吗",
     "这个磁吸充电宝可以带上飞机吗？容量多少？",
     "您好，容量 10000mAh（约 38.5Wh），符合民航随身携带标准，可以带上飞机，但不能托运。", None),
    ("logistics_tracking", "en", "Where is my package?",
     "Where is my package? It was supposed to arrive yesterday.",
     "Your package is in transit and the carrier updated the estimated delivery. I'll keep monitoring it for you.", None),
    ("logistics_tracking", "es", "¿Dónde está mi paquete?",
     "¿Dónde está mi paquete? Lleva una semana en tránsito.",
     "Tu paquete sigue en tránsito y la entrega estimada se actualizó. Te avisaré si hay novedades.", None),
    ("order_status", "en", "Has my order shipped?",
     "Has my order shipped yet? I placed it two days ago.",
     "Your order has shipped and is on its way. Estimated delivery is shown in the tracking link.", None),
    ("order_status", "zh", "订单发货了吗",
     "我前天下的单，发货了吗？",
     "您好，订单已发货，正在运输中，预计送达时间见物流详情。", None),
    ("return_request", "en", "Charger stopped working",
     "The charger stopped working after a month. I want a replacement.",
     "I'm sorry about that. Your return request has been registered and a teammate will confirm the next steps.",
     "Hi, we've approved your replacement under warranty. A prepaid return label is on its way to your email."),
    ("refund", "en", "Refund for damaged item",
     "The cable arrived damaged. I want a full refund right now.",
     "I'm very sorry it arrived damaged. A teammate will confirm the refund for you shortly.",
     "Hello, we've processed a full refund to your original payment method; it should appear within 3–5 business days."),
    ("complaint", "en", "Very disappointed",
     "This is the second time delivery failed. I want to file a complaint and will report you.",
     "I'm truly sorry for the repeated trouble. A teammate is taking over your case right away.",
     "We sincerely apologize. We've reshipped your order with priority delivery and added a goodwill credit."),
    ("address_change", "en", "Wrong delivery address",
     "I entered the wrong address. Can you change the delivery address?",
     "Thanks for letting us know. A teammate will check whether the parcel can still be rerouted.",
     "Good news — we caught it before dispatch and updated the delivery address as requested."),
    ("wholesale", "en", "Bulk pricing for 200 units",
     "We need bulk pricing for 200 units of the braided cable for our store.",
     "Thanks for your interest. A teammate will prepare a wholesale quote for you.",
     "Hello, for 200 units we can offer USD 7.80 per unit including standard shipping. Let us know if that works."),
    ("general_qa", "en", "Do you ship to Canada?",
     "Do you ship to Canada, and how long does it take?",
     "Yes, we ship to Canada. Standard delivery takes 7–12 business days; duties may apply on arrival.", None),
    ("general_qa", "es", "¿Hacen envíos a México?",
     "¿Hacen envíos a México? ¿Cuánto tarda?",
     "Sí, enviamos a México. El envío estándar tarda de 8 a 14 días hábiles.", None),
]

_HANDOFF_REASON = {
    "refund": "涉及退款，需人工确认",
    "complaint": "投诉/法律风险，需人工处理",
    "address_change": "修改收货地址，需人工核对订单",
    "wholesale": "批发询盘，需人工报价",
    "return_request": "退货申请单待人工确认",
}

# 拒答问题（知识库无依据）：同主题问法共享关键词，供知识缺口聚类演示
_REFUSED = [
    ("Do you have the power bank in pink?", "en", 0.21),
    ("Is there a pink color version of the magnetic power bank?", "en", 0.24),
    ("I want the pink color power bank, is it available?", "en", 0.19),
    ("¿La batería magnética viene en color rosa?", "es", 0.22),
    ("Can the charger charge my Apple Watch?", "en", 0.28),
    ("Does it support Apple Watch charging?", "en", 0.31),
    ("Will this charge an Apple Watch Series 9?", "en", 0.26),
    ("Is the power bank waterproof? What is the IP rating?", "en", 0.18),
    ("Is the power bank waterproof in the rain?", "en", 0.23),
    ("What IP waterproof rating does the charger have?", "en", 0.2),
    ("Can you issue a VAT invoice for my order?", "en", 0.3),
    ("I need an invoice with VAT for reimbursement.", "en", 0.27),
    ("¿Pueden emitir una factura con IVA?", "es", 0.25),
    ("Do you offer gift wrapping with a message card?", "en", 0.29),
    ("Can I add gift wrap and a handwritten message?", "en", 0.24),
    ("Does the power bank support solar panel charging?", "en", 0.17),
    ("Can I charge it with a solar panel outdoors?", "en", 0.2),
    ("What is the exact weight of the retail box?", "en", 0.33),
    ("Do you have a store in Berlin I can visit?", "en", 0.15),
    ("这个充电器支持华为超级快充吗？", "zh", 0.3),
]


def _event(db, tenant_id, event_type, when, actor="agent@demo.uniserve",
           conversation_id=None, payload=None):
    db.add(AuditEvent(
        tenant_id=tenant_id, actor=actor, event_type=event_type,
        conversation_id=conversation_id,
        payload_json=json.dumps(payload or {}, ensure_ascii=False),
        created_at=when,
    ))


def seed_stage3_if_needed(db: Session) -> bool:
    tenant = db.scalar(select(Tenant).order_by(Tenant.id).limit(1))
    if not tenant:
        return False
    if db.scalar(
        select(AuditEvent.id).where(
            AuditEvent.tenant_id == tenant.id,
            AuditEvent.event_type == "seed_stage3",
        )
    ):
        return False
    rng = random.Random(20261214)
    now = datetime.now(timezone.utc)
    customers = db.scalars(
        select(Customer).where(Customer.tenant_id == tenant.id)
        .order_by(Customer.id)
    ).all()
    channels = db.scalars(
        select(Channel).where(Channel.tenant_id == tenant.id)
    ).all()
    orders = db.scalars(
        select(Order).where(Order.tenant_id == tenant.id)
    ).all()
    if not customers or not channels:
        return False
    channel_by_kind = {c.kind: c for c in channels}
    channel_kinds = ["amazon", "web", "whatsapp", "tiktok", "email"]

    # 现有种子会话补时间点（等待时长/解决时长口径）
    for conv in db.scalars(
        select(Conversation).where(Conversation.tenant_id == tenant.id)
    ).all():
        if conv.status == "waiting_human" and conv.handoff_at is None:
            conv.handoff_at = conv.updated_at
        if conv.status == "resolved" and conv.resolved_at is None:
            conv.resolved_at = conv.updated_at

    # 历史会话计划：(模板下标, 天前, 结局) 结局 ai=AI独立解决 human=人工解决
    # waiting=仍待人工 ai_handling/pending=进行中
    plan: list[tuple[int, float, str]] = []
    ai_templates = [0, 1, 2, 3, 4, 5, 6, 7, 13, 14]
    human_templates = [8, 9, 10, 11, 12]
    for i in range(17):
        plan.append((ai_templates[i % len(ai_templates)], 1 + (i * 5) % 27, "ai"))
    for i in range(9):
        plan.append((human_templates[i % len(human_templates)], 1 + (i * 7) % 27, "human"))
    plan += [(4, 2, "ai_handling"), (0, 3, "ai_handling"), (13, 1, "pending"),
             (1, 4, "pending"), (6, 5, "ai_handling")]
    # 待人工队列演示：投诉（高优先，等待 30h）> 退货（等待 20h）> 退款（等待 8h）
    waiting_plan = [(10, 30, "high"), (8, 20, "normal"), (9, 8, "normal")]

    def add_conversation(tpl_idx, created, outcome, priority="normal",
                         handoff_hours_ago=None):
        intent, lang, subject, buyer, ai_reply, agent_reply = _TEMPLATES[tpl_idx]
        customer = customers[rng.randrange(len(customers))]
        kind = channel_kinds[rng.randrange(len(channel_kinds))]
        conv = Conversation(
            tenant_id=tenant.id,
            channel_id=channel_by_kind.get(kind, channels[0]).id,
            customer_id=customer.id,
            order_id=(orders[rng.randrange(len(orders))].id
                      if orders and rng.random() < 0.5 else None),
            subject=subject, language=lang, intent=intent,
            status={"ai": "resolved", "human": "resolved"}.get(outcome, outcome),
            priority=priority,
            ai_confidence=round(rng.uniform(0.55, 0.97), 2),
            summary_zh="",
            created_at=created, updated_at=created,
        )
        db.add(conv)
        db.flush()
        t = created
        db.add(Message(tenant_id=tenant.id, conversation_id=conv.id,
                       sender="customer", body=buyer, language=lang, created_at=t))
        t = t + timedelta(minutes=rng.uniform(1, 4))
        db.add(Message(tenant_id=tenant.id, conversation_id=conv.id,
                       sender="ai", body=ai_reply, language=lang, created_at=t))
        if outcome in ("human", "waiting_human"):
            conv.handoff_at = (
                now - timedelta(hours=handoff_hours_ago)
                if handoff_hours_ago else t + timedelta(minutes=2)
            )
            # 模拟转人工时自动生成的四段摘要（格式与 services/summary.py 一致）
            conv.summary_zh = "\n".join([
                f"买家诉求：{subject}。买家原文：「{buyer[:120]}」",
                "已查信息：AI 已初步回复，订单/物流细节待人工核对",
                f"卡点：{_HANDOFF_REASON.get(intent, '需人工处理')}",
                "建议动作：人工核实后回复买家，高风险事项确认前不做承诺",
            ])
            _event(db, tenant.id, "handoff", conv.handoff_at,
                   conversation_id=conv.id,
                   payload={"reason": _HANDOFF_REASON.get(intent, "需人工处理"),
                            "intent": intent})
        if outcome == "human" and agent_reply:
            t = t + timedelta(minutes=rng.uniform(25, 240))
            db.add(Message(tenant_id=tenant.id, conversation_id=conv.id,
                           sender="agent", body=agent_reply, language=lang,
                           created_at=t))
        if outcome in ("ai", "human"):
            if rng.random() < 0.4:
                t = t + timedelta(minutes=rng.uniform(5, 90))
                db.add(Message(tenant_id=tenant.id, conversation_id=conv.id,
                               sender="customer", body="Thank you!",
                               language=lang, created_at=t))
            conv.resolved_at = t + timedelta(minutes=rng.uniform(5, 60))
            conv.updated_at = conv.resolved_at
        else:
            conv.updated_at = conv.handoff_at or t
        return conv

    for tpl_idx, days_ago, outcome in plan:
        created = now - timedelta(days=days_ago, hours=rng.uniform(1, 20))
        add_conversation(tpl_idx, created, outcome)
    for tpl_idx, wait_hours, priority in waiting_plan:
        created = now - timedelta(hours=wait_hours + rng.uniform(0.5, 2))
        add_conversation(tpl_idx, created, "waiting_human", priority=priority,
                         handoff_hours_ago=wait_hours)
    db.flush()

    # 草稿采纳埋点：生成 40（采纳 18 / 编辑 9 / 弃用 9 / 未判定 4）
    draft_outcomes = (["draft_adopted"] * 18 + ["draft_edited_sent"] * 9
                      + ["draft_discarded"] * 9 + [None] * 4)
    for i, outcome in enumerate(draft_outcomes):
        when = now - timedelta(days=1 + (i * 7) % 27, hours=rng.uniform(0, 18))
        ev = AuditEvent(
            tenant_id=tenant.id, actor="agent@demo.uniserve",
            event_type="draft_generated",
            payload_json=json.dumps(
                {"draft_body": "(历史草稿)", "intent": "product_info",
                 "needs_human": False, "confidence": 0.9},
                ensure_ascii=False),
            created_at=when,
        )
        db.add(ev)
        db.flush()
        if outcome:
            _event(db, tenant.id, outcome, when + timedelta(minutes=3),
                   payload={"draft_event_id": ev.id})

    # 拒答问题（知识缺口）+ 已答问题
    for i, (question, lang, conf) in enumerate(_REFUSED):
        when = now - timedelta(days=1 + (i * 5) % 27, hours=rng.uniform(0, 20))
        _event(db, tenant.id, "agent_turn", when, actor="widget",
               payload={"question": question, "intent": "general_qa",
                        "state": "handoff", "needs_human": True,
                        "reason": "知识库无可靠依据，已转人工",
                        "confidence": conf, "language": lang,
                        "refused": True, "channel": "web"})
    for i in range(12):
        when = now - timedelta(days=1 + (i * 3) % 27, hours=rng.uniform(0, 20))
        _event(db, tenant.id, "agent_turn", when, actor="widget",
               payload={"question": _TEMPLATES[i % len(_TEMPLATES)][3],
                        "intent": _TEMPLATES[i % len(_TEMPLATES)][0],
                        "state": "resolved", "needs_human": False,
                        "reason": "", "confidence": 0.9,
                        "language": _TEMPLATES[i % len(_TEMPLATES)][1],
                        "refused": False, "channel": "web"})

    # 工具调用审计存量（参数脱敏格式与工具层一致）
    tool_plan = [("get_logistics_tracking", 14), ("get_order_status", 9),
                 ("get_product_info", 11), ("create_return_request", 4)]
    for tool, count in tool_plan:
        for i in range(count):
            when = now - timedelta(days=1 + (i * 4) % 27, hours=rng.uniform(0, 20))
            failed = tool != "get_product_info" and i % 7 == 3
            db.add(ToolAuditLog(
                tenant_id=tenant.id, actor="widget", tool_name=tool,
                params_masked=json.dumps(
                    {"order_no": "***8456", "email": "b***@example.com"}
                    if tool != "get_product_info" else {"query": "charger specs"},
                    ensure_ascii=False),
                result_status="identity_failed" if failed else "ok",
                result_summary="身份校验失败" if failed else "查询成功",
                duration_ms=round(rng.uniform(3, 60), 1),
                session_key=f"widget:seed-{tool}-{i}",
                created_at=when,
            ))

    # Agent 会话状态存量
    for i, (state, intent) in enumerate([
        ("resolved", "logistics_tracking"), ("resolved", "product_info"),
        ("resolved", "order_status"), ("handoff", "refund"),
        ("handoff", "complaint"), ("slot_filling", "return_request"),
        ("resolved", "general_qa"), ("idle", ""),
    ]):
        db.add(AgentSession(
            tenant_id=tenant.id, session_key=f"widget:seed-{i}", channel="web",
            state=state, intent=intent, slots_json="{}",
            turn_count=rng.randint(1, 5), language="en",
            created_at=now - timedelta(days=1 + i % 20),
            updated_at=now - timedelta(days=1 + i % 20),
        ))

    _event(db, tenant.id, "seed_stage3", now, actor="system",
           payload={"conversations": len(plan) + len(waiting_plan)})
    db.commit()
    return True
