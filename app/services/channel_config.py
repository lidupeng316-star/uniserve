"""商家自助渠道凭据（邮箱/Shopify/WhatsApp/亚马逊）。

与 AI 模型接入同一套纪律：密钥 Fernet 加密落库、接口只回掩码尾 4 位、
仅管理员可改/测/删、审计只记动作不记凭据值。状态由真实测试驱动：
未配置 / 待验证（已填未测或测试失败）/ 已接入（测试通过）。
环境变量仍可作部署级兜底（商家未自助填写时），状态标注来源。
"""
import imaplib
import json
import os
import smtplib
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ChannelCredential, User
from . import audit
from .ai_config import decrypt_key, encrypt_key

# 字段规格：商家在接入中心卡片里直接填。secret=True 加密存储只回掩码。
FIELD_SPECS: dict[str, list[dict]] = {
    "email": [
        {"name": "email_address", "label": "客服邮箱地址", "type": "text",
         "required": True, "placeholder": "support@你的域名.com",
         "help": "买家发到这个邮箱的邮件会进工作台，回复也从这个邮箱发出。"},
        {"name": "imap_host", "label": "收信服务器（IMAP）", "type": "text",
         "required": True, "placeholder": "imap.gmail.com",
         "help": "在邮箱服务商帮助里查 IMAP 地址；QQ 邮箱是 imap.qq.com，163 是 imap.163.com。"},
        {"name": "imap_port", "label": "IMAP 端口", "type": "number",
         "required": False, "default": "993", "placeholder": "993", "help": ""},
        {"name": "smtp_host", "label": "发信服务器（SMTP）", "type": "text",
         "required": True, "placeholder": "smtp.gmail.com",
         "help": "QQ 邮箱是 smtp.qq.com，163 是 smtp.163.com。"},
        {"name": "smtp_port", "label": "SMTP 端口", "type": "number",
         "required": False, "default": "465", "placeholder": "465",
         "help": "465 为加密端口，587 为 STARTTLS。"},
        {"name": "username", "label": "登录账号", "type": "text",
         "required": False, "placeholder": "通常就是邮箱地址本身",
         "help": "留空则用客服邮箱地址登录。"},
        {"name": "password", "label": "应用专用密码", "type": "secret",
         "required": True, "placeholder": "在邮箱设置里生成的应用专用密码",
         "help": "不要填邮箱登录密码：在邮箱设置里开启 IMAP/SMTP 后生成应用专用密码填这里。加密存在你自己的服务器上。"},
    ],
    "shopify": [
        {"name": "shop_domain", "label": "店铺域名", "type": "text",
         "required": True, "placeholder": "your-store.myshopify.com",
         "help": "Shopify 后台地址栏里的 xxx.myshopify.com，不要带 https://。"},
        {"name": "access_token", "label": "Admin API 访问令牌", "type": "secret",
         "required": True, "placeholder": "shpat_ 开头的令牌",
         "help": "Shopify 后台 → 设置 → 应用 → 开发应用 → 创建应用，授予读产品/读订单权限，安装后复制 Admin API 访问令牌填这里。"},
    ],
    "whatsapp": [
        {"name": "phone_number_id", "label": "Phone Number ID", "type": "text",
         "required": True, "placeholder": "Meta 后台 WhatsApp → API 设置里的一串数字",
         "help": "在 Meta 开发者后台你的应用 → WhatsApp → API 设置页面能看到。"},
        {"name": "access_token", "label": "访问令牌（Access Token）", "type": "secret",
         "required": True, "placeholder": "Meta 后台生成的永久访问令牌",
         "help": "建议用系统用户生成的永久令牌，临时令牌 24 小时过期。"},
        {"name": "verify_token", "label": "Verify Token（自己定一串）", "type": "secret",
         "required": True, "placeholder": "自己编一串，如 uniserve-2026",
         "help": "把下方展示的 Webhook 地址和这串 Verify Token 一起填到 Meta 后台的 Webhook 配置里。"},
        {"name": "app_secret", "label": "App Secret（可选，验签用）", "type": "secret",
         "required": False, "placeholder": "Meta 应用设置里的 App Secret",
         "help": "填了会校验每条回调签名，防伪造消息；不填则只校验 Verify Token。"},
    ],
    "amazon": [
        {"name": "client_id", "label": "LWA Client ID", "type": "text",
         "required": True, "placeholder": "amzn1.application-oa2-client.…",
         "help": "卖家中心 SP-API 应用创建后在应用详情里能看到。"},
        {"name": "client_secret", "label": "LWA Client Secret", "type": "secret",
         "required": True, "placeholder": "应用详情里的 Client Secret", "help": ""},
        {"name": "refresh_token", "label": "Refresh Token", "type": "secret",
         "required": True, "placeholder": "Atzr| 开头，授权后生成",
         "help": "在卖家中心对应用点「授权」后生成的 Refresh Token。"},
        {"name": "marketplace_id", "label": "Marketplace ID", "type": "text",
         "required": True, "placeholder": "美国站 ATVPDKIKX0DER",
         "help": "你销售的站点 ID：美国 ATVPDKIKX0DER、英国 A1F83G8C2ARO7P、德国 A1PA6795UKMFR9、日本 A1VC38T7YXB528。"},
        {"name": "seller_id", "label": "卖家 ID（可选）", "type": "text",
         "required": False, "placeholder": "卖家中心账号信息里的 Merchant ID", "help": ""},
    ],
}
KINDS = list(FIELD_SPECS)

