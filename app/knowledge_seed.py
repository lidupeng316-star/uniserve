"""种子知识：示例店铺 3 个产品 + FAQ + 退换货/物流/保修政策（中英西）。

内容与 seed.py 的产品规格、价格、保修期保持一致；价格/库存等动态数据
不进知识库（阶段 2 走工具查询），这里只放稳定事实。
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import KnowledgeDoc, Tenant
from .services import knowledge

DOCS: list[dict] = [
    {
        "title": "磁吸充电宝 Magnetic Power Bank 10000mAh 产品资料",
        "source_type": "product",
        "content": """# Magnetic Power Bank 10000mAh (PB-MAG-10000)
## Specifications
Capacity is 10000mAh (37Wh). Wireless output is up to 15W and MagSafe-compatible. The USB-C port supports 20W PD wired fast charging. Weight is 198g. It can charge a phone wirelessly and earbuds by cable at the same time, with 20W total output.
## Compatibility
Works with iPhone 12, 13, 14, 15 and 16 series and MagSafe cases. Android phones with Qi wireless charging can charge on the pad but will not magnetically snap unless they use a magnetic case. It does not support Apple Watch charging.
## Charging the power bank
Recharge the power bank itself through the USB-C port with a PD adapter; a full recharge takes about 2.5 hours with a 20W adapter. Four LED dots show the remaining battery level.
## Air travel
At 37Wh it is below the 100Wh airline limit, so it can be carried in hand luggage. Power banks must not go in checked baggage.

# 磁吸充电宝 10000mAh（PB-MAG-10000）
## 规格参数
容量 10000mAh（37Wh）。无线输出最高 15W，兼容 MagSafe 磁吸。USB-C 口支持 20W PD 有线快充。重量 198g。可同时无线充手机、有线充耳机，总输出 20W。
## 兼容性
适用于 iPhone 12、13、14、15、16 系列及 MagSafe 手机壳。支持 Qi 无线充电的安卓手机可放在充电面充电，但没有磁吸壳不会吸附。不支持 Apple Watch 充电。
## 给充电宝充电
用 PD 适配器通过 USB-C 口给充电宝充电，20W 适配器约 2.5 小时充满。四颗 LED 灯显示剩余电量。
## 航空携带
37Wh 低于航空 100Wh 上限，可随身携带登机。充电宝禁止托运。

# Batería magnética 10000mAh (PB-MAG-10000)
## Especificaciones
Capacidad de 10000mAh (37Wh). Carga inalámbrica de hasta 15W compatible con MagSafe. El puerto USB-C admite carga rápida PD de 20W. El peso es de 198g.
## Compatibilidad
Funciona con iPhone 12, 13, 14, 15 y 16 y fundas MagSafe. No es compatible con la carga del Apple Watch.
## Viajes en avión
Con 37Wh está por debajo del límite de 100Wh y puede llevarse en el equipaje de mano. No debe facturarse.
""",
    },
    {
        "title": "氮化镓充电器 GaN Charger 65W 产品资料",
        "source_type": "product",
        "content": """# GaN Charger 65W (CH-GAN-65W)
## Specifications
Maximum output is 65W with 2 USB-C ports and 1 USB-A port. Supports PD3.0, PPS and QC4+ fast charging protocols. The US plug folds flat for travel. Size is 50x50x28mm. Input voltage is 100-240V, so it works worldwide with a simple plug adapter.
## Charging multiple devices
The main USB-C port delivers up to 65W alone, enough for a MacBook Air at full speed. When two or three ports are used together, power is shared automatically: for example a laptop gets 45W and a phone gets 20W. Total output never exceeds 65W.
## Compatibility
Charges MacBook Air and MacBook Pro 13-inch, iPad, iPhone, Samsung Galaxy with PPS super fast charging, and Nintendo Switch. It is not powerful enough for gaming laptops that need 100W or more.
## Heat
GaN chargers run warm under full load; surface temperatures around 45 degrees Celsius are normal and the charger has over-temperature protection that reduces power if it gets too hot.

