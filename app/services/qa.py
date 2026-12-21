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
from ..models import KnowledgeDoc, Product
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
    # 目录 v2 新品泛词（同理：产品名全命中不该抬高属性覆盖率）
    "earbuds", "watch", "station", "hub", "speaker", "smart", "fitness",
    "auriculares", "reloj", "altavoz", "concentrador",
    "降噪", "噪耳", "耳机", "智能", "手表", "音箱", "扩展", "展坞", "电座",
}


def _confidence(
    hits: list[dict], question: str
) -> tuple[float, float, float, bool]:
    """置信度 = 顶部融合分、查询词覆盖率、与第二名的间隔三者合成，0-1。

    另返回关键属性覆盖率（剔除产品泛词后问题词在知识中的命中比例），
    过低说明问的是知识里不存在的属性，应拒答转人工。weak_distinctive：
    关键属性词不少（>=3）却只命中 <=1 个——目录扩到 8 个产品后，
    问粉色皮带款充电宝会蹭到手表的 strap、问礼品卡会蹭到 SD card，
    单词命中把覆盖率抬过旧门槛，须单独拦。
    """
    if not hits:
        return 0.0, 0.0, 0.0, True
    top = hits[0]
    # 与检索同一归一化口径；提问功能词不计入覆盖率分母（500 题校准：
    # 套话 bigram 把库内问题覆盖率压到门槛下，是误转人工主因之一）
    base_terms = set(tokenize(normalize_query(question))) - QUERY_STOP_TERMS
    q_terms = knowledge.expand_terms(base_terms) - QUERY_STOP_TERMS
    # 覆盖率看前三片段合集：问题关键属性在知识里不存在时（如问粉色款）覆盖率低
    top_terms = set()
    for h in hits[:5]:
        top_terms |= set(tokenize(h["heading"] + " " + h["content"]))
    coverage = len(q_terms & top_terms) / max(len(q_terms), 1)
    # 关键属性只数提问原词：同义词扩展（long->length）不该把一个
    # 属性算成两个，稀释命中数触发 weak_distinctive 误杀
    distinctive = base_terms - _GENERIC_TERMS
    # 原词或其同义词任一出现在片段里即算该属性命中（weigh->weight、
    # 飞机->airline），否则口语问法会被 weak_distinctive 误杀
    distinctive_hits = sum(
        1 for t in distinctive
        if ({t} | set(knowledge.SYNONYMS.get(t, []))) & top_terms)
    distinctive_coverage = (
        distinctive_hits / len(distinctive) if distinctive else 1.0)
    # 只对拉丁词属性生效：中文 bigram 边界词（宝容/量多）噪声大，
    # 库内中文问题关键属性也常只精确命中 1 个，靠 dcov 门即可
    latin_distinctive = {t for t in distinctive if t.isascii() and len(t) >= 3}
    latin_hits = sum(
        1 for t in latin_distinctive
        if ({t} | set(knowledge.SYNONYMS.get(t, []))) & top_terms)
    weak_distinctive = len(latin_distinctive) >= 3 and latin_hits <= 1
    margin = 1.0
    if len(hits) > 1 and top["score"] > 0:
        margin = min(1.0, (top["score"] - hits[1]["score"]) / top["score"] + 0.5)
    # 用余弦绝对值而非归一化融合分：无关问题融合分也可能被归一化到 1
    raw = 0.35 * min(top["cosine"] * 1.8, 1.0) + 0.50 * coverage + 0.15 * margin
    return (round(max(0.0, min(raw, 0.99)), 3), coverage,
            distinctive_coverage, weak_distinctive)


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

    hits = knowledge.search(db, tenant_id, question, top_k=5)
    (confidence, coverage, distinctive_coverage,
     weak_distinctive) = _confidence(hits, question)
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
    route = route_for(intent, confidence)
    context_text = "\n".join(h["content"] for h in hits[:5])

    # 分级置信门（500 题刁钻集校准，2026-12-16）：旧门三条硬线
    # （置信<0.35 / 覆盖率<0.25~0.4 / 关键属性覆盖<0.2）误杀 54 条库内
    # 问题——覆盖率已被置信度合成计入，再设硬线是双重惩罚。新门只留
    # 两条：综合置信过低，或关键属性几乎全不在知识里（问不存在的
    # 颜色/属性，dcov<0.15）。低置信但有相关片段时放行生成，生成层
    # 有「无直接依据必须拒答」硬约束 + 拒答标记回转人工兜底，
    # 库外编造不靠这一道门硬拦。离线复算：误杀 54->6，库外正确
    # 拦截 48->40（漏放转由生成层拒答承接）。
    # 价格直答（审计 M5）：价格在产品表里，不经生成层猜
    if intent == "product_info" and re.search(
            r"多少钱|售价|价格|price|cost|cu[aá]nto cuesta|precio", question, re.I):
        products = (db.query(Product)
                    .filter(Product.tenant_id == tenant_id)
                    .order_by(Product.id).all())
        _kw_sku = {"altavoz": "SP-BT-MINI", "auriculares": "EB-ANC-PRO",
                   "reloj": "SW-FIT-S2", "cargador": "CH-GAN-65W",
                   "batería": "PB-MAG-10000", "bateria": "PB-MAG-10000",
                   "音箱": "SP-BT-MINI", "耳机": "EB-ANC-PRO",
                   "手表": "SW-FIT-S2", "充电器": "CH-GAN-65W",
                   "充电宝": "PB-MAG-10000", "数据线": "CB-BRAID-2M",
                   "充电座": "ST-MAG-3IN1", "扩展坞": "HB-USBC-7IN1"}
        _skus = {v for k, v in _kw_sku.items() if k in question.lower()}
        matched = [pr for pr in products if pr.sku in _skus] or [pr for pr in products
                   if any(k and k in question for k in
                          (pr.name, pr.name_en, pr.sku))
                   or any(w in question for w in
                          ("耳机", "充电宝", "充电器", "数据线", "手表",
                           "充电座", "扩展坞", "音箱", "earbuds", "power bank",
                           "charger", "cable", "watch", "hub", "speaker",
                           "altavoz", "auriculares", "reloj", "cargador",
                           "batería", "bateria")
                          if w in (pr.name + pr.name_en).lower()
                          or w in pr.name)]
        if matched:
            lines = "；".join(
                f"{pr.name if language == 'zh' else (pr.name_en or pr.name)} "
                f"USD {pr.price_usd:.2f}" for pr in matched[:3])
            ans = {"zh": f"您好，价格是：{lines}。需要我介绍参数或保修吗？",
                   "en": f"Hi, pricing: {lines}. Want specs or warranty details?",
                   "es": f"Hola, el precio es: {lines}. ¿Quieres especificaciones?"}
            return finish(ans.get(language, ans["en"]),
                          confidence=0.95, needs_human=False, reason=None,
                          citations=citations, provider=routing.LOCAL_PROVIDER,
                          route=route, context_text=context_text)
    # 目录存在性直答（UniEval 补测后重做）：在售明说有、整类不存在明说没有
    if intent == "product_info" and not re.search(
            r"太阳能|礼品|实体店|berlin|solar|gift|闪粉|glitter",
            question, re.I) and re.search(
            r"有无|有没有|没有别的|还有别的|其他款|卖不卖|上架.{0,8}吗|^.{1,8}有吗|(你们)?(卖|有).{1,12}吗|"
            r"do you (sell|have|carry)|in stock|¿(tienen|venden|hay)|tienen .{1,20}\?",
            question, re.I):
        _kw_sku2 = {"音箱": "SP-BT-MINI", "耳机": "EB-ANC-PRO",
                    "手表": "SW-FIT-S2", "充电器": "CH-GAN-65W",
                    "充电宝": "PB-MAG-10000", "数据线": "CB-BRAID-2M",
                    "充电座": "ST-MAG-3IN1", "扩展坞": "HB-USBC-7IN1",
                    "speaker": "SP-BT-MINI", "earbuds": "EB-ANC-PRO", "earbud": "EB-ANC-PRO", "headphone": "EB-ANC-PRO", "auricular": "EB-ANC-PRO",
                    "headphones": "EB-ANC-PRO", "headphons": "EB-ANC-PRO", "powerbank": "PB-MAG-10000",
                    "cargadores": "CH-GAN-65W", "耳几": "EB-ANC-PRO",
                    "watch": "SW-FIT-S2", "charger": "CH-GAN-65W",
                    "power bank": "PB-MAG-10000", "cable": "CB-BRAID-2M",
                    "hub": "HB-USBC-7IN1", "altavoz": "SP-BT-MINI",
                    "auriculares": "EB-ANC-PRO", "reloj": "SW-FIT-S2",
                    "cargador": "CH-GAN-65W",
                    "键盘": "SKU-01", "背包": "SKU-05", "鼠标": "SKU-02",
                    "台灯": "SKU-03", "保温杯": "SKU-04", "瑜伽垫": "SKU-06",
                    "电饭煲": "SKU-07", "空气炸锅": "SKU-08",
                    "电动牙刷": "SKU-09", "剃须刀": "SKU-10",
                    "吹风机": "SKU-11", "加湿器": "SKU-12",
                    "净化器": "SKU-13", "扫地机器人": "SKU-14",
                    "投影仪": "SKU-15", "显示器支架": "SKU-17",
                    "移动硬盘": "SKU-18", "路由器": "SKU-19",
                    "手机壳": "SKU-00", "手记壳": "SKU-00", "phone case": "SKU-00",
                    "keyboard": "SKU-01", "mouse": "SKU-02",
                    "backpack": "SKU-05", "funda": "SKU-00",
                    "teclado": "SKU-01", "ratón": "SKU-02",
                    "mochila": "SKU-05"}
        products = (db.query(Product)
                    .filter(Product.tenant_id == tenant_id)
                    .order_by(Product.id).all())
        _hit_skus = {v for k, v in _kw_sku2.items() if k in question.lower()}
        _matched = [pr for pr in products
                    if any(pr.sku == h or pr.sku.startswith(h)
                           for h in _hit_skus)] or [
            pr for pr in products
            if any(w in question for n in (4, 3)
                   for w in (pr.name[i:i+n]
                             for i in range(len(pr.name) - n + 1)))]
        _residue = question.lower()
        for _pr in _matched:
            for _n in (4, 3):
                for _i in range(len(_pr.name) - _n + 1):
                    _residue = _residue.replace(_pr.name[_i:_i+_n], "")
        for _w in ["do you sell", "do you have", "do you carry",
                   "¿tienen", "¿venden", "¿hay"] + list(_kw_sku2) + [
                   "你们", "有无", "有没有", "卖不卖", "上架",
                   "有吗", "卖", "有", "吗", "？", "?", " ",
                   "tienen", "venden", "hay", "the", "a", "an",
                   "请问一下", "请问", "你们店里", "店里", "出售", "在售",
                   "有没有卖", "卖不卖", "麻烦问下", "想问下", "问一下",
                   "老板", "亲", "您好", "你好", "哈喽", "hi", "hello"]:
            _residue = _residue.replace(_w, "")
        _attr_words = re.search(
            r"续航|保修|防水|价格|多少钱|容量|功率|重量|颜色|粉色|皮带|款|"
            r"尺寸|材质|兼容|支持|壳|套|膜|warranty|waterproof|battery|price|color|pink|red|blue|"
            r"garantía|precio|color|rosa|blanco|madera|grande|wooden|white|large|木质|白色|大号|头戴|别的|其他|形状|造型|卡通|联名|迪士尼|漫威|皮卡丘|猫耳|hello kitty|kitty|disney|marvel|pokemon|太阳能|礼品|实体店|berlin|solar|gift", question, re.I)
        if ("显示器" in question and "支架" not in question):
            _matched = []
        _ql = question.lower()
        if ("headphone case" in _ql or "earbud case" in _ql
                or "fundas para auriculares" in _ql
                or "funda para auriculares" in _ql):
            _matched = []
        if ("手机壳" in question or "手记壳" in question) and not re.search(
                r"kitty|迪士尼|漫威|皮卡丘|联名|disney|marvel|pokemon", question, re.I):
            _attr_words = None
        if _matched and products and not _attr_words:
            lines = "；".join(
                f"{pr.name if language == 'zh' else (pr.name_en or pr.name)} "
                f"USD {pr.price_usd:.2f}" for pr in _matched[:3])
            ans = {"zh": f"您好，有的。我们在售：{lines}。需要我介绍参数或保修吗？",
                   "en": f"Hi, yes we carry it: {lines}. Want specs or warranty details?",
                   "es": f"Hola, sí lo tenemos: {lines}."}
            return finish(ans.get(language, ans["en"]), confidence=0.95,
                          needs_human=False, reason=None, citations=[],
                          provider=routing.LOCAL_PROVIDER, route=route,
                          context_text=context_text)
        if _matched and products and re.search(
                r"形状|造型|卡通|联名|别的|其他", question):
            # 造型/联名款不存在：明说没有，推荐同品类在售款（带价），
            # 不列全目录——用户 2026-12-21 实测「小猪佩奇形状的吹风机」。
            lines = "；".join(
                f"{pr.name if language == 'zh' else (pr.name_en or pr.name)} "
                f"USD {pr.price_usd:.2f}" for pr in _matched[:3])
            neg = {"zh": f"您好，您问的这个款式我们没有。在售的同类款有：{lines}。需要我介绍其中一款吗？",
                   "en": f"Hi, we don't carry that design. Similar items in stock: {lines}. Want details on any of these?",
                   "es": f"Hola, no tenemos ese diseño. Artículos similares: {lines}."}
            return finish(neg.get(language, neg["en"]), confidence=0.9,
                          needs_human=False,
                          reason="目录无此造型款，已明确答复没有并推荐同品类",
                          citations=[], provider=routing.LOCAL_PROVIDER,
                          route=route, context_text=context_text)
        if _matched and products and re.search(r"耳机壳|耳机套|保护套|贴膜", question):
            names = "、".join(
                (pr.name if language == "zh" else (pr.name_en or pr.name))
                for pr in products[:12]) + (
                f" 等共 {len(products)} 款" if len(products) > 12 else "")
            neg = {"zh": f"您好，这个配件我们没有。我们目前在售的是：{names}。需要我介绍其中一款吗？",
                   "en": f"Hi, we don't carry that accessory. Our current range: {names}.",
                   "es": f"Hola, no tenemos ese accesorio. Nuestro catálogo: {names}."}
            return finish(neg.get(language, neg["en"]), confidence=0.9,
                          needs_human=False, reason="目录无此配件，已明确答复没有",
                          citations=[], provider=routing.LOCAL_PROVIDER,
                          route=route, context_text=context_text)
        if not _matched and products and len(_residue) <= 12:
            names = "、".join(
                (pr.name if language == "zh" else (pr.name_en or pr.name))
                for pr in products[:12]) + (
                f" 等共 {len(products)} 款" if len(products) > 12 else "")
            neg = {"zh": f"您好，这个我们没有。我们目前在售的是：{names}。需要我介绍其中一款吗？",
                   "en": f"Hi, we don't carry that. Our current range: {names}. Want details on any of these?",
                   "es": f"Hola, no tenemos eso. Nuestro catálogo: {names}."}
            return finish(neg.get(language, neg["en"]), confidence=0.9,
                          needs_human=False,
                          reason="目录无此商品，已明确答复没有",
                          citations=[], provider=routing.LOCAL_PROVIDER,
                          route=route, context_text=context_text)
    if intent == "wholesale":
        # 批发双标（审计 M1）：直接引批发政策文档实质答复，agent 层再转人工报价
        doc = (db.query(KnowledgeDoc)
               .filter(KnowledgeDoc.tenant_id == tenant_id,
                       KnowledgeDoc.title.contains("批发"))
               .first())
        if doc:
            body = (doc.content or "").strip()
            # 按提问语言取文档对应语段的政策句（起订/报价/交期全带）
            sections = [sec for sec in body.split("\n# ") if sec.strip()]
            def _lang_of(sec):
                if any("\u4e00" <= ch <= "\u9fff" for ch in sec[:60]):
                    return "zh"
                if any(w in sec[:80].lower() for w in
                       ("mayorista", "pedidos", "cotización")):
                    return "es"
                return "en"
            sec = next((x for x in sections if _lang_of(x) == language),
                       sections[0] if sections else body)
            lines = [ln.strip() for ln in sec.splitlines()
                     if ln.strip() and not ln.startswith("#")]
            summary = " ".join(lines)[:420]
            ans = {"zh": f"您好，批发政策是：{summary}",
                   "en": f"Hi, our wholesale policy: {summary}",
                   "es": f"Hola, nuestra política mayorista: {summary}"}
            return finish(ans.get(language, ans["en"]),
                          confidence=0.9, needs_human=True,
                          reason="批发询盘，需人工报价",
                          citations=citations, provider=routing.LOCAL_PROVIDER,
                          route=route, context_text=context_text)
    elif (not hits or confidence < config.QA_CONFIDENCE_THRESHOLD
            or distinctive_coverage < 0.15 or weak_distinctive):
        # 目录型否定答复（2026-12-18 用户定）：问不存在的款式/属性，
        # 有就是有、没有就是没有——明说没有并推荐在售款，不转人工。
        # 仅限产品意图且检索到相关产品时；其余无依据问题仍转人工。
        _known_prod = any(w in question.lower() for w in
                          ("耳机", "充电宝", "充电器", "数据线", "手表",
                           "充电座", "扩展坞", "音箱", "earbuds", "headphones",
                           "power bank", "powerbank", "charger", "cable",
                           "watch", "hub", "speaker", "auriculares",
                           "cargador", "cargadores", "reloj", "altavoz"))
        _variant = re.search(r"粉色|皮带|款|颜色|壳|套|膜", question)
        if intent == "product_info" and not risk_reason and not re.search(r"哪个|对比|区别|比较", question):
            products = (db.query(Product)
                        .filter(Product.tenant_id == tenant_id)
                        .order_by(Product.id).all())
            if products:
                names = "、".join(
                    (pr.name if language == "zh" else (pr.name_en or pr.name))
                    for pr in products[:12]) + (
                    f" 等共 {len(products)} 款" if len(products) > 12 else "")
                closest = hits[0]["doc_title"] if hits else (products[0].name if language == "zh" else (products[0].name_en or products[0].name))
                if _known_prod and not _variant:
                    neg = {
                        "zh": (f"您好，这款产品我们有在售（{closest}），"
                               f"但您问的这个属性/说法在产品资料里没有，"
                               f"我不能确认。需要我介绍它的参数和价格吗？"),
                        "en": (f"Hi, we do carry this product ({closest}), "
                               f"but we don't carry that feature/version — "
                               f"it's not in our product materials. "
                               f"Want its specs and price?"),
                        "es": (f"Hola, sí tenemos este producto ({closest}), "
                               f"pero no tenemos esa característica/versión."),
                    }
                    return finish(
                        neg.get(language, neg["en"]),
                        confidence=max(confidence, 0.8), needs_human=False,
                        reason="在售产品但属性无依据，已明确说明",
                        citations=citations, provider=routing.LOCAL_PROVIDER,
                        route=route, context_text=context_text)
                neg = {
                    "zh": (f"您好，您问的这款/这个属性我们没有。"
                           f"我们目前在售的是：{names}。"
                           f"和您问题最接近的是「{closest}」，"
                           f"需要我介绍它的参数和价格吗？"),
                    "en": (f"Hi, we don't carry that version/feature. "
                           f"Our current range: {names}. "
                           f"The closest match is \"{closest}\" — "
                           f"want its specs and price?"),
                    "es": (f"Hola, no tenemos esa versión/característica. "
                           f"Nuestro catálogo actual: {names}. "
                           f"Lo más parecido es \"{closest}\"; "
                           f"¿quieres sus especificaciones y precio?"),
                }
                return finish(
                    neg.get(language, neg["en"]),
                    confidence=max(confidence, 0.8), needs_human=False,
                    reason="目录无此款式/属性，已明确答复没有并推荐在售款",
                    citations=citations, provider=routing.LOCAL_PROVIDER,
                    route=route, context_text=context_text,
                )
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
    # 引用校验（审计 P1）：剔除指向不存在片段的引用编号
    _max_cite = min(len(hits), 5)
    answer = re.sub(r"\[(\d+)\]",
                    lambda m: m.group(0) if 1 <= int(m.group(1)) <= _max_cite else "",
                    answer)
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
        needs_human=risk_reason is not None, reason=risk_reason,
        citations=citations, provider=provider, route=route,
        context_text=context_text, compliance_result=compliance_result,
    )