# 环境变量兜底映射（部署级配置，商家未自助填写时生效）
_ENV_MAP = {
    "email": {"email_address": "UNISERVE_EMAIL_FROM",
              "imap_host": "UNISERVE_EMAIL_IMAP_HOST",
              "imap_port": "UNISERVE_EMAIL_IMAP_PORT",
              "smtp_host": "UNISERVE_EMAIL_SMTP_HOST",
              "smtp_port": "UNISERVE_EMAIL_SMTP_PORT",
              "username": "UNISERVE_EMAIL_IMAP_USER",
              "password": "UNISERVE_EMAIL_IMAP_PASSWORD"},
    "shopify": {"shop_domain": "UNISERVE_SHOPIFY_SHOP_DOMAIN",
                "access_token": "UNISERVE_SHOPIFY_ACCESS_TOKEN"},
    "whatsapp": {"phone_number_id": "UNISERVE_WHATSAPP_PHONE_NUMBER_ID",
                 "access_token": "UNISERVE_WHATSAPP_ACCESS_TOKEN",
                 "verify_token": "UNISERVE_WHATSAPP_VERIFY_TOKEN",
                 "app_secret": "UNISERVE_WHATSAPP_APP_SECRET"},
    "amazon": {"client_id": "UNISERVE_AMAZON_SP_API_CLIENT_ID",
               "client_secret": "UNISERVE_AMAZON_SP_API_CLIENT_SECRET",
               "refresh_token": "UNISERVE_AMAZON_SP_API_REFRESH_TOKEN",
               "marketplace_id": "UNISERVE_AMAZON_MARKETPLACE_ID",
               "seller_id": "UNISERVE_AMAZON_SELLER_ID"},
}


def _row(db: Session, tenant_id: int, kind: str) -> ChannelCredential | None:
    return db.scalar(select(ChannelCredential).where(
        ChannelCredential.tenant_id == tenant_id,
        ChannelCredential.kind == kind))


def _loads(text: str) -> dict:
    try:
        return json.loads(text or "{}")
    except json.JSONDecodeError:
        return {}


def effective_config(db: Session, tenant_id: int, kind: str) -> dict | None:
    """生效凭据（含解密密钥，仅服务端内部用）。商家配置优先，环境变量兜底。"""
    row = _row(db, tenant_id, kind)
    if row and row.enabled:
        cfg = dict(_loads(row.config_json))
        for name, cipher in _loads(row.secrets_json).items():
            cfg[name] = decrypt_key(cipher)
        if _required_filled(kind, cfg):
            cfg["_source"] = "merchant"
            cfg["_test_ok"] = bool(row.last_test_ok)
            return cfg
    env_cfg = {name: (os.environ.get(var) or "").strip()
               for name, var in _ENV_MAP.get(kind, {}).items()}
    env_cfg = {k: v for k, v in env_cfg.items() if v}
    if env_cfg and _required_filled(kind, env_cfg):
        env_cfg["_source"] = "env"
        env_cfg["_test_ok"] = False
        return env_cfg
    return None


def _required_filled(kind: str, cfg: dict) -> bool:
    return all(str(cfg.get(f["name"]) or "").strip()
               for f in FIELD_SPECS[kind] if f["required"])


def status_of(db: Session, tenant_id: int, kind: str) -> dict:
    row = _row(db, tenant_id, kind)
    cfg = effective_config(db, tenant_id, kind)
    if cfg and cfg.get("_test_ok"):
        status, label = "connected", "已接入"
        detail = "凭据已保存且测试通过，真实收发/同步已启用。"
    elif cfg:
        status, label = "configured", "待验证"
        detail = ("凭据已保存，点「测试连接」验证通过后才算接入成功。"
                  if cfg["_source"] == "merchant"
                  else "部署环境变量已配置，尚未做真实连接验证。")
    else:
        status, label = "not_configured", "未接入"
        detail = "在下方表单填你自己的凭据即可接入，不用找服务方。"
    return {"status": status, "status_label": label, "detail": detail,
            "source": cfg["_source"] if cfg else "",
            "last_test_at": row.last_test_at.isoformat() if row and row.last_test_at else None,
            "last_test_ok": row.last_test_ok if row else None,
            "last_test_message": row.last_test_message if row else ""}