# 氮化镓充电器 65W（CH-GAN-65W）
## 规格参数
最高输出 65W，2 个 USB-C 口加 1 个 USB-A 口。支持 PD3.0、PPS、QC4+ 快充协议。美规插头可折叠。尺寸 50x50x28mm。输入电压 100-240V 全球通用，配简单转接头即可在欧洲使用。
## 多设备同时充电
主 USB-C 口单口最高 65W，可满速充 MacBook Air。多口同时使用时自动分配功率，例如笔记本 45W、手机 20W，总输出不超过 65W。
## 兼容性
可充 MacBook Air、MacBook Pro 13 英寸、iPad、iPhone、支持 PPS 的三星 Galaxy、Nintendo Switch。不适合需要 100W 以上的游戏本。
## 发热
氮化镓充电器满载时会发热，表面约 45 摄氏度属正常；内置过温保护，过热时自动降功率。

# Cargador GaN 65W (CH-GAN-65W)
## Especificaciones
Salida máxima de 65W con 2 puertos USB-C y 1 puerto USB-A. Admite PD3.0, PPS y QC4+. El enchufe estadounidense es plegable. Voltaje de entrada de 100-240V.
## Varios dispositivos
El puerto USB-C principal entrega hasta 65W, suficiente para un MacBook Air a plena velocidad. Al usar varios puertos, la energía se reparte automáticamente y el total no supera 65W.
## Compatibilidad
Carga MacBook Air, iPad, iPhone, Samsung Galaxy con PPS y Nintendo Switch. No es suficiente para portátiles gaming que necesitan 100W o más.
""",
    },
    {
        "title": "编织数据线 Braided USB-C Cable 2m 产品资料",
        "source_type": "product",
        "content": """# Braided USB-C Cable 2m 100W (CB-BRAID-2M)
## Specifications
Length is 2 meters. Supports up to 100W PD fast charging (20V/5A) with an e-marker chip. The nylon braided jacket passed 30000+ bend tests. Data transfer speed is 480Mbps (USB 2.0), suitable for photos and documents but not for 4K video output.
## Compatibility
USB-C to USB-C cable for iPhone 15/16, iPad, MacBook, Samsung Galaxy and other USB-C devices. It does not work with older iPhones that use a Lightning port; those need a USB-C to Lightning cable.
## Fast charging
With a PD adapter it fast-charges an iPhone 15 to about 50 percent in 30 minutes. Actual speed depends on the adapter wattage.

# 编织数据线 2m（CB-BRAID-2M）
## 规格参数
长度 2 米。支持最高 100W PD 快充（20V/5A），带 e-marker 芯片。尼龙编织外被通过 30000 次以上弯折测试。数据传输 480Mbps（USB 2.0），适合传照片和文档，不支持 4K 视频输出。
## 兼容性
USB-C 转 USB-C，适用于 iPhone 15/16、iPad、MacBook、三星 Galaxy 等 USB-C 设备。不适用于 Lightning 接口的旧款 iPhone，那类需要 USB-C 转 Lightning 线。
## 快充速度
配 PD 适配器，iPhone 15 约 30 分钟可充到 50%。实际速度取决于适配器功率。

# Cable trenzado USB-C 2m 100W (CB-BRAID-2M)
## Especificaciones
Longitud de 2 metros. Admite carga rápida PD de hasta 100W con chip e-marker. La funda trenzada de nailon superó 30000 flexiones. Transferencia de datos de 480Mbps.
## Compatibilidad
Cable USB-C a USB-C para iPhone 15/16, iPad, MacBook y Samsung Galaxy. No funciona con iPhones antiguos con puerto Lightning.
""",
    },
    {
        "title": "常见问题 FAQ",
        "source_type": "faq",
        "content": """# Frequently Asked Questions
## Order confirmation email
The order confirmation email is sent within 1 hour after payment. If you cannot find it, check the spam folder first; the order number in that email is needed for support.
## Invoice
An invoice or receipt can be downloaded from your order page after the order ships. Business buyers who need a VAT invoice should contact support with their company details.
## Discount codes
Only one discount code can be used per order. Codes cannot be applied after the order has been placed.
## Product authenticity and certification
All products are CE and FCC certified. Certificates can be provided to business buyers on request.

