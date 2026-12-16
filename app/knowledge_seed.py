"""种子知识：示例店铺 8 个产品 + FAQ + 退换货/物流/保修/批发政策（中英西）。

内容与 catalog_seed.CATALOG_PRODUCTS 的产品规格、保修期保持一致；
价格/库存等动态数据不进知识库（走工具查询），这里只放稳定事实。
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
Capacidad de 10000mAh (37Wh). La salida inalámbrica máxima es de 15W compatible con MagSafe. El puerto USB-C admite carga rápida PD de 20W. El peso es de 198g.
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
        "title": "无线降噪耳机 Wireless ANC Earbuds 产品资料",
        "source_type": "product",
        "content": """# Wireless ANC Earbuds (EB-ANC-PRO)
## Specifications
Bluetooth 5.3 with hybrid active noise cancellation up to -35dB. Playtime is up to 8 hours per charge with ANC on, and up to 32 hours in total with the charging case. Each earbud weighs 4.2g. The earbuds are IPX5 splash-resistant. Audio codecs are AAC and SBC; LDAC is not supported.
## Compatibility and connection
Works with iPhone, Android phones, tablets and laptops over Bluetooth. The earbuds connect to one device at a time; multipoint connection to two devices at once is not supported. Pairing mode starts automatically when the case is opened for the first time.
## Charging
The case charges through USB-C in about 1.5 hours. The case does not support wireless charging. A 10-minute quick charge gives about 2 hours of playback.
## Water resistance
IPX5 means protection against sweat and light rain. The earbuds must not be worn while swimming or showering, and the charging case is not water-resistant.

# 无线降噪耳机（EB-ANC-PRO）
## 规格参数
蓝牙 5.3，混合主动降噪最高 -35dB。开启降噪单次续航最长 8 小时，配合充电盒总续航最长 32 小时。单只耳机重 4.2g。耳机 IPX5 防泼溅。音频编码 AAC 与 SBC，不支持 LDAC。
## 兼容与连接
通过蓝牙连接 iPhone、安卓手机、平板与笔记本。耳机同一时间只能连接一台设备，不支持多点连接同时连两台。首次开盖自动进入配对模式。
## 充电
充电盒通过 USB-C 约 1.5 小时充满。充电盒不支持无线充电。快充 10 分钟约可播放 2 小时。
## 防水说明
IPX5 防汗与小雨。耳机不能戴着游泳或淋浴，充电盒不防水。

# Auriculares inalámbricos con cancelación de ruido (EB-ANC-PRO)
## Especificaciones
Bluetooth 5.3 con cancelación activa de ruido híbrida de hasta -35dB. Autonomía de hasta 8 horas por carga con ANC activado y hasta 32 horas en total con el estuche. Cada auricular pesa 4.2g. Resistencia IPX5 contra salpicaduras. Códecs AAC y SBC; no admite LDAC.
## Compatibilidad y conexión
Funciona con iPhone, teléfonos Android, tabletas y portátiles por Bluetooth. Solo se conecta a un dispositivo a la vez; no admite conexión multipunto.
## Carga
El estuche se carga por USB-C en unas 1.5 horas y no admite carga inalámbrica. Una carga rápida de 10 minutos da unas 2 horas de reproducción.
""",
    },
    {
        "title": "智能手表 Smart Fitness Watch S2 产品资料",
        "source_type": "product",
        "content": """# Smart Fitness Watch S2 (SW-FIT-S2)
## Specifications
1.43-inch AMOLED display. Battery lasts up to 10 days in typical use, or about 5 days with the always-on display enabled. Built-in GPS records outdoor runs without carrying a phone. The watch is IP68 water-resistant and uses a replaceable 22mm strap.
## Health tracking
Tracks heart rate, sleep, blood oxygen (SpO2) and over 100 sport modes. It is a fitness tracker, not a medical device, and its readings must not be used for diagnosis.
## Compatibility and calls
Works with Android and iPhone through the companion app. Bluetooth calling lets you answer calls on the watch when your phone is nearby. The watch has no eSIM and no cellular connection, so it cannot make calls on its own away from the phone.
## Water resistance
IP68 covers swimming in a pool, but IP68 does not cover hot showers, saunas or diving, because steam and high pressure can damage the seals.

# 智能手表 S2（SW-FIT-S2）
## 规格参数
1.43 英寸 AMOLED 屏幕。典型使用续航最长 10 天，开启常亮显示约 5 天。内置 GPS，户外跑步不用带手机也能记录轨迹。IP68 防水，表带为可更换的 22mm 规格。
## 健康监测
监测心率、睡眠、血氧（SpO2）与 100 多种运动模式。它是健身追踪设备，不是医疗器械，读数不能用于诊断。
## 兼容与通话
通过配套 App 连接安卓与 iPhone。手机在附近时可通过蓝牙通话在手表上接听。手表没有 eSIM、没有蜂窝网络，离开手机不能独立打电话。
## 防水说明
IP68 可在泳池游泳。不适合热水淋浴、桑拿或潜水，蒸汽与高压会损坏密封。

