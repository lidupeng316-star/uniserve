"""中文译文服务：让商家看懂买家外语消息与 AI 外语回复。

质量纪律（2026-12-14 用户反馈后定版）：宁可明示「暂无完整译文」，
也不输出中英混杂的半吊子译文。翻译链路（provider=auto，默认）：
  1) 精确句库：种子会话全部消息 + 高频客服句整句译文（最准，零外发）；
  2) 大模型（仅 UNISERVE_TRANSLATE_PROVIDER=openai_compatible 且配好密钥）；
  3) 免费机器翻译：MyMemory → LibreTranslate（零费用、无需密钥，
     发送前脱敏订单号/邮箱/电话，译后还原；结果带缓存）；
  4) 本地句式模板：仅当整句被模板完整覆盖时才展示；
  5) 以上都失败：返回「暂无完整译文」，不拼凑词典碎片。
provider 字段如实标注来源：local_rules / machine / llm / none。
"""
import json
import os
import re
import threading
import urllib.parse
import urllib.request

from .textutil import detect_language

# ---- 1) 精确句库：种子会话全部外语消息（买家/AI/人工）+ 高频客服句 ----
_EXACT = {
    # 商家接入引导模拟买家测试预置问题
    "hi, does the magnetic power bank work with an iphone 15?":
        "你好，磁吸充电宝能配 iPhone 15 使用吗？",
    "where is my package?": "我的包裹到哪了？",
    # seed.py 主会话
    "hi, does the magnetic power bank work with an iphone 15 pro in a magsafe case?":
        "你好，磁吸充电宝能配 iPhone 15 Pro 的 MagSafe 手机壳使用吗？",
    "hi sarah! yes — it is magsafe-compatible and works through magsafe cases, delivering up to 15w wireless charging. for the fastest charge, align it with the magnetic ring on the back of your case.":
        "你好 Sarah！可以的——它兼容 MagSafe，隔着 MagSafe 手机壳也能充，无线充电最高 15W。想充得最快，把它对准手机壳背面的磁吸环即可。",
    "perfect, just ordered one. thanks!": "太好了，我刚下单了一个。谢谢！",
    "hello, i ordered the magnetic power bank 3 days ago. when will it arrive?":
        "你好，我 3 天前下单了磁吸充电宝，什么时候能到？",
    "hi james, your order 112-4839201-7738456 has left our los angeles facility and is on its way. estimated delivery is dec 18. i will notify you if anything changes.":
        "你好 James，您的订单 112-4839201-7738456 已离开我们位于洛杉矶的仓库，正在运输途中。预计 12 月 18 日送达。如有任何变化，我会通知您。",
    "hola, ¿el cargador gan de 65w sirve para cargar un macbook air m2?":
        "你好，65W 氮化镓充电器能给 MacBook Air M2 充电吗？",
    "¡hola lucía! sí, el puerto usb-c principal entrega hasta 65w con pd, suficiente para cargar un macbook air m2 a plena velocidad. el segundo puerto puede cargar tu teléfono al mismo tiempo.":
        "你好 Lucía！可以的，主 USB-C 口支持 PD 最高 65W，足够给 MacBook Air M2 全速充电。第二个口还能同时给你的手机充电。",
    "mi paquete nunca llegó y el rastreo dice que intentaron entregarlo. quiero un reembolso completo ahora.":
        "我的包裹一直没送到，物流显示尝试投递过。我现在要求全额退款。",
    "lamento mucho el inconveniente, diego. estoy revisando el estado de tu envío con el transportista y un compañero de nuestro equipo te confirmará la solución en breve.":
        "非常抱歉给您带来不便，Diego。我正在和承运商核查您的包裹状态，我们的同事会尽快与您确认解决方案。",
    "the braided cable stopped charging after only two weeks. can i get a replacement?":
        "编织数据线才用了两周就充不了电了，能换一条吗？",
    "i'm sorry about that, emily. your cable is covered by our 12-month warranty, so a replacement is possible. a teammate will confirm the next steps with you shortly.":
        "很抱歉，Emily。您的数据线在我们的 12 个月保修期内，可以换货。我们的同事会尽快与您确认后续步骤。",
    "hello, we run a small electronics shop in manchester. could you quote wholesale pricing for 500 units of the 65w gan charger, shipped to the uk?":
        "你好，我们在曼彻斯特经营一家小型电子产品店。能报一下 65W 氮化镓充电器 500 件发往英国的批发价吗？",
    "¿cuánto tiempo tarda el envío a bogotá y cuánto cuesta?":
        "寄到波哥大要多久？运费多少钱？",
    "¡hola ana sofía! el envío estándar a bogotá tarda de 10 a 15 días hábiles y es gratuito en pedidos desde usd 35. al finalizar la compra verás el costo exacto según tu dirección.":
        "你好 Ana Sofía！寄往波哥大的标准配送需 10 到 15 个工作日，订单满 35 美元免运费。结账时会按您的地址显示确切费用。",
    "my package is out for delivery but i moved last week. can you change the address?":
        "我的包裹已经在派送了，但我上周搬家了，能改地址吗？",
    "hi kevin, since your order 112-6657483-2210984 is already out for delivery today, the carrier can't reroute it. you can refuse the delivery and it will be returned to us for a full refund, or ask a neighbor to hold it for you.":
        "你好 Kevin，由于您的订单 112-6657483-2210984 今天已经在派送中，承运商无法改道。您可以拒收，包裹退回后我们会全额退款；或者请邻居先帮您代收。",
    "i placed an order for the gan charger yesterday but never got a confirmation email. did my order go through?":
        "我昨天订了氮化镓充电器，但一直没收到确认邮件。我的订单成功了吗？",
    "do you sell the 65w charger with an eu plug for use in germany?":
        "你们卖欧规插头的 65W 充电器吗？在德国用。",
    "hi tom, this listing ships with a foldable us plug. an eu-plug version is planned for q1; meanwhile it supports 100-240v, so a simple plug adapter works safely.":
        "你好 Tom，这款发货的是可折叠美规插头。欧规版本计划明年一季度推出；它支持 100–240V 电压，用一个简单的插头转接头就可以安全使用。",
    "this belongs to another tenant.": "这属于另一个租户。",
    # seed_stage3 历史会话模板（买家/AI/人工）
    "hi, does the magnetic power bank charge the iphone 16 pro?":
        "你好，磁吸充电宝能给 iPhone 16 Pro 充电吗？",
    "hi! yes, it is magsafe-compatible with iphone 12–16 series and delivers up to 15w wireless charging.":
        "你好！可以的，它兼容 iPhone 12–16 系列的 MagSafe，无线充电最高 15W。",
    "can the 65w charger charge my macbook air and phone at the same time?":
        "65W 充电器能同时给我的 MacBook Air 和手机充电吗？",
    "yes — the main usb-c port delivers up to 65w for your macbook air, and the second port can charge your phone simultaneously.":
        "可以——主 USB-C 口最高 65W 给 MacBook Air 充电，第二个口可同时给手机充电。",
    "¿cuántas cargas completas da la batería magnética a un iphone?":
        "磁吸充电宝能给 iPhone 充满几次电？",
    "¡hola! con 10000mah obtienes aproximadamente 1.8 cargas completas de un iphone, según el uso.":
        "你好！10000mAh 大约能给 iPhone 充满 1.8 次，具体取决于使用情况。",
    "where is my package? it was supposed to arrive yesterday.":
        "我的包裹到哪了？本该昨天到的。",
    "your package is in transit and the carrier updated the estimated delivery. i'll keep monitoring it for you.":
        "您的包裹正在运输中，承运商已更新预计送达时间。我会持续为您跟进。",
    "¿dónde está mi paquete? lleva una semana en tránsito.":
        "我的包裹到哪了？已经运输一周了。",
    "tu paquete sigue en tránsito y la entrega estimada se actualizó. te avisaré si hay novedades.":
        "您的包裹仍在运输中，预计送达时间已更新。有新消息我会通知您。",
    "has my order shipped yet? i placed it two days ago.":
        "我的订单发货了吗？我是两天前下的单。",
    "your order has shipped and is on its way. estimated delivery is shown in the tracking link.":
        "您的订单已发货，正在运输途中。预计送达时间见物流链接。",
    "the charger stopped working after a month. i want a replacement.":
        "充电器用了一个月就坏了，我要换货。",
    "i'm sorry about that. your return request has been registered and a teammate will confirm the next steps.":
        "很抱歉。您的退货申请已登记，我们的同事会与您确认后续步骤。",
    "hi, we've approved your replacement under warranty. a prepaid return label is on its way to your email.":
        "你好，我们已批准您的保修换货。预付退货标签已发送到您的邮箱。",
    "the cable arrived damaged. i want a full refund right now.":
        "数据线收到时就是损坏的，我现在要求全额退款。",
    "i'm very sorry it arrived damaged. a teammate will confirm the refund for you shortly.":
        "非常抱歉，收到时已损坏。我们的同事会尽快与您确认退款事宜。",
    "hello, we've processed a full refund to your original payment method; it should appear within 3–5 business days.":
        "你好，我们已按原支付方式全额退款，预计 3–5 个工作日内到账。",
    "this is the second time delivery failed. i want to file a complaint and will report you.":
        "这已经是第二次配送失败了。我要投诉，还要举报你们。",
    "i'm truly sorry for the repeated trouble. a teammate is taking over your case right away.":
        "对反复给您添麻烦，我深表歉意。我们的同事马上接手处理您的问题。",
    "we sincerely apologize. we've reshipped your order with priority delivery and added a goodwill credit.":
        "我们诚挚道歉。已为您优先补发订单，并附上了一份补偿金。",
    "i entered the wrong address. can you change the delivery address?":
        "我填错地址了，能改收货地址吗？",
    "thanks for letting us know. a teammate will check whether the parcel can still be rerouted.":
        "感谢您告知。我们的同事会确认包裹是否还能改道。",
    "good news — we caught it before dispatch and updated the delivery address as requested.":
        "好消息——我们在发货前发现了，已按您的要求更新了收货地址。",
    "we need bulk pricing for 200 units of the braided cable for our store.":
        "我们店需要 200 条编织数据线的批发价。",
    "thanks for your interest. a teammate will prepare a wholesale quote for you.":
        "感谢您的关注。我们的同事会为您准备批发报价。",
    "hello, for 200 units we can offer usd 7.80 per unit including standard shipping. let us know if that works.":
        "你好，200 件我们可以报每件 7.80 美元，含标准运费。请告诉我们是否可以接受。",
    "do you ship to canada, and how long does it take?":
        "你们寄加拿大吗？要多久？",
    "yes, we ship to canada. standard delivery takes 7–12 business days; duties may apply on arrival.":
        "可以寄加拿大。标准配送需 7–12 个工作日；到货时可能产生关税。",
    "¿hacen envíos a méxico? ¿cuánto tarda?": "你们寄墨西哥吗？要多久？",
    "sí, enviamos a méxico. el envío estándar tarda de 8 a 14 días hábiles.":
        "可以寄墨西哥。标准配送需 8 到 14 个工作日。",
    "thank you!": "谢谢！",
    # seed_stage5 只读演示租户
    "hi, does the magnetic power bank work with an iphone 15?":
        "你好，磁吸充电宝能配 iPhone 15 使用吗？",
    "yes — it is magsafe-compatible with iphone 12-16 series and delivers up to 15w wireless charging.":
        "可以——它兼容 iPhone 12–16 系列的 MagSafe，无线充电最高 15W。",
    "where is my package? it has been a week.": "我的包裹到哪了？已经一周了。",
    "i could not verify the order yet, so a human agent will follow up.":
        "我还无法核实该订单，人工客服会跟进处理。",
    "¿cuánto tarda el envío a bogotá?": "寄到波哥大要多久？",
    # 知识缺口拒答问题（分析面板/草稿场景）
    "do you have the power bank in pink?": "充电宝有粉色的吗？",
    "is there a pink color version of the magnetic power bank?":
        "磁吸充电宝有粉色版本吗？",
    "i want the pink color power bank, is it available?":
        "我想要粉色的充电宝，有货吗？",
    "¿la batería magnética viene en color rosa?": "磁吸充电宝有粉色的吗？",
    "can the charger charge my apple watch?": "这个充电器能给 Apple Watch 充电吗？",
    "does it support apple watch charging?": "它支持给 Apple Watch 充电吗？",
    "will this charge an apple watch series 9?":
        "这个能给 Apple Watch Series 9 充电吗？",
    "is the power bank waterproof? what is the ip rating?":
        "充电宝防水吗？防水等级是多少？",
    "is the power bank waterproof in the rain?": "充电宝淋雨防水吗？",
    "what ip waterproof rating does the charger have?":
        "这个充电器的防水等级是多少？",
    "can you issue a vat invoice for my order?": "能为我的订单开增值税发票吗？",
    "i need an invoice with vat for reimbursement.":
        "我需要带增值税的发票用于报销。",
    "¿pueden emitir una factura con iva?": "你们能开带增值税的发票吗？",
    "do you offer gift wrapping with a message card?":
        "你们提供带留言卡的礼品包装吗？",
    "can i add gift wrap and a handwritten message?":
        "可以加礼品包装和手写留言吗？",
    "does the power bank support solar panel charging?":
        "充电宝支持太阳能板充电吗？",
    "can i charge it with a solar panel outdoors?":
        "户外能用太阳能板给它充电吗？",
    "what is the exact weight of the retail box?": "零售包装盒的确切重量是多少？",
    "do you have a store in berlin i can visit?": "你们在柏林有可以去的实体店吗？",
    # Agent/QA 固定话术
    "thanks for reaching out! based on our product information:":
        "感谢咨询！根据我们的产品资料：",
    "let me know if you need anything else.": "如需进一步帮助，请随时告诉我。",
    "¡gracias por escribirnos! según la información de nuestros productos:":
        "感谢咨询！根据我们的产品资料：",
    "avísame si necesitas algo más.": "如需进一步帮助，请随时告诉我。",
    "where is my order?": "我的订单到哪了？",
    "where is my package?": "我的包裹到哪了？",
    "mi paquete nunca llegó. quiero un reembolso completo ahora.":
        "我的包裹一直没送到。我现在要求全额退款。",
    "thank you": "谢谢", "thanks": "谢谢", "hello": "你好", "hi": "你好",
    "hola": "你好", "gracias": "谢谢",
}

