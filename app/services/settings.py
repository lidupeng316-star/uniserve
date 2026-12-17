"""商家设置中心（阶段 3）。

纪律（AGENTS.md）：新规则一律做成设置开关+字段，不写死进引擎。
本模块是设置项的唯一登记处：默认值、类型与取值范围校验都在这里，
队列排序/分析/知识缺口/快捷回复只读 get_settings() 的结果。

设置项：
- queue_sort_enabled        待人工队列紧急度排序开关（关 = 按更新时间倒序）
- queue_risk_weight         高风险意图基础分（默认 10）
- queue_medium_risk_weight  中风险意图基础分（默认 4）
- queue_priority_weight     priority=high 加分（默认 5）
- queue_wait_weight_per_hour 等待每多 1 小时加分（默认 1.0）
- queue_wait_cap_hours      等待计分封顶小时数（默认 72，防陈年会话永远压顶）
- queue_high_risk_intents   高风险意图清单（商家可增删）
- analytics_window_days     分析面板默认窗口天数（7/30/90）
- knowledge_gap_min_count   知识缺口聚类最小出现次数
- draft_adoption_tracking   草稿采纳埋点开关
- canned_replies            快捷回复模板 [{title, body}]
阶段 4 新增：
- model_routing_enabled     模型路由开关（关 = 用环境变量配置）
- model_route_*_provider/model  默认/复杂意图/低置信度/西语四条路由
- model_route_low_confidence_threshold  低置信路由阈值
- model_cost_input/output_per_1k_usd    外部模型估算单价（本地恒为 0）
- compliance_check_enabled  亚马逊沟通合规预检总开关
- compliance_apply_all_channels  内置合规规则是否对全部渠道生效
- compliance_block_*        索评/好评换激励/站外导流/索要联系方式开关
- compliance_custom_blocked_phrases  商家自定义禁用短语 [str]
阶段 5 新增：
- auto_reply_enabled / auto_reply_shadow_mode  自动回复总开关 / 影子模式
  （影子模式：AI 只拟草稿不自动发送，蓝图第十节开通默认）
- auto_reply_allowed_intents / auto_reply_confidence_threshold
  按意图放开清单 / 自动发送置信度阈值
- public_demo_enabled       公开演示开关（关时 widget 必须每店铺 API Key）
- widget_rate_limit_per_minute  网页组件每 Key 每分钟限流
商家接入引导新增：
- merchant_guide_dismissed  接入进度清单已关闭（全部完成后关闭不再打扰）
- merchant_selected_channel 商家在接入中心选定的主渠道（空=未选）
- merchant_shadow_confirmed 商家已确认开启影子模式（引导第 4 步）
"""
import json
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..models import TenantSettings, User
from .intents import HIGH_RISK_INTENTS, INTENT_ZH

DEFAULT_CANNED_REPLIES = [
    {
        "title": "已收到，正在核查",
        "body": "Thanks for your message. We're checking on this for you right now and will update you shortly.",
    },
    {
        "title": "物流延迟致歉",
        "body": "I'm very sorry for the delivery delay. I've contacted the carrier for an update and will let you know as soon as I hear back.",
    },
    {
        "title": "退货指引",
        "body": "To start a return, please keep the item and its original packaging. We'll email you the return label and steps within one business day.",
    },
    {
        "title": "保修说明",
        "body": "Your product is covered by our warranty. Please send us a short video or photo of the issue so we can arrange a replacement quickly.",
    },
]


