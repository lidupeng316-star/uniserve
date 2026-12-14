"""数据模型（阶段 0）。

所有业务表都带 tenant_id 做租户隔离；阶段 1 起在此基础上加
knowledge_docs / knowledge_chunks（pgvector）、agent_runs、eval_* 等表。
时间统一存 UTC。
"""
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    plan: Mapped[str] = mapped_column(String(32), default="trial")
    # 阶段 5：演示租户标记。is_readonly 租户登录后全部写操作 403（中间件收口）
    is_demo: Mapped[bool] = mapped_column(default=False)
    is_readonly: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    display_name: Mapped[str] = mapped_column(String(80), default="")
    role: Mapped[str] = mapped_column(String(32), default="agent")  # admin/agent/viewer
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Channel(Base):
    __tablename__ = "channels"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32))  # web/email/shopify/whatsapp/amazon/tiktok
    name: Mapped[str] = mapped_column(String(80))
    is_enabled: Mapped[bool] = mapped_column(default=True)
    external_id: Mapped[str] = mapped_column(String(160), default="")  # 渠道侧店铺/号码标识（非密钥）


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    email: Mapped[str] = mapped_column(String(160), default="")
    phone: Mapped[str] = mapped_column(String(32), default="")  # 身份校验要素（阶段2）
    country: Mapped[str] = mapped_column(String(8), default="")
    language: Mapped[str] = mapped_column(String(8), default="en")


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    sku: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(160))
    name_en: Mapped[str] = mapped_column(String(160), default="")
    price_usd: Mapped[float] = mapped_column(Float, default=0)
    stock: Mapped[int] = mapped_column(Integer, default=0)
    specs: Mapped[str] = mapped_column(Text, default="")  # JSON 字符串，阶段1 进知识库
    warranty_months: Mapped[int] = mapped_column(Integer, default=12)
    source: Mapped[str] = mapped_column(String(32), default="manual")  # manual/shopify/shopify_simulation
    external_id: Mapped[str] = mapped_column(String(160), default="")


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), nullable=True)
    order_no: Mapped[str] = mapped_column(String(64), index=True)
    channel_kind: Mapped[str] = mapped_column(String(32), default="amazon")
    status: Mapped[str] = mapped_column(String(32), default="paid")  # paid/shipped/delivered/refunded
    total_usd: Mapped[float] = mapped_column(Float, default=0)
    items: Mapped[str] = mapped_column(Text, default="")  # JSON: [{sku, qty, price}]
    shipping_address: Mapped[str] = mapped_column(String(256), default="")
    source: Mapped[str] = mapped_column(String(32), default="manual")  # manual/shopify/shopify_simulation/amazon_simulation
    external_id: Mapped[str] = mapped_column(String(160), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    shipment: Mapped["Shipment | None"] = relationship(back_populates="order", uselist=False)


class Shipment(Base):
    __tablename__ = "shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    carrier: Mapped[str] = mapped_column(String(64), default="")
    tracking_no: Mapped[str] = mapped_column(String(64), default="")
    # 归一化状态：label_created/in_transit/out_for_delivery/delivered/exception
    status: Mapped[str] = mapped_column(String(32), default="label_created")
    last_event: Mapped[str] = mapped_column(String(256), default="")
    estimated_delivery: Mapped[str] = mapped_column(String(32), default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    order: Mapped[Order] = relationship(back_populates="shipment")


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"))
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True)
    subject: Mapped[str] = mapped_column(String(200), default="")
    language: Mapped[str] = mapped_column(String(8), default="en")
    intent: Mapped[str] = mapped_column(String(32), default="other")
    # pending(待处理)/ai_handling(AI处理中)/waiting_human(待人工)/resolved(已解决)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    priority: Mapped[str] = mapped_column(String(16), default="normal")  # low/normal/high
    ai_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary_zh: Mapped[str] = mapped_column(Text, default="")  # 转人工中文摘要（阶段3自动生成）
    # 阶段 3：转人工/解决时间点（等待时长、响应时长、转人工率口径）；老数据为空时用 updated_at 兜底
    handoff_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", order_by="Message.id"
    )
    customer: Mapped[Customer] = relationship()
    channel: Mapped[Channel] = relationship()


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    sender: Mapped[str] = mapped_column(String(16))  # customer/ai/agent/system
    body: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(8), default="en")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class KnowledgeDoc(Base):
    """知识文档。version 递增、旧版本 is_active=False 保留可回滚。"""

    __tablename__ = "knowledge_docs"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    title: Mapped[str] = mapped_column(String(200), index=True)
    # product/faq/policy/shipping/warranty/manual/other
    source_type: Mapped[str] = mapped_column(String(32), default="other")
    language: Mapped[str] = mapped_column(String(8), default="multi")
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_active: Mapped[bool] = mapped_column(default=True, index=True)
    content: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    chunks: Mapped[list["KnowledgeChunk"]] = relationship(
        back_populates="doc", order_by="KnowledgeChunk.chunk_index"
    )


