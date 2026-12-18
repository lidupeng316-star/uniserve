import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# 阶段 0/1 用 SQLite；切 PostgreSQL+pgvector 时改此连接串
# （例如 postgresql+psycopg://user:pass@host:5432/uniserve），模型层无需改动。
DATABASE_URL = os.environ.get(
    "UNISERVE_DATABASE_URL", f"sqlite:///{BASE_DIR / 'uniserve.db'}"
)
SECRET_KEY = os.environ.get("UNISERVE_SECRET_KEY", "dev-only-change-me")
# 生产拒绝默认密钥启动（Codex 审计 P0）：UNISERVE_ENV=production 时强制
if os.environ.get("UNISERVE_ENV") == "production" and SECRET_KEY in (
        "dev-only-change-me", "change-me-in-production", ""):
    raise RuntimeError(
        "生产环境必须设置强随机 UNISERVE_SECRET_KEY，拒绝以默认密钥启动")
TOKEN_TTL_SECONDS = int(os.environ.get("UNISERVE_TOKEN_TTL", "86400"))

# ---- 阶段 1 知识库 / RAG ----
# 切分与置信度门控（新规则进配置，不写死在引擎里）
KB_CHUNK_SIZE = int(os.environ.get("UNISERVE_KB_CHUNK_SIZE", "700"))
KB_CHUNK_OVERLAP = int(os.environ.get("UNISERVE_KB_CHUNK_OVERLAP", "80"))
# 500 题刁钻集校准（2026-12-16）：0.35 误杀过多库内问题，降至 0.30
# 并配合分级门（关键属性覆盖硬线 + 生成层拒答兜底），见 services/qa.py
QA_CONFIDENCE_THRESHOLD = float(os.environ.get("UNISERVE_QA_THRESHOLD", "0.30"))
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

# ---- 阶段 2 Agent 工具调用 / 状态机（新规则进配置，不写死在引擎里）----
AGENT_MAX_SLOT_ATTEMPTS = int(os.environ.get("UNISERVE_AGENT_MAX_SLOT_ATTEMPTS", "3"))
AGENT_MAX_IDENTITY_FAILURES = int(os.environ.get("UNISERVE_AGENT_MAX_IDENTITY_FAILURES", "2"))
AGENT_SESSION_TTL_MINUTES = int(os.environ.get("UNISERVE_AGENT_SESSION_TTL_MINUTES", "30"))
# 意图分类 provider：默认 local_rules（本地规则+关键词，可解释、零费用）；
# 预留 llm 预留接口，配置后仍需实现 provider 才能启用，未实现时回退本地规则。
AGENT_INTENT_PROVIDER = os.environ.get("UNISERVE_AGENT_INTENT_PROVIDER", "local_rules")

# ---- 阶段 3 人工工作台 / 分析面板 ----
# 商家可调项（队列排序权重、分析窗口、知识缺口阈值、快捷回复模板）存
# tenant_settings 表，由工作台设置中心修改；这里只给新租户的出厂默认值，
# 可用环境变量覆盖出厂值。字段定义与校验见 services/settings.py。
QUEUE_SORT_ENABLED = os.environ.get("UNISERVE_QUEUE_SORT_ENABLED", "1") == "1"
ANALYTICS_WINDOW_DAYS = int(os.environ.get("UNISERVE_ANALYTICS_WINDOW_DAYS", "30"))

# ---- 阶段 5 渠道接入 / 演示站 / 开通向导 ----
# 密钥只走环境变量；未配置时渠道状态如实标注「模拟/未配置」，绝不假装接通。
# 公开演示：开时 widget 可用演示 Key（仅演示租户）；关时必须每店铺 API Key。
PUBLIC_DEMO_ENABLED = os.environ.get("UNISERVE_PUBLIC_DEMO_ENABLED", "0") == "1"
DEMO_WIDGET_KEY = os.environ.get("UNISERVE_DEMO_WIDGET_KEY", "demo-widget-key")
# 渠道模拟入站/同步开关（生产接真实渠道后可关，关后模拟端点 403）
CHANNEL_SIMULATION_ENABLED = (
    os.environ.get("UNISERVE_CHANNEL_SIMULATION_ENABLED", "1") == "1")
# widget 限流出厂值（每 Key 每分钟请求数，商家可在设置中心改）
WIDGET_RATE_LIMIT_PER_MINUTE = int(
    os.environ.get("UNISERVE_WIDGET_RATE_LIMIT_PER_MINUTE", "30"))
# 演示数据重置总开关（仍需管理员登录；关时重置 API 403）
DEMO_RESET_ENABLED = os.environ.get("UNISERVE_DEMO_RESET_ENABLED", "1") == "1"
# 各渠道真实配置环境变量名登记在 services/channels.py 的 CHANNEL_SPECS，
# 运行时动态读 os.environ（改 .env 重启生效，状态 API 不回显密钥值）。
