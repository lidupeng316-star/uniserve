"""商家自助 AI 模型接入（设置中心「AI 模型」区）。

商家在网页里填自己的 API Key（DeepSeek/通义/OpenAI/自定义 OpenAI 兼容），
保存后问答、Agent 草稿、中文翻译统一走该配置；未配置时如实走本地
规则/抽取式，零费用但回复是模板拼装。

安全纪律：
- Key 用 SECRET_KEY 派生的 Fernet 密钥加密落库，接口永不回传明文，
  只回掩码尾 4 位；审计只记变更动作与服务商/模型，不记 Key 值。
- 仅管理员可改/测/删；测试连接发一条最小请求，错误原因商家语言化。
- 月度费用上限：按审计 usage 估算成本累计，超限自动回退本地规则。
环境变量 UNISERVE_LLM_* 仍可作部署级兜底（商家未自助配置时生效）。
"""
import base64
import hashlib
import json
import urllib.error
import urllib.request
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..models import AiModelConfig, AuditEvent, User
from . import audit
from .audit import payload_of

TZ = ZoneInfo("Asia/Shanghai")

# 服务商预设：去哪申请 Key、价格量级（以官网为准）、推荐模型预填。
# 价格只给量级提示帮商家决策，不冒充实时报价。
PRESETS = [
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "signup_url": "https://platform.deepseek.com/api_keys",
        "signup_hint": "打开 DeepSeek 开放平台，注册后在「API Keys」里创建密钥，充值后即可用。",
        "price_hint": "价格量级：约 ¥1–2 / 百万 token（以官网为准），客服对话一天几百条通常几毛到几元。",
        "recommended": True,
    },
    {
        "id": "qwen",
        "name": "通义千问（阿里云百炼）",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "signup_url": "https://bailian.console.aliyun.com/",
        "signup_hint": "打开阿里云百炼控制台，开通后在「API-KEY 管理」里创建密钥。",
        "price_hint": "价格量级：约 ¥0.8–4 / 百万 token（以官网为准），新用户常有免费额度。",
        "recommended": False,
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "signup_url": "https://platform.openai.com/api-keys",
        "signup_hint": "打开 OpenAI 平台，在 API Keys 页面创建密钥，需绑定支付方式充值。",
        "price_hint": "价格量级：约 $0.15–0.6 / 百万 token（以官网为准），需境外支付方式。",
        "recommended": False,
    },
    {
        "id": "custom",
        "name": "自定义（OpenAI 兼容接口）",
        "base_url": "",
        "model": "",
        "signup_url": "",
        "signup_hint": "任何提供 OpenAI 兼容接口的服务商都可以：填它给你的接口地址、密钥和模型名。",
        "price_hint": "价格以你所选服务商官网为准。",
        "recommended": False,
    },
]
PRESET_IDS = {p["id"] for p in PRESETS}


