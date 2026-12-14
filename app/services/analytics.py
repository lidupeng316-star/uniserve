"""数据分析面板（阶段 3）：指标口径在此统一定义，前端只渲染。

数据来源：conversations / messages（会话与响应时长）、
audit_events（草稿采纳、转人工原因、拒答问题）、
tool_audit_logs（工具调用）、agent_sessions（Agent 状态分布）。

口径（写给商家看的定义，README 同步）：
- 窗口：按会话创建时间圈定近 N 天（商家时区 Asia/Shanghai 分日）。
- AI 独立解决率 = 窗口内已解决会话中、全程无人工消息的比例。
- 转人工率 = 窗口内曾转人工（handoff_at 有值或当前待人工）的会话占比。
- 草稿采纳率 =（原样采纳 + 编辑后发送）/ 已判定草稿（采纳+编辑+弃用）；
  另给原样采纳率。生成未判定的草稿不进分母。
- 平均首次响应 = 买家首条消息 → 首条 AI/人工回复的分钟数均值。
- 知识缺口 = 拒答/低置信问题按关键词相似度聚类，次数达阈值才上榜。
"""
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AgentSession, AuditEvent, Conversation, Message, ToolAuditLog
from .audit import payload_of
from .intents import intent_label, normalize_intent
from .routing import usage_summary
from .textutil import tokenize

TZ = ZoneInfo("Asia/Shanghai")


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _window_start(days: int) -> datetime:
    today = datetime.now(TZ).date()
    start_local = datetime.combine(today - timedelta(days=days - 1), time.min, tzinfo=TZ)
    return start_local.astimezone(timezone.utc)


def _rate(numer: int, denom: int) -> float | None:
    return round(numer / denom, 4) if denom else None


