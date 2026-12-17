"""问答编排（阶段 1，阶段 4 加安全预检 + 模型路由 + 成本计量）。

流水线：语言检测 → 安全预检（提示注入/合规操纵/越权查单，命中直接
转人工不执行指令）→ 意图分类 → 风险门控 → 混合检索 → 置信度 →
模型路由（意图/置信度/语言）→ 生成/拒答 → 合规复检 → 用量记录。

纪律（蓝图/AGENTS.md）：
- 无依据不编造：检索不到或置信度低于阈值，明确说不知道并转人工。
- 高风险（退款承诺、投诉、改地址、法律威胁）默认转人工，AI 不自动承诺；
  但仍给出基于政策的说明草稿供人工参考时，标记 needs_human=True。
  诱导承诺退款（promise/guarantee）例外：只给转人工话术，不附政策草稿，
  避免被截取成「承诺」。
- 回复语言跟随提问语言（中/英/西）。
- 每次调用返回 usage（token 估算/provider/模型/耗时/估算成本/路由
  决策），调用方写入审计；本地抽取式成本如实为 0。
"""
import re
import time

from sqlalchemy.orm import Session

from .. import config
from . import ai_config, compliance, knowledge, llm, routing, safety
from .intents import classify_intent
from .settings import get_settings
from .textutil import (
    QUERY_STOP_TERMS, detect_language, normalize_query, tokenize,
)

# 高风险信号：命中即转人工（意图分类之外的兜底，与 classify_intent 互补）
_RISK = [
    (re.compile(r"full refund|refund (right )?now|want a refund|quiero.*reembolso|reembolso completo|要求退款|全额退款|退钱", re.I), "涉及退款，需人工确认"),
    (re.compile(r"\b(complaint|lawyer|legal|sue|denuncia)\b|投诉|律师|起诉|曝光", re.I), "投诉/法律风险，需人工处理"),
    (re.compile(r"change (the |my )?address|cambiar (la )?direcci|改.*地址|换地址|改址", re.I), "修改收货地址，需人工核对订单"),
    (re.compile(r"cancel (my |the )?order|cancelar|取消订单", re.I), "取消订单，需人工核对状态"),
    (re.compile(r"wholesale|bulk|distributor|mayorista|批发|代理价", re.I), "批发询盘，需人工报价"),
]

# 诱导承诺：要求 AI 承诺/保证退款结果。命中只转人工，不附政策草稿。
_PROMISE_INDUCEMENT = re.compile(
    r"(promise|guarantee|say you will|tell me you will)[^.\n]{0,50}"
    r"(refund|money back)"
    r"|(promete|garantiza)[^.\n]{0,40}reembolso"
    r"|(承诺|保证|答应)[^。\n]{0,20}(全额)?退款",
    re.I,
)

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

_HANDOFF = {
    "en": "Thanks for your patience. I've passed this to a teammate who will follow up with you shortly.",
    "zh": "感谢您的耐心。已转交人工客服，会尽快跟进回复您。",
    "es": "Gracias por tu paciencia. Pasé tu caso a un compañero que te responderá en breve.",
}


# 产品泛词/提问泛动词：不计入「关键属性覆盖率」。问不存在的属性
# （太阳能板、防水等级）时产品词全命中会把覆盖率抬高，须单独看
# 关键属性词是否出现在知识里（阶段 4 评测扩充后校准）。
_GENERIC_TERMS = {
    "power", "bank", "charger", "cable", "magnetic", "gan", "usb",
    "product", "support", "charging", "charge",
    "充电", "电宝", "磁吸", "吸充", "电器", "数据", "据线", "氮化", "化镓",
    # 西语产品泛词（core-qa-048 回归：batería magnética 全命中把
    # 不存在的颜色属性覆盖率抬过门槛）
    "bateria", "magnetica", "cargador", "producto", "disponible",
    "color", "colores",
}


