# 渠道接入说明（阶段 5）

UniServe 渠道层采用适配器模式：入站统一进会话模型（买家/会话/消息），
出站统一过合规预检并写发送日志。**状态口径诚实标注**：

| 状态 | 含义 |
| --- | --- |
| 已接入 | 商家自助凭据已保存且真实测试连接通过，真实收发/同步可用 |
| 待验证 | 凭据已填但还没测通（或测试失败），不冒充已接入 |
| 未接入 | 还没填凭据 |

**商家自助填写**：邮箱/Shopify/WhatsApp/亚马逊凭据都在工作台「接入中心」
各渠道卡片里自己填，密钥 Fernet 加密落库、接口只回掩码尾 4 位、仅管理员
可改、变更写审计（不记凭据值）。环境变量仍可作部署级兜底（商家未填时
生效），变量名见各渠道小节。模拟入站/模拟同步是明确标注的演示数据入口，
不真发、不真拉。模拟总开关：
`UNISERVE_CHANNEL_SIMULATION_ENABLED`（默认 `1`，生产接真实渠道后可设 `0`
关闭全部模拟端点）。

自动回复策略对所有异步渠道入站生效：默认**影子模式**（AI 只拟草稿不发送），
商家在设置中心按意图放开 + 置信度阈值后才自动发送；高风险意图永远转人工；
每次判定写审计事件 `auto_reply_decision`。网页组件是买家主动发起的实时会话，
不受影子模式影响（仍过合规与转人工判定）。

---

## 网页客服组件 {#web}

- **现状：真实可用。** 每店铺 API Key 鉴权 + 限流。
- **开通步骤**：
  1. 工作台「渠道接入」页生成 API Key（明文只显示一次，服务端只存 SHA-256 哈希）。
  2. 独立站组件请求 `POST /api/widget/chat`（多轮）或 `POST /api/widget/ask`
     （单轮问答）时带请求头 `X-API-Key: <店铺 Key>`。
  3. 限流：每访客（session）每分钟上限在设置中心配置（默认 30），整 Key
     总量上限为其 20 倍，超限返回 `429` + `Retry-After`。
  4. Key 泄露时在渠道页吊销，立即失效，再生成新 Key 替换组件配置。
- **公开演示**：设置中心「公开演示开关」开启时，演示页可用演示 Key
  `demo-widget-key`（可用 `UNISERVE_DEMO_WIDGET_KEY` 覆盖），只服务演示租户；
  关闭后演示 Key 被拒绝，widget 必须店铺 Key。环境变量
  `UNISERVE_PUBLIC_DEMO_ENABLED=0` 可强制关闭公开演示（总闸）。
- **所需资质**：无。生产部署务必关闭公开演示或改演示 Key，并改演示账号密码。

## 邮件 {#email}

- **现状：IMAP/SMTP 配置预留 + 本地模拟收发。** 未配置时模拟入站生成会话与
  草稿，出站只写发送日志（`status=simulated`），不真发。
- **环境变量**：

  ```bash
  UNISERVE_EMAIL_IMAP_HOST=imap.example.com
  UNISERVE_EMAIL_IMAP_PORT=993
  UNISERVE_EMAIL_IMAP_USER=support@yourshop.example
  UNISERVE_EMAIL_IMAP_PASSWORD=...
  UNISERVE_EMAIL_SMTP_HOST=smtp.example.com
  UNISERVE_EMAIL_SMTP_PORT=587
  UNISERVE_EMAIL_SMTP_USER=support@yourshop.example
  UNISERVE_EMAIL_SMTP_PASSWORD=...
  UNISERVE_EMAIL_FROM=support@yourshop.example
  # 真实发送总开关：配置齐全后显式开启才会走 SMTP 真发（防误发）
  UNISERVE_EMAIL_SEND_ENABLED=1
  ```

- **开通步骤**：准备专用客服邮箱（建议独立子域 + SPF/DKIM/DMARC）→
  邮箱服务商开启 IMAP/SMTP 并生成应用专用密码 → 在接入中心卡片自助填写并测试连接 →
  `POST /api/channels/email/fetch` 拉取未读邮件入站（未配置返回 409）→
  确认无误后开启 `UNISERVE_EMAIL_SEND_ENABLED=1`。
- **所需资质**：自有域名邮箱；大批量发送需注意服务商限额与反垃圾合规。
- **已知限制**：暂无定时轮询（需外部 cron 调 fetch 接口）、附件与 HTML
  邮件正文解析为基础实现、线程合并按新会话处理。

## Shopify {#shopify}

- **现状：订单/产品同步接口预留 + 模拟数据同步。** 未配置时模拟同步写入
  产品/订单表并标注 `source=shopify_simulation`（幂等 upsert，重复同步只更新）。
- **环境变量**：

  ```bash
  UNISERVE_SHOPIFY_SHOP_DOMAIN=yourshop.myshopify.com
  UNISERVE_SHOPIFY_ACCESS_TOKEN=shpat_...
  ```

