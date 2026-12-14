from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .db import Base, SessionLocal, engine
from .knowledge_seed import seed_knowledge_if_empty
from .routers import auth, catalog, conversations, knowledge, qa
from .seed import seed_if_empty

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed_if_empty(db)
        seed_knowledge_if_empty(db)
    yield


app = FastAPI(title="UniServe 跨境电商智能客服", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(conversations.router)
app.include_router(catalog.router)
app.include_router(knowledge.router)
app.include_router(qa.router)


@app.get("/api/health")
def health():
    return {"ok": True, "service": "uniserve", "stage": 1}


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/widget")
def widget():
    """网页客服组件演示页（买家视角）。"""
    return FileResponse(STATIC_DIR / "widget.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