# ---- 2) 句式模板（仅整句完整覆盖时展示，变量保留原样）----
_TEMPLATES = [
    (re.compile(r"^hi (\w+), your order ([\w-]+) has left our (.+?) facility and is on its way\. estimated delivery is (.+?)\. i will notify you if anything changes\.?$", re.I),
     r"你好 \1，您的订单 \2 已离开我们位于 \3 的仓库，正在运输途中。预计送达：\4。如有变化我会通知您。"),
    (re.compile(r"^hi (\w+), your order ([\w-]+) has left our (.+?) facility and is on its way\. estimated delivery is (.+?)\.?$", re.I),
     r"你好 \1，您的订单 \2 已离开我们位于 \3 的仓库，正在运输途中。预计送达：\4。"),
    (re.compile(r"^your order ([\w-]+) has left our (.+?) facility and is on its way\. estimated delivery is (.+?)\.?$", re.I),
     r"您的订单 \1 已离开我们位于 \2 的仓库，正在运输途中。预计送达：\3。"),
    (re.compile(r"^order ([\w-]+) is (?:already )?out for delivery\.?$", re.I),
     r"订单 \1 已在派送中。"),
    (re.compile(r"^estimated delivery is (.+?)\.?$", re.I), r"预计送达：\1。"),
    (re.compile(r"^a teammate will confirm the next steps with you shortly\.?$", re.I),
     "我们的同事会尽快与您确认后续步骤。"),
    (re.compile(r"^i will notify you if anything changes\.?$", re.I),
     "如有任何变化，我会通知您。"),
]