# Reloj inteligente Smart Fitness Watch S2 (SW-FIT-S2)
## Especificaciones
Pantalla AMOLED de 1.43 pulgadas. Batería de hasta 10 días en uso típico, o unos 5 días con la pantalla siempre encendida. GPS integrado para registrar carreras sin llevar el teléfono. Resistencia al agua IP68 y correa reemplazable de 22mm.
## Salud
Registra frecuencia cardíaca, sueño, oxígeno en sangre (SpO2) y más de 100 modos deportivos. Es un rastreador de actividad, no un dispositivo médico.
## Compatibilidad y llamadas
Funciona con Android y iPhone mediante la aplicación. Permite responder llamadas por Bluetooth con el teléfono cerca. No tiene eSIM ni conexión celular.
""",
    },
    {
        "title": "三合一磁吸充电座 3-in-1 Magnetic Charging Station 产品资料",
        "source_type": "product",
        "content": """# 3-in-1 Magnetic Charging Station (ST-MAG-3IN1)
## Specifications
Charges three devices at once: iPhone at up to 15W MagSafe-compatible magnetic wireless charging, Apple Watch at 5W, and AirPods at 5W. Total output is 25W maximum and the station weighs 268g. It folds flat for travel.
## Adapter requirement
A PD adapter of 30W or more is required and is not included in the box. With a weaker adapter the station may charge slowly or drop the watch or earbuds pad. Our 65W GaN charger is a suitable adapter.
## Compatibility
The phone pad works with iPhone 12, 13, 14, 15 and 16 series and MagSafe cases. The watch pad charges all Apple Watch models, including Ultra. The earbuds pad works with AirPods cases that support wireless charging.
## Not a power bank
The station has no built-in battery. It only works while plugged into an adapter, so it cannot charge devices on the go like a power bank.

# 三合一磁吸充电座（ST-MAG-3IN1）
## 规格参数
同时充三台设备：iPhone 最高 15W MagSafe 兼容磁吸无线充电、Apple Watch 5W、AirPods 5W。总输出最高 25W，充电座重 268g，可折叠平放便于携带。
## 适配器要求
需要 30W 或更高功率的 PD 适配器，包装内不含适配器。适配器功率不足时可能充电缓慢，或手表/耳机位断充。本店 65W 氮化镓充电器可作为适配器。
## 兼容性
手机位适用于 iPhone 12、13、14、15、16 系列及 MagSafe 手机壳。手表位可充全部 Apple Watch 型号，包括 Ultra。耳机位适用于支持无线充电的 AirPods 充电盒。
## 不是充电宝
充电座没有内置电池，只能插着适配器使用，不能像充电宝那样在移动中给设备充电。

# Estación de carga magnética 3 en 1 (ST-MAG-3IN1)
## Especificaciones
Carga tres dispositivos a la vez: iPhone hasta 15W con carga magnética compatible con MagSafe, Apple Watch a 5W y AirPods a 5W. Salida total máxima de 25W. Se pliega para viajar y pesa 268g.
## Adaptador necesario
Requiere un adaptador PD de 30W o más, no incluido en la caja. Con un adaptador débil la carga puede ser lenta o interrumpirse.
## Compatibilidad
La base del teléfono funciona con iPhone 12, 13, 14, 15 y 16 y fundas MagSafe. La base del reloj carga todos los modelos de Apple Watch, incluido Ultra.
## No es una batería externa
La estación no tiene batería interna; solo funciona conectada a un adaptador.
""",
    },
    {
        "title": "USB-C 七合一扩展坞 7-in-1 USB-C Hub 产品资料",
        "source_type": "product",
        "content": """# 7-in-1 USB-C Hub (HB-USBC-7IN1)
## Specifications
Seven ports: HDMI up to 4K@60Hz, two USB-A ports at 5Gbps, one USB-C data port at 5Gbps, SD and microSD card slots, and a USB-C PD passthrough port. The aluminum body has a 15cm built-in cable.
## Power delivery
The PD port accepts up to 100W input and delivers up to 85W to the laptop, because the hub itself uses part of the power. A charger is not included; connect your own USB-C PD adapter to the hub to charge the laptop while using it.
## Compatibility
Works with MacBook, iPad Pro/Air with USB-C, and Windows laptops whose USB-C port supports DisplayPort Alt Mode and power delivery. Video output requires DisplayPort Alt Mode on the host; a USB-C port without it will not drive an external display through this hub.
## Limitations
The hub has no Ethernet port. It does not work with iPhones that use a Lightning port. SD and microSD cards can be read at the same time, and the USB ports run at 5Gbps.

