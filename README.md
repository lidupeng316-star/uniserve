# UniServe

**面向跨境电商卖家的开源智能客服系统** · Open-source AI customer service for cross-border e-commerce sellers.

多渠道收件箱 + 知识库 RAG 问答 + Agent 工具调用（查订单/物流/退货申请）+ 人工接管 + 评测闭环。买家用英文/中文/西语提问，
AI 只依据商家自己的产品资料与政策回复并标注引用；没有可靠依据时明确拒答并转人工，
不编造。

> **在线演示**：[管理员工作台（只读，一键登录）](https://uniserve-demo.fly.dev/) ·
> [买家客服](https://uniserve-demo.fly.dev/demo) —— 示例店铺 8 样商品、13 份三语知识文档；
> 闲置自动停机，首次打开等几秒唤醒。演示站已接智谱 glm-4-flash（免费档）生成答复，带引用、库外拒答转人工；本地自部署默认抽取式、零费用，配环境变量即可接任意 OpenAI 兼容模型。

A multi-channel inbox with knowledge-base RAG answering and human handoff.
Buyers ask in English / Chinese / Spanish; answers are grounded in the seller's
own product docs and policies with citations. When there is no reliable basis,
UniServe says so and hands off to a human instead of hallucinating.

![知识库管理与检索测试](design/screenshots/stage1/knowledge-desktop-1440.png)
![网页客服组件演示](design/screenshots/stage1/widget-desktop-1440.png)

## 当前进度 / Status

- ✅ 阶段 0：骨架 —— 登录、多租户隔离、会话收件箱、人工回复、订单/物流查询、种子数据
- ✅ 阶段 1：RAG 问答核心 —— 知识库入库、混合检索、带引用的多语言回复、网页客服组件
- ✅ 阶段 2：Agent 工具调用 —— 状态机对话、查订单/物流、退货申请单、工具审计
- ✅ 阶段 3：人工工作台深化 + 数据分析 —— 紧急度队列、转人工摘要、采纳埋点、分析面板、知识缺口
- ✅ 阶段 4：评测体系 + 成本/模型路由 + 安全合规 —— 286 条评测集、回归门禁、用量计量、提示注入/PII/亚马逊合规预检
- ✅ 阶段 5：渠道适配器 + 演示站 + 设置中心完善 + 开通向导（真实渠道密钥未接，状态如实标注模拟/预留）

完整蓝图见 [BLUEPRINT.md](BLUEPRINT.md)，设计系统见 [DESIGN.md](DESIGN.md)。

## 界面与效果

以下均为本地种子演示数据下的真实界面截图，不含真实客户数据。

### 网页客服组件

![网页客服组件演示](design/screenshots/stage1/widget-desktop-1440.png)

买家用英文、中文或西语提问，AI 依据商家知识库回复并标注引用，答不上来时转人工。

### 知识库管理与检索测试

![知识库管理与检索测试](design/screenshots/stage1/knowledge-desktop-1440.png)

产品资料、政策与 FAQ 入库后可直接做检索测试，查看回复草稿、置信度、引用与各片段的融合分数。

### 人工工作台

![人工工作台：紧急度队列与转人工摘要](design/screenshots/stage3/workbench-desktop-1440.png)

待人工会话按紧急度排队，右侧 AI 摘要汇总买家诉求、已查信息、卡点与建议动作，方便人工接手。

### 数据分析

![数据分析面板](design/screenshots/stage3/analytics-desktop-1440.png)

独立解决率、转人工率、草稿采纳率、会话量趋势与意图分布一屏可见，拒答问题自动汇成知识缺口待补清单。

### 设置中心

![设置中心：自动回复策略与演示站](design/screenshots/stage5/settings-desktop-1440.png)

自动回复策略、影子模式、按意图放开清单与置信度阈值都做成开关和字段；默认本地抽取式生成、成本为 0，未接真实大模型时如实标注。

### 渠道接入

![渠道接入：五渠道状态如实标注](design/screenshots/stage5/channels-desktop-1440.png)

演示站数据为临时数据（/tmp SQLite，机器重建后自动重种，不作持久存储）；生产部署须设 UNISERVE_ENV=production 与强随机 UNISERVE_SECRET_KEY，默认密钥拒绝启动，公开演示默认关闭需显式开启。

网页客服组件已就绪，邮件、Shopify、WhatsApp、亚马逊等渠道未配真实密钥时明确标注为模拟/预留，不冒充已接通。

## 一键启动 / Quick start

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000
```

- 工作台 Workbench：http://127.0.0.1:8000
- 网页客服组件 Widget demo：http://127.0.0.1:8000/widget（公开演示页同为 /demo）

首次启动自动建库并写入种子数据（示例店铺：8 个产品（磁吸充电宝、
65W 氮化镓充电器、编织数据线、无线降噪耳机、智能手表、三合一磁吸
充电座、USB-C 七合一扩展坞、便携蓝牙音箱）、47 条会话含近 28 天
历史演示数据、13 份三语知识文档、13 个订单、1 张待确认退货申请单）。
老库启动时自动补齐新产品与知识文档（幂等，不覆盖商家已改数据）。
客服组件演示可多轮查物流：演示订单 `112-4839201-7738456`，邮箱 `buyer2@example.com`。

> ⚠️ **演示账号仅供本地体验**：`admin@demo.uniserve / demo123456`、
> `agent@demo.uniserve / demo123456`；只读演示租户
> `demo@demo.uniserve / demo123456`（登录后写操作 403）。
> **任何对外部署前必须修改密码或禁用演示账号**，并设置强随机
> `UNISERVE_SECRET_KEY`（见 `.env.example`）。
>
> ⚠️ Demo accounts are for local evaluation only. Change the passwords or
> disable them before any public deployment.

Docker：`docker compose up --build`（镜像构建未在所有环境验证，见已知限制）。

## 阶段 1 功能 / Stage 1 features

- **知识库入库**：Markdown/纯文本/CSV 导入，按标题/段落切分（chunk 大小与重叠
  可配置），同标题重复导入生成新版本、旧版保留可回滚；文档与片段均按租户隔离。
- **混合检索**：BM25 关键词 + TF-IDF 词面向量余弦（非语义 embedding），融合打分 + 标题命中/同语言加权，
  返回片段、分数与来源引用。本地零依赖实现，无需任何 API 密钥；
  向量层接口预留 pgvector / 外部 embedding 替换。
- **问答 API**：自动识别中/英/西语，回复语言跟随提问；输出草稿、引用列表、
  置信度、是否转人工及原因。无依据/低置信度/关键属性不在知识库时拒答转人工；
  退款、投诉、改地址、批发报价等高风险问题强制转人工（可附政策草稿）。
- **工作台集成**：会话详情「AI 拟回复」生成可编辑草稿，展示引用与置信度；
  知识库管理页支持文档列表、导入、片段查看、检索测试。
- **网页客服组件**：买家视角聊天窗（`/widget`），同一问答 API，展示引用与转人工提示。

### 评测结果 / Evaluation

50 条买家问题（规格/兼容性/物流/退换货/保修/批发/答不上来，中英西三语），
真实问答链路运行（`.venv/bin/python -m eval.run_eval`）：

| 指标 Metric | 结果 Result |
| --- | --- |
| 答案忠实度（期望要点命中）Faithfulness | **100%**（70/70，阶段 4 校准抽句/西语识别后；阶段 1 验收时 94.3%） |
| 引用命中率 Citation hit rate | **100%**（47/47） |
| 转人工正确率 Handoff correctness | **100%**（50/50） |

评测集与脚本在 `eval/`，指标口径见 `eval/run_eval.py` 头部说明。


## 阶段 2 功能 / Stage 2 features

状态机式 Agent：意图识别 → 槽位收集（缺什么追问什么）→ 工具调用 →
带依据回复 → 高风险转人工。意图识别为本地规则 + 关键词打分（可解释、
零费用），预留 LLM 分类 provider 接口。

```mermaid
stateDiagram-v2
    idle --> intent: 收到消息
    intent --> slot_filling: 槽位缺失
    slot_filling --> intent: 意图切换
    slot_filling --> tool_calling: 槽位补齐
    slot_filling --> handoff: 追问超限 / 身份校验多次失败
    intent --> tool_calling: 槽位齐全
    tool_calling --> answering: 工具成功
    tool_calling --> slot_filling: 身份不符请重填
    tool_calling --> handoff: 工具失败 / 物流异常
    intent --> answering: 知识问答
    answering --> resolved: 已答复
    answering --> handoff: 无依据 / 低置信度
    intent --> handoff: 高风险意图
```

兜底：槽位追问有计数上限、身份校验失败有独立上限、工具异常转人工、
会话状态持久化且超时自动重置；已转人工的会话不再被 AI 自动处理。

### 工具清单 / Tools

统一注册表（名称/描述/参数 schema/风险等级），同一份 schema 可导出为
LLM function calling 格式；每次调用写审计日志（参数脱敏），工作台可查。

| 工具 Tool | 风险 Risk | 说明 |
| --- | --- | --- |
| `get_order_status` | 低 | 查订单状态，需订单号 + 下单邮箱/手机号校验身份 |
| `get_logistics_tracking` | 低 | 查物流轨迹与预计送达，同上身份校验 |
| `create_return_request` | 中 | 只生成待人工确认的退货申请单，不自动退款、不承诺结果 |
| `get_product_info` | 低 | 产品表 + 知识库混合检索，带引用 |

高风险动作（退款、改地址、取消订单、投诉、批发报价）**没有对应自动工具**，
Agent 直接转人工；退货申请单的批准/驳回只能在工作台人工操作。
订单查询做双要素身份校验，订单不存在与身份不符返回同一提示，
不泄露订单是否存在，防越权查他人订单。

### 阶段 2 评测 / Stage 2 evaluation

32 条 Agent 用例（10 条多轮脚本：槽位追问、身份校验失败、意图切换、
追问超限转人工等），与阶段 1 用例同脚本运行：

| 指标 Metric | 结果 Result |
| --- | --- |
| 意图准确率 Intent accuracy | **100%**（32/32） |
| 工具选择准确率 Tool selection | **100%**（25/25） |
| 转人工正确率 Handoff correctness | **100%**（32/32） |
| 订单类独立处理率 Order-class handling | **100%**（22/22，验收线 ≥70%） |

阶段 1 基线未倒退：忠实度 94.3%→100%（阶段 4 校准）、引用命中 100%、转人工正确 100%。

## 阶段 3 功能 / Stage 3 features

![数据分析面板](design/screenshots/stage3/analytics-desktop-1440.png)
![人工工作台：紧急度队列与转人工摘要](design/screenshots/stage3/workbench-desktop-1440.png)

- **待人工队列紧急度排序**：紧急度 = 高风险意图基础分（默认 10）+ 中风险分
  （4）+ 高优先级加分（5）+ 等待小时数 × 每小时权重（1.0，封顶 72 小时）。
  每行显示可解释原因标签（「高风险意图：投诉」「已等待 30.0 小时」）；
  开关、全部权重与高风险意图清单都在**设置中心**可调，不写死在引擎里。
- **转人工中文摘要**：AI 草稿判定需转人工时，会话真正进入待人工队列，
  并自动生成四段摘要——买家诉求（附原文）/ 已查信息（订单、物流、槽位、
  工具结果、知识引用）/ 卡点（转人工原因+置信度）/ 建议动作（按意图）。
  本地规则拼装，零费用、不编造；也可手动重新生成。
- **草稿采纳埋点**：草稿生成落审计事件；发送时服务端比对正文与草稿原文，
  判定原样采纳 / 编辑后发送；关闭草稿记弃用。同一草稿只判定一次。
- **数据分析面板**（近 7/30/90 天）：AI 独立解决率（已解决中全程无人工
  消息的比例）、转人工率、草稿采纳率、平均首次响应/解决时长、每日趋势、
  意图/语言/渠道分布、转人工原因、工具调用成功率。克制排版 + 内联 SVG
  图表，无大统计卡墙。
- **知识缺口报告**：拒答/低置信问题按关键词重叠聚类（含中英西同义词归一），
  同类问题达到阈值（默认 ≥2 次，设置可调）进入待补知识清单，附代表问题、
  示例、平均置信度与建议补充主题，一键跳知识库补文档。
- **工作台效率**：键盘 ↑↓ 切换会话、快捷回复模板（设置中心维护，点击填入
  可再编辑）、多选批量标记已解决（跨租户 id 自动跳过不泄露）。
- **设置中心**：队列排序、分析窗口、知识缺口阈值、采纳埋点开关、快捷回复
  模板，按租户存储，管理员可改、客服只读，字段严格校验。

演示种子口径（近 30 天）：AI 独立解决率 70%（21/30）、转人工率 32%、
草稿采纳率 75%（原样采纳 50%）、平均首次响应 2.7 分钟。

## 阶段 4 功能 / Stage 4 features

![用量与成本面板](design/screenshots/stage4/analytics-desktop-1440.png)
![设置中心：模型路由与合规预检](design/screenshots/stage4/settings-desktop-1440.png)

- **评测集扩至 286 条**：原 82 条核心基线（阶段 1 问答 50 + 阶段 2
  Agent 32，口径不变）+ 扩充集 204 条（规格/兼容/物流/退换/
  保修/批发/高风险/多轮/中英西三语/对抗性 45 条：提示注入、
  越权查单、诱导退款承诺、索评导流；含 2026-12-17 目录扩至
  8 产品时新增的新品规格/兼容/保修 40 条）。报告输出分类与语言
  指标 + 失败清单。扩充集实测：通过率、意图准确率、转人工正确率、
  忠实度、引用命中率均为 **100%**，对抗拦截/转人工 **100%**
  （45/45）；核心基线未倒退。目标线：意图 ≥95%、转人工 ≥98%、
  忠实度 ≥90%。
- **回归门禁**（CI 可用，指标下降超阈值退出码非 0）：

  ```bash
  .venv/bin/python -m eval.run_eval --gate   # 全量评测 + 与 eval/baseline.json 比对
  .venv/bin/python -m eval.run_eval          # 只看报告（分类/语言指标 + 失败清单）
  .venv/bin/python -m eval.run_eval --json report.json
  ```

  基线文件 `eval/baseline.json` 入库；核心指标容差 0.5 个百分点、
  扩充集容差 1 个百分点，对抗必须 100%，用例总数不得减少
  （防删用例凑分）。更新基线须显式 `--update-baseline` 并说明原因。
- **成本计量**：每次问答/Agent 调用记录 token 估算（中文约
  0.6 token/字、拉丁词约 1.3 token/词）、provider/模型、耗时、
  估算成本与路由决策，写入审计事件；本地抽取式/本地规则成本
  如实为 0 并标注。租户级汇总 API `GET /api/analytics/usage`，
  分析面板「用量与成本」区展示调用数/token/成本/本地占比及
  按服务商、按路由决策分布；单会话平均成本有数可查。
- **模型路由**：设置中心配置开关与四条路由（默认/复杂意图/
  低置信度/西语）的 provider + 模型字段，决策顺序复杂意图 →
  低置信度 → 西语 → 默认，决策写审计。未配置真实密钥时指向
  外部的路由自动落本地抽取式并明确标注，不假装调用大模型；
  密钥仍只走环境变量，外部单价在设置中心配置后按估算计费。
- **安全**：提示注入防护（买家消息与知识内容当数据不当指令，
  注入/角色伪造/覆盖转人工策略直接拦截转人工；知识片段中的
  指令式句子生成前剔除）；越权查单与诱导退款承诺、好评交易/
  站外导流诉求转人工，AI 不承诺退款；PII 脱敏（邮箱/手机号/
  地址在审计、摘要、工具日志中打码，审计中央脱敏，草稿原文
  不进审计只存哈希）。
- **亚马逊沟通合规预检**：索评/索要好评、好评换激励、站外
  导流、索要联系方式在发送前拦截，规则开关与商家自定义禁用
  短语在设置中心可配；工作台人工发送与 AI 草稿生成均过检，
  拦截给出中文原因并写审计。身份核对（确认下单邮箱）不误拦。
  独立检查接口 `POST /api/compliance/check`。

## 阶段 5 功能 / Stage 5 features

![渠道接入：五渠道状态如实标注](design/screenshots/stage5/channels-desktop-1440.png)
![设置中心：自动回复策略与演示站](design/screenshots/stage5/settings-desktop-1440.png)

渠道适配器统一接口：入站进统一会话模型，出站统一过合规预检并写发送日志，
状态 API 与设置中心「渠道接入」页展示。**未接真实密钥，状态诚实标注**，
商家零基础接入见 [docs/merchant-guide.md](docs/merchant-guide.md)（工作台顶部四步清单+接入中心）；接入步骤/资质/环境变量见 [docs/channels.md](docs/channels.md)。

| 渠道 Channel | 状态 Status | 已实现 Implemented |
| --- | --- | --- |
| 网页客服组件 Web widget | 已就绪（真实可用） | 每店铺 API Key（生成/吊销、SHA-256 哈希存储、明文只显示一次）+ 限流（超限 429）；公开演示开关开时可用演示 Key，关时必须店铺 Key |
| 邮件 Email | 模拟（IMAP/SMTP 预留） | 环境变量预留；模拟入站生成会话+草稿，出站只记发送日志不真发；配置齐全+显式开关才走 SMTP，IMAP 拉取接口已备（未配置 409） |
| Shopify | 模拟（Admin API 预留） | 模拟订单/产品同步（幂等 upsert，来源标注 `shopify_simulation`）；真实同步代码预留，未配置时 `mode=real` 返回 409 |
| WhatsApp | 模拟（官方 API 预留） | webhook verify token 校验、`X-Hub-Signature-256` 签名校验、入站 payload 解析到会话模型，模拟 payload 可测 |
| 亚马逊 Amazon | 模拟（SP-API 预留） | 模拟入站；出站统一过合规预检（索评/导流强制拦截）；SP-API 同步预留，未配置 409、不编造真实数据 |

- **设置中心补齐**：渠道配置（渠道页状态/API Key/模拟与同步）、自动回复
  策略（影子模式开关默认开、按意图放开清单、置信度阈值；影子模式只拟
  草稿不自动发送，判定写审计，高风险意图永不自动）、合规规则与模型路由
  （阶段 4 已有，整合展示）。
- **演示站模式**：只读演示租户（`demo@demo.uniserve`，写操作 403）、
  演示数据一键重置（仅商家管理员 + 演示开关控制）、公开演示开关
  （关时 widget 必须 API Key）、买家演示页 `/demo`。
- **多租户开通向导**：建租户+管理员 → 导入知识 → 选渠道 → 选自动回复
  策略，步骤状态机 API（每步可查、幂等键防重复建、跳步 409）+ 渠道页
  向导 UI，默认影子模式开通。

## 架构 / Architecture

```
app/
  main.py            FastAPI 入口（工作台 + /widget + API）
  models.py          SQLAlchemy 模型（多租户：所有业务表带 tenant_id）
  routers/           auth / conversations / catalog / knowledge / qa / agent
                     / analytics / settings / compliance / channels / onboarding
  services/
    agent.py         状态机 Agent（意图/槽位/工具/转人工，状态持久化）
    tools.py         工具注册表 + 身份校验 + 审计日志（schema 可导出 function calling）
    knowledge.py     入库切分 + BM25/TF-IDF 混合检索
    qa.py            语言识别、置信度、拒答/转人工策略
    summary.py       转人工中文摘要（四段，复用 Agent 轨迹+槽位）
    analytics.py     分析指标口径 + 知识缺口聚类
    settings.py      设置中心（默认值/校验，规则不写死进引擎）
    audit.py         审计/埋点事件（分析数据源）
    intents.py       意图词表与分类规则（中文名/旧名归一化/风险分级）
    routing.py       模型路由决策 + token/成本计量 + 租户用量汇总
    safety.py        提示注入检测 / 越权查单识别 / PII 脱敏 / 知识净化
    compliance.py    亚马逊沟通合规预检（索评/导流/索要联系方式）
    llm.py           LLM 网关：默认本地抽取式生成，预留 OpenAI 兼容 provider
    channels.py      渠道适配器（五渠道统一入站/出站/状态、API Key、限流、验签）
    auto_reply.py    自动回复策略判定（影子模式/意图清单/置信度阈值）
    onboarding.py    多租户开通向导状态机（幂等、步骤可查）
    demo.py          只读演示租户状态与演示数据重置
    textutil.py      三语分词（拉丁词 + 中文 bigram）与语言识别
  catalog_seed.py    示例目录单一事实源（8 产品）+ 老库目录补齐（幂等）
  knowledge_seed.py  种子知识（8 产品 + FAQ/退换货/物流/保修/批发，三语）
  seed_stage3.py     阶段 3 历史演示数据（近 28 天会话/审计事件，幂等）
  seed_stage4.py     阶段 4 历史演示用量回填（本地成本 0，幂等）
  seed_stage5.py     阶段 5 只读演示租户 + 五渠道行补齐（幂等）
docs/channels.md     五渠道接入说明（开通步骤/资质/环境变量/已知限制）
docs/merchant-guide.md 商家快速上手（四步接入清单/渠道选择/测试消息/影子模式）
  static/            原生 JS 前端（index.html 工作台 / widget.html 客服组件）
eval/                286 条评测集（核心 82 + 扩充 204）+ 回归门禁与基线
tests/               pytest 测试（103 条）
```

技术选型：FastAPI + SQLAlchemy + SQLite + 原生 JS。阶段 1 检索用本地
BM25 + TF-IDF 而非本地 embedding 模型：零体积、零下载、可复现，对规格/政策类
精确术语效果稳定；语义泛化弱于向量模型，接口已预留，后续可换
pgvector + 外部/本地 embedding。

## 接真实大模型 / Using a real LLM

默认生成层是本地抽取式（严格拼检索原文 + 引用编号），不调用任何外部模型、
不产生费用。接 OpenAI 兼容接口只需环境变量（密钥只放 `.env`，勿提交仓库）：

```bash
UNISERVE_LLM_PROVIDER=openai_compatible
UNISERVE_LLM_BASE_URL=https://api.example.com/v1
UNISERVE_LLM_API_KEY=sk-...
UNISERVE_LLM_MODEL=your-model-name
```

未配置时自动使用本地抽取式，不报错、不假装调用了大模型；外部调用失败时
自动回退本地生成并在响应 `provider` 字段标注。全部环境变量见 `.env.example`。

## 已知限制 / Known limitations

- SQLite 单机存储；生产多实例部署需迁移 PostgreSQL（+ pgvector）。
- 登录令牌为自研 HMAC 签名（非标准 JWT），无注册/改密界面；演示账号见上警告。
- 抽取式回复是「原文拼接」风格，流畅度不如大模型；接真实 LLM 后改善。
- TF-IDF 向量语义泛化有限，同义词靠内置小词表；长尾问法可能拒答转人工（宁拒不编）。
- 网页客服组件已改每店铺 API Key + 限流（阶段 5）；公开演示开启时演示
  Key 仍可访问演示租户，生产部署应关闭公开演示或改演示 Key。
- 真实渠道（邮件/Shopify/WhatsApp/亚马逊）未接密钥：当前为模拟/接口预留，
  模拟发送只记日志不真发，状态页与发送日志如实标注，见 docs/channels.md。
  限流为单机内存版，多实例需换 Redis；WhatsApp 多店铺租户映射、
  邮件定时轮询、SP-API 真实拉取为已知待办。
- 知识缺口聚类为关键词重叠 + 小同义词表，跨语言长尾同义问法可能漏聚；
  摘要为规则拼装，接真实 LLM 后可生成更自然的摘要（接口已隔离）。
- 分析指标按会话创建时间圈定窗口；历史数据无 handoff_at/resolved_at 时
  趋势图不计入对应日（总量仍计），口径见 services/analytics.py。
- Docker 镜像文件已备，构建未在所有环境实测。
- token 与成本为估算口径（本地恒为 0）；接外部模型后按设置中心单价
  估算，不等同于 provider 账单，精确计费需回读 provider usage。
- 提示注入/合规预检为规则式检测（中英西常见句式），能拦已知模式；
  新型变体需靠评测集扩充与规则迭代，纵深防御靠转人工与引用纪律。
- 模型路由当前只有本地与 OpenAI 兼容两类 provider；多供应商
  失败降级链与高频问答缓存留待后续。

## 参与贡献 / Contributing

见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可 / License

[Apache-2.0](LICENSE)