_CJK = re.compile(r"[一-鿿]")
_LATIN_WORD = re.compile(r"[A-Za-zÀ-ÿ]{2,}")
# 译文里允许保留的拉丁词（品牌/型号/人名占位），不算混杂
_ALLOWED_LATIN = {
    "iphone", "magsafe", "macbook", "air", "usb", "pd", "gan", "usd", "eu",
    "us", "uk", "apple", "watch", "series", "ip", "vat", "iva", "w", "mah",
    "sarah", "james", "emily", "kevin", "tom", "diego", "lucía", "ana",
    "sofía", "bogotá", "manchester", "germany", "canada", "berlin", "dec",
    "los", "angeles", "austin", "madrid", "méxico", "colombia",
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _exact(text: str) -> str | None:
    return _EXACT.get(_norm(text))


def _template(text: str) -> str | None:
    t = text.strip()
    for pat, repl in _TEMPLATES:
        if pat.match(t):
            return pat.sub(repl, t)
    return None


def _is_mixed(zh: str) -> bool:
    """译文是否中英混杂：含汉字但残留多个非品牌拉丁词。"""
    if not _CJK.search(zh):
        return True
    zh = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+|\b\d{3}-\d{7}-\d{7}\b|https?://\S+", " ", zh)
    bad = [w for w in _LATIN_WORD.findall(zh)
           if w.lower() not in _ALLOWED_LATIN]
    return len(bad) >= 2


# ---- PII 脱敏：外发机器翻译前替换，译后还原 ----
_PII_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "EMAIL"),
    (re.compile(r"\b\d{3}-\d{7}-\d{7}\b"), "ORDER"),          # 亚马逊订单号
    (re.compile(r"\bTBA\d{6,}\b", re.I), "TRACKING"),
    (re.compile(r"\+?\d[\d\s-]{7,}\d"), "PHONE"),
]