def overview(db: Session, tenant_id: int, days: int) -> dict:
    start = _window_start(days)
    convs = db.scalars(
        select(Conversation).where(
            Conversation.tenant_id == tenant_id,
            Conversation.created_at >= start,
        )
    ).all()
    conv_ids = [c.id for c in convs]
    messages = []
    if conv_ids:
        messages = db.scalars(
            select(Message)
            .where(Message.tenant_id == tenant_id,
                   Message.conversation_id.in_(conv_ids))
            .order_by(Message.conversation_id, Message.id)
        ).all()
    by_conv: dict[int, list[Message]] = defaultdict(list)
    for m in messages:
        by_conv[m.conversation_id].append(m)

    resolved = [c for c in convs if c.status == "resolved"]
    ai_resolved = [
        c for c in resolved
        if not any(m.sender == "agent" for m in by_conv.get(c.id, []))
    ]
    handed_off = [
        c for c in convs if c.handoff_at or c.status == "waiting_human"
    ]

    intent_counts = Counter(normalize_intent(c.intent) for c in convs)
    language_counts = Counter(c.language or "en" for c in convs)
    channel_counts = Counter(c.channel.kind for c in convs)

    first_response: list[float] = []
    resolution: list[float] = []
    for c in convs:
        msgs = by_conv.get(c.id, [])
        first_buyer = next((m for m in msgs if m.sender == "customer"), None)
        first_reply = next(
            (m for m in msgs if m.sender in ("ai", "agent")), None
        )
        if first_buyer and first_reply:
            delta = (_aware(first_reply.created_at)
                     - _aware(first_buyer.created_at)).total_seconds() / 60
            if delta >= 0:
                first_response.append(delta)
        if c.status == "resolved":
            end = _aware(c.resolved_at) or (
                _aware(msgs[-1].created_at) if msgs else None
            )
            if end:
                delta = (end - _aware(c.created_at)).total_seconds() / 60
                if delta >= 0:
                    resolution.append(delta)

    # 草稿采纳与转人工原因（审计事件，窗口内）
    events = db.scalars(
        select(AuditEvent).where(
            AuditEvent.tenant_id == tenant_id,
            AuditEvent.created_at >= start,
            AuditEvent.event_type.in_([
                "draft_generated", "draft_adopted", "draft_edited_sent",
                "draft_discarded", "handoff",
            ]),
        )
    ).all()
    draft_counts = Counter(e.event_type for e in events)
    adopted = draft_counts.get("draft_adopted", 0)
    edited = draft_counts.get("draft_edited_sent", 0)
    discarded = draft_counts.get("draft_discarded", 0)
    decided = adopted + edited + discarded
    handoff_reasons = Counter(
        payload_of(e).get("reason") or "未注明原因"
        for e in events if e.event_type == "handoff"
    )

    # 每日趋势（商家时区分日；转人工/解决按各自时间点计，无时间点不进趋势）
    trend: dict[str, dict] = {}
    for i in range(days):
        day = (datetime.now(TZ).date() - timedelta(days=days - 1 - i)).isoformat()
        trend[day] = {"date": day, "conversations": 0, "resolved": 0, "handoffs": 0}
    for c in convs:
        day = _aware(c.created_at).astimezone(TZ).date().isoformat()
        if day in trend:
            trend[day]["conversations"] += 1
        if c.resolved_at:
            day = _aware(c.resolved_at).astimezone(TZ).date().isoformat()
            if day in trend:
                trend[day]["resolved"] += 1
        if c.handoff_at:
            day = _aware(c.handoff_at).astimezone(TZ).date().isoformat()
            if day in trend:
                trend[day]["handoffs"] += 1

    # 工具调用统计
    tool_rows = db.scalars(
        select(ToolAuditLog).where(
            ToolAuditLog.tenant_id == tenant_id,
            ToolAuditLog.created_at >= start,
        )
    ).all()
    tool_agg: dict[str, dict] = {}
    for r in tool_rows:
        agg = tool_agg.setdefault(
            r.tool_name, {"tool": r.tool_name, "calls": 0, "ok": 0, "ms": 0.0}
        )
        agg["calls"] += 1
        agg["ok"] += 1 if r.result_status == "ok" else 0
        agg["ms"] += r.duration_ms or 0
    tool_stats = [
        {
            "tool": a["tool"], "calls": a["calls"],
            "success_rate": _rate(a["ok"], a["calls"]),
            "avg_ms": round(a["ms"] / a["calls"], 1) if a["calls"] else 0,
        }
        for a in sorted(tool_agg.values(), key=lambda x: -x["calls"])
    ]

    # Agent 会话状态分布（widget/工作台 Agent 轨迹存量）
    agent_states = Counter(
        s.state for s in db.scalars(
            select(AgentSession).where(AgentSession.tenant_id == tenant_id)
        ).all()
    )

    total = len(convs)
    return {
        "window_days": days,
        "total_conversations": total,
        "resolved": len(resolved),
        "ai_resolved": len(ai_resolved),
        "ai_resolution_rate": _rate(len(ai_resolved), len(resolved)),
        "handoff_count": len(handed_off),
        "handoff_rate": _rate(len(handed_off), total),
        "waiting_human_now": sum(
            1 for c in convs if c.status == "waiting_human"
        ),
        "avg_first_response_minutes": (
            round(sum(first_response) / len(first_response), 1)
            if first_response else None
        ),
        "avg_resolution_minutes": (
            round(sum(resolution) / len(resolution), 1) if resolution else None
        ),
        "intent_distribution": [
            {"intent": k, "label": intent_label(k), "count": v,
             "share": _rate(v, total)}
            for k, v in intent_counts.most_common()
        ],
        "language_distribution": [
            {"language": k, "count": v, "share": _rate(v, total)}
            for k, v in language_counts.most_common()
        ],
        "channel_distribution": [
            {"channel": k, "count": v, "share": _rate(v, total)}
            for k, v in channel_counts.most_common()
        ],
        "draft_adoption": {
            "generated": draft_counts.get("draft_generated", 0),
            "adopted": adopted, "edited": edited, "discarded": discarded,
            "decided": decided,
            "adoption_rate": _rate(adopted + edited, decided),
            "exact_adopt_rate": _rate(adopted, decided),
        },
        "handoff_reasons": [
            {"reason": k, "count": v} for k, v in handoff_reasons.most_common(5)
        ],
        "daily_trend": list(trend.values()),
        "tool_stats": tool_stats,
        "agent_states": [
            {"state": k, "count": v} for k, v in agent_states.most_common()
        ],
        # 阶段 4：用量与成本（口径见 services/routing.py usage_summary）
        "usage": usage_summary(db, tenant_id, days),
    }