def public_view(db: Session, tenant_id: int, kind: str, can_edit: bool) -> dict:
    row = _row(db, tenant_id, kind)
    plain = _loads(row.config_json) if row else {}
    last4 = _loads(row.secret_last4_json) if row else {}
    fields = []
    for spec in FIELD_SPECS[kind]:
        item = dict(spec)
        if spec["type"] == "secret":
            item["value"] = ""
            item["masked"] = f"••••{last4[spec['name']]}" if last4.get(spec["name"]) else ""
        else:
            item["value"] = plain.get(spec["name"], spec.get("default", ""))
            item["masked"] = ""
        fields.append(item)
    return {"kind": kind, "fields": fields, "can_edit": can_edit,
            "configured": bool(row), "enabled": bool(row and row.enabled),
            **status_of(db, tenant_id, kind)}


def save_config(db: Session, user: User, kind: str, patch: dict) -> dict:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以修改渠道凭据")
    if kind not in FIELD_SPECS:
        raise HTTPException(status_code=404, detail="渠道不存在")
    row = _row(db, user.tenant_id, kind)
    if row is None:
        row = ChannelCredential(tenant_id=user.tenant_id, kind=kind)
        db.add(row)
    plain = _loads(row.config_json)
    secrets = _loads(row.secrets_json)
    last4 = _loads(row.secret_last4_json)
    changed_secret = False
    for spec in FIELD_SPECS[kind]:
        name = spec["name"]
        if name not in patch:
            continue
        value = str(patch.get(name) or "").strip()
        if spec["type"] == "secret":
            if value:
                if len(value) > 2000:
                    raise HTTPException(status_code=422, detail=f"{spec['label']}过长")
                secrets[name] = encrypt_key(value)
                last4[name] = value[-4:]
                changed_secret = True
        else:
            if len(value) > 300:
                raise HTTPException(status_code=422, detail=f"{spec['label']}过长")
            plain[name] = value
    merged = dict(plain)
    for name, cipher in secrets.items():
        merged[name] = decrypt_key(cipher)
    missing = [f["label"] for f in FIELD_SPECS[kind]
               if f["required"] and not str(merged.get(f["name"]) or "").strip()]
    if missing:
        raise HTTPException(status_code=422,
                            detail="还缺必填项：" + "、".join(missing))
    row.config_json = json.dumps(plain, ensure_ascii=False)
    row.secrets_json = json.dumps(secrets)
    row.secret_last4_json = json.dumps(last4)
    row.enabled = bool(patch.get("enabled", True))
    row.updated_by = user.email
    # 凭据变更后旧测试结果失效，状态回到待验证
    row.last_test_ok = None
    row.last_test_message = ""
    db.flush()
    audit.record(db, user.tenant_id, "channel_config_updated", actor=user.email,
                 payload={"kind": kind, "secret_changed": changed_secret,
                          "enabled": row.enabled}, commit=True)
    return public_view(db, user.tenant_id, kind, can_edit=True)


def delete_config(db: Session, user: User, kind: str) -> dict:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以删除渠道凭据")
    row = _row(db, user.tenant_id, kind)
    if row:
        db.delete(row)
        db.flush()
    audit.record(db, user.tenant_id, "channel_config_deleted", actor=user.email,
                 payload={"kind": kind}, commit=True)
    return public_view(db, user.tenant_id, kind, can_edit=True)


def _merged_for_test(db: Session, tenant_id: int, kind: str, patch: dict) -> dict:
    """测试用合并配置：表单新值优先，密钥留空用已保存的。"""
    cfg = effective_config(db, tenant_id, kind) or {}
    cfg = {k: v for k, v in cfg.items() if not k.startswith("_")}
    for spec in FIELD_SPECS[kind]:
        value = str(patch.get(spec["name"]) or "").strip()
        if value:
            cfg[spec["name"]] = value
    missing = [f["label"] for f in FIELD_SPECS[kind]
               if f["required"] and not str(cfg.get(f["name"]) or "").strip()]
    if missing:
        raise HTTPException(status_code=422,
                            detail="先填好再测试，还缺：" + "、".join(missing))
    return cfg


def _http_json(req: urllib.request.Request, timeout: float = 20) -> dict:
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode() or "{}")