def default_settings() -> dict:
    # 环境变量已配外部大模型（provider+地址+密钥）时，默认路由直接走外部
    # 模型，部署即生效；未配置时全本地抽取式、零费用（原行为不变）。
    _ext = (config.LLM_PROVIDER == "openai_compatible"
            and bool(config.LLM_BASE_URL and config.LLM_API_KEY))
    _route_provider = "openai_compatible" if _ext else "local_extractive"
    _route_model = (config.LLM_MODEL or "local-extractive-v1") if _ext \
        else "local-extractive-v1"
    return {
        "queue_sort_enabled": config.QUEUE_SORT_ENABLED,
        "queue_risk_weight": 10.0,
        "queue_medium_risk_weight": 4.0,
        "queue_priority_weight": 5.0,
        "queue_wait_weight_per_hour": 1.0,
        "queue_wait_cap_hours": 72.0,
        "queue_high_risk_intents": sorted(HIGH_RISK_INTENTS),
        "analytics_window_days": config.ANALYTICS_WINDOW_DAYS,
        "knowledge_gap_min_count": 2,
        "draft_adoption_tracking": True,
        "canned_replies": [dict(r) for r in DEFAULT_CANNED_REPLIES],
        # 阶段 4：模型路由（默认全本地，零费用；接外部模型改 provider+模型名，
        # 密钥仍只走环境变量，未配置时路由自动落本地并在审计标注）
        "model_routing_enabled": True,
        "model_route_default_provider": _route_provider,
        "model_route_default_model": _route_model,
        "model_route_complex_provider": _route_provider,
        "model_route_complex_model": _route_model,
        "model_route_low_confidence_threshold": 0.65,
        "model_route_low_confidence_provider": _route_provider,
        "model_route_low_confidence_model": _route_model,
        "model_route_spanish_provider": _route_provider,
        "model_route_spanish_model": _route_model,
        "model_cost_input_per_1k_usd": 0.0,
        "model_cost_output_per_1k_usd": 0.0,
        # 阶段 4：亚马逊沟通合规预检
        "compliance_check_enabled": True,
        "compliance_apply_all_channels": True,
        "compliance_block_review_solicitation": True,
        "compliance_block_incentive_for_review": True,
        "compliance_block_off_platform": True,
        "compliance_block_contact_request": True,
        "compliance_custom_blocked_phrases": [],
        # 阶段 5：自动回复策略（默认影子模式，先拟草稿跑一周再放开）
        "auto_reply_enabled": False,
        "auto_reply_shadow_mode": True,
        "auto_reply_allowed_intents": [
            "greeting", "general_qa", "logistics_tracking",
            "order_status", "product_info",
        ],
        "auto_reply_confidence_threshold": 0.8,
        # 阶段 5：公开演示与 widget 限流
        "public_demo_enabled": True,
        "widget_rate_limit_per_minute": config.WIDGET_RATE_LIMIT_PER_MINUTE,
        # 商家接入引导：进度清单关闭状态 / 选定主渠道 / 影子模式已确认
        "merchant_guide_dismissed": False,
        "merchant_selected_channel": "",
        "merchant_shadow_confirmed": False,
        "email_poll_minutes": 5,
    }


# 字段校验规格：(类型, 最小值, 最大值)。bool 单独处理（注意 bool 是 int 子类）。
_NUMERIC_FIELDS = {
    "queue_risk_weight": (0.0, 100.0),
    "queue_medium_risk_weight": (0.0, 100.0),
    "queue_priority_weight": (0.0, 100.0),
    "queue_wait_weight_per_hour": (0.0, 24.0),
    "queue_wait_cap_hours": (1.0, 24 * 30.0),
    "analytics_window_days": (1, 365),
    "knowledge_gap_min_count": (1, 100),
    "model_route_low_confidence_threshold": (0.0, 1.0),
    "model_cost_input_per_1k_usd": (0.0, 1000.0),
    "model_cost_output_per_1k_usd": (0.0, 1000.0),
    "auto_reply_confidence_threshold": (0.0, 1.0),
    "widget_rate_limit_per_minute": (1, 10000),
    "email_poll_minutes": (1, 1440),
}
_BOOL_FIELDS = {
    "queue_sort_enabled", "draft_adoption_tracking",
    "model_routing_enabled",
    "compliance_check_enabled", "compliance_apply_all_channels",
    "compliance_block_review_solicitation",
    "compliance_block_incentive_for_review",
    "compliance_block_off_platform",
    "compliance_block_contact_request",
    "auto_reply_enabled", "auto_reply_shadow_mode", "public_demo_enabled",
    "merchant_guide_dismissed", "merchant_shadow_confirmed",
}
_PROVIDER_FIELDS = {
    "model_route_default_provider", "model_route_complex_provider",
    "model_route_low_confidence_provider", "model_route_spanish_provider",
}
_MODEL_FIELDS = {
    "model_route_default_model", "model_route_complex_model",
    "model_route_low_confidence_model", "model_route_spanish_model",
}
_PROVIDERS = {"local_extractive", "openai_compatible"}
_MODEL_NAME = re.compile(r"^[A-Za-z0-9._:/-]{1,80}$")


