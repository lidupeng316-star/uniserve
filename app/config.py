import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# 阶段 0/1 用 SQLite；切 PostgreSQL+pgvector 时改此连接串
# （例如 postgresql+psycopg://user:pass@host:5432/uniserve），模型层无需改动。
DATABASE_URL = os.environ.get(
    "UNISERVE_DATABASE_URL", f"sqlite:///{BASE_DIR / 'uniserve.db'}"
)
SECRET_KEY = os.environ.get("UNISERVE_SECRET_KEY", "dev-only-change-me")
TOKEN_TTL_SECONDS = int(os.environ.get("UNISERVE_TOKEN_TTL", "86400"))

# ---- 阶段 1 知识库 / RAG ----
# 切分与置信度门控（新规则进配置，不写死在引擎里）
KB_CHUNK_SIZE = int(os.environ.get("UNISERVE_KB_CHUNK_SIZE", "700"))
KB_CHUNK_OVERLAP = int(os.environ.get("UNISERVE_KB_CHUNK_OVERLAP", "80"))
QA_CONFIDENCE_THRESHOLD = float(os.environ.get("UNISERVE_QA_THRESHOLD", "0.35"))
# 网页客服组件演示绑定的租户（公开问答端点只服务该租户；设 0 关闭）
WIDGET_TENANT_ID = int(os.environ.get("UNISERVE_WIDGET_TENANT_ID", "1"))

# ---- LLM 网关（默认本地抽取式生成，零费用、零密钥）----
# 接真实大模型时设置以下环境变量（OpenAI 兼容接口），未配置不报错、不假装调用：
#   UNISERVE_LLM_PROVIDER=openai_compatible
#   UNISERVE_LLM_BASE_URL=https://api.example.com/v1
#   UNISERVE_LLM_API_KEY=...（只走环境变量，禁止写进代码/仓库）
#   UNISERVE_LLM_MODEL=...
LLM_PROVIDER = os.environ.get("UNISERVE_LLM_PROVIDER", "local_extractive")
LLM_BASE_URL = os.environ.get("UNISERVE_LLM_BASE_URL", "")
LLM_API_KEY = os.environ.get("UNISERVE_LLM_API_KEY", "")
LLM_MODEL = os.environ.get("UNISERVE_LLM_MODEL", "")
LLM_TIMEOUT_SECONDS = float(os.environ.get("UNISERVE_LLM_TIMEOUT", "30"))