def _friendly_http(exc: Exception, what: str) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return f"{what}凭据无效或权限不足：请确认令牌复制完整、权限已授予。"
        if exc.code == 404:
            return f"{what}地址不对：请检查填写的域名/ID 是否正确。"
        if exc.code == 429:
            return f"{what}调用太频繁：稍等一会儿再试。"
        return f"{what}返回错误（HTTP {exc.code}），请稍后重试或检查配置。"
    if isinstance(exc, (urllib.error.URLError, TimeoutError, OSError)):
        return f"连不上{what}：请检查地址是否正确、服务器网络是否能访问外网。"
    return f"{what}测试失败：{exc}"


# ---- 各渠道真实测试连接 ----

def _test_email(cfg: dict) -> str:
    user = cfg.get("username") or cfg["email_address"]
    imap_port = int(cfg.get("imap_port") or 993)
    with imaplib.IMAP4_SSL(cfg["imap_host"], imap_port, timeout=20) as imap:
        imap.login(user, cfg["password"])
        imap.select("INBOX", readonly=True)
    smtp_port = int(cfg.get("smtp_port") or 465)
    if smtp_port == 465:
        with smtplib.SMTP_SSL(cfg["smtp_host"], smtp_port, timeout=20) as smtp:
            smtp.login(user, cfg["password"])
    else:
        with smtplib.SMTP(cfg["smtp_host"], smtp_port, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(user, cfg["password"])
    return "邮箱收发登录都成功：买家邮件会自动进工作台，回复会从这个邮箱发出。"


def _test_shopify(cfg: dict) -> str:
    domain = cfg["shop_domain"].replace("https://", "").strip("/")
    req = urllib.request.Request(
        f"https://{domain}/admin/api/2024-10/shop.json",
        headers={"X-Shopify-Access-Token": cfg["access_token"]})
    data = _http_json(req)
    name = (data.get("shop") or {}).get("name") or domain
    return f"Shopify 连接成功：已连上店铺「{name}」，可同步产品与订单。"


def _test_whatsapp(cfg: dict) -> str:
    req = urllib.request.Request(
        f"https://graph.facebook.com/v21.0/{cfg['phone_number_id']}"
        "?fields=display_phone_number,verified_name",
        headers={"Authorization": f"Bearer {cfg['access_token']}"})
    data = _http_json(req)
    number = data.get("display_phone_number") or cfg["phone_number_id"]
    return (f"WhatsApp 连接成功：企业号 {number}。"
            "记得把下方 Webhook 地址与 Verify Token 填到 Meta 后台，买家消息才会进来。")


def amazon_access_token(cfg: dict) -> str:
    """LWA refresh token 换 access token（真实调用）。"""
    body = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "refresh_token": cfg["refresh_token"],
        "client_id": cfg["client_id"],
        "client_secret": cfg["client_secret"],
    }).encode()
    req = urllib.request.Request(
        "https://api.amazon.com/auth/o2/token", data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST")
    data = _http_json(req)
    token = data.get("access_token") or ""
    if not token:
        raise RuntimeError("亚马逊未返回 access token，请检查授权是否有效")
    return token


def _test_amazon(cfg: dict) -> str:
    amazon_access_token(cfg)
    return ("亚马逊授权验证成功：LWA 已换到 access token。"
            "站内信同步受 SP-API Messaging 权限限制，见卡片说明。")


_TESTERS = {"email": _test_email, "shopify": _test_shopify,
            "whatsapp": _test_whatsapp, "amazon": _test_amazon}
_LABELS = {"email": "邮箱", "shopify": "Shopify",
           "whatsapp": "WhatsApp", "amazon": "亚马逊"}


def test_connection(db: Session, user: User, kind: str, patch: dict) -> dict:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以测试渠道连接")
    if kind not in FIELD_SPECS:
        raise HTTPException(status_code=404, detail="渠道不存在")
    cfg = _merged_for_test(db, user.tenant_id, kind, patch)
    ok, message = False, ""
    try:
        message = _TESTERS[kind](cfg)
        ok = True
    except imaplib.IMAP4.error:
        message = "邮箱收信登录失败：请确认开启了 IMAP，且填的是应用专用密码不是登录密码。"
    except smtplib.SMTPAuthenticationError:
        message = "邮箱发信登录失败：请确认开启了 SMTP，应用专用密码是否正确。"
    except Exception as exc:
        message = _friendly_http(exc, _LABELS[kind])
    row = _row(db, user.tenant_id, kind)
    if row:
        row.last_test_at = datetime.now(timezone.utc)
        row.last_test_ok = ok
        row.last_test_message = message[:400]
        db.flush()
    audit.record(db, user.tenant_id, "channel_config_tested", actor=user.email,
                 payload={"kind": kind, "ok": ok}, commit=True)
    return {"ok": ok, "message": message,
            "status": status_of(db, user.tenant_id, kind)}