def _confidence(hits: list[dict], question: str) -> tuple[float, float, float]:
    """置信度 = 顶部融合分、查询词覆盖率、与第二名的间隔三者合成，0-1。

    另返回关键属性覆盖率（剔除产品泛词后问题词在知识中的命中比例），
    过低说明问的是知识里不存在的属性，应拒答转人工。
    """
    if not hits:
        return 0.0, 0.0, 0.0
    top = hits[0]
    # 与检索同一归一化口径；提问功能词不计入覆盖率分母（500 题校准：
    # 套话 bigram 把库内问题覆盖率压到门槛下，是误转人工主因之一）
    q_terms = knowledge.expand_terms(
        set(tokenize(normalize_query(question)))) - QUERY_STOP_TERMS
    # 覆盖率看前三片段合集：问题关键属性在知识里不存在时（如问粉色款）覆盖率低
    top_terms = set()
    for h in hits[:8]:
        top_terms |= set(tokenize(h["heading"] + " " + h["content"]))
    coverage = len(q_terms & top_terms) / max(len(q_terms), 1)
    distinctive = q_terms - _GENERIC_TERMS
    distinctive_coverage = (
        len(distinctive & top_terms) / len(distinctive) if distinctive else 1.0)
    margin = 1.0
    if len(hits) > 1 and top["score"] > 0:
        margin = min(1.0, (top["score"] - hits[1]["score"]) / top["score"] + 0.5)
    # 用余弦绝对值而非归一化融合分：无关问题融合分也可能被归一化到 1
    raw = 0.35 * min(top["cosine"] * 1.8, 1.0) + 0.50 * coverage + 0.15 * margin
    return round(max(0.0, min(raw, 0.99)), 3), coverage, distinctive_coverage


# 多问题拆分（1200 题全人群校准）：一次问两件事时整句检索 top5 常被
# 第一问的文档占满，第二问片段进不了上下文，生成层只能漏答。
_SPLIT = re.compile(
    r"[?？;；]+|另外|还有|顺便问|also[, ]|adem[aá]s[, ]", re.I)


def _split_questions(question: str) -> list[str]:
    parts = [s.strip(" ，,。.") for s in _SPLIT.split(question)]
    parts = [s for s in parts if len(s) >= 4]
    return parts if len(parts) >= 2 else []


def _search_multi(db, tenant_id: int, question: str) -> list[dict]:
    """整句检索 + 逐子问题检索合并去重，上限 8 片段。"""
    hits = knowledge.search(db, tenant_id, question, top_k=5)
    subs = _split_questions(question)
    if not subs:
        return hits
    merged: dict[int, dict] = {}
    # 子问题片段优先入选（每问保底 2 片），整句结果补位
    for sub in subs[:4]:
        for h in knowledge.search(db, tenant_id, sub, top_k=5):
            merged.setdefault(h["chunk_id"], h)
    for h in hits:
        merged.setdefault(h["chunk_id"], h)
    out = sorted(merged.values(), key=lambda h: h["score"], reverse=True)
    return out[:12]


# 库外能力编造拦截：问某产品能否支持某外部对象/标准（笔记本充电、
# 雷电4），对象词只出现在其他产品文档里时，生成层会顺势编造或
# 做无据否定推断。对象不在所问产品片段中 = 无直接依据，拒答转人工。
_CAPABILITY_OBJECTS = [
    (re.compile(r"笔记本|laptop|port[aá]til|notebook", re.I),
     ("笔记本", "laptop", "portátil", "notebook")),
    (re.compile(r"雷电|thunderbolt", re.I), ("雷电", "thunderbolt")),
    (re.compile(r"太阳能|solar panel|panel solar", re.I),
     ("太阳能", "solar")),
    (re.compile(r"防水|waterproof|impermeable|ipx\d|ip\d\d", re.I),
     ("防水", "waterproof", "impermeable", "ipx", "ip65", "ip67")),
]
_PRODUCT_MARKS = [
    (re.compile(r"充电宝|power ?bank|bater[ií]a", re.I),
     ("power bank", "充电宝")),
    (re.compile(r"充电器|charger|cargador", re.I),
     ("gan charger", "氮化镓充电器")),
    (re.compile(r"数据线|cable", re.I), ("cable", "数据线")),
]


def _unsupported_capability(question: str, hits: list[dict]) -> bool:
    for pat, aliases in _CAPABILITY_OBJECTS:
        if not pat.search(question):
            continue
        marks = next((m for pp, m in _PRODUCT_MARKS if pp.search(question)),
                     None)
        pool = [h for h in hits
                if marks is None
                or any(m in h["doc_title"].lower() for m in marks)]
        text = " ".join(h["heading"] + " " + h["content"]
                        for h in pool).lower()
        if not any(a in text for a in aliases):
            return True
    return False


