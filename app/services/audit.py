"""审计/埋点事件写入（阶段 3，阶段 4 中央脱敏）。

分析面板与知识缺口报告的数据来源。写入方：Agent 每轮（agent_turn）、
问答 API（qa_ask）、草稿生成/采纳/编辑/弃用、转人工、解决、设置变更、
合规拦截（compliance_blocked）。
阶段 4：payload 与 actor 在此统一 PII 脱敏（邮箱/手机/地址打码），
调用方即使传入原文也不会落库明文；草稿原文不再进审计（只存哈希，
见 routers/qa.py），采纳判定按哈希比对。
"""
import json

from sqlalchemy.orm import Session

from ..models import AuditEvent
from .safety import mask_pii, mask_pii_obj


def record(
    db: Session,
    tenant_id: int,
    event_type: str,
    actor: str = "",
    conversation_id: int | None = None,
    payload: dict | None = None,
    commit: bool = False,
) -> AuditEvent:
    """写一条事件。默认不单独 commit，跟随调用方事务；
    调用方已 commit 的场景（如 Agent finish 后）传 commit=True。"""
    event = AuditEvent(
        tenant_id=tenant_id,
        actor=mask_pii(actor or ""),
        event_type=event_type,
        conversation_id=conversation_id,
        payload_json=json.dumps(
            mask_pii_obj(payload or {}), ensure_ascii=False),
    )
    db.add(event)
    if commit:
        db.commit()
        db.refresh(event)
    else:
        db.flush()
    return event


def payload_of(event: AuditEvent) -> dict:
    try:
        return json.loads(event.payload_json or "{}")
    except json.JSONDecodeError:
        return {}
