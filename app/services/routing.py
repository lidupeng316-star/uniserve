"""模型路由 + 成本计量（阶段 4）。

路由配置在设置中心（开关 + 每条路由的 provider/模型字段），决策顺序：
高风险/复杂意图 → 低置信度 → 西语 → 默认。未配置真实密钥时，
指向外部 provider 的路由一律落回本地抽取式并在审计中明确标注
fallback_reason，绝不假装调用了大模型（与阶段 1 纪律一致）。

成本计量：每次问答/Agent 调用记录 token 估算、provider/模型、耗时、
估算成本，写入审计事件 payload.usage（qa_ask / agent_turn）。
本地抽取式/本地规则成本如实为 0；外部模型按设置中心单价估算，
未配置单价时估算为 0 并注明不代表实际账单。
"""
import re
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..models import AuditEvent
from .audit import payload_of

LOCAL_PROVIDER = "local_extractive"
LOCAL_MODEL = "local-extractive-v1"
RULES_PROVIDER = "local_rules"
RULES_MODEL = "local-rules-v1"
EXTERNAL_PROVIDER = "openai_compatible"
PROVIDER_OPTIONS = [LOCAL_PROVIDER, EXTERNAL_PROVIDER]

# 复杂/高风险意图走复杂路由（草稿质量优先）；退货申请含政策解释一并算复杂
COMPLEX_INTENTS = {
    "refund", "complaint", "address_change", "cancel_order", "wholesale",
    "return_request", "compliance_risk", "prompt_injection",
}

_CJK = re.compile(r"[\u4e00-\u9fff]")
_WORD = re.compile(r"[A-Za-zÀ-ÿ0-9]+")


def estimate_tokens(text: str) -> int:
    """token 粗估：中文约 0.6 token/字，拉丁词约 1.3 token/词。

    只用于成本量级估算与路由报表，不冒充 provider 的精确计费 token。
    """
    text = text or ""
    cjk = len(_CJK.findall(text))
    words = len(_WORD.findall(_CJK.sub(" ", text)))
    return max(1, round(cjk * 0.6 + words * 1.3)) if text.strip() else 0


def external_configured() -> bool:
    """真实外部模型是否已配置（只看有无，不回显密钥）。"""
    return bool(config.LLM_BASE_URL and config.LLM_API_KEY)


def decide_route(settings: dict, *, intent: str, confidence: float,
                 language: str, external_available: bool | None = None,
                 cap_blocked_reason: str = "") -> dict:
    """按意图/置信度/语言决定路由。返回请求与实际生效的 provider/模型。"""
    if not settings.get("model_routing_enabled", True):
        requested_provider = (
            EXTERNAL_PROVIDER
            if config.LLM_PROVIDER == EXTERNAL_PROVIDER else LOCAL_PROVIDER
        )
        requested_model = config.LLM_MODEL or LOCAL_MODEL
        rule, reason = "routing_disabled", "模型路由已关闭，使用环境变量配置"
    elif intent in COMPLEX_INTENTS:
        requested_provider = settings.get(
            "model_route_complex_provider", LOCAL_PROVIDER)
        requested_model = settings.get(
            "model_route_complex_model", LOCAL_MODEL)
        rule, reason = "complex_intent", f"复杂/高风险意图（{intent}）走复杂路由"
    elif confidence < float(settings.get(
            "model_route_low_confidence_threshold", 0.65)):
        requested_provider = settings.get(
            "model_route_low_confidence_provider", LOCAL_PROVIDER)
        requested_model = settings.get(
            "model_route_low_confidence_model", LOCAL_MODEL)
        rule = "low_confidence"
        reason = (f"置信度 {confidence:.2f} 低于阈值 "
                  f"{float(settings.get('model_route_low_confidence_threshold', 0.65)):.2f}，走低置信路由")
    elif language == "es":
        requested_provider = settings.get(
            "model_route_spanish_provider", LOCAL_PROVIDER)
        requested_model = settings.get(
            "model_route_spanish_model", LOCAL_MODEL)
        rule, reason = "spanish", "西语提问走西语路由"
    else:
        requested_provider = settings.get(
            "model_route_default_provider", LOCAL_PROVIDER)
        requested_model = settings.get(
            "model_route_default_model", LOCAL_MODEL)
        rule, reason = "default", "默认路由"

    fallback_reason = ""
    available = external_configured() if external_available is None else external_available
    if requested_provider == EXTERNAL_PROVIDER and cap_blocked_reason:
        effective_provider, effective_model = LOCAL_PROVIDER, LOCAL_MODEL
        fallback_reason = cap_blocked_reason
    elif requested_provider == EXTERNAL_PROVIDER and not available:
        effective_provider, effective_model = LOCAL_PROVIDER, LOCAL_MODEL
        fallback_reason = "未配置真实 API 密钥/地址，落本地抽取式"
    elif requested_provider == EXTERNAL_PROVIDER:
        effective_provider = EXTERNAL_PROVIDER
        effective_model = requested_model or config.LLM_MODEL
    else:
        effective_provider = LOCAL_PROVIDER
        effective_model = requested_model or LOCAL_MODEL
    return {
        "route_rule": rule,
        "route_reason": reason,
        "requested_provider": requested_provider,
        "requested_model": requested_model,
        "provider": effective_provider,
        "model": effective_model,
        "fallback_reason": fallback_reason,
    }