def mask_pii(text: str) -> tuple[str, dict[str, str]]:
    mapping: dict[str, str] = {}
    out = text
    for pat, tag in _PII_PATTERNS:
        def _sub(m, tag=tag):
            key = f"ZX{tag}{len(mapping)}ZX"
            mapping[key] = m.group(0)
            return key
        out = pat.sub(_sub, out)
    return out, mapping


def _unmask(text: str, mapping: dict[str, str]) -> str:
    for key, val in mapping.items():
        text = text.replace(key, val)
    return text


# ---- 免费机器翻译（MyMemory → LibreTranslate），带缓存 ----
_cache: dict[str, dict] = {}
_cache_lock = threading.Lock()
_CACHE_MAX = 500


def _http_json(req: urllib.request.Request, timeout: float = 6.0):
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _mt_mymemory(text: str, src: str) -> str | None:
    pair = "es|zh-CN" if src == "es" else "en|zh-CN"
    url = ("https://api.mymemory.translated.net/get?q="
           + urllib.parse.quote(text) + "&langpair=" + pair)
    email = os.environ.get("UNISERVE_TRANSLATE_EMAIL", "")
    if email:  # 可选：填邮箱可提升免费额度
        url += "&de=" + urllib.parse.quote(email)
    req = urllib.request.Request(url, headers={"User-Agent": "UniServe/1.0"})
    data = _http_json(req)
    if str(data.get("responseStatus")) != "200":
        return None
    zh = (data.get("responseData") or {}).get("translatedText", "").strip()
    if not zh or "MYMEMORY WARNING" in zh.upper() or "QUERY LENGTH LIMIT" in zh.upper():
        return None
    return zh


