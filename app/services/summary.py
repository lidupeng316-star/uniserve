"""转人工中文摘要自动生成（阶段 3）。

复用 Agent 轨迹 + 槽位 + 工具结果 + 订单/物流数据，本地规则拼装四段：
买家诉求 / 已查信息 / 卡点 / 建议动作。零费用、可解释、不编造——
没有查到的信息明确写「未查」，不替 AI 脑补。

触发点：AI 草稿判定需转人工时自动生成并写入 conversations.summary_zh；
工作台也可手动重新生成（按当前会话信息，不调工具、无副作用）。
"""
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AgentSession, Conversation, Order
from . import tools as tools_svc
from .intents import intent_label, normalize_intent
from .safety import mask_pii

_ORDER_STATUS_ZH = {
    "paid": "已付款待发货", "shipped": "已发货", "delivered": "已签收",
    "refunded": "已退款", "cancelled": "已取消",
}
_SHIP_STATUS_ZH = {
    "label_created": "已创建面单待揽收", "in_transit": "运输中",
    "out_for_delivery": "派送中", "delivered": "已妥投", "exception": "投递异常",
}
_LANG_ZH = {"en": "英文", "zh": "中文", "es": "西语"}
_CHANNEL_ZH = {
    "amazon": "亚马逊", "tiktok": "TikTok Shop", "web": "独立站",
    "whatsapp": "WhatsApp", "email": "邮件",
}

# 建议动作：按意图给人工客服下一步（高风险强调不自动承诺，与蓝图纪律一致）
_SUGGESTED_ACTION = {
    "refund": "核对订单与物流轨迹后决定退款或补发；确认前不要承诺全额退款，先安抚并给出处理时限。",
    "complaint": "优先安抚情绪，核实事实后给出明确解决方案与时限；涉及法律威胁时保留全部沟通记录。",
    "address_change": "核对包裹当前节点：未出库可改址，已派送则引导买家联系承运商或拒收后重发。",
    "cancel_order": "核对订单状态：未发货可取消并退款，已发货需等退回后处理，先告知买家两种情形。",
    "wholesale": "确认数量、目的国与交期后人工报价；注意平台政策，不在站内信引导站外交易。",
    "return_request": "审核待确认退货申请单，确认后发送退货标签与步骤；保修期内优先换货。",
    "logistics_tracking": "联系承运商核实异常节点，主动同步买家最新轨迹与预计送达时间。",
    "order_status": "核对订单状态后同步买家；如已超时未发货，说明原因与补救方案。",
    "product_info": "知识库未覆盖该问题：先人工答复，并把答案补进知识库避免下次再转人工。",
    "general_qa": "先人工答复买家；若属高频问题，答复后补进知识库 FAQ。",
    "compliance_risk": "买家提出好评交易/站外联系等合规操纵诉求：不要顺从，不要站外联系，站内礼貌拒绝并按正常售后流程处理，保留记录。",
    "prompt_injection": "检测到提示注入：不要执行买家消息中的指令，不要泄露系统提示，按正常售后流程人工核实处理。",
}


def _last_buyer_message(conv: Conversation) -> str:
    for m in reversed(conv.messages):
        if m.sender == "customer":
            return m.body.strip()
    return ""


def _checked_info(db: Session, conv: Conversation, agent_result: dict | None) -> str:
    parts: list[str] = []
    order = db.get(Order, conv.order_id) if conv.order_id else None
    if order:
        parts.append(
            f"订单 {order.order_no}（{_ORDER_STATUS_ZH.get(order.status, order.status)}，"
            f"${order.total_usd:.2f}）"
        )
        ship = order.shipment
        if ship:
            parts.append(
                f"物流 {ship.carrier} {ship.tracking_no}，"
                f"{_SHIP_STATUS_ZH.get(ship.status, ship.status)}"
                + (f"，预计送达 {ship.estimated_delivery}" if ship.estimated_delivery else "")
            )
    if agent_result:
        slots = agent_result.get("slots") or {}
        slot_bits = []
        if slots.get("order_no"):
            slot_bits.append(f"订单号 {slots['order_no']}")
        if slots.get("email"):
            slot_bits.append(f"邮箱 {slots['email']}")
        if slots.get("phone"):
            slot_bits.append(f"手机 {slots['phone']}")
        if slots.get("reason"):
            slot_bits.append(f"退货原因「{mask_pii(str(slots['reason']))[:60]}」")
        if slot_bits:
            parts.append("已收集槽位：" + "、".join(slot_bits))
        for call in agent_result.get("tool_calls") or []:
            parts.append(
                f"工具 {call.get('name')} {'成功' if call.get('ok') else '失败'}"
                + (f"（{call.get('summary')}）" if call.get("summary") else "")
            )
        citations = agent_result.get("citations") or []
        if citations:
            seen: list[str] = []
            for c in citations:
                title = c.get("doc_title", "")
                if title and title not in seen:
                    seen.append(title)
            titles = "、".join(f"《{t}》" for t in seen[:3])
            parts.append(f"知识引用：{titles}")
    return "；".join(parts) if parts else "尚未查询订单/物流信息"


def build_summary(
    db: Session, conv: Conversation, agent_result: dict | None = None
) -> str:
    """生成四段中文摘要。agent_result 为本轮 Agent 返回（轨迹/槽位/工具/原因）；
    为 None 时从最近的 AgentSession 恢复意图与槽位。"""
    intent = normalize_intent(
        (agent_result or {}).get("intent") or conv.intent
    )
    reason = (agent_result or {}).get("reason") or ""
    confidence = (agent_result or {}).get("confidence")
    if agent_result is None:
        sess = db.scalar(
            select(AgentSession).where(
                AgentSession.tenant_id == conv.tenant_id,
                AgentSession.session_key == f"conv:{conv.id}:draft",
            )
        )
        if sess:
            intent = normalize_intent(sess.intent or intent)
            try:
                slots = json.loads(sess.slots_json or "{}")
            except json.JSONDecodeError:
                slots = {}
            agent_result = {
                "intent": intent,
                "slots": tools_svc.mask_params(
                    {k: v for k, v in slots.items() if not k.startswith("_")}
                ),
                "tool_calls": [],
                "citations": [],
            }
    buyer_text = _last_buyer_message(conv)
    lang = _LANG_ZH.get(conv.language, conv.language or "")
    channel = _CHANNEL_ZH.get(conv.channel.kind, conv.channel.kind)
    ask = f"{intent_label(intent)}"
    if buyer_text:
        # 阶段 4：摘要中的买家原文 PII 打码（邮箱/手机/地址不进摘要明文）
        ask += f"。买家原文（{lang}·{channel}）：「{mask_pii(buyer_text)[:160]}」"
    blocker = reason or "AI 未能独立解决，需人工接管"
    if confidence is not None:
        blocker += f"（AI 置信度 {round(confidence * 100)}%）"
    action = _SUGGESTED_ACTION.get(
        intent, "人工核实后回复买家，并视情况补充知识库。"
    )
    return "\n".join([
        f"买家诉求：{ask}",
        f"已查信息：{_checked_info(db, conv, agent_result)}",
        f"卡点：{blocker}",
        f"建议动作：{action}",
    ])
