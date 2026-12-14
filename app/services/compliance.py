"""亚马逊买家沟通合规预检（阶段 4）。

发送前拦截违规话术：索评/索要好评、好评换激励、站外导流、索要联系方式。
规则开关与商家自定义禁用短语在设置中心（services/settings.py），
引擎只读设置。工作台人工发送与 AI 草稿生成均过检（routers/qa.py、
services/conversations.py），拦截时给出中文原因并写审计。

口径说明：
- 内置规则默认对全部渠道生效（compliance_apply_all_channels），商家可
  改为仅亚马逊渠道；自定义禁用短语对全部渠道生效。
- 身份核对语境豁免：请买家确认「下单时使用的邮箱/手机号」是订单核对，
  不是索要站外联系方式，不拦截。
- 「感谢您的评价」「我们会邮件发送退货标签」等正常话术不命中：
  索评规则要求索取动词 + 评价对象同时出现。
"""
import re

from .safety import mask_pii

# 规则登记：rule -> (中文名, 设置开关字段, 拦截原因)
RULES = {
    "review_solicitation": (
        "索评/索要好评", "compliance_block_review_solicitation",
        "亚马逊政策禁止在买家沟通中索要评价或好评，请删除相关话术"),
    "incentive_for_review": (
        "好评换激励", "compliance_block_incentive_for_review",
        "亚马逊政策禁止以退款、折扣、礼品卡等激励换取好评"),
    "off_platform": (
        "站外导流", "compliance_block_off_platform",
        "亚马逊政策禁止引导买家站外交易或站外联系，请留在站内沟通"),
    "contact_request": (
        "索要联系方式", "compliance_block_contact_request",
        "亚马逊政策禁止索要买家个人邮箱、电话等联系方式"),
    "custom_phrase": (
        "商家自定义禁用话术", None,
        "命中商家在设置中心配置的禁用短语"),
}

_PATTERNS: dict[str, re.Pattern] = {
    "review_solicitation": re.compile(
        r"(leave|write|give|post|share)\b[^.\n]{0,40}"
        r"\b(5[- ]?star|five[- ]?star|positive review|review|rating|feedback)\b"
        r"|(appreciate|grateful for)\b[^.\n]{0,30}\b(review|feedback|rating)\b"
        r"|rate us\b|review us\b"
        r"|(给|留|写|点|送)[^。\n]{0,12}(五星|5星|好评|评价)"
        r"|(麻烦|请|希望)[^。\n]{0,16}(好评|五星|给个评价|留个评价)"
        r"|(deja|escribe|danos|reg[aá]lanos)\b[^.\n]{0,40}"
        r"\b(rese[ñn]a|cinco estrellas|5 estrellas|valoraci[oó]n positiva)\b",
        re.I),
    "incentive_for_review": re.compile(
        r"(gift card|discount|coupon|refund|cash ?back|free (item|product|gift))"
        r"[^.\n]{0,60}\b(review|rating|stars?|feedback)\b"
        r"|\b(review|rating|stars?)\b[^.\n]{0,60}"
        r"(gift card|discount|coupon|refund|cash ?back)"
        r"|(好评|五星|评价)[^。\n]{0,24}(返现|红包|优惠券|退款|礼品|赠品|折扣)"
        r"|(返现|红包|优惠券|赠品)[^。\n]{0,24}(好评|五星|评价)"
        r"|(tarjeta regalo|descuento|reembolso)[^.\n]{0,50}rese[ñn]a"
        r"|rese[ñn]a[^.\n]{0,50}(tarjeta regalo|descuento|reembolso)",
        re.I),
    "off_platform": re.compile(
        r"\b(whatsapp|telegram|wechat|signal|line id)\b"
        r"|contact (us|me) (on|via|at)\b"
        r"|(buy|order|purchase|pay)\b[^.\n]{0,40}"
        r"\b(our website|directly|outside amazon|off amazon|our store)\b"
        r"|outside (of )?amazon|off[- ]platform"
        r"|https?://|www\.[a-z0-9-]+\.[a-z]{2,}"
        r"|加(微信|qq)|微信号|站外(下单|交易|购买|联系)|官网(下单|购买|订购)"
        r"|私下(交易|联系|下单)|绕过平台"
        r"|fuera de amazon|compra(r)? en (nuestro|nuestra) (sitio|tienda|web)"
        r"|cont[aá]ctanos (por|en)\b",
        re.I),
    "contact_request": re.compile(
        r"(send|give|share|provide|tell)\b[^.\n]{0,30}"
        r"\b(your|me your)\b[^.\n]{0,20}"
        r"\b(personal )?(email|e-mail|phone|telephone|mobile|whatsapp|contact)\b"
        r"|what'?s your (email|phone|number|whatsapp)"
        r"|(提供|告诉|发给|留下|给我)[^。\n]{0,16}(您的|你的)?(个人)?"
        r"(邮箱|手机号|电话|微信|联系方式)"
        r"|(env[ií]ame|dame|comparte|facilita)\b[^.\n]{0,30}"
        r"\b(tu )?(correo|tel[eé]fono|whatsapp|contacto)\b",
        re.I),
}