# ---------------------------------------------------------------- 知识缺口
def _refused_questions(db: Session, tenant_id: int, days: int) -> list[dict]:
    """窗口内拒答/低置信问题（agent_turn 与 qa_ask 事件中 refused=true）。"""
    start = _window_start(days)
    events = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.tenant_id == tenant_id,
            AuditEvent.created_at >= start,
            AuditEvent.event_type.in_(["agent_turn", "qa_ask"]),
        )
        .order_by(AuditEvent.id)
    ).all()
    out = []
    for e in events:
        p = payload_of(e)
        if p.get("refused") and (p.get("question") or "").strip():
            out.append({
                "question": p["question"].strip(),
                "language": p.get("language") or "en",
                "confidence": p.get("confidence"),
                "created_at": _aware(e.created_at),
            })
    return out


# 聚类用同义词/词形归一（小词表、可解释；跨语言同主题靠它合并，
# 如西语 rosa/factura 与英文 pink/invoice。长尾同义词仍可能漏聚，见已知限制）
_TERM_ALIASES = {
    "rosa": "pink", "factura": "invoice", "iva": "vat",
    "bateria": "power", "magnetica": "magnetic", "cargador": "charger",
    "wrapping": "wrap", "charging": "charge", "charges": "charge",
}
# 产品泛词与泛动词不参与聚类：几乎每条问题都带 power bank/charger/have，
# 不排除会把不同主题误并成一簇
_CLUSTER_STOP = {
    "power", "bank", "charger", "cable", "magnetic", "product",
    "have", "available", "want", "need", "support", "offer", "add",
    "use", "get", "come", "viene", "pueden", "there", "version",
}


def _cluster_terms(question: str) -> set[str]:
    return {
        _TERM_ALIASES.get(t, t) for t in tokenize(question)
    } - _CLUSTER_STOP


def knowledge_gaps(
    db: Session, tenant_id: int, days: int, min_count: int
) -> dict:
    """拒答问题聚类：与簇代表问题比关键词重叠系数 ≥ 0.4 贪心合并。

    重叠系数 = |交集| / min(|A|,|B|)，对长短问法更宽容；
    与代表（首个问题）比而非簇并集，避免并集膨胀稀释相似度。
    每簇给出代表问题、次数、最近出现、示例问题与建议补充主题，
    商家照着往知识库补文档即可（蓝图模块 2「知识缺口报告」）。
    """
    questions = _refused_questions(db, tenant_id, days)
    clusters: list[dict] = []
    for q in questions:
        terms = _cluster_terms(q["question"])
        best, best_sim = None, 0.0
        for cluster in clusters:
            denom = min(len(terms), len(cluster["rep_terms"]))
            sim = len(terms & cluster["rep_terms"]) / denom if denom else 0.0
            if sim > best_sim:
                best, best_sim = cluster, sim
        if best is not None and best_sim >= 0.4:
            best["items"].append(q)
            best["term_counts"].update(terms)
        else:
            clusters.append({
                "rep_terms": set(terms),
                "term_counts": Counter(terms),
                "items": [q],
            })

    gaps = []
    for cluster in clusters:
        items = cluster["items"]
        if len(items) < min_count:
            continue
        top_terms = [t for t, _ in cluster["term_counts"].most_common(4)]
        confidences = [i["confidence"] for i in items if i["confidence"] is not None]
        gaps.append({
            "representative_question": min(
                (i["question"] for i in items), key=len
            ),
            "count": len(items),
            "last_seen": max(i["created_at"] for i in items),
            "languages": sorted({i["language"] for i in items}),
            "sample_questions": [i["question"] for i in items[:3]],
            "avg_confidence": (
                round(sum(confidences) / len(confidences), 3)
                if confidences else None
            ),
            "top_terms": top_terms,
            "suggested_topic": (
                "建议在知识库补充「" + " / ".join(top_terms[:3]) + "」相关说明"
                if top_terms else "建议补充相关产品说明"
            ),
        })
    gaps.sort(key=lambda g: (-g["count"], g["representative_question"]))
    return {
        "window_days": days,
        "min_count": min_count,
        "refused_total": len(questions),
        "gaps": gaps,
    }
