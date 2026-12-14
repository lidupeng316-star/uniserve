"""自动回复策略判定（阶段 5）。

蓝图第十节开通路径：先影子模式（AI 只拟草稿不直发），跑一周看准确率，
再按意图/置信度逐步放开。策略全部来自设置中心，不写死在引擎里：

判定顺序（任一不满足即不自动发送）：
1. 影子模式开 -> draft_only（只拟草稿）
2. 自动回复总开关关 -> draft_only
3. Agent 已判定需转人工 / 高风险意图 -> handoff（永远不自动发）
4. 意图不在放开清单 -> draft_only
5. 置信度低于阈值 -> draft_only
6. 全部满足 -> auto_send

每次判定由调用方写审计事件 auto_reply_decision（见 services/channels.py
与 routers/qa.py 的 ai-draft），商家能复盘「为什么这条没自动发」。
"""
from .intents import HIGH_RISK_INTENTS, intent_label, normalize_intent


def decide(settings: dict, *, intent: str, confidence: float | None,
           needs_human: bool = False) -> dict:
    intent = normalize_intent(intent)
    conf = float(confidence or 0)
    threshold = float(settings.get("auto_reply_confidence_threshold", 0.8))
    base = {
        "intent": intent,
        "intent_label": intent_label(intent),
        "confidence": round(conf, 3),
        "threshold": threshold,
        "shadow_mode": bool(settings.get("auto_reply_shadow_mode", True)),
        "auto_reply_enabled": bool(settings.get("auto_reply_enabled", False)),
    }
    if base["shadow_mode"]:
        return {**base, "action": "draft_only",
                "reason": "影子模式开启：AI 只拟草稿，不自动发送"}
    if not base["auto_reply_enabled"]:
        return {**base, "action": "draft_only",
                "reason": "自动回复总开关关闭：只拟草稿"}
    if needs_human or intent in HIGH_RISK_INTENTS:
        return {**base, "action": "handoff",
                "reason": f"意图「{intent_label(intent)}」需人工处理，不自动发送"}
    allowed = settings.get("auto_reply_allowed_intents") or []
    if intent not in allowed:
        return {**base, "action": "draft_only",
                "reason": f"意图「{intent_label(intent)}」不在自动回复放开清单"}
    if conf < threshold:
        return {**base, "action": "draft_only",
                "reason": f"置信度 {conf:.2f} 低于自动发送阈值 {threshold:.2f}"}
    return {**base, "action": "auto_send",
            "reason": "意图已放开且置信度达标，自动发送"}