# USB-C 七合一扩展坞（HB-USBC-7IN1）
## 规格参数
七个接口：HDMI 最高 4K@60Hz、两个 USB-A 口 5Gbps、一个 USB-C 数据口 5Gbps、SD 与 microSD 卡槽、一个 USB-C PD 供电口。铝合金外壳，自带 15cm 线缆。
## 供电说明
PD 口最高接受 100W 输入，给笔记本最高输出 85W，因为扩展坞自身会消耗一部分功率。包装不含充电器；把自己的 USB-C PD 适配器接到扩展坞上，即可边用边给笔记本充电。
## 兼容性
适用于 MacBook、USB-C 接口的 iPad Pro/Air，以及 USB-C 口支持 DisplayPort Alt Mode 与 PD 供电的 Windows 笔记本。视频输出要求主机支持 DisplayPort Alt Mode；不支持的 USB-C 口接此扩展坞无法外接显示器。
## 限制说明
扩展坞没有网线（Ethernet）接口。不适用于 Lightning 接口的 iPhone。SD 与 microSD 卡可同时读取，USB 口速度均为 5Gbps。

# Concentrador USB-C 7 en 1 (HB-USBC-7IN1)
## Especificaciones
Siete puertos: HDMI hasta 4K@60Hz, dos puertos USB-A de 5Gbps, un puerto de datos USB-C de 5Gbps, ranuras SD y microSD y un puerto PD USB-C. Cuerpo de aluminio con cable integrado de 15cm.
## Alimentación
El puerto PD acepta hasta 100W y entrega hasta 85W al portátil. No incluye cargador; conecta tu propio adaptador PD USB-C al concentrador.
## Compatibilidad
Funciona con MacBook, iPad Pro/Air con USB-C y portátiles Windows cuyo puerto USB-C admita DisplayPort Alt Mode. Sin DisplayPort Alt Mode no habrá salida de video.
## Limitaciones
No tiene puerto Ethernet y no funciona con iPhones con puerto Lightning.
""",
    },
    {
        "title": "便携蓝牙音箱 Portable Bluetooth Speaker 产品资料",
        "source_type": "product",
        "content": """# Portable Bluetooth Speaker (SP-BT-MINI)
## Specifications
20W output with dual passive radiators, and playtime is up to 24 hours at 50 percent volume. Bluetooth 5.3 with a range of up to 30 meters in open space. Weight is 540g. An AUX input is included for wired playback.
## Water resistance
IPX7 waterproof: it can be submerged in 1 meter of water for up to 30 minutes, so it is safe by the pool or in the shower. Dry the USB-C port fully before charging after it gets wet.
## Pairing and stereo
Two speakers can be paired together in TWS mode for left-right stereo sound. The speaker has a built-in microphone for hands-free calls, but no built-in voice assistant; use the assistant on your phone instead.
## Charging
Charges through USB-C in about 3 hours and weighs 540g. Playback from a TF/microSD card is not supported; music plays over Bluetooth or AUX only.

# 便携蓝牙音箱（SP-BT-MINI）
## 规格参数
20W 输出，双被动辐射器。50% 音量下续航最长 24 小时。蓝牙 5.3，开阔环境连接距离最长 30 米。重 540g。带 AUX 输入，可有线播放。
## 防水说明
IPX7 防水：可在 1 米深水中浸泡最长 30 分钟，泳池边或淋浴时使用都安全。沾水后充电前须把 USB-C 口完全擦干。
## 配对与立体声
两台音箱可通过 TWS 模式配对组左右声道立体声。音箱带内置麦克风可免提通话，但没有内置语音助手，请使用手机上的语音助手。
## 充电
通过 USB-C 约 3 小时充满，音箱重 540g。不支持 TF/microSD 卡播放，音乐只能通过蓝牙或 AUX 播放。

# Altavoz Bluetooth portátil (SP-BT-MINI)
## Especificaciones
Salida de 20W con doble radiador pasivo. Autonomía de hasta 24 horas al 50 por ciento del volumen. Bluetooth 5.3 con alcance de hasta 30 metros en espacios abiertos. Pesa 540g e incluye entrada AUX.
## Resistencia al agua
IPX7: puede sumergirse en 1 metro de agua hasta 30 minutos, seguro junto a la piscina o en la ducha. Seca bien el puerto USB-C antes de cargarlo.
## Emparejamiento
Dos altavoces pueden emparejarse en modo TWS para sonido estéreo. Tiene micrófono integrado para llamadas manos libres, pero no asistente de voz integrado.
## Carga
Se carga por USB-C en unas 3 horas. No admite reproducción desde tarjeta TF/microSD.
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
## Adapters and cables in the box
The 3-in-1 magnetic charging station (ST-MAG-3IN1) and the 7-in-1 USB-C hub (HB-USBC-7IN1) do not include a power adapter; use a PD adapter of 30W or more, such as our 65W GaN charger. The wireless earbuds, smart watch and Bluetooth speaker include a USB-C charging cable but no wall adapter.

