from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DATABASE_URL

connect_args = ({"check_same_thread": False, "timeout": 30}
                if DATABASE_URL.startswith("sqlite") else {})
engine = create_engine(DATABASE_URL, connect_args=connect_args)

if DATABASE_URL.startswith("sqlite"):
    from sqlalchemy import event

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# 轻量迁移登记：表 -> {列名: SQLite 列定义}。create_all 只建新表，
# 已有表的新列在此补齐，老开发库升级不丢数据。
# 生产 PostgreSQL 应改用正式迁移工具（Alembic）。
_LIGHT_MIGRATIONS: dict[str, dict[str, str]] = {
    # 阶段 2：买家手机号（身份校验要素）
    "customers": {"phone": "VARCHAR(32) DEFAULT ''"},
    # 阶段 3：转人工/解决时间点（等待时长与分析口径）
    "conversations": {
        "handoff_at": "DATETIME",
        "resolved_at": "DATETIME",
    },
    # 阶段 5：演示只读租户、渠道/产品/订单来源标注
    "tenants": {
        "is_demo": "BOOLEAN DEFAULT 0",
        "is_readonly": "BOOLEAN DEFAULT 0",
    },
    "channels": {"external_id": "VARCHAR(160) DEFAULT ''"},
    "products": {
        "source": "VARCHAR(32) DEFAULT 'manual'",
        "external_id": "VARCHAR(160) DEFAULT ''",
    },
    "orders": {
        "source": "VARCHAR(32) DEFAULT 'manual'",
        "external_id": "VARCHAR(160) DEFAULT ''",
    },
}


def ensure_schema() -> None:
    # 退货幂等（审计 P1）：同租户同订单至多一张 pending 申请单
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_return_pending "
                "ON return_requests(tenant_id, order_id) "
                "WHERE status='pending'"))
    except Exception:
        pass
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    for table, columns in _LIGHT_MIGRATIONS.items():
        if table not in tables:
            continue
        existing = {c["name"] for c in insp.get_columns(table)}
        for name, ddl in columns.items():
            if name not in existing:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