def _fernet() -> Fernet:
    digest = hashlib.sha256(config.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_key(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt_key(cipher: str) -> str:
    try:
        return _fernet().decrypt(cipher.encode()).decode()
    except (InvalidToken, ValueError):
        return ""


def _row(db: Session, tenant_id: int) -> AiModelConfig | None:
    return db.scalar(
        select(AiModelConfig).where(AiModelConfig.tenant_id == tenant_id))


def effective_config(db: Session, tenant_id: int) -> dict | None:
    """当前生效的外部模型配置（含解密 Key，仅服务端内部用，禁止回传）。

    商家自助配置优先；没有时回退部署环境变量；都没有返回 None（本地模式）。
    """
    row = _row(db, tenant_id)
    if row and row.enabled and row.api_key_encrypted:
        key = decrypt_key(row.api_key_encrypted)
        if key and row.base_url and row.model:
            return {
                "source": "merchant",
                "preset": row.preset,
                "base_url": row.base_url.rstrip("/"),
                "api_key": key,
                "model": row.model,
            }
    if config.LLM_BASE_URL and config.LLM_API_KEY and config.LLM_MODEL:
        return {
            "source": "env",
            "preset": "custom",
            "base_url": config.LLM_BASE_URL.rstrip("/"),
            "api_key": config.LLM_API_KEY,
            "model": config.LLM_MODEL,
        }
    return None


def month_usage(db: Session, tenant_id: int) -> dict:
    """本月（Asia/Shanghai 自然月）外部模型用量：次数/token/估算费用。

    数据源为审计 usage（qa_ask/agent_turn/translate）；有真实 usage
    返回时用真实 token，否则用估算并标注。
    """
    now_local = datetime.now(TZ)
    start_local = datetime.combine(now_local.date().replace(day=1), time.min, tzinfo=TZ)
    start = start_local.astimezone(timezone.utc)
    events = db.scalars(
        select(AuditEvent).where(
            AuditEvent.tenant_id == tenant_id,
            AuditEvent.created_at >= start,
            AuditEvent.event_type.in_(["qa_ask", "agent_turn", "translate"]),
        )
    ).all()
    calls = in_tok = out_tok = 0
    cost = 0.0
    real_tokens = False
    for e in events:
        usage = payload_of(e).get("usage")
        if not isinstance(usage, dict):
            continue
        if usage.get("provider") not in ("openai_compatible", "llm"):
            continue
        calls += 1
        if usage.get("actual_input_tokens") is not None:
            real_tokens = True
            in_tok += int(usage.get("actual_input_tokens") or 0)
            out_tok += int(usage.get("actual_output_tokens") or 0)
        else:
            in_tok += int(usage.get("input_tokens_est") or 0)
            out_tok += int(usage.get("output_tokens_est") or 0)
        cost += float(usage.get("estimated_cost_usd") or 0)
    return {
        "month": now_local.strftime("%Y-%m"),
        "calls": calls,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_tokens": in_tok + out_tok,
        "estimated_cost_usd": round(cost, 6),
        "token_source": "provider" if real_tokens else "estimate",
    }


def cap_blocked(db: Session, tenant_id: int) -> tuple[bool, str]:
    """月度上限检查：超限回退本地并给出商家能懂的原因。"""
    row = _row(db, tenant_id)
    if not row or not row.monthly_cap_enabled or row.monthly_cap_usd <= 0:
        return False, ""
    used = month_usage(db, tenant_id)["estimated_cost_usd"]
    if used >= row.monthly_cap_usd:
        return True, (
            f"本月 AI 估算费用 ${used:.2f} 已达你设置的上限 "
            f"${row.monthly_cap_usd:.2f}，已自动回退本地规则模式；"
            "调高上限或下月自动恢复。")
    return False, ""


def public_view(db: Session, tenant_id: int, can_edit: bool) -> dict:
    row = _row(db, tenant_id)
    eff = effective_config(db, tenant_id)
    blocked, blocked_reason = cap_blocked(db, tenant_id)
    return {
        "presets": PRESETS,
        "can_edit": can_edit,
        "configured": bool(row and row.api_key_encrypted),
        "enabled": bool(row and row.enabled),
        "preset": row.preset if row else "deepseek",
        "base_url": row.base_url if row else "",
        "model": row.model if row else "",
        # 永不回传明文，只给掩码尾 4 位让商家确认填的是哪把 Key
        "api_key_masked": f"••••{row.api_key_last4}" if row and row.api_key_last4 else "",
        "monthly_cap_enabled": bool(row and row.monthly_cap_enabled),
        "monthly_cap_usd": row.monthly_cap_usd if row else 10.0,
        "last_test_at": row.last_test_at.isoformat() if row and row.last_test_at else None,
        "last_test_ok": row.last_test_ok if row else None,
        "last_test_message": row.last_test_message if row else "",
        "mode": ("external" if eff and not blocked else "local"),
        "mode_source": eff["source"] if eff else "",
        "cap_blocked": blocked,
        "cap_blocked_reason": blocked_reason,
        "usage": month_usage(db, tenant_id),
        "local_mode_note": (
            "当前为本地规则模式：不花钱、不用 Key，但回复是按产品资料"
            "抽取拼装的模板式回答，实时对话的自然度和理解力有限。"
            "接入你自己的 AI 模型后，回复会像真人客服一样流畅，"
            "费用从你自己的 API 账户扣除。"),
    }


def _validate_base_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url.startswith(("https://", "http://")) or len(url) > 300:
        raise HTTPException(status_code=422, detail="接口地址需以 https:// 开头")
    return url


def save_config(db: Session, user: User, patch: dict) -> dict:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以修改 AI 模型配置")
    preset = str(patch.get("preset") or "custom")
    if preset not in PRESET_IDS:
        raise HTTPException(status_code=422, detail="未知服务商")
    base_url = _validate_base_url(str(patch.get("base_url") or ""))
    model = str(patch.get("model") or "").strip()
    if not model or len(model) > 80:
        raise HTTPException(status_code=422, detail="请填写模型名")
    row = _row(db, user.tenant_id)
    if row is None:
        row = AiModelConfig(tenant_id=user.tenant_id)
        db.add(row)
    new_key = str(patch.get("api_key") or "").strip()
    if new_key:
        if len(new_key) < 8 or len(new_key) > 400:
            raise HTTPException(status_code=422, detail="API Key 长度不正常，请检查是否复制完整")
        row.api_key_encrypted = encrypt_key(new_key)
        row.api_key_last4 = new_key[-4:]
    elif not row.api_key_encrypted:
        raise HTTPException(status_code=422, detail="请先填写 API Key")
    row.preset = preset
    row.base_url = base_url
    row.model = model
    row.enabled = bool(patch.get("enabled", True))
    row.monthly_cap_enabled = bool(patch.get("monthly_cap_enabled", False))
    try:
        cap = float(patch.get("monthly_cap_usd") or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="月度上限必须是数字")
    if not (0 <= cap <= 100000):
        raise HTTPException(status_code=422, detail="月度上限取值不正常")
    row.monthly_cap_usd = cap
    row.updated_by = user.email
    db.flush()
    # 保存即启用：四条模型路由同步指向外部模型，问答/Agent 立即走商家配置
    if row.enabled:
        from .settings import update_settings
        update_settings(db, user, {
            "model_route_default_provider": "openai_compatible",
            "model_route_default_model": model,
            "model_route_complex_provider": "openai_compatible",
            "model_route_complex_model": model,
            "model_route_low_confidence_provider": "openai_compatible",
            "model_route_low_confidence_model": model,
            "model_route_spanish_provider": "openai_compatible",
            "model_route_spanish_model": model,
        })
    audit.record(
        db, user.tenant_id, "ai_config_updated", actor=user.email,
        payload={"preset": preset, "model": model, "enabled": row.enabled,
                 "key_changed": bool(new_key),
                 "monthly_cap_enabled": row.monthly_cap_enabled},
        commit=True,
    )
    return public_view(db, user.tenant_id, can_edit=True)


def delete_config(db: Session, user: User) -> dict:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以删除 AI 模型配置")
    row = _row(db, user.tenant_id)
    if row:
        db.delete(row)
        db.flush()
    audit.record(db, user.tenant_id, "ai_config_deleted", actor=user.email,
                 payload={}, commit=True)
    return public_view(db, user.tenant_id, can_edit=True)


def _chat_completion(base_url: str, api_key: str, model: str,
                     messages: list[dict], timeout: float = 20,
                     max_tokens: int | None = None) -> dict:
    """OpenAI 兼容 chat/completions 原始调用，返回完整 JSON（含 usage）。"""
    payload: dict = {"model": model, "messages": messages, "temperature": 0.2}
    if max_tokens:
        payload["max_tokens"] = max_tokens
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def friendly_error(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        body = ""
        try:
            body = exc.read().decode(errors="replace")[:300]
        except Exception:
            pass
        if exc.code in (401, 403):
            return "Key 无效或没有权限：请确认 Key 复制完整、账号已开通该模型。"
        if exc.code == 402:
            return "账户余额不足：请到服务商平台充值后再试。"
        if exc.code == 404:
            return "接口地址或模型名不对：请检查 Base URL 与模型名是否与服务商文档一致。"
        if exc.code == 429:
            return "调用太频繁或额度受限：稍等一会儿再试，或检查账户额度。"
        return f"服务商返回错误（HTTP {exc.code}）：{body or '请稍后重试'}"
    if isinstance(exc, (urllib.error.URLError, TimeoutError, OSError)):
        return "连不上服务商接口：请检查接口地址是否正确、服务器网络是否能访问外网。"
    return f"测试失败：{exc}"


def test_connection(db: Session, user: User, patch: dict) -> dict:
    """真实发一条最小请求验证。可用未保存的表单值测，也可测已保存配置。"""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以测试 AI 模型连接")
    base_url = str(patch.get("base_url") or "").strip()
    model = str(patch.get("model") or "").strip()
    api_key = str(patch.get("api_key") or "").strip()
    row = _row(db, user.tenant_id)
    if not api_key and row and row.api_key_encrypted:
        api_key = decrypt_key(row.api_key_encrypted)
        base_url = base_url or row.base_url
        model = model or row.model
    if not (base_url and model and api_key):
        raise HTTPException(status_code=422, detail="请先填好接口地址、模型名和 API Key 再测试")
    base_url = _validate_base_url(base_url)
    ok, message, usage = False, "", {}
    try:
        data = _chat_completion(
            base_url, api_key, model,
            [{"role": "user", "content": "Reply with OK only."}],
            timeout=20, max_tokens=8)
        content = (data["choices"][0]["message"]["content"] or "").strip()
        usage = data.get("usage") or {}
        ok = True
        message = f"连接成功，模型已响应（{content[:40] or 'OK'}）。保存后问答、草稿与翻译将走这个模型。"
    except Exception as exc:  # 商家语言化错误，不崩、不回显 Key
        message = friendly_error(exc)
    if row:
        row.last_test_at = datetime.now(timezone.utc)
        row.last_test_ok = ok
        row.last_test_message = message[:300]
        db.flush()
    audit.record(
        db, user.tenant_id, "ai_config_tested", actor=user.email,
        payload={"model": model, "ok": ok}, commit=True)
    return {"ok": ok, "message": message, "usage": usage}