def _validate(patch: dict) -> dict:
    """校验并清洗设置补丁；未知字段与越界值一律 422，不静默吞掉。"""
    if not isinstance(patch, dict) or not patch:
        raise HTTPException(status_code=422, detail="设置内容不能为空")
    defaults = default_settings()
    unknown = set(patch) - set(defaults)
    if unknown:
        raise HTTPException(status_code=422, detail=f"未知设置项：{sorted(unknown)}")
    clean: dict = {}
    for key, value in patch.items():
        if key in _BOOL_FIELDS:
            if not isinstance(value, bool):
                raise HTTPException(status_code=422, detail=f"{key} 必须是布尔值")
            clean[key] = value
        elif key in _NUMERIC_FIELDS:
            lo, hi = _NUMERIC_FIELDS[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise HTTPException(status_code=422, detail=f"{key} 必须是数字")
            if not (lo <= value <= hi):
                raise HTTPException(
                    status_code=422, detail=f"{key} 取值范围 {lo}–{hi}"
                )
            clean[key] = int(value) if key in (
                "analytics_window_days", "knowledge_gap_min_count",
                "widget_rate_limit_per_minute", "email_poll_minutes",
            ) else float(value)
        elif key in ("queue_high_risk_intents", "auto_reply_allowed_intents"):
            if not isinstance(value, list) or not all(
                isinstance(v, str) for v in value
            ):
                raise HTTPException(
                    status_code=422, detail=f"{key} 必须是意图名数组"
                )
            bad = [v for v in value if v not in INTENT_ZH]
            if bad:
                raise HTTPException(status_code=422, detail=f"未知意图：{bad}")
            clean[key] = sorted(set(value))
        elif key in _PROVIDER_FIELDS:
            if value not in _PROVIDERS:
                raise HTTPException(
                    status_code=422,
                    detail=f"{key} 只能是 {sorted(_PROVIDERS)}")
            clean[key] = value
        elif key in _MODEL_FIELDS:
            if not isinstance(value, str) or not _MODEL_NAME.match(value.strip()):
                raise HTTPException(
                    status_code=422, detail=f"{key} 模型名不合法")
            clean[key] = value.strip()
        elif key == "compliance_custom_blocked_phrases":
            if not isinstance(value, list) or len(value) > 50:
                raise HTTPException(
                    status_code=422, detail="自定义禁用短语最多 50 条")
            phrases = []
            for item in value:
                phrase = str(item).strip()[:80]
                if phrase and phrase not in phrases:
                    phrases.append(phrase)
            clean[key] = phrases
        elif key == "merchant_selected_channel":
            if value not in ("", "web", "email", "shopify", "whatsapp", "amazon"):
                raise HTTPException(status_code=422, detail="未知渠道")
            clean[key] = value
        elif key == "canned_replies":
            if not isinstance(value, list) or len(value) > 30:
                raise HTTPException(
                    status_code=422, detail="快捷回复模板最多 30 条"
                )
            replies = []
            for item in value:
                if not isinstance(item, dict):
                    raise HTTPException(status_code=422, detail="模板格式不正确")
                title = str(item.get("title", "")).strip()[:40]
                body = str(item.get("body", "")).strip()[:1000]
                if not title or not body:
                    raise HTTPException(
                        status_code=422, detail="模板标题与内容不能为空"
                    )
                replies.append({"title": title, "body": body})
            clean[key] = replies
    return clean


def get_settings(db: Session, tenant_id: int) -> dict:
    """读租户设置（缺项补默认值）；无记录时返回出厂默认，不写库。"""
    row = db.scalar(
        select(TenantSettings).where(TenantSettings.tenant_id == tenant_id)
    )
    merged = default_settings()
    if row:
        try:
            stored = json.loads(row.settings_json or "{}")
        except json.JSONDecodeError:
            stored = {}
        for key in merged:
            if key in stored:
                merged[key] = stored[key]
    return merged


def update_settings(db: Session, user: User, patch: dict) -> dict:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以修改设置")
    clean = _validate(patch)
    row = db.scalar(
        select(TenantSettings).where(TenantSettings.tenant_id == user.tenant_id)
    )
    current = get_settings(db, user.tenant_id)
    current.update(clean)
    if row is None:
        row = TenantSettings(tenant_id=user.tenant_id)
        db.add(row)
    row.settings_json = json.dumps(current, ensure_ascii=False)
    db.commit()
    return current
