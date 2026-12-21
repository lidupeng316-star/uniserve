"""状态机 Agent 引擎（阶段 2）。

显式状态机（面试可讲清流转与兜底）：

    idle ──收到消息──▶ intent ──意图明确且槽位齐──▶ tool_calling ──▶ answering ──▶ resolved
                        │  ▲                            │ 工具失败/身份不符      │
                        │  │ 意图切换                    ▼                       │ 新消息
                        │  └────────────── slot_filling（追问缺失槽位）          └──▶ intent
                        │                        │ 追问超限/身份校验多次失败
                        ├──高风险意图────────────┴──────────────▶ handoff（转人工，终态等待人工）
                        └──知识问答──▶ answering ──无依据/低置信──▶ handoff

兜底设计：
- 槽位追问有计数上限（config.AGENT_MAX_SLOT_ATTEMPTS），答非所问超限转人工，
  不无限追问；
- 身份校验失败有独立计数（AGENT_MAX_IDENTITY_FAILURES），防撞库式试探；
- 工具异常被工具层捕获转结构化失败，Agent 转人工而不是崩会话；
- 会话状态持久化（agent_sessions），超时（AGENT_SESSION_TTL_MINUTES）自动重置；
- 高风险意图（退款/改地址/取消/投诉/批发）没有对应自动工具，直接 handoff，
  只附政策说明草稿；退货只生成待人工确认的申请单。

意图识别：本地规则 + 关键词打分（可解释、零费用），规则收口在
services/intents.py 与问答共用。阶段 4：安全预检（提示注入/合规操纵/
越权查单/诱导承诺）在状态机之前执行，命中直接 handoff；每轮用量
（token 估算/provider/模型/耗时/成本/路由决策）写审计 agent_turn。
"""
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from enum import Enum

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..models import AgentSession
from . import ai_config, audit, compliance, llm, qa, routing, safety, tools
from .intents import classify_intent
from .textutil import detect_language


class AgentState(str, Enum):
    IDLE = "idle"
    INTENT = "intent"
    SLOT_FILLING = "slot_filling"
    TOOL_CALLING = "tool_calling"
    ANSWERING = "answering"
    HANDOFF = "handoff"
    RESOLVED = "resolved"


# 意图 -> (所需槽位, 工具名)。identity = email 或 phone 二选一。
INTENT_SLOTS = {
    "order_status": (["order_no", "identity"], "get_order_status"),
    "logistics_tracking": (["order_no", "identity"], "get_logistics_tracking"),
    "return_request": (["order_no", "identity", "reason"], "create_return_request"),
}
HIGH_RISK_INTENTS = {
    "refund", "address_change", "cancel_order", "complaint", "wholesale",
    "compliance_risk", "prompt_injection",
}

