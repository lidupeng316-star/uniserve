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
