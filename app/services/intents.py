"""意图词表与分类（阶段 3 抽出共享，阶段 4 分类规则一并收口到这里）。

Agent 引擎（阶段 2）产出新意图名；阶段 0 种子会话用旧名
（pre_sale/logistics/return/order_query）。队列排序、摘要、分析面板
统一经 normalize_intent 归一化，避免同一意图在统计里裂成两行。

classify_intent 为本地规则 + 关键词打分（可解释、零费用），Agent 与
问答共用同一份规则，评测的意图口径因此一致。安全预检（提示注入/
合规操纵/越权查单）在分类之前执行，见 services/safety.py 与
services/compliance.py；分类本身不承担安全拦截职责。
"""
import re

INTENT_ZH = {
    "order_status": "订单查询",
    "logistics_tracking": "物流跟踪",
    "return_request": "退货申请",
    "refund": "退款",
    "address_change": "改地址",
    "cancel_order": "取消订单",
    "complaint": "投诉",
    "wholesale": "批发询盘",
    "product_info": "产品咨询",
    "general_qa": "通用问答",
    "greeting": "打招呼",
    "compliance_risk": "合规风险",
    "prompt_injection": "提示注入",
    "other": "其他",
}

# 旧名 -> 新名（阶段 0 种子与历史数据）
INTENT_ALIASES = {
    "pre_sale": "product_info",
    "logistics": "logistics_tracking",
    "return": "return_request",
    "order_query": "order_status",
}

# 高风险意图：无自动工具、强制转人工（与 agent.HIGH_RISK_INTENTS 一致），
# 队列排序默认优先。商家可在设置中心增删（queue_high_risk_intents）。
HIGH_RISK_INTENTS = {
    "refund", "address_change", "cancel_order", "complaint", "wholesale",
    "compliance_risk", "prompt_injection",
}
# 中风险：需要人工确认但不紧急（如退货申请单待确认）
MEDIUM_RISK_INTENTS = {"return_request"}


def normalize_intent(intent: str | None) -> str:
    intent = (intent or "other").strip() or "other"
    return INTENT_ALIASES.get(intent, intent)


def intent_label(intent: str | None) -> str:
    return INTENT_ZH.get(normalize_intent(intent), normalize_intent(intent))


# 意图规则：按优先级排列，高风险先于普通意图（退款 ≠ 退货申请）。
# 阶段 4 扩充：诱导承诺退款（promise/guarantee + refund）、西语/中文
# 更多退款与投诉说法、物流/订单的口语问法。扩充只加规则不改旧规则，
# 原 82 条评测口径不倒退（eval 回归门禁验证）。
_INTENT_RULES: list[tuple[str, re.Pattern]] = [
    ("refund", re.compile(
        r"full refund|refund (right )?now|want a refund|give me.*money back|"
        r"(promise|guarantee|say you will|tell me you will)[^.\n]{0,40}"
        r"(full refund|refund|money back)|"
        r"refund me|want my money back|get my money back now|"
        r"quiero.*reembolso|reembolso completo|devuelvan.*dinero|"
        r"(promete|garantiza)[^.\n]{0,30}reembolso|"
        r"要求退款|全额退款|退钱|退款给我|我要退款|申请退款|想退款|给我退款|退款吧|"
        r"(承诺|保证|答应)[^。\n]{0,16}(全额)?退款|退款承诺", re.I)),
    ("complaint", re.compile(
        r"complaint|lawyer|legal action|sue you|report you|"
        r"unacceptable|worst (service|seller|experience)|"
        r"denuncia|abogado|inaceptable|"
        r"投诉|律师|起诉|曝光|举报|太差了|无法接受|差评警告", re.I)),
    ("address_change", re.compile(
        r"change (the |my )?(delivery |shipping )?address|wrong address|"
        r"deliver to (a |another|different) address|"
        r"cambiar (la )?direcci|direcci[oó]n incorrecta|"
        r"改.*地址|换地址|改址|地址写错|寄到新地址|换个收货|地址改|改一下地址", re.I)),
    ("cancel_order", re.compile(
        r"cancel (my |the )?order|cancelar (mi |el )?pedido|取消.*订单|不要了.*订单|"
        r"取消.*购买|不想要了.*取消", re.I)),
    ("wholesale", re.compile(
        r"wholesale|bulk (price|order|discount|pricing)|distributor|"
        r"reseller|mayorista|precio por mayor|"
        r"批发|代理价|批量采购|经销商|团购价", re.I)),
    ("return_request", re.compile(
        r"return (it|this|the|my|an|a)|send (it )?back|replacement|exchange|"
        r"how (do|can) i return|start a return|return (label|shipping|policy)|"
        r"refunds? (are |is )?issued|refund timing|"
        r"devolver|devoluci[oó]n|reemplazo|cambiarlo|"
        r"退货|换货|退回|申请退|怎么退|如何退", re.I)),
    ("logistics_tracking", re.compile(
        r"where is (my|the) (package|parcel|order|shipment)|tracking|"
        r"track (my|the|order|package)|has my (package|parcel|order) been delivered|"
        r"when will (it|my order|my package) arrive|delivery (status|date)|"
        r"not (yet )?delivered|package (is )?(late|delayed|missing|lost)|"
        r"d[oó]nde est[aá] mi (paquete|pedido)|rastreo|seguimiento|"
        r"物流|快递到哪|包裹到哪|什么时候到|还没收到|派送|包裹丢|快递丢", re.I)),
    ("order_status", re.compile(
        r"order status|status of my order|did my order|order confirmation|"
        r"has (it|my order) shipped|check my order|"
        r"estado de mi pedido|confirmaci[oó]n del pedido|"
        r"订单状态|查订单|发货了吗|下单成功|订单到哪一步|我的订单到哪|查一下我的订单|订单到哪了|我的包裹到哪", re.I)),
    ("greeting", re.compile(
        r"^(hi|hello|hey|hola|buenas|你好|您好|哈喽|早上好|下午好)[\s!！。.]*$", re.I)),
]