# 常见问题
## 订单确认邮件
订单确认邮件在付款后 1 小时内发送。找不到时先查看垃圾邮件箱；邮件中的订单号是售后查询所需信息。
## 发票
发票或收据可在订单发货后于订单页面下载。企业买家如需增值税发票，请联系客服提供公司信息。
## 优惠码
每笔订单只能使用一个优惠码。订单提交后不能再补加优惠码。
## 产品认证
全部产品通过 CE 与 FCC 认证。企业买家可索取证书文件。
## 包装内含与适配器
三合一磁吸充电座（ST-MAG-3IN1）与 USB-C 七合一扩展坞（HB-USBC-7IN1）不含电源适配器，请使用 30W 或更高功率的 PD 适配器，如本店 65W 氮化镓充电器。无线降噪耳机、智能手表与蓝牙音箱附带 USB-C 充电线，不含墙充适配器。

# Preguntas frecuentes
## Correo de confirmación
El correo de confirmación se envía dentro de 1 hora tras el pago. Si no lo encuentras, revisa la carpeta de spam.
## Factura
La factura puede descargarse desde la página del pedido después del envío.
## Códigos de descuento
Solo puede usarse un código de descuento por pedido y no puede añadirse después de completar la compra.
## Adaptadores incluidos
La estación de carga magnética 3 en 1 (ST-MAG-3IN1) y el concentrador USB-C 7 en 1 (HB-USBC-7IN1) no incluyen adaptador de corriente; usa un adaptador PD de 30W o más. Los auriculares, el reloj inteligente y el altavoz incluyen cable de carga USB-C, sin adaptador de pared.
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
The magnetic power bank (PB-MAG-10000) has an 18-month warranty. The GaN charger (CH-GAN-65W) has a 24-month warranty. The braided cable (CB-BRAID-2M) has a 12-month warranty. The wireless ANC earbuds (EB-ANC-PRO) have a 12-month warranty. The smart fitness watch S2 (SW-FIT-S2) has a 12-month warranty. The 3-in-1 magnetic charging station (ST-MAG-3IN1) has an 18-month warranty. The 7-in-1 USB-C hub (HB-USBC-7IN1) has an 18-month warranty. The portable Bluetooth speaker (SP-BT-MINI) has a 12-month warranty. Warranty starts on the delivery date.
## What is covered
Manufacturing defects, charging failure under normal use, and loose or broken connectors caused by material defects are covered. Accidental damage, water damage and unauthorized repair are not covered.
## Making a claim
Contact support with the order number and a short video showing the fault. Approved claims receive a replacement shipped free of charge; returning the faulty item is usually not required for cables.

# 保修政策
## 保修期限
磁吸充电宝（PB-MAG-10000）保修 18 个月。氮化镓充电器（CH-GAN-65W）保修 24 个月。编织数据线（CB-BRAID-2M）保修 12 个月。无线降噪耳机（EB-ANC-PRO）保修 12 个月。智能手表 S2（SW-FIT-S2）保修 12 个月。三合一磁吸充电座（ST-MAG-3IN1）保修 18 个月。USB-C 七合一扩展坞（HB-USBC-7IN1）保修 18 个月。便携蓝牙音箱（SP-BT-MINI）保修 12 个月。保修期自签收日起算。
## 保修范围
制造缺陷、正常使用下无法充电、材料缺陷导致的接口松动或损坏在保修范围内。意外损坏、进水、私自维修不在保修范围内。
## 申请保修
联系客服提供订单号与故障短视频。审核通过后免费寄出换新商品；数据线通常无需寄回故障件。

# Política de garantía
## Periodos de garantía
La batería magnética (PB-MAG-10000) tiene 18 meses de garantía. El cargador GaN (CH-GAN-65W) tiene 24 meses. El cable trenzado (CB-BRAID-2M) tiene 12 meses. Los auriculares ANC (EB-ANC-PRO) tienen 12 meses. El reloj inteligente S2 (SW-FIT-S2) tiene 12 meses. La estación de carga 3 en 1 (ST-MAG-3IN1) tiene 18 meses. El concentrador USB-C 7 en 1 (HB-USBC-7IN1) tiene 18 meses. El altavoz Bluetooth (SP-BT-MINI) tiene 12 meses. La garantía comienza en la fecha de entrega.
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