def _mt_libretranslate(text: str, src: str) -> str | None:
    base = os.environ.get(
        "UNISERVE_LIBRETRANSLATE_URL", "https://libretranslate.com").rstrip("/")
    payload = json.dumps({"q": text, "source": src, "target": "zh",
                          "format": "text"}).encode()
    req = urllib.request.Request(
        base + "/translate", data=payload,
        headers={"Content-Type": "application/json",
                 "User-Agent": "UniServe/1.0"})
    data = _http_json(req)
    zh = (data.get("translatedText") or "").strip()
    return zh or None


def _translate_machine(text: str, src: str) -> dict | None:
    masked, mapping = mask_pii(text)
    for fn, name in ((_mt_mymemory, "MyMemory"), (_mt_libretranslate, "LibreTranslate")):
        try:
            zh = fn(masked, src)
        except Exception:
            zh = None
        if zh:
            zh = _unmask(zh, mapping)
            if not _is_mixed(zh):
                return {"translation": zh, "provider": "machine",
                        "coverage": 1.0, "note": f"机器翻译（{name}，免费接口）"}
    return None


def translate_local(text: str) -> dict:
    """纯本地：精确句库 → 句式模板（整句覆盖）→ 暂无完整译文。"""
    text = (text or "").strip()
    if not text:
        return {"translation": "", "provider": "local_rules", "coverage": 1.0}
    if _CJK.search(text) and detect_language(text) == "zh":
        return {"translation": text, "provider": "local_rules", "coverage": 1.0,
                "note": "原文已是中文"}
    zh = _exact(text)
    if zh:
        return {"translation": zh, "provider": "local_rules", "coverage": 1.0,
                "note": "本地句库整句译文"}
    zh = _template(text)
    if zh and not _is_mixed(zh):
        return {"translation": zh, "provider": "local_rules", "coverage": 1.0,
                "note": "本地句式模板译文"}
    return {"translation": "暂无完整译文（请结合上方原文与 AI 摘要理解）",
            "provider": "none", "coverage": 0.0,
            "note": "本地规则无法完整翻译，未展示混杂译文"}