# 常见问题
## 订单确认邮件
订单确认邮件在付款后 1 小时内发送。找不到时先查看垃圾邮件箱；邮件中的订单号是售后查询所需信息。
## 发票
发票或收据可在订单发货后于订单页面下载。企业买家如需增值税发票，请联系客服提供公司信息。
## 优惠码
每笔订单只能使用一个优惠码。订单提交后不能再补加优惠码。
## 产品认证
全部产品通过 CE 与 FCC 认证。企业买家可索取证书文件。

# Preguntas frecuentes
## Correo de confirmación
El correo de confirmación se envía dentro de 1 hora tras el pago. Si no lo encuentras, revisa la carpeta de spam.
## Factura
La factura puede descargarse desde la página del pedido después del envío.
## Códigos de descuento
Solo puede usarse un código de descuento por pedido y no puede añadirse después de completar la compra.
""",
    },
    {
        "title": "退换货政策",
        "source_type": "policy",
        "content": """# Returns and Refund Policy
## 30-day returns
Unused items in original packaging can be returned within 30 days of delivery. For change-of-mind returns, the buyer pays return shipping.
## Defective items
If an item arrives defective or stops working within the warranty period, we provide a free replacement or a prepaid return label; you do not pay return shipping for defective items.
## Refund timing
Refunds are issued to the original payment method within 5-10 business days after we receive and inspect the returned item. Bank processing may add extra days.
## How to start a return
Contact support with your order number and a photo or video of the problem. We reply with return instructions within 1 business day.

# 退换货政策
## 30 天退货
签收后 30 天内，未使用且包装完好的商品可退货。因个人原因退货，运费由买家承担。
## 质量问题
商品到货损坏或保修期内故障，免费换新或提供预付退货标签；质量问题退货不收买家运费。
## 退款时效
收到退货并检查后 5-10 个工作日内原路退款。银行处理可能另需数日。
## 如何申请退货
联系客服并提供订单号与问题照片或视频，我们在 1 个工作日内回复退货指引。

# Política de devoluciones y reembolsos
## Devolución en 30 días
Los artículos sin usar y en su embalaje original pueden devolverse dentro de los 30 días posteriores a la entrega. En devoluciones por cambio de opinión, el comprador paga el envío de retorno.
## Artículos defectuosos
Si un artículo llega defectuoso o deja de funcionar dentro de la garantía, ofrecemos reemplazo gratuito o etiqueta de devolución prepagada.
## Plazo del reembolso
El reembolso se emite al método de pago original dentro de 5-10 días hábiles tras recibir e inspeccionar el artículo.
## Cómo iniciar una devolución
Contacta con soporte indicando tu número de pedido y una foto o video del problema.
""",
    },
    {
        "title": "物流与配送政策",
        "source_type": "shipping",
        "content": """# Shipping Policy
## Processing time
Orders are processed within 1-2 business days. Orders placed on weekends ship the next business day.
## Delivery times
Standard delivery to the United States takes 3-5 business days and is free for orders over USD 35; below that it costs USD 4.99. Expedited delivery takes 2-3 business days and costs USD 9.99. Europe takes 7-12 business days. Latin America takes 10-15 business days.
## Tracking
A tracking number is emailed when the order ships. Tracking updates may take 24 hours to appear after the label is created.
## Address changes
The delivery address can only be changed before the order ships. Once a package is out for delivery, the carrier cannot reroute it; you may refuse delivery for a full refund.

# 物流与配送政策
## 处理时效
订单在 1-2 个工作日内处理发出。周末订单顺延至下一工作日发货。
## 配送时效
美国标准配送 3-5 个工作日，订单满 35 美元免运费，未满收 4.99 美元。加急配送 2-3 个工作日，收 9.99 美元。欧洲 7-12 个工作日。拉丁美洲 10-15 个工作日。
## 物流查询
发货后通过邮件发送物流单号。面单创建后物流轨迹可能需要 24 小时才更新。
## 修改地址
收货地址只能在发货前修改。包裹进入派送后承运商无法改址，可拒收并全额退款。