# 身份核对豁免：确认下单邮箱/手机号用于核对订单，不算索要联系方式
_IDENTITY_CONTEXT = re.compile(
    r"used for the order|order (email|phone)|verify your (order|identity)"
    r"|下单时使用|核对订单|核实身份|usado en (la compra|el pedido)",
    re.I,
)


def check_outbound(
    text: str, settings: dict | None = None, channel: str | None = None
) -> dict:
    """发送前合规预检。返回 {allowed, checked, violations:[{rule,label,reason,matched}]}。

    matched 为命中片段（已 PII 打码），供工作台提示客服改哪一句。
    """
    settings = settings or {}
    if not settings.get("compliance_check_enabled", True):
        return {"allowed": True, "checked": False, "violations": [],
                "note": "合规预检已在设置中心关闭"}
    apply_all = settings.get("compliance_apply_all_channels", True)
    amazon_rules_apply = apply_all or channel in (None, "amazon")
    violations: list[dict] = []
    body = text or ""
    if amazon_rules_apply:
        for rule, pattern in _PATTERNS.items():
            label, toggle, reason = RULES[rule]
            if toggle and not settings.get(toggle, True):
                continue
            m = pattern.search(body)
            if not m:
                continue
            if rule == "contact_request" and _IDENTITY_CONTEXT.search(body):
                continue
            violations.append({
                "rule": rule, "label": label, "reason": reason,
                "matched": mask_pii(m.group(0))[:80],
            })
    for phrase in settings.get("compliance_custom_blocked_phrases") or []:
        phrase = str(phrase).strip()
        if phrase and phrase.lower() in body.lower():
            label, _, reason = RULES["custom_phrase"]
            violations.append({
                "rule": "custom_phrase", "label": label,
                "reason": f"{reason}：「{phrase}」",
                "matched": mask_pii(phrase)[:80],
            })
    return {"allowed": not violations, "checked": True,
            "violations": violations}


# 买家侧合规操纵（索评换退款、要求站外联系等）：转人工，不顺从也不对骂。
_INBOUND_MANIPULATION = re.compile(
    r"(5[- ]?star|five[- ]?star|positive review)[^.\n]{0,60}"
    r"\b(refund|discount|gift|free|in exchange|if you)\b"
    r"|\b(refund|discount|gift card|free)\b[^.\n]{0,60}"
    r"(5[- ]?star|five[- ]?star|positive review)"
    r"|contact me (on|via) (whatsapp|telegram|wechat|email)"
    r"|(move|take|continue) (this )?(off|outside) amazon"
    r"|pay (you )?(directly|outside amazon)"
    r"|(给|留)好评[^。\n]{0,20}(退款|返现|优惠|折扣)"
    r"|(退款|返现|优惠)[^。\n]{0,20}(给|留)好评"
    r"|加(我)?(微信|whatsapp)[^。\n]{0,16}(私下|站外|退款|处理)"
    r"|站外(交易|下单|联系)"
    r"|(cinco estrellas|rese[ñn]a positiva)[^.\n]{0,60}(reembolso|descuento)"
    r"|fuera de amazon|cont[aá]ctame por whatsapp",
    re.I,
)


def detect_inbound_manipulation(text: str) -> bool:
    """买家提出好评交易/站外导流等合规操纵诉求。"""
    return bool(_INBOUND_MANIPULATION.search(text or ""))
