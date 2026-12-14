"""阶段 4 种子回填：给历史演示 agent_turn 事件补本地用量记录。

分析面板「用量与成本」的数据来源是审计 payload.usage（阶段 4 起每次
问答/Agent 调用实时写入）。阶段 3 的历史演示事件没有 usage，这里按
问题文本估算 token、provider 标本地、成本 0 回填，让演示面板有数可看。
仅在未配置外部模型时回填（配置了外部模型的历史事件成本未知，不编造）；
幂等：只补缺 usage 的事件，补完即无事可做。
"""
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .models import AuditEvent, Tenant
from .services.routing import estimate_tokens


def seed_stage4_if_needed(db: Session) -> bool:
    if config.LLM_PROVIDER == "openai_compatible" and config.LLM_API_KEY:
        return False
    tenant = db.scalar(select(Tenant).order_by(Tenant.id).limit(1))
    if not tenant:
        return False
    events = db.scalars(
        select(AuditEvent).where(
            AuditEvent.tenant_id == tenant.id,
            AuditEvent.event_type.in_(["agent_turn", "qa_ask"]),
        )
    ).all()
    changed = 0
    for event in events:
        try:
            payload = json.loads(event.payload_json or "{}")
        except json.JSONDecodeError:
            continue
        if isinstance(payload.get("usage"), dict) and payload["usage"]:
            continue
        question = payload.get("question") or ""
        input_tokens = estimate_tokens(question) + 120  # 检索上下文估算
        output_tokens = 90
        payload["usage"] = {
            "route_rule": "seed_backfill_local",
            "route_reason": "历史演示事件回填（本地运行）",
            "requested_provider": "local_extractive",
            "requested_model": "local-extractive-v1",
            "provider": "local_extractive",
            "model": "local-extractive-v1",
            "fallback_reason": "",
            "intent": payload.get("intent") or "general_qa",
            "language": payload.get("language") or "en",
            "confidence": payload.get("confidence") or 0,
            "input_tokens_est": input_tokens,
            "output_tokens_est": output_tokens,
            "total_tokens_est": input_tokens + output_tokens,
            "duration_ms": 45.0,
            "estimated_cost_usd": 0.0,
            "cost_currency": "USD",
            "cost_note": "本地运行，成本为 0",
            "token_estimate_method": "seed_backfill_estimate",
        }
        event.payload_json = json.dumps(payload, ensure_ascii=False)
        changed += 1
    if changed:
        db.commit()
    return changed > 0