- **开通步骤**：Shopify 后台创建自定义应用（Settings → Apps → Develop apps）
  → 授予 `read_products`、`read_orders` 权限 → 安装后复制 Admin API access
  token → 在接入中心卡片自助填写并测试连接 → 渠道页或 `POST /api/channels/shopify/sync`
  （`mode=auto`）同步。未配置时 `mode=real` 明确返回 409。
- **所需资质**：Shopify 店铺管理员权限；上架应用市场需走 Shopify 应用审核
  （本阶段为自定义应用/私有 token 模式）。
- **已知限制**：同步为手动触发（无 webhook 增量）、只拉最近 50 条、
  客户/库存多地点未同步。

## WhatsApp {#whatsapp}

- **现状：官方 Business Platform 接口预留 + webhook 验签骨架。**
  verify token 订阅校验、`X-Hub-Signature-256` 签名校验、入站 payload
  解析到会话模型均已实现并有模拟 payload 测试；未配置时不真发。
- **环境变量**：

  ```bash
  UNISERVE_WHATSAPP_ACCESS_TOKEN=...
  UNISERVE_WHATSAPP_PHONE_NUMBER_ID=...
  UNISERVE_WHATSAPP_VERIFY_TOKEN=自定义校验串
  UNISERVE_WHATSAPP_APP_SECRET=...
  UNISERVE_WHATSAPP_TENANT_ID=1
  # 真实发送总开关（配置齐全后显式开启）
  UNISERVE_WHATSAPP_SEND_ENABLED=1
  ```

- **开通步骤**：Meta 开发者平台创建应用并添加 WhatsApp 产品 → 绑定
  WhatsApp Business 账号与手机号 → 配置 webhook 回调地址
  `https://<你的域名>/api/channels/whatsapp/webhook`，verify token 与
  环境变量一致 → 订阅 `messages` 字段 → 填 access token / phone number id /
  app secret 重启。24 小时窗口外主动消息需使用审核通过的模板消息。
- **所需资质**：Meta 企业验证（规模化发送需要）、专用手机号（不能与
  个人 WhatsApp 共用同一号码注册 API）。
- **已知限制**：多店铺按 `phone_number_id` 映射租户未做（当前单租户环境
  变量映射）；模板消息、媒体消息、状态回执处理为预留。

## 亚马逊 {#amazon}

- **现状：SP-API 接口预留 + 发送前合规拦截已接入。** 出站统一过合规预检
  （索评/好评换激励/站外导流/索要联系方式，亚马逊渠道强制全规则），
  违规拦截并写日志；未配置时模拟入站验证流程，同步接口明确返回 409/501，
  不编造真实订单数据。
- **环境变量**：

  ```bash
  UNISERVE_AMAZON_SP_API_CLIENT_ID=...
  UNISERVE_AMAZON_SP_API_CLIENT_SECRET=...
  UNISERVE_AMAZON_SP_API_REFRESH_TOKEN=...
  UNISERVE_AMAZON_SELLER_ID=...
  UNISERVE_AMAZON_MARKETPLACE_ID=ATVPDKIKX0DER
  UNISERVE_AMAZON_SEND_ENABLED=0
  ```

- **开通步骤**：亚马逊卖家中心申请 SP-API 开发者资质（审核周期最长，
  提前规划）→ 创建应用并完成 LWA 授权拿到 refresh token → 在接入中心卡片自助填写 →
  实现 LWA 换 token + SigV4 签名后启用订单/消息拉取（本阶段预留）。
- **所需资质**：专业卖家账号、SP-API 开发者审核（含数据保护与合规问卷）；
  买家沟通必须遵守亚马逊买家-卖家消息政策，合规预检是第一道防线，
  不能替代人工审核高风险话术。
- **已知限制**：真实 SP-API 拉取/发送未实现（预留）；站内信以模拟入站 +
  合规拦截为主路径。

---

## 演示站与开通向导

- **只读演示租户**：`demo@demo.uniserve / demo123456`（viewer），登录后
  全部写操作 403；买家演示页 `/demo`（同 `/widget`）。
- **演示数据重置**：`POST /api/demo/reset`，仅商家管理员且演示开关开启时
  可用，只清演示租户并恢复种子快照。环境变量
  `UNISERVE_DEMO_RESET_ENABLED=0` 可关闭。
- **开通向导**：工作台「渠道接入」页底部，或 API：
  `POST /api/onboarding/start`（建租户+管理员，`idempotency_key` 幂等）→
  `POST /api/onboarding/steps/knowledge` → `.../steps/channels` →
  `.../steps/auto-reply`；`GET /api/onboarding/status` 查每步状态。
  默认影子模式，符合「先拟草稿跑一周再放开」的开通路径。

## 生产部署提醒

1. 改演示账号密码或禁用、设强随机 `UNISERVE_SECRET_KEY`、关闭公开演示
   或改演示 Key。
2. 限流为单机内存版，多实例部署需换 Redis 共享计数。
3. 真实渠道发送开关（`*_SEND_ENABLED`）逐个开启并先小流量验证，
   避免误发真实买家。