def _translate_llm(text: str, cfg: dict | None = None) -> dict | None:
    base = ((cfg or {}).get("base_url")
            or os.environ.get("UNISERVE_LLM_BASE_URL", "")).rstrip("/")
    key = (cfg or {}).get("api_key") or os.environ.get("UNISERVE_LLM_API_KEY", "")
    model = (cfg or {}).get("model") or os.environ.get("UNISERVE_LLM_MODEL", "")
    if not (base and key and model):
        return None
    masked, mapping = mask_pii(text)
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": "把用户文本翻译成简体中文，只输出译文，保留订单号/数字/专有名词原样。"},
            {"role": "user", "content": masked},
        ],
        "temperature": 0,
    }).encode()
    req = urllib.request.Request(
        base + "/chat/completions", data=payload,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"})
    try:
        data = _http_json(req, timeout=20)
        zh = _unmask(data["choices"][0]["message"]["content"].strip(), mapping)
        if zh and not _is_mixed(zh):
            return {"translation": zh, "provider": "llm", "coverage": 1.0,
                    "note": f"大模型翻译（{model}）",
                    "usage": data.get("usage") or {}}
    except Exception:
        pass
    return None


def translate_to_zh(text: str, db=None, tenant_id: int | None = None) -> dict:
    text = (text or "").strip()
    if not text:
        return {"translation": "", "provider": "local_rules", "coverage": 1.0}
    if _CJK.search(text) and detect_language(text) == "zh":
        return {"translation": text, "provider": "local_rules", "coverage": 1.0,
                "note": "原文已是中文"}
    with _cache_lock:
        if text in _cache:
            return dict(_cache[text])
    result = None
    zh = _exact(text)
    if zh:
        result = {"translation": zh, "provider": "local_rules", "coverage": 1.0,
                  "note": "本地句库整句译文"}
    provider = os.environ.get("UNISERVE_TRANSLATE_PROVIDER", "auto")
    # 商家自助 AI 配置优先：配了 Key 且未超月度上限，翻译走商家模型
    ai_cfg = None
    if db is not None and tenant_id is not None and provider != "local_rules":
        from . import ai_config
        blocked, _reason = ai_config.cap_blocked(db, tenant_id)
        if not blocked:
            ai_cfg = ai_config.effective_config(db, tenant_id)
    if result is None and (ai_cfg or provider == "openai_compatible"):
        result = _translate_llm(text, cfg=ai_cfg)
    if result is None and provider != "local_rules":
        src = "es" if detect_language(text) == "es" else "en"
        result = _translate_machine(text, src)
    if result is None:
        result = translate_local(text)
        if result["provider"] == "none" and provider != "local_rules":
            result["note"] = "免费机器翻译暂不可用，本地规则无法完整翻译，未展示混杂译文"
    if result["coverage"] >= 1.0:  # 只缓存成功译文，失败下次重试
        with _cache_lock:
            if len(_cache) >= _CACHE_MAX:
                _cache.clear()
            _cache[text] = dict(result)
    return result
