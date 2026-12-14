from datetime import datetime

from pydantic import BaseModel


class LoginIn(BaseModel):
    email: str
    password: str


class TokenOut(BaseModel):
    token: str
    user: dict


class ReplyIn(BaseModel):
    body: str
    # 阶段 3：发送的是 AI 草稿时带草稿事件 id，服务端比对原文判定采纳/编辑
    draft_event_id: int | None = None


class BulkResolveIn(BaseModel):
    conversation_ids: list[int]


class DraftDiscardIn(BaseModel):
    draft_event_id: int


class MessageOut(BaseModel):
    id: int
    sender: str
    body: str
    language: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ConversationOut(BaseModel):
    id: int
    subject: str
    language: str
    intent: str
    status: str
    priority: str
    ai_confidence: float | None
    customer_name: str
    channel_kind: str
    order_no: str | None
    last_message: str
    updated_at: datetime
    # 阶段 3：待人工队列紧急度（仅 waiting_human 有值）与可解释原因
    urgency_score: float | None = None
    wait_minutes: float | None = None
    urgency_reasons: list[str] = []


class ConversationDetailOut(ConversationOut):
    summary_zh: str
    messages: list[MessageOut]


class ProductOut(BaseModel):
    id: int
    sku: str
    name: str
    name_en: str
    price_usd: float
    stock: int
    specs: str
    warranty_months: int

    model_config = {"from_attributes": True}


class KnowledgeImportIn(BaseModel):
    title: str
    content: str
    source_type: str = "other"
    language: str = "multi"
    format: str = "markdown"  # markdown/text/csv


class KnowledgeSearchIn(BaseModel):
    query: str
    top_k: int = 5


class AskIn(BaseModel):
    question: str


class AgentChatIn(BaseModel):
    session_key: str
    message: str
    conversation_id: int | None = None


class WidgetChatIn(BaseModel):
    session_key: str
    message: str


class ReturnReviewIn(BaseModel):
    note: str = ""


class ComplianceCheckIn(BaseModel):
    text: str
    channel: str | None = None


# ---- 阶段 5 渠道 / 向导 / 演示 ----
class ApiKeyCreateIn(BaseModel):
    name: str = "网页客服组件"


class SimulateInboundIn(BaseModel):
    customer_name: str = "模拟买家"
    email: str = ""
    phone: str = ""
    subject: str = ""
    body: str
    language: str = "en"
    external_id: str = ""


class ChannelSendIn(BaseModel):
    conversation_id: int
    body: str


class ShopifySyncIn(BaseModel):
    mode: str = "auto"  # auto / simulation / real


class OnboardingStartIn(BaseModel):
    tenant_name: str
    admin_email: str
    admin_password: str
    admin_name: str = ""
    plan: str = "trial"
    idempotency_key: str = ""


class OnboardingKnowledgeIn(BaseModel):
    title: str = ""
    content: str = ""
    source_type: str = "faq"
    skip: bool = False


class OnboardingChannelsIn(BaseModel):
    kinds: list[str]


class OnboardingAutoReplyIn(BaseModel):
    shadow_mode: bool = True
    auto_reply_enabled: bool = False
    allowed_intents: list[str] | None = None
    confidence_threshold: float = 0.8


class MerchantSelectChannelIn(BaseModel):
    kind: str


class MerchantTestMessageIn(BaseModel):
    preset_id: str = "product_en"