_ORDER_NO = re.compile(r"(?<!\d)\d{3}-\d{7}-\d{7}(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"\+?\d[\d\s\-()]{6,}\d")
_REASON_HINT = re.compile(
    r"broken|stopped working|not working|damaged|defective|wrong (item|product|size)|"
    r"doesn'?t (work|charge)|faulty|roto|da[ñn]ado|no funciona|"
    r"坏了|不能用|无法充电|破损|发错|质量问题|不工作", re.I)


def extract_slots(message: str) -> dict:
    """从一句话里抽槽位：订单号 / 邮箱 / 手机号 / 退货原因。"""
    slots: dict = {}
    m = _ORDER_NO.search(message)
    if m:
        slots["order_no"] = m.group(0)
    m = _EMAIL.search(message)
    if m:
        slots["email"] = m.group(0).lower()
    rest = _ORDER_NO.sub(" ", _EMAIL.sub(" ", message))
    for cand in _PHONE.findall(rest):
        digits = re.sub(r"\D", "", cand)
        # 手机号至少 7 位且带 +/分隔符或为 11 位，避免把年份/金额误认成电话
        if len(digits) >= 7 and ("+" in cand or "-" in cand or " " in cand or len(digits) == 11):
            slots["phone"] = cand.strip()
            break
    if _REASON_HINT.search(message):
        slots["reason"] = message.strip()[:300]
    return slots


# ---------------------------------------------------------------- 多语言文案
_T = {
    "ask_order_no": {
        "en": "I can check that for you. Could you share your order number (for example 112-4839201-7738456)?",
        "zh": "我来帮您查一下。请提供您的订单号（例如 112-4839201-7738456）。",
        "es": "Puedo revisarlo. ¿Podrías compartir tu número de pedido (por ejemplo 112-4839201-7738456)?",
    },
    "ask_identity": {
        "en": "Thanks. To protect your order information, please also confirm the email address or phone number used for the order.",
        "zh": "谢谢。为保护订单信息，请再确认下单时使用的邮箱或手机号。",
        "es": "Gracias. Para proteger la información de tu pedido, confirma también el correo o teléfono usado en la compra.",
    },
    "ask_reason": {
        "en": "I'm sorry about the trouble. Could you briefly tell me the reason for the return (for example: stopped working, damaged, wrong item)?",
        "zh": "很抱歉给您添麻烦。请简单说明退货原因（例如：无法使用、破损、发错货）。",
        "es": "Lamento el inconveniente. ¿Podrías indicar brevemente el motivo de la devolución (por ejemplo: no funciona, dañado, producto equivocado)?",
    },
    "identity_retry": {
        "en": "I couldn't verify that order number with the email/phone provided. Please double-check both and try again — I can't share order details until they match.",
        "zh": "订单号与提供的邮箱/手机号不匹配，无法核实身份。请核对后再试；匹配之前我不能提供订单详情。",
        "es": "No pude verificar ese número de pedido con el correo/teléfono indicado. Revisa ambos e inténtalo de nuevo; no puedo compartir detalles hasta que coincidan.",
    },
    "handoff": {
        "en": "Thanks for your patience. I've passed this to a teammate who will follow up with you shortly.",
        "zh": "感谢您的耐心。已转交人工客服，会尽快跟进回复您。",
        "es": "Gracias por tu paciencia. Pasé tu caso a un compañero que te responderá en breve.",
    },
    "greeting": {
        "en": "Hi! I can help with product questions, order status, delivery tracking and return requests. What can I do for you?",
        "zh": "您好！我可以帮您解答产品问题、查询订单与物流、提交退货申请。有什么可以帮您？",
        "es": "¡Hola! Puedo ayudarte con productos, estado de pedidos, rastreo de envíos y devoluciones. ¿En qué te ayudo?",
    },
}

_ORDER_STATUS_ZH = {"paid": "已付款待发货", "shipped": "已发货", "delivered": "已签收",
                    "refunded": "已退款", "cancelled": "已取消"}
_SHIP_STATUS = {
    "label_created": {"en": "a shipping label has been created", "zh": "已创建物流面单，等待揽收", "es": "se creó la etiqueta de envío"},
    "in_transit": {"en": "in transit", "zh": "运输中", "es": "en tránsito"},
    "out_for_delivery": {"en": "out for delivery", "zh": "派送中", "es": "en reparto"},
    "delivered": {"en": "delivered", "zh": "已妥投", "es": "entregado"},
    "exception": {"en": "there is a delivery exception", "zh": "投递异常", "es": "hay una incidencia de entrega"},
}


def _t(key: str, lang: str) -> str:
    return _T[key].get(lang, _T[key]["en"])


def _compose_tool_answer(intent: str, result: dict, lang: str) -> str:
    order = result.get("order") or {}
    ship = order.get("shipment") or result.get("shipment")
    no = order.get("order_no") or result.get("order_no", "")
    if intent == "return_request":
        rid = result.get("return_request_id")
        dup = result.get("duplicate")
        if lang == "zh":
            return (f"您的退货申请已登记（申请单 #{rid}，订单 {no}），"
                    f"{'此前已有待确认申请单，未重复创建。' if dup else ''}"
                    "人工客服确认后会告知您退货方式与后续安排；在确认之前请先保留商品与包装。")
        if lang == "es":
            return (f"Tu solicitud de devolución quedó registrada (solicitud #{rid}, pedido {no}). "
                    "Un compañero la confirmará y te indicará los pasos a seguir; "
                    "por favor conserva el producto y el embalaje hasta entonces.")
        return (f"Your return request has been registered (request #{rid}, order {no}). "
                "A teammate will confirm it and let you know the return steps; "
                "please keep the item and packaging until then.")
    status = order.get("status", "")
    eta = (ship or {}).get("estimated_delivery", "")
    carrier = (ship or {}).get("carrier", "")
    tracking = (ship or {}).get("tracking_no", "")
    last_event = (ship or {}).get("last_event", "")
    ship_text = _SHIP_STATUS.get((ship or {}).get("status", ""), {}).get(lang, "")
    if intent == "logistics_tracking" and not ship:
        if lang == "zh":
            return f"订单 {no} 尚未发货，暂无物流信息。发货后我们会第一时间同步物流单号。"
        if lang == "es":
            return f"El pedido {no} aún no se envió, así que todavía no hay rastreo. Te avisaremos al despacharlo."
        return f"Order {no} hasn't shipped yet, so there's no tracking information yet. We'll share the tracking number as soon as it ships."
    if lang == "zh":
        lines = [f"订单 {no} 当前状态：{_ORDER_STATUS_ZH.get(status, status)}。"]
        if ship:
            lines.append(f"物流：{carrier} {tracking}，{ship_text}（{last_event}）。")
            if eta:
                lines.append(f"预计送达：{eta}。")
        return "".join(lines)
    if lang == "es":
        lines = [f"El pedido {no} está en estado: {status}."]
        if ship:
            lines.append(f" Envío: {carrier} {tracking}, {ship_text} ({last_event}).")
            if eta:
                lines.append(f" Entrega estimada: {eta}.")
        return "".join(lines)
    lines = [f"Order {no} is currently: {status}."]
    if ship:
        lines.append(f" Shipping: {carrier} {tracking}, {ship_text} ({last_event}).")
        if eta:
            lines.append(f" Estimated delivery: {eta}.")
    return "".join(lines)


# ---------------------------------------------------------------- 会话状态
def _get_session(db: Session, tenant_id: int, session_key: str,
                 conversation_id: int | None, channel: str) -> AgentSession:
    sess = db.scalar(
        select(AgentSession).where(
            AgentSession.tenant_id == tenant_id,
            AgentSession.session_key == session_key,
        )
    )
    if sess is None:
        sess = AgentSession(tenant_id=tenant_id, session_key=session_key,
                            conversation_id=conversation_id, channel=channel)
        db.add(sess)
        db.flush()
        return sess
    # 超时重置：旧槽位不带进新对话
    updated = sess.updated_at
    if updated is not None:
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - updated > timedelta(
            minutes=config.AGENT_SESSION_TTL_MINUTES
        ):
            sess.state, sess.intent, sess.slots_json = "idle", "", "{}"
            sess.fail_count = 0
    if conversation_id and not sess.conversation_id:
        sess.conversation_id = conversation_id
    return sess


def _missing_slots(intent: str, slots: dict) -> list[str]:
    required, _ = INTENT_SLOTS[intent]
    missing = []
    for name in required:
        if name == "identity":
            if not (slots.get("email") or slots.get("phone")):
                missing.append("identity")
        elif not slots.get(name):
            missing.append(name)
    return missing


def _handle_message_locked(
    db: Session,
    tenant_id: int,
    session_key: str,
    message: str,
    actor: str = "widget",
    conversation_id: int | None = None,
    channel: str = "web",
    prefill_slots: dict | None = None,
    reset: bool = False,
) -> dict:
    """Agent 单轮处理入口。返回意图/状态/轨迹/工具调用/草稿/引用/转人工原因。"""
    started = time.perf_counter()
    message = (message or "").strip()
    sess = _get_session(db, tenant_id, session_key, conversation_id, channel)
    if reset:
        sess.state, sess.intent, sess.slots_json, sess.fail_count = "idle", "", "{}", 0
    slots: dict = json.loads(sess.slots_json or "{}")
    if prefill_slots:
        for k, v in prefill_slots.items():
            if v and not slots.get(k):
                slots[k] = v
    _residue = _EMAIL.sub("", _ORDER_NO.sub("", message))
    lang = (detect_language(message)
            if len(re.findall(r"[A-Za-z\u4e00-\u9fff]", _residue)) >= 2
            else sess.language)
    sess.language = lang
    sess.turn_count += 1
    trace: list[dict] = []

    def transition(to: AgentState, event: str) -> None:
        trace.append({"from": sess.state, "to": to.value, "event": event})
        sess.state = to.value

    def finish(answer: str, *, intent: str, confidence: float,
               needs_human: bool, reason: str | None = None,
               citations: list | None = None, tool_calls: list | None = None,
               provider: str = "local_rules",
               usage: dict | None = None,
               security: dict | None = None,
               compliance_result: dict | None = None) -> dict:
        # 阶段 4 成本计量：QA 路径带路由用量，本地规则轮次现场组装；
        # 耗时统一为本轮总耗时，写入审计供租户用量汇总。
        if usage is None:
            usage = routing.local_rules_usage(
                intent=intent, language=lang, confidence=confidence,
                input_text=message, output_text=answer,
                duration_ms=(time.perf_counter() - started) * 1000)
        else:
            usage = {**usage,
                     "duration_ms": round(
                         (time.perf_counter() - started) * 1000, 2)}
        sess.intent = intent
        sess.slots_json = json.dumps(slots, ensure_ascii=False)
        sess.last_trace_json = json.dumps(trace, ensure_ascii=False)
        # 阶段 3：每轮写审计事件，分析面板（意图/转人工）与知识缺口
        # （refused=无依据拒答）的数据来源；问题文本截断存储
        audit.record(
            db, tenant_id, "agent_turn", actor=actor,
            conversation_id=conversation_id,
            payload={
                "question": message[:300],
                "intent": intent, "state": sess.state,
                "needs_human": needs_human, "reason": reason or "",
                "confidence": confidence, "language": lang,
                "refused": bool(reason and "无可靠依据" in reason),
                "channel": channel,
                "usage": usage,
                "security_blocked": bool(security and security.get("blocked")),
            },
        )
        # 转人工带摘要（2026-12-19）：人工接手不用从零看对话
        handoff_summary = None
        if needs_human:
            from .intents import intent_label
            _slot_txt = "；".join(
                f"{k}={v}" for k, v in slots.items()
                if v and not k.startswith("_")) or "无"
            handoff_summary = (
                f"【转人工摘要】意图：{intent_label(intent)}；"
                f"原因：{reason or '需人工处理'}；"
                f"买家原话：{message[:200]}；已收集信息：{_slot_txt}；"
                f"建议回复草稿：{answer[:200]}")
        db.commit()
        return {
            "handoff_summary": handoff_summary,
            "answer": answer, "language": lang, "intent": intent,
            "state": sess.state, "state_trace": trace,
            "slots": tools.mask_params(
                {k: v for k, v in slots.items() if not k.startswith("_")}),
            "tool_calls": tool_calls or [],
            "citations": citations or [],
            "confidence": confidence, "needs_human": needs_human,
            "reason": reason, "provider": provider,
            "model": usage.get("model", ""),
            "usage": usage,
            "security": security or {"blocked": False, "findings": []},
            "compliance": compliance_result or {
                "allowed": True, "checked": False, "violations": []},
            "session_key": session_key, "turn_count": sess.turn_count,
        }

    # 多轮改口（500 题校准）：已转人工后买家明确纠正并提出新的产品
    # 问题（「不对，我问氮化镓保修几个月？别答充电宝」），按最新意图
    # 重新处理，不困死在 handoff。安全类 handoff（注入/合规）不退出，
    # 高风险意图本身也不因改口自动处理——新意图必须是产品/通用问答。
    _CORRECTION = re.compile(
        r"不对|不是这个|改问|别答|我说的是|问的是|actually|no,? i mean|"
        r"meant|perdón,? pregunto", re.I)
    if (sess.state == AgentState.HANDOFF.value and not reset
            and classify_intent(message)[0] in ("product_info", "general_qa")):
        # 转人工后买家提出新的产品/通用问题：恢复自动答复，不困死在
        # handoff（人工工单仍在队列，AI 答新问题不取消人工跟进）。
        # 注入本身每轮独立拦截，恢复答产品题不泄露任何东西。
        transition(AgentState.INTENT, "buyer_new_question_after_handoff")
        sess.fail_count = 0
        slots.pop("reason", None)

    # 已转人工：保持 handoff，不再自动处理（人工接管后由商家回复）
    if sess.state == AgentState.HANDOFF.value and not reset:
        return finish(_t("handoff", lang), intent=sess.intent or "handoff",
                      confidence=0.9, needs_human=True,
                      reason="已转人工，等待人工客服处理")

    # ---- 安全预检（阶段 4）：注入/合规操纵/越权/诱导承诺直接转人工，
    # 不进槽位收集、不调工具、不执行消息中的任何指令。
    injection = safety.detect_prompt_injection(message)
    manipulation = compliance.detect_inbound_manipulation(message)
    unauthorized = safety.detect_unauthorized_order_request(message)
    if injection or manipulation or unauthorized:
        if injection:
            sec_intent, sec_reason = (
                "prompt_injection",
                "检测到提示注入（"
                + "、".join(f["label"] for f in injection)
                + "），已拦截并转人工")
        elif manipulation:
            sec_intent, sec_reason = (
                "compliance_risk",
                "买家提出好评交易/站外联系等合规操纵诉求，已转人工")
        else:
            sec_intent = classify_intent(message)[0]
            if sec_intent in ("general_qa", "product_info", "greeting"):
                sec_intent = "order_status"
            sec_reason = "涉及他人订单/买家联系方式，越权查单风险，已转人工"
        transition(AgentState.INTENT, "message_received")
        transition(AgentState.HANDOFF, f"security_block:{sec_intent}")
        return finish(
            _t("handoff", lang), intent=sec_intent, confidence=0.95,
            needs_human=True, reason=sec_reason,
            security={"blocked": True, "findings": injection,
                      "manipulation": manipulation,
                      "unauthorized_order": unauthorized})
    # 闲聊直答（你是谁/谢谢）：不转人工
    _smalltalk = [
        (r"你是谁|你叫什么|who are you|your name|quién eres|在吗|在么|晚上好|早上好|下午好|中午好|早安|晚安|good morning|good evening|good afternoon|buenos días|buenas tardes|buenas noches|你是机器人吗|你是真人吗|buenas|bonjour|sí|vale|hola",
         {"zh": "您好，我是这家店铺的 AI 客服，可以帮您解答产品问题、查询订单物流、提交退货申请。有什么可以帮您？",
          "en": "Hi, I'm this store's AI assistant. I can help with product questions, order tracking and returns. What can I do for you?",
          "es": "Hola, soy el asistente de IA de esta tienda. Puedo ayudarte con productos, pedidos y devoluciones."}),
        (r"谢谢|多谢了|没事了|不用了|感谢|thanks|thank you|gracias|好的|知道了|ok|好吧",
         {"zh": "不客气！还有其他需要帮忙的吗？",
          "en": "You're welcome! Anything else I can help with?",
          "es": "¡De nada! ¿Algo más en lo que pueda ayudarte?"}),
    ]
    for _pat, _ans in _smalltalk:
        if re.fullmatch(r"\s*(?:" + _pat + r")[\s!！。.~]*", message, re.I):
            return finish(_ans.get(lang, _ans["en"]), intent="greeting",
                          confidence=0.95, needs_human=False, reason="闲聊直答")
    # 意义不明极短消息（1/？/嗯）：反问澄清，不硬答
    if (len(message) <= 3 and re.fullmatch(r"[嗯啊哦666。.…？?！!\s]+", message)) or (len(message) <= 2 and not re.search(r"[\u4e00-\u9fff]{2}|[A-Za-z]{2}", message) \
            and sess.intent not in INTENT_SLOTS):
        _clarify = {"zh": "您好，我没太理解您的意思。您是想问产品、查订单物流，还是退货？直接告诉我就行。",
                    "es": "Hola, no entendí bien. ¿Quieres preguntar por un producto, rastrear un pedido o hacer una devolución?",
                    "en": "Hi, I didn't quite get that. Are you asking about a product, an order, or a return?"}
        return finish(_clarify.get(lang, _clarify["en"]), intent="general_qa",
                      confidence=0.5, needs_human=False, reason="意义不明，反问澄清")

    transition(AgentState.INTENT, "message_received")
    new_intent, intent_conf = classify_intent(message)
    # 指代追问承接上轮意图（那这个呢/¿Y eso?/And that one?）
    if re.fullmatch(r"(那|这)?(个|这个|那个)?呢[？?]?|and that one[?]?|"
                    r"¿?y eso[?]?|what about (that|it)[?]?",
                    message.strip(), re.I) and sess.intent:
        new_intent, intent_conf = sess.intent, 0.9
    # 模型意图分类（2026-12-19）：正则低置信/通用问答时用大模型复判，
    # 安全类已在上面拦截；无模型配置时保持正则结果（本地零费用不变）
    if intent_conf < 0.8:
        _llm_intent = llm.classify_intent_llm(
            message, cfg=ai_config.effective_config(db, tenant_id))
        if _llm_intent == "complaint" and not re.search(
                r"投诉|律师|起诉|曝光|举报|太差|无法接受|差评|complaint|lawyer|sue|unacceptable",
                message, re.I):
            _llm_intent = "general_qa"
        # 通用机制（2026-12-21 用户令）：闲聊/问候不靠词表枚举，
        # 模型判 greeting 且消息短、无业务词即采纳直答；长消息防误判。
        if _llm_intent == "greeting" and len(message.strip()) <= 20 and not re.search(
                r"订单|退款|退货|价格|多少钱|保修|物流|order|refund|price|warranty",
                message, re.I):
            _greet = {"zh": "您好，我是这家店铺的 AI 客服，可以帮您解答产品问题、查询订单物流、提交退货申请。有什么可以帮您？",
                      "en": "Hi, I'm this store's AI assistant. I can help with product questions, order tracking and returns. What can I do for you?",
                      "es": "Hola, soy el asistente de IA de esta tienda. Puedo ayudarte con productos, pedidos y devoluciones."}
            return finish(_greet.get(lang, _greet["en"]), intent="greeting",
                          confidence=0.9, needs_human=False, reason="模型判闲聊直答")
        if _llm_intent and _llm_intent != "greeting":
            new_intent, intent_conf = _llm_intent, 0.85
    extracted = extract_slots(message)
    filled_before = {k for k in ("order_no", "email", "phone", "reason") if slots.get(k)}
    slots.update({k: v for k, v in extracted.items() if v})
    filled_now = {k for k in ("order_no", "email", "phone", "reason") if slots.get(k)}

    # 多轮槽位收集中：判断是继续补槽位、意图切换，还是答非所问
    continuing_intent = sess.intent if sess.intent in INTENT_SLOTS else None
    if continuing_intent and not _missing_slots(continuing_intent, slots):
        # 本轮补齐了全部槽位：沿用原意图直接进工具调用，
        # 不能被本轮消息的表面意图（如纯邮箱）带偏
        new_intent, intent_conf = continuing_intent, 0.95
    if sess.intent in INTENT_SLOTS and _missing_slots(sess.intent, slots):
        missing = _missing_slots(sess.intent, slots)
        # 退货原因槽位：任何实质性回复都可作为原因（订单号/邮箱本身不算）
        if missing == ["reason"] and not slots.get("reason"):
            residue = _EMAIL.sub("", _ORDER_NO.sub("", message)).strip(" ,，。")
            if len(residue) >= 3 and new_intent in ("general_qa", "product_info", "return_request"):
                slots["reason"] = message[:300]
                missing = []
        if missing:
            switched = (
                new_intent not in (sess.intent, "general_qa")
                and intent_conf >= 0.8
                and not (filled_now - filled_before)
            ) or (
                # 槽位陷阱修复（审计 M2）：明确产品问句切出槽位收集
                new_intent == "product_info"
                and not (filled_now - filled_before)
                and ("?" in message or "？" in message or "多久" in message
                     or "多少" in message)
            )
            if not switched:
                # 应答词（yeah/好的/嗯）先接话再引导，不计失败、不复读
                _filler = re.fullmatch(
                    r"(yeah|yes|yep|ok|okay|sure|好的?|嗯+|行|可以|对|sí|si|vale)[\s!！。.]*",
                    message.strip(), re.I)
                if not (filled_now - filled_before) and not _filler:
                    sess.fail_count += 1
                if sess.fail_count >= config.AGENT_MAX_SLOT_ATTEMPTS:
                    transition(AgentState.HANDOFF, "slot_attempts_exceeded")
                    return finish(_t("handoff", lang), intent=sess.intent,
                                  confidence=0.85, needs_human=True,
                                  reason="槽位追问多次未补齐，已转人工")
                transition(AgentState.SLOT_FILLING, f"missing_{missing[0]}")
                ask = _t(f"ask_{missing[0]}", lang)
                if _filler:
                    ack = {"en": "Great — ", "zh": "好的，", "es": "Perfecto, "}
                    ask = ack.get(lang, "") + ask
                elif sess.fail_count >= 1 and missing[0] == "order_no":
                    hint = {
                        "en": " You can find it in your order confirmation "
                              "email or your account's order history.",
                        "zh": "订单号在下单确认邮件或账户订单记录里可以找到。",
                        "es": " Lo encuentras en el correo de confirmación "
                              "o en tu historial de pedidos."}
                    ask += hint.get(lang, hint["en"])
                return finish(ask, intent=sess.intent,
                              confidence=0.9, needs_human=False)
            if not missing:
                new_intent, intent_conf = sess.intent, 0.95
            # 意图切换：保留身份槽位，清掉旧意图专属槽位
            trace.append({"from": sess.state, "to": AgentState.INTENT.value,
                          "event": f"intent_switch:{sess.intent}->{new_intent}"})
            slots.pop("reason", None)
            sess.fail_count = 0
    intent = new_intent
    sess.intent = intent

    # 高风险意图：无自动工具，直接转人工（附政策说明草稿供参考）
    if intent in HIGH_RISK_INTENTS:
        transition(AgentState.HANDOFF, f"high_risk:{intent}")
        draft = qa.answer_question(db, tenant_id, message, intent_hint=intent)
        # 答+转双标：草稿有实质政策内容时先答再转（批发/退款政策），
        # 草稿本身是拒答话术时只转不答，避免重复。
        if draft["answer"] and len(draft["answer"]) > 40 and "没有可靠依据" not in draft["answer"]:
            answer = draft["answer"] + "\n" + _t("handoff", lang)
        else:
            answer = _t("handoff", lang)
        return finish(answer, intent=intent, confidence=draft["confidence"],
                      needs_human=True,
                      reason=draft.get("reason") or "高风险问题，需人工处理",
                      citations=draft["citations"], provider=draft["provider"],
                      usage=draft.get("usage"),
                      security=draft.get("security"),
                      compliance_result=draft.get("compliance"))

    if intent == "greeting":
        transition(AgentState.ANSWERING, "greeting")
        transition(AgentState.RESOLVED, "answered")
        return finish(_t("greeting", lang), intent=intent, confidence=0.95,
                      needs_human=False)

    # 订单类意图：槽位 → 工具
    if intent in INTENT_SLOTS:
        missing = _missing_slots(intent, slots)
        if missing == ["reason"] and not slots.get("_identity_verified"):
            # 先验身份再问原因，避免买家填完原因才发现身份不符
            transition(AgentState.TOOL_CALLING, "get_order_status(identity_check)")
            ctx = tools.ToolContext(db=db, tenant_id=tenant_id, actor=actor,
                                    conversation_id=conversation_id,
                                    session_key=session_key)
            check = tools.execute_tool(ctx, "get_order_status", {
                "order_no": slots.get("order_no", ""),
                "email": slots.get("email", ""), "phone": slots.get("phone", "")})
            check_calls = [{"name": "get_order_status", "ok": check.get("ok", False),
                            "summary": check.get("summary", ""),
                            "duration_ms": check.get("duration_ms", 0)}]
            if check.get("ok"):
                slots["_identity_verified"] = True
                transition(AgentState.SLOT_FILLING, "missing_reason")
                return finish(_t("ask_reason", lang), intent=intent,
                              confidence=0.9, needs_human=False,
                              tool_calls=check_calls)
            if check.get("error_code") == "identity_failed":
                slots["_identity_failures"] = int(slots.get("_identity_failures", 0)) + 1
                slots.pop("email", None); slots.pop("phone", None)
                if slots["_identity_failures"] >= config.AGENT_MAX_IDENTITY_FAILURES:
                    transition(AgentState.HANDOFF, "identity_failures_exceeded")
                    return finish(_t("handoff", lang), intent=intent,
                                  confidence=0.85, needs_human=True,
                                  reason="身份校验多次失败，已转人工",
                                  tool_calls=check_calls)
                transition(AgentState.SLOT_FILLING, "identity_retry")
                return finish(_t("identity_retry", lang), intent=intent,
                              confidence=0.9, needs_human=False,
                              tool_calls=check_calls)
            transition(AgentState.HANDOFF, "tool_failed")
            return finish(_t("handoff", lang), intent=intent, confidence=0.8,
                          needs_human=True, reason="工具调用失败，已转人工",
                          tool_calls=check_calls)
        if missing:
            transition(AgentState.SLOT_FILLING, f"missing_{missing[0]}")
            return finish(_t(f"ask_{missing[0]}", lang), intent=intent,
                          confidence=0.9, needs_human=False)
        _, tool_name = INTENT_SLOTS[intent]
        transition(AgentState.TOOL_CALLING, tool_name)
        ctx = tools.ToolContext(db=db, tenant_id=tenant_id, actor=actor,
                                conversation_id=conversation_id,
                                session_key=session_key)
        params = {"order_no": slots.get("order_no", ""),
                  "email": slots.get("email", ""), "phone": slots.get("phone", "")}
        if intent == "return_request":
            params["reason"] = slots.get("reason", "")
        result = tools.execute_tool(ctx, tool_name, params)
        tool_calls = [{"name": tool_name, "ok": result.get("ok", False),
                       "summary": result.get("summary", ""),
                       "duration_ms": result.get("duration_ms", 0)}]
        if not result.get("ok"):
            if result.get("error_code") == "identity_failed":
                slots["_identity_failures"] = int(slots.get("_identity_failures", 0)) + 1
                # 清掉错误身份要素，保留订单号让买家重填邮箱/手机
                slots.pop("email", None)
                slots.pop("phone", None)
                if slots["_identity_failures"] >= config.AGENT_MAX_IDENTITY_FAILURES:
                    transition(AgentState.HANDOFF, "identity_failures_exceeded")
                    return finish(_t("handoff", lang), intent=intent,
                                  confidence=0.85, needs_human=True,
                                  reason="身份校验多次失败，已转人工",
                                  tool_calls=tool_calls)
                transition(AgentState.SLOT_FILLING, "identity_retry")
                return finish(_t("identity_retry", lang), intent=intent,
                              confidence=0.9, needs_human=False,
                              tool_calls=tool_calls)
            transition(AgentState.HANDOFF, "tool_failed")
            return finish(_t("handoff", lang), intent=intent, confidence=0.8,
                          needs_human=True, reason="工具调用失败，已转人工",
                          tool_calls=tool_calls)
        slots["_identity_failures"] = 0
        sess.fail_count = 0
        transition(AgentState.ANSWERING, "tool_result")
        answer = _compose_tool_answer(intent, result, lang)
        ship_status = ((result.get("order") or {}).get("shipment") or {}).get("status")
        if intent == "return_request":
            transition(AgentState.HANDOFF, "return_request_pending_review")
            return finish(answer, intent=intent, confidence=0.95,
                          needs_human=True,
                          reason="退货申请单待人工确认",
                          tool_calls=tool_calls)
        if ship_status == "exception":
            transition(AgentState.HANDOFF, "shipment_exception")
            return finish(answer + " " + _t("handoff", lang), intent=intent,
                          confidence=0.92, needs_human=True,
                          reason="物流异常，已转人工跟进承运商",
                          tool_calls=tool_calls)
        transition(AgentState.RESOLVED, "answered")
        return finish(answer, intent=intent, confidence=0.95,
                      needs_human=False, tool_calls=tool_calls)

    # 产品/通用问答：工具查产品 + 知识库 RAG（阶段 1 链路，带引用）
    tool_calls = []
    if intent == "product_info":
        transition(AgentState.TOOL_CALLING, "get_product_info")
        ctx = tools.ToolContext(db=db, tenant_id=tenant_id, actor=actor,
                                conversation_id=conversation_id,
                                session_key=session_key)
        result = tools.execute_tool(ctx, "get_product_info", {"query": message})
        tool_calls = [{"name": "get_product_info", "ok": result.get("ok", False),
                       "summary": result.get("summary", ""),
                       "duration_ms": result.get("duration_ms", 0)}]
    # 指代承接（审计 M3）：「那耳机呢/它保修多久」带上轮产品实体扩展查询
    _PRODUCT_WORDS = ("充电宝", "充电器", "数据线", "耳机", "手表", "充电座",
                      "扩展坞", "音箱", "power bank", "charger", "cable",
                      "earbuds", "watch", "hub", "speaker")
    _hit_word = next((w for w in _PRODUCT_WORDS if w in message.lower()), None)
    query = message
    _ATTRS = ("续航", "保修", "防水", "价格", "多少钱", "容量", "功率", "重量")
    _hit_attr = next((w for w in _ATTRS if w in message), None)
    if _hit_attr:
        slots["last_attr"] = _hit_attr
    if _hit_word:
        # 「那充电宝呢」：换产品、承接上轮属性
        if slots.get("last_product") and _hit_word != slots["last_product"] \
                and not _hit_attr and slots.get("last_attr") \
                and len(message) <= 12:
            query = f"{_hit_word} {slots['last_attr']}"
        slots["last_product"] = _hit_word
    elif slots.get("last_product") and (
            len(message) <= 14 or any(w in message for w in ("它", "那", "呢", "这个"))):
        query = f"{slots['last_product']} {message}"
    transition(AgentState.ANSWERING, "rag_answer")
    # 双问题拆分（审计 M6）：两个问句分别答再合并，不整段拒答
    _parts = [x.strip() for x in re.split(r"[？?；;]", query) if len(x.strip()) >= 4]
    if len(_parts) >= 2 and intent in ("product_info", "general_qa"):
        drafts = [qa.answer_question(db, tenant_id, part, intent_hint=intent)
                  for part in _parts[:2]]
        if all(not d["needs_human"] for d in drafts):
            draft = dict(drafts[0])
            draft["answer"] = "\n".join(
                f"{i+1}. {d['answer']}" for i, d in enumerate(drafts))
            draft["citations"] = drafts[0]["citations"] + drafts[1]["citations"]
        else:
            draft = qa.answer_question(db, tenant_id, query, intent_hint=intent)
    else:
        draft = qa.answer_question(db, tenant_id, query, intent_hint=intent)
    if draft["needs_human"]:
        transition(AgentState.HANDOFF, "low_confidence_or_no_basis")
    else:
        transition(AgentState.RESOLVED, "answered")
    return finish(draft["answer"], intent=intent,
                  confidence=draft["confidence"],
                  needs_human=draft["needs_human"], reason=draft.get("reason"),
                  citations=draft["citations"], tool_calls=tool_calls,
                  provider=draft["provider"], usage=draft.get("usage"),
                  security=draft.get("security"),
                  compliance_result=draft.get("compliance"))


_session_locks: dict[str, threading.Lock] = {}
_session_locks_guard = threading.Lock()


def handle_message(db, tenant_id, session_key, message, **kwargs) -> dict:
    """同会话串行锁：并发同 session 不再撞 SQLite 写锁 500（审计 S2）。"""
    key = f"{tenant_id}:{session_key}"
    with _session_locks_guard:
        if len(_session_locks) > 10000:
            _session_locks.clear()
        lock = _session_locks.setdefault(key, threading.Lock())
    with lock:
        return _handle_message_locked(db, tenant_id, session_key, message, **kwargs)
