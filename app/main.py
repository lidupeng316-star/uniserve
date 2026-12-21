import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .db import Base, SessionLocal, engine, ensure_schema
from .catalog_seed import seed_catalog_v2_if_needed, seed_csv_products_if_needed
from .knowledge_seed import seed_knowledge_if_empty
from .models import Tenant, User
from .routers import (
    agent,
    ai_settings,
    analytics,
    auth,
    channels,
    compliance,
    catalog,
    conversations,
    knowledge,
    onboarding,
    qa,
    settings,
    translate,
)
from .security import decode_token
from .seed import seed_if_empty, seed_stage2_if_needed
from .seed_stage3 import seed_stage3_if_needed
from .seed_stage4 import seed_stage4_if_needed
from .seed_stage5 import seed_stage5_if_needed

STATIC_DIR = Path(__file__).parent / "static"


async def _email_poll_loop():
    """客服邮箱定时轮询：按商家设置 email_poll_minutes 拉未读邮件进队列。

    只处理已自助配置邮箱的租户；单租户失败不影响其他租户，不刷屏日志。
    """
    import time as _time

    from sqlalchemy import select as _select

    from .models import ChannelCredential
    from .services import channel_config, channels as channels_svc
    from .services.settings import get_settings

    last_poll: dict[int, float] = {}
    while True:
        await asyncio.sleep(60)
        try:
            with SessionLocal() as db:
                rows = db.scalars(_select(ChannelCredential).where(
                    ChannelCredential.kind == "email",
                    ChannelCredential.enabled.is_(True))).all()
                for row in rows:
                    interval = int(get_settings(db, row.tenant_id).get(
                        "email_poll_minutes") or 5) * 60
                    if _time.monotonic() - last_poll.get(row.tenant_id, 0) < interval:
                        continue
                    last_poll[row.tenant_id] = _time.monotonic()
                    cfg = channel_config.effective_config(
                        db, row.tenant_id, "email")
                    if not cfg:
                        continue
                    try:
                        mails = await asyncio.to_thread(
                            channels_svc.fetch_email_inbound, cfg)
                    except Exception:
                        continue
                    for mail in mails:
                        channels_svc.ingest_inbound(
                            db, row.tenant_id, "email",
                            customer_name=mail["from"] or "买家",
                            email=mail.get("email", ""), body=mail["body"],
                            subject=mail["subject"], actor="email_poll",
                            simulated=False)
        except asyncio.CancelledError:
            raise
        except Exception:
            continue


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(engine)
    ensure_schema()
    with SessionLocal() as db:
        seed_if_empty(db)
        seed_stage2_if_needed(db)
        seed_knowledge_if_empty(db)
        seed_catalog_v2_if_needed(db)
        seed_csv_products_if_needed(db)
        seed_stage3_if_needed(db)
        seed_stage4_if_needed(db)
        seed_stage5_if_needed(db)
    poll_task = asyncio.create_task(_email_poll_loop())
    try:
        yield
    finally:
        poll_task.cancel()


app = FastAPI(title="UniServe 跨境电商智能客服", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(conversations.router)
app.include_router(catalog.router)
app.include_router(knowledge.router)
app.include_router(qa.router)
app.include_router(agent.router)
app.include_router(analytics.router)
app.include_router(settings.router)
app.include_router(ai_settings.router)
app.include_router(compliance.router)
app.include_router(channels.router)
app.include_router(onboarding.router)
app.include_router(translate.router)


@app.get("/api/health")
def health():
    return {"ok": True, "service": "uniserve", "stage": 5, "version": "b2501c3"}


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.middleware("http")
async def readonly_demo_guard(request: Request, call_next):
    """只读演示租户守卫（阶段 5）：演示账号登录后全部写操作 403。

    在中间件层收口，避免某个写接口漏加只读校验；登录接口除外。
    """
    if (request.method in ("POST", "PUT", "PATCH", "DELETE")
            and request.url.path.startswith("/api/")
            and request.url.path != "/api/auth/login"):
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        payload = decode_token(token) if token else None
        if payload:
            with SessionLocal() as db:
                user = db.get(User, payload["sub"])
                tenant = db.get(Tenant, user.tenant_id) if user else None
                if tenant is not None and tenant.is_readonly:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "演示租户为只读模式：可以查看会话与数据，"
                                           "不能回复、修改设置或导入内容"})
    return await call_next(request)


@app.get("/demo")
def demo():
    """公开演示站（买家视角）：与 /widget 同一客服组件演示页。

    商家工作台只读演示账号 demo@demo.uniserve 登录 / 即可。
    """
    return FileResponse(STATIC_DIR / "widget.html")


@app.get("/widget")
def widget():
    """网页客服组件演示页（买家视角）。"""
    return FileResponse(STATIC_DIR / "widget.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