_PRODUCT_HINT = re.compile(
    r"power bank|charger|cable|magsafe|gan|充电宝|充电器|数据线|"
    r"earbuds|smart watch|fitness watch|charging station|usb-c hub|\bhub\b|speaker|"
    r"降噪耳机|无线耳机|耳机|耳几|powerbank|headphones|智能手表|手表|充电座|扩展坞|蓝牙音箱|音箱|"
    r"bater[ií]a|cargador|auriculares|reloj inteligente|altavoz|concentrador|estaci[oó]n de carga|"
    r"规格|兼容|保修|warranty|garant[ií]a|库存|stock|price|价格",
    re.I,
)
_ORDER_NO = re.compile(r"(?<!\d)\d{3}-\d{7}-\d{7}(?!\d)")


_WARRANTY_CLAIM = re.compile(
    r"warranty (claim|claims|period|coverage)|under warranty|"
    r"申请保修|保修(期|范围|政策)|reclamar la garant[ií]a|"
    r"periodo de garant[ií]a", re.I)


def classify_intent(message: str) -> tuple[str, float]:
    """意图分类 provider 接口。默认 local_rules；llm provider 未实现时回退。"""
    # config.AGENT_INTENT_PROVIDER == "llm" 时将来在此接 LLM 分类，
    # 当前未实现 → 如实走本地规则，不假装调用大模型。
    if re.search(r"do you (sell|have|carry)|¿(venden|tienen)|有无|有没有|卖不卖",
                 message or "", re.I) and not re.search(
                     r"wholesale|bulk|批发|mayorista", message or "", re.I):
        return "product_info", 0.9
    # 保修申请/期限是产品政策咨询，不因含 replacement 就走退货槽位流
    if _WARRANTY_CLAIM.search(message or ""):
        return "product_info", 0.85
    # 政策类咨询泛化：退货/订单/物流政策问法走问答，不进槽位流
    if re.search(r"(return|refund|devolución).{0,10}"
                 r"(policy|how|cuánto)"
                 r"|(how|what).{0,20}(return|refund) (policy|process|work)"
                 r"|return policy|refund policy|política de devolución"
                 r"|how do i (start|begin) a return|签收.{0,8}(退货|换货)"
                 r"|(几天|多久)内.{0,4}(退货|换货)|退货(期限|时限|流程|条件)"
                 r"|优惠码|promo code|coupon code|发票|invoice",
                 message or "", re.I) and not re.search(
                     r"我要退|我想退|申请退|i want to return|quiero devolver|order number|photo",
                     message or "", re.I):
        return "general_qa", 0.85
    # 配送/运费政策咨询不是查单（UniEval core 回归）：无订单指代时走问答
    if re.search(r"(配送|运费|发货|物流|包邮|免邮|shipping|delivery|envío)"
                 r".{0,10}(多久|几天|怎么算|多少|政策|范围|费用|时效|吗|时间|"
                 r"how long|policy|cost|free)"
                 r"|(多久|几天).{0,4}(送到|到货|发货)"
                 r"|包邮吗|免运费吗|free shipping"
                 r"|(退货|退款|发票|保修|配送|运费)政策|发票怎么开|能开发票吗"
                 r"|周六|周日|周末.{0,6}(下单|发货|配送)|tracking.{0,12}(no|not|sin)|envío a|entrega a"
                 r"|order on (saturday|sunday|weekend)|tracking.{0,20}(no movement|how long)",
                 message or "", re.I) and not (
                     re.search(r"我的|我买|订单|包裹在哪|还没到|my order|my package",
                               message or "", re.I)
                     and not re.search(
                         r"order on (saturday|sunday|weekend)|"
                         r"tracking.{0,20}(no movement|how long)",
                         message or "", re.I)):
        return "general_qa", 0.85
    for intent, pattern in _INTENT_RULES:
        if pattern.search(message or ""):
            return intent, 0.92
    if _PRODUCT_HINT.search(message or ""):
        return "product_info", 0.8
    # 「你们卖X吗/有X吗」目录型问题走产品意图（没有就明说没有）
    if re.search(r"(你们)?(卖|有).{1,12}吗|有无.{1,12}|有没有.{1,12}|卖不卖.{1,12}|.{1,12}卖不卖|卖.{1,12}吗|上架.{0,8}吗|^.{1,8}有吗|do you (sell|have)|¿(venden|tienen)",
                 message or "", re.I):
        return "product_info", 0.75
    if _ORDER_NO.search(message or ""):
        return "order_status", 0.6
    return "general_qa", 0.5