# Política de envío
## Tiempo de preparación
Los pedidos se preparan en 1-2 días hábiles. Los pedidos del fin de semana se envían el siguiente día hábil.
## Plazos de entrega
El envío estándar a Estados Unidos tarda 3-5 días hábiles y es gratuito en pedidos desde USD 35; por debajo cuesta USD 4.99. Europa tarda 7-12 días hábiles. América Latina tarda 10-15 días hábiles.
## Seguimiento
El número de seguimiento se envía por correo al despachar el pedido y puede tardar 24 horas en mostrar movimientos.
## Cambios de dirección
La dirección solo puede cambiarse antes del envío. Una vez en reparto, el transportista no puede redirigir el paquete.
""",
    },
    {
        "title": "保修政策",
        "source_type": "warranty",
        "content": """# Warranty Policy
## Warranty periods
The magnetic power bank has an 18-month warranty. The GaN charger has a 24-month warranty. The braided cable has a 12-month warranty. Warranty starts on the delivery date.
## What is covered
Manufacturing defects, charging failure under normal use, and loose or broken connectors caused by material defects are covered. Accidental damage, water damage and unauthorized repair are not covered.
## Making a claim
Contact support with the order number and a short video showing the fault. Approved claims receive a replacement shipped free of charge; returning the faulty item is usually not required for cables.

# 保修政策
## 保修期限
磁吸充电宝保修 18 个月。氮化镓充电器保修 24 个月。编织数据线保修 12 个月。保修期自签收日起算。
## 保修范围
制造缺陷、正常使用下无法充电、材料缺陷导致的接口松动或损坏在保修范围内。意外损坏、进水、私自维修不在保修范围内。
## 申请保修
联系客服提供订单号与故障短视频。审核通过后免费寄出换新商品；数据线通常无需寄回故障件。

# Política de garantía
## Periodos de garantía
La batería magnética tiene 18 meses de garantía. El cargador GaN tiene 24 meses. El cable trenzado tiene 12 meses. La garantía comienza en la fecha de entrega.
## Cobertura
Cubre defectos de fabricación y fallos de carga en uso normal. No cubre daños accidentales, daños por agua ni reparaciones no autorizadas.
## Reclamar la garantía
Contacta con soporte con el número de pedido y un video corto del fallo. Los reclamos aprobados reciben un reemplazo gratuito.
""",
    },
    {
        "title": "批发与企业采购",
        "source_type": "policy",
        "content": """# Wholesale and Business Orders
## Minimum order
Wholesale pricing starts from 100 units per SKU. Mixed-SKU orders of 300 units or more can also be quoted.
## Quotation
Wholesale prices depend on quantity, destination and shipping method, so each order is quoted individually by our sales team within 2 business days. Retail discount codes do not apply to wholesale orders.
## Lead time
In-stock wholesale orders ship within 5-7 business days after payment confirmation.

# 批发与企业采购
## 起订量
批发价自单 SKU 100 件起。混合 SKU 合计 300 件以上也可报价。
## 报价方式
批发价取决于数量、目的地与运输方式，由销售团队在 2 个工作日内逐单报价。零售优惠码不适用于批发订单。
## 交期
现货批发订单在付款确认后 5-7 个工作日内发货。

# Pedidos mayoristas
## Pedido mínimo
El precio mayorista aplica desde 100 unidades por SKU. Pedidos mixtos de 300 unidades o más también pueden cotizarse.
## Cotización
El precio mayorista depende de la cantidad, el destino y el método de envío; nuestro equipo comercial cotiza cada pedido en 2 días hábiles.
## Plazo de envío
Los pedidos mayoristas en stock se envían en 5-7 días hábiles tras confirmar el pago.
""",
    },
]


def seed_knowledge_if_empty(db: Session) -> bool:
    """给第一个租户（示例店铺）写入种子知识；已有知识则跳过。"""
    tenant = db.scalar(select(Tenant).order_by(Tenant.id).limit(1))
    if not tenant:
        return False
    exists = db.scalar(
        select(KnowledgeDoc.id).where(KnowledgeDoc.tenant_id == tenant.id).limit(1)
    )
    if exists:
        return False
    for doc in DOCS:
        knowledge.import_document(
            db, tenant.id, doc["title"], doc["content"],
            source_type=doc["source_type"], language="multi", fmt="markdown",
        )
    return True