class KnowledgeChunk(Base):
    """知识片段。embedding_json 存稀疏 TF 向量（term->tf），
    阶段 1 本地混合检索用；切 pgvector 时新增稠密向量列，接口不变。"""

    __tablename__ = "knowledge_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("knowledge_docs.id"), index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, default=0)
    heading: Mapped[str] = mapped_column(String(200), default="")
    content: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(8), default="multi")
    token_count: Mapped[int] = mapped_column(Integer, default=0)
    embedding_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    doc: Mapped[KnowledgeDoc] = relationship(back_populates="chunks")


class ReturnRequest(Base):
    """退货/换货申请单（阶段2）。AI 只能生成待确认申请单，
    批准/驳回必须人工操作，AI 不得自动执行退款或承诺。"""

    __tablename__ = "return_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversations.id"), nullable=True
    )
    customer_email: Mapped[str] = mapped_column(String(160), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    # pending(待人工确认)/approved(已批准)/rejected(已驳回)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    requested_by: Mapped[str] = mapped_column(String(32), default="buyer")  # buyer/agent/ai
    reviewed_by: Mapped[str] = mapped_column(String(160), default="")
    review_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    order: Mapped[Order] = relationship()


class AgentSession(Base):
    """Agent 会话状态（阶段2 状态机持久化）。

    state 为显式状态机当前状态；slots_json 存已收集槽位（订单号/身份要素/
    退货原因等）；fail_count 为槽位追问兜底计数，超限转人工。
    """

    __tablename__ = "agent_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    session_key: Mapped[str] = mapped_column(String(128), index=True)
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversations.id"), nullable=True
    )
    channel: Mapped[str] = mapped_column(String(32), default="web")
    state: Mapped[str] = mapped_column(String(32), default="idle")
    intent: Mapped[str] = mapped_column(String(32), default="")
    slots_json: Mapped[str] = mapped_column(Text, default="{}")
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    turn_count: Mapped[int] = mapped_column(Integer, default=0)
    language: Mapped[str] = mapped_column(String(8), default="en")
    last_trace_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class ToolAuditLog(Base):
    """工具调用审计日志（阶段2）：谁/何时/工具/参数脱敏/结果/耗时。"""

    __tablename__ = "tool_audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    actor: Mapped[str] = mapped_column(String(160), default="")  # 用户邮箱/widget/eval
    tool_name: Mapped[str] = mapped_column(String(64), index=True)
    params_masked: Mapped[str] = mapped_column(Text, default="{}")
    result_status: Mapped[str] = mapped_column(String(32), default="ok")
    result_summary: Mapped[str] = mapped_column(String(256), default="")
    duration_ms: Mapped[float] = mapped_column(Float, default=0)
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversations.id"), nullable=True
    )
    session_key: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    """通用审计/埋点事件（阶段 3）：分析面板与知识缺口的数据来源。

    event_type 取值：agent_turn（Agent 每轮：意图/状态/置信度/是否转人工）、
    qa_ask（问答 API 一次调用）、draft_generated / draft_adopted /
    draft_edited_sent / draft_discarded（草稿采纳埋点）、handoff（会话转人工）、
    conversation_resolved、reply_sent、summary_generated、settings_updated。
    payload_json 存结构化细节（问题文本截断、原因、草稿原文等），不存密钥。
    """

    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    actor: Mapped[str] = mapped_column(String(160), default="")  # 邮箱/widget/eval/system
    event_type: Mapped[str] = mapped_column(String(48), index=True)
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversations.id"), nullable=True, index=True
    )
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )


class TenantSettings(Base):
    """商家设置中心（阶段 3）：每租户一行，settings_json 存全部设置项。

    新规则一律进设置（AGENTS.md）：队列排序开关/权重、分析窗口、
    知识缺口阈值、快捷回复模板等都在此，引擎只读设置不写死。
    默认值与校验见 services/settings.py。
    """

    __tablename__ = "tenant_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(
        ForeignKey("tenants.id"), unique=True, index=True
    )
    settings_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class ApiKey(Base):
    """每店铺 API Key（阶段 5 网页组件鉴权）。

    明文只在生成时返回一次；库里只存 SHA-256 哈希 + 前缀（列表展示用）。
    吊销 = is_active=False + revoked_at，校验立即失效。
    """

    __tablename__ = "api_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(80), default="网页客服组件")
    scope: Mapped[str] = mapped_column(String(32), default="widget")
    key_prefix: Mapped[str] = mapped_column(String(24), index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    is_active: Mapped[bool] = mapped_column(default=True, index=True)
    created_by: Mapped[str] = mapped_column(String(160), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)


class ChannelMessageLog(Base):
    """渠道出站/入站发送日志（阶段 5）。

    status 如实标注：simulated（模拟，未真发）/ blocked_compliance（合规拦截）/
    not_configured（未配置未发送）/ sent（真实渠道已发送，仅真实配置+开关开启时）。
    payload_json 只存脱敏摘要，不存密钥、不存完整 PII。
    """

    __tablename__ = "channel_message_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    channel_kind: Mapped[str] = mapped_column(String(32), index=True)
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversations.id"), nullable=True, index=True)
    direction: Mapped[str] = mapped_column(String(16), default="outbound")
    status: Mapped[str] = mapped_column(String(32), index=True)
    external_id: Mapped[str] = mapped_column(String(160), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True)


class OnboardingState(Base):
    """多租户开通向导状态（阶段 5）：每租户一行，步骤状态机持久化。

    steps_json: {step: {status: pending/done/skipped, detail, updated_at}}；
    idempotency_key 保证重复提交开通请求不重复建租户。
    """

    __tablename__ = "onboarding_states"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(
        ForeignKey("tenants.id"), unique=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(
        String(128), unique=True, index=True, default="")
    current_step: Mapped[str] = mapped_column(String(32), default="knowledge")
    steps_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow)

class AiModelConfig(Base):
    """商家自助 AI 模型配置（设置中心「AI 模型」区）。

    API Key 只存 Fernet 密文 + 尾 4 位掩码，明文永不回传/落日志；
    每租户一行。月度上限超限时问答/翻译自动回退本地规则。
    """

    __tablename__ = "ai_model_configs"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(
        ForeignKey("tenants.id"), unique=True, index=True)
    preset: Mapped[str] = mapped_column(String(32), default="deepseek")
    base_url: Mapped[str] = mapped_column(String(300), default="")
    model: Mapped[str] = mapped_column(String(80), default="")
    api_key_encrypted: Mapped[str] = mapped_column(Text, default="")
    api_key_last4: Mapped[str] = mapped_column(String(8), default="")
    enabled: Mapped[bool] = mapped_column(default=True)
    monthly_cap_enabled: Mapped[bool] = mapped_column(default=False)
    monthly_cap_usd: Mapped[float] = mapped_column(Float, default=10.0)
    last_test_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    last_test_ok: Mapped[bool | None] = mapped_column(nullable=True)
    last_test_message: Mapped[str] = mapped_column(String(300), default="")
    updated_by: Mapped[str] = mapped_column(String(160), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow)

class ChannelCredential(Base):
    """商家自助渠道凭据（邮箱/Shopify/WhatsApp/亚马逊）。

    非密字段存 config_json；密钥字段逐个 Fernet 加密存 secrets_json，
    接口只回掩码尾 4 位。状态由真实测试结果驱动：
    未配置 / 待验证（已填未测或测试失败）/ 已接入（测试通过）。
    """

    __tablename__ = "channel_credentials"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    config_json: Mapped[str] = mapped_column(Text, default="{}")
    secrets_json: Mapped[str] = mapped_column(Text, default="{}")
    secret_last4_json: Mapped[str] = mapped_column(Text, default="{}")
    enabled: Mapped[bool] = mapped_column(default=True)
    last_test_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    last_test_ok: Mapped[bool | None] = mapped_column(nullable=True)
    last_test_message: Mapped[str] = mapped_column(String(400), default="")
    last_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    updated_by: Mapped[str] = mapped_column(String(160), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow)