def build_usage(*, route: dict, settings: dict, intent: str, language: str,
                confidence: float, input_text: str, output_text: str,
                duration_ms: float, context_text: str = "",
                actual_usage: dict | None = None) -> dict:
    """组装一次调用的用量记录（写入审计 payload.usage）。"""
    input_tokens = estimate_tokens(input_text) + estimate_tokens(context_text)
    output_tokens = estimate_tokens(output_text)
    actual_in = actual_out = None
    if actual_usage:
        actual_in = actual_usage.get("prompt_tokens")
        actual_out = actual_usage.get("completion_tokens")
        if actual_in is not None:
            input_tokens = int(actual_in)
        if actual_out is not None:
            output_tokens = int(actual_out)
    provider = route["provider"]
    if provider in (LOCAL_PROVIDER, RULES_PROVIDER):
        cost, note = 0.0, "本地运行，成本为 0"
    else:
        in_price = float(settings.get("model_cost_input_per_1k_usd", 0) or 0)
        out_price = float(settings.get("model_cost_output_per_1k_usd", 0) or 0)
        cost = round(input_tokens / 1000 * in_price
                     + output_tokens / 1000 * out_price, 6)
        note = ("按设置中心单价估算" if (in_price or out_price)
                else "未配置单价，估算成本为 0（不代表实际账单）")
    return {
        **route,
        "intent": intent,
        "language": language,
        "confidence": confidence,
        "input_tokens_est": input_tokens,
        "output_tokens_est": output_tokens,
        "total_tokens_est": input_tokens + output_tokens,
        "duration_ms": round(duration_ms, 2),
        "estimated_cost_usd": cost,
        "cost_currency": "USD",
        "cost_note": note,
        "token_estimate_method": "cjk_chars*0.6 + latin_words*1.3",
        "actual_input_tokens": actual_in,
        "actual_output_tokens": actual_out,
    }


def local_rules_usage(*, intent: str, language: str, confidence: float,
                      input_text: str, output_text: str,
                      duration_ms: float) -> dict:
    """Agent 本地规则轮次（槽位追问/工具答复/打招呼）的用量记录。"""
    route = {
        "route_rule": "agent_local_rules",
        "route_reason": "本地规则/工具答复，不调用生成模型",
        "requested_provider": RULES_PROVIDER,
        "requested_model": RULES_MODEL,
        "provider": RULES_PROVIDER,
        "model": RULES_MODEL,
        "fallback_reason": "",
    }
    return build_usage(
        route=route, settings={}, intent=intent, language=language,
        confidence=confidence, input_text=input_text,
        output_text=output_text, duration_ms=duration_ms,
    )


# ---------------------------------------------------------------- 用量汇总
TZ = ZoneInfo("Asia/Shanghai")


def _window_start(days: int) -> datetime:
    today = datetime.now(TZ).date()
    start_local = datetime.combine(
        today - timedelta(days=days - 1), time.min, tzinfo=TZ)
    return start_local.astimezone(timezone.utc)


def usage_summary(db: Session, tenant_id: int, days: int) -> dict:
    """租户级用量汇总：审计 qa_ask/agent_turn 的 payload.usage 聚合。

    只统计带 usage 的事件（阶段 4 起每次调用都有；历史演示事件由
    seed_stage4 回填本地用量）。租户隔离在查询层收口。
    """
    start = _window_start(days)
    events = db.scalars(
        select(AuditEvent).where(
            AuditEvent.tenant_id == tenant_id,
            AuditEvent.created_at >= start,
            AuditEvent.event_type.in_(["qa_ask", "agent_turn"]),
        )
    ).all()
    usages = []
    for e in events:
        usage = payload_of(e).get("usage")
        if isinstance(usage, dict) and usage.get("provider"):
            usages.append(usage)

    def agg(key: str) -> list[dict]:
        buckets: dict[str, dict] = defaultdict(
            lambda: {"calls": 0, "tokens": 0, "cost": 0.0, "ms": 0.0})
        for u in usages:
            b = buckets[str(u.get(key) or "unknown")]
            b["calls"] += 1
            b["tokens"] += int(u.get("total_tokens_est") or 0)
            b["cost"] += float(u.get("estimated_cost_usd") or 0)
            b["ms"] += float(u.get("duration_ms") or 0)
        return [
            {key: name, "calls": b["calls"], "total_tokens_est": b["tokens"],
             "estimated_cost_usd": round(b["cost"], 6),
             "avg_duration_ms": round(b["ms"] / b["calls"], 1) if b["calls"] else 0}
            for name, b in sorted(buckets.items(), key=lambda kv: -kv[1]["calls"])
        ]

    calls = len(usages)
    total_cost = round(
        sum(float(u.get("estimated_cost_usd") or 0) for u in usages), 6)
    local_calls = sum(
        1 for u in usages
        if u.get("provider") in (LOCAL_PROVIDER, RULES_PROVIDER))
    return {
        "window_days": days,
        "calls": calls,
        "input_tokens_est": sum(int(u.get("input_tokens_est") or 0) for u in usages),
        "output_tokens_est": sum(int(u.get("output_tokens_est") or 0) for u in usages),
        "total_tokens_est": sum(int(u.get("total_tokens_est") or 0) for u in usages),
        "estimated_cost_usd": total_cost,
        "avg_cost_per_call_usd": round(total_cost / calls, 6) if calls else 0,
        "avg_duration_ms": (
            round(sum(float(u.get("duration_ms") or 0) for u in usages) / calls, 1)
            if calls else 0),
        "local_calls": local_calls,
        "local_share": round(local_calls / calls, 4) if calls else None,
        "fallback_calls": sum(1 for u in usages if u.get("fallback_reason")),
        "cost_note": ("当前全部为本地运行，估算成本为 0"
                      if calls and local_calls == calls
                      else "外部模型成本按设置中心单价估算"),
        "by_provider": agg("provider"),
        "by_model": agg("model"),
        "by_route": agg("route_rule"),
        "by_intent": agg("intent"),
    }