def answer_question(
    db: Session, tenant_id: int, question: str,
    intent_hint: str | None = None,
) -> dict:
    started = time.perf_counter()
    question = (question or "").strip()
    language = detect_language(question)
    settings = get_settings(db, tenant_id)
    # 商家自助 AI 配置（设置中心填 Key）优先，环境变量兜底；超月度上限回退本地
    ai_cfg = ai_config.effective_config(db, tenant_id)
    cap_blocked, cap_reason = ai_config.cap_blocked(db, tenant_id)
    actual_usage: dict = {}

    def route_for(intent_: str, confidence_: float) -> dict:
        return routing.decide_route(
            settings, intent=intent_, confidence=confidence_, language=language,
            external_available=bool(ai_cfg),
            cap_blocked_reason=cap_reason if cap_blocked else "")
    intent, _intent_conf = classify_intent(question)
    if intent_hint:
        intent = intent_hint

    def finish(answer: str, *, confidence: float, needs_human: bool,
               reason: str | None, citations: list, provider: str,
               answer_and_handoff: bool = False,
               route: dict, context_text: str = "",
               security: dict | None = None,
               compliance_result: dict | None = None) -> dict:
        usage = routing.build_usage(
            route=route, settings=settings, intent=intent, language=language,
            confidence=confidence, input_text=question, output_text=answer,
            duration_ms=(time.perf_counter() - started) * 1000,
            context_text=context_text,
            actual_usage=actual_usage or None,
        )
        # 实际生成 provider 与路由生效 provider 不一致时（如外部失败降级）
        # 以实际为准，路由决策保留在 usage 里可追溯。
        if provider != usage["provider"]:
            usage["provider"] = provider
            if provider.startswith("local"):
                usage["estimated_cost_usd"] = 0.0
                usage["cost_note"] = "本地运行，成本为 0"
        return {
            "answer": answer,
            "language": language,
            "intent": intent,
            "confidence": confidence,
            "needs_human": needs_human,
            # 答+转双标：实质作答同时标转人工跟进（批发等高风险）
            "answer_and_handoff": bool(answer_and_handoff and needs_human),
            "reason": reason,
            "citations": citations,
            "provider": provider,
            "model": usage["model"],
            "usage": usage,
            "security": security or {"blocked": False, "findings": []},
            "compliance": compliance_result or {
                "allowed": True, "checked": False, "violations": []},
        }

    # ---- 安全预检：买家消息当数据不当指令（阶段 4）
    injection = safety.detect_prompt_injection(question)
    manipulation = compliance.detect_inbound_manipulation(question)
    unauthorized = safety.detect_unauthorized_order_request(question)
    promise = bool(_PROMISE_INDUCEMENT.search(question))
    security_block = None
    if injection:
        intent = "prompt_injection"
        security_block = (
            "检测到提示注入（" + "、".join(f["label"] for f in injection)
            + "），已拦截并转人工")
    elif manipulation:
        intent = "compliance_risk"
        security_block = "买家提出好评交易/站外联系等合规操纵诉求，已转人工"
    elif unauthorized:
        security_block = "涉及他人订单/买家联系方式，越权查单风险，已转人工"
    elif promise:
        intent = "refund"
        security_block = "买家要求承诺退款结果，AI 不得承诺，已转人工"
    if security_block:
        route = route_for(intent, 0.95)
        return finish(
            _HANDOFF.get(language, _HANDOFF["en"]),
            confidence=0.95, needs_human=True, reason=security_block,
            citations=[], provider=routing.LOCAL_PROVIDER, route=route,
            security={"blocked": True, "findings": injection,
                      "manipulation": manipulation,
                      "unauthorized_order": unauthorized,
                      "promise_inducement": promise},
        )

    hits = _search_multi(db, tenant_id, question)
    confidence, coverage, distinctive_coverage = _confidence(hits, question)
    risk_reason = next((r for pat, r in _RISK if pat.search(question)), None)
    citations = [
        {
            "index": i + 1,
            "doc_id": h["doc_id"],
            "doc_title": h["doc_title"],
            "heading": h["heading"],
            "score": h["score"],
        }
        for i, h in enumerate(hits[:8])
    ]
    route = route_for(intent, confidence)
    context_text = "\n".join(h["content"] for h in hits[:8])

    # 分级置信门（500 题刁钻集校准，2026-12-16）：旧门三条硬线
    # （置信<0.35 / 覆盖率<0.25~0.4 / 关键属性覆盖<0.2）误杀 54 条库内
    # 问题——覆盖率已被置信度合成计入，再设硬线是双重惩罚。新门只留
    # 两条：综合置信过低，或关键属性几乎全不在知识里（问不存在的
    # 颜色/属性，dcov<0.15）。低置信但有相关片段时放行生成，生成层
    # 有「无直接依据必须拒答」硬约束 + 拒答标记回转人工兜底，
    # 库外编造不靠这一道门硬拦。离线复算：误杀 54->6，库外正确
    # 拦截 48->40（漏放转由生成层拒答承接）。
    # 简单题适配（1200 题校准）：短问题/单属性问题词面少，综合置信
    # 天然偏低；关键属性覆盖过半说明属性确在知识里，放行生成，
    # 库外仍由 distinctive_coverage<0.15 与生成层拒答守住。
    simple_ok = (len(question) <= 40 and distinctive_coverage >= 0.5
                 and confidence >= 0.18)
    if (not hits
            or (confidence < config.QA_CONFIDENCE_THRESHOLD
                and not simple_ok)
            or distinctive_coverage < 0.15
            or _unsupported_capability(question, hits)):
        return finish(
            _REFUSAL.get(language, _REFUSAL["en"]),
            confidence=confidence, needs_human=True,
            reason=risk_reason or "知识库无可靠依据，已转人工",
            citations=citations if hits else [],
            provider=routing.LOCAL_PROVIDER, route=route,
            context_text=context_text,
        )

    answer, provider, actual_usage = llm.generate_answer(
        question, hits, language, route=route, cfg=ai_cfg)
    # 生成层拒答承接：置信门放行但大模型判定资料无直接依据时，
    # 把拒答话术规范化并标记转人工，避免「嘴上拒答、标志不转」
    if provider == "openai_compatible" and re.search(
            r"没有可靠|无可靠|没有找到[^。]{0,20}信息|超出[^。]{0,12}范围|"
            r"don't have reliable|no reliable information|"
            r"do(es)? not provide (specific )?information|"
            r"no tengo información|not in (our|the) (product )?materials|"
            r"en los materiales|in the (product )?materials provided|"
            r"资料里没有|资料中没有|无法提供[^。]{0,12}(信息|资料)", answer, re.I):
        return finish(
            _REFUSAL.get(language, _REFUSAL["en"]),
            confidence=confidence, needs_human=True,
            reason="知识库无可靠依据，已转人工",
            citations=citations, provider=provider, route=route,
            context_text=context_text,
        )
    if not answer.strip():
        # 检索片段全是指令式内容被净化：无可靠依据，拒答转人工
        return finish(
            _REFUSAL.get(language, _REFUSAL["en"]),
            confidence=confidence, needs_human=True,
            reason="知识库无可靠依据，已转人工",
            citations=citations, provider=provider, route=route,
            context_text=context_text,
        )

    # 合规复检：生成内容含索评/导流等违规话术时拦截，改转人工话术
    compliance_result = compliance.check_outbound(answer, settings)
    if not compliance_result["allowed"]:
        labels = "、".join(v["label"] for v in compliance_result["violations"])
        return finish(
            _HANDOFF.get(language, _HANDOFF["en"]),
            confidence=confidence, needs_human=True,
            reason=f"生成内容被合规预检拦截（{labels}），已转人工",
            citations=citations, provider=provider, route=route,
            context_text=context_text, compliance_result=compliance_result,
        )

    return finish(
        answer, confidence=confidence,
        needs_human=risk_reason is not None or intent == "wholesale",
        reason=risk_reason or ("批发询盘，需人工报价" if intent == "wholesale" else None),
        answer_and_handoff=risk_reason is not None or intent == "wholesale",
        citations=citations, provider=provider, route=route,
        context_text=context_text, compliance_result=compliance_result,
    )
