"""问答编排（阶段 1）：语言检测 → 风险门控 → 混合检索 → 置信度 → 生成/拒答。

纪律（蓝图/AGENTS.md）：
- 无依据不编造：检索不到或置信度低于阈值，明确说不知道并转人工。
- 高风险（退款承诺、投诉、改地址、法律威胁）默认转人工，AI 不自动承诺；
  但仍给出基于政策的说明草稿供人工参考时，标记 needs_human=True。
- 回复语言跟随提问语言（中/英/西）。
"""
import re

from sqlalchemy.orm import Session

from .. import config
from . import knowledge, llm
from .textutil import detect_language, tokenize

# 高风险信号：命中即转人工（阶段 2 Agent 引擎做更细的意图分类）
_RISK = [
    (re.compile(r"full refund|refund (right )?now|want a refund|quiero.*reembolso|reembolso completo|要求退款|全额退款|退钱", re.I), "涉及退款，需人工确认"),
    (re.compile(r"complaint|lawyer|legal|sue|denuncia|投诉|律师|起诉|曝光", re.I), "投诉/法律风险，需人工处理"),
    (re.compile(r"change (the |my )?address|cambiar (la )?direcci|改.*地址|换地址|改址", re.I), "修改收货地址，需人工核对订单"),
    (re.compile(r"cancel (my |the )?order|cancelar|取消订单", re.I), "取消订单，需人工核对状态"),
    (re.compile(r"wholesale|bulk|distributor|mayorista|批发|代理价", re.I), "批发询盘，需人工报价"),
]

_REFUSAL = {
    "en": (
        "Thanks for your message. I don't have reliable information about that "
        "in our product materials, so I don't want to guess. A teammate will "
        "follow up with you shortly."
    ),
    "zh": "您好，感谢留言。这个问题在我们的产品资料里没有可靠依据，我不想凭猜测答复。已转交人工客服，会尽快回复您。",
    "es": (
        "Gracias por tu mensaje. No tengo información confiable sobre eso en "
        "nuestros materiales, así que prefiero no adivinar. Un compañero de "
        "nuestro equipo te responderá en breve."
    ),
}


def _confidence(hits: list[dict], question: str) -> tuple[float, float]:
    """置信度 = 顶部融合分、查询词覆盖率、与第二名的间隔三者合成，0-1。"""
    if not hits:
        return 0.0, 0.0
    top = hits[0]
    q_terms = knowledge.expand_terms(set(tokenize(question)))
    # 覆盖率看前三片段合集：问题关键属性在知识里不存在时（如问粉色款）覆盖率低
    top_terms = set()
    for h in hits[:5]:
        top_terms |= set(tokenize(h["heading"] + " " + h["content"]))
    coverage = len(q_terms & top_terms) / max(len(q_terms), 1)
    margin = 1.0
    if len(hits) > 1 and top["score"] > 0:
        margin = min(1.0, (top["score"] - hits[1]["score"]) / top["score"] + 0.5)
    # 用余弦绝对值而非归一化融合分：无关问题融合分也可能被归一化到 1
    raw = 0.35 * min(top["cosine"] * 1.8, 1.0) + 0.50 * coverage + 0.15 * margin
    return round(max(0.0, min(raw, 0.99)), 3), coverage


def answer_question(db: Session, tenant_id: int, question: str) -> dict:
    question = (question or "").strip()
    language = detect_language(question)
    hits = knowledge.search(db, tenant_id, question, top_k=5)
    confidence, coverage = _confidence(hits, question)

    risk_reason = next((r for pat, r in _RISK if pat.search(question)), None)
    citations = [
        {
            "index": i + 1,
            "doc_id": h["doc_id"],
            "doc_title": h["doc_title"],
            "heading": h["heading"],
            "score": h["score"],
        }
        for i, h in enumerate(hits[:5])
    ]

    # 覆盖率过低 = 问题关键属性不在知识里（如问不存在的颜色），即使产品命中也拒答
    if not hits or confidence < config.QA_CONFIDENCE_THRESHOLD or coverage < (0.25 if language == "zh" else 0.4):
        return {
            "answer": _REFUSAL.get(language, _REFUSAL["en"]),
            "language": language,
            "confidence": confidence,
            "needs_human": True,
            "reason": risk_reason or "知识库无可靠依据，已转人工",
            "citations": citations if hits else [],
            "provider": "local_extractive",
        }

    answer, provider = llm.generate_answer(question, hits, language)
    return {
        "answer": answer,
        "language": language,
        "confidence": confidence,
        "needs_human": risk_reason is not None,
        "reason": risk_reason,
        "citations": citations,
        "provider": provider,
    }
