# UniServe

**面向跨境电商卖家的开源智能客服系统** · Open-source AI customer service for cross-border e-commerce sellers.

多渠道收件箱 + 知识库 RAG 问答 + 人工接管 + 评测闭环。买家用英文/中文/西语提问，
AI 只依据商家自己的产品资料与政策回复并标注引用；没有可靠依据时明确拒答并转人工，
不编造。

A multi-channel inbox with knowledge-base RAG answering and human handoff.
Buyers ask in English / Chinese / Spanish; answers are grounded in the seller's
own product docs and policies with citations. When there is no reliable basis,
UniServe says so and hands off to a human instead of hallucinating.

![知识库管理与检索测试](design/screenshots/stage1/knowledge-desktop-1440.png)
![网页客服组件演示](design/screenshots/stage1/widget-desktop-1440.png)

## 当前进度 / Status

- ✅ 阶段 0：骨架 —— 登录、多租户隔离、会话收件箱、人工回复、订单/物流查询、种子数据
- ✅ 阶段 1：RAG 问答核心 —— 知识库入库、混合检索、带引用的多语言回复、网页客服组件
- ⏳ 阶段 2：Agent 工具调用（查订单/物流、状态机流程）
- ⏳ 阶段 3：人工工作台深化 + 数据分析
- ⏳ 阶段 4：评测体系 + 成本/模型路由
- ⏳ 阶段 5：渠道扩展 + 公开演示站

完整蓝图见 [BLUEPRINT.md](BLUEPRINT.md)，设计系统见 [DESIGN.md](DESIGN.md)。

## 一键启动 / Quick start

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000
```

- 工作台 Workbench：http://127.0.0.1:8000
- 网页客服组件 Widget demo：http://127.0.0.1:8000/widget

首次启动自动建库并写入种子数据（深圳 3C 配件示例店铺：3 个产品、10 条会话、
8 份三语知识文档）。

> ⚠️ **演示账号仅供本地体验**：`admin@demo.uniserve / demo123456`、
> `agent@demo.uniserve / demo123456`。
> **任何对外部署前必须修改密码或禁用演示账号**，并设置强随机
> `UNISERVE_SECRET_KEY`（见 `.env.example`）。
>
> ⚠️ Demo accounts are for local evaluation only. Change the passwords or
> disable them before any public deployment.

Docker：`docker compose up --build`（镜像构建未在所有环境验证，见已知限制）。

## 阶段 1 功能 / Stage 1 features

- **知识库入库**：Markdown/纯文本/CSV 导入，按标题/段落切分（chunk 大小与重叠
  可配置），同标题重复导入生成新版本、旧版保留可回滚；文档与片段均按租户隔离。
- **混合检索**：BM25 关键词 + TF-IDF 向量余弦，融合打分 + 标题命中/同语言加权，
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
| 答案忠实度（期望要点命中）Faithfulness | **94.3%**（66/70） |
| 引用命中率 Citation hit rate | **100%**（47/47） |
| 转人工正确率 Handoff correctness | **100%**（50/50） |

评测集与脚本在 `eval/`，指标口径见 `eval/run_eval.py` 头部说明。

## 架构 / Architecture

```
app/
  main.py            FastAPI 入口（工作台 + /widget + API）
  models.py          SQLAlchemy 模型（多租户：所有业务表带 tenant_id）
  routers/           auth / conversations / catalog / knowledge / qa
  services/
    knowledge.py     入库切分 + BM25/TF-IDF 混合检索
    qa.py            语言识别、置信度、拒答/转人工策略
    llm.py           LLM 网关：默认本地抽取式生成，预留 OpenAI 兼容 provider
    textutil.py      三语分词（拉丁词 + 中文 bigram）与语言识别
  knowledge_seed.py  种子知识（3 产品 + FAQ/退换货/物流/保修/批发，三语）
  static/            原生 JS 前端（index.html 工作台 / widget.html 客服组件）
eval/                50 条评测集 + 评测脚本
tests/               pytest 冒烟测试（11 条）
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
- 网页客服组件演示接口 `/api/widget/ask` 为公开演示（绑定单租户、无鉴权）；
  生产接入需改为每店铺 API Key + 限流（阶段 5）。
- 尚无真实渠道接入（Amazon/WhatsApp/独立站），人工回复仅落库不外发。
- Docker 镜像文件已备，构建未在所有环境实测。

## 参与贡献 / Contributing

见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可 / License

[Apache-2.0](LICENSE)
