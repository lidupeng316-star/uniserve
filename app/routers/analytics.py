"""数据分析 API（阶段 3/4）：概览指标 + 知识缺口报告 + 用量成本汇总。

全部需登录、按租户隔离；口径定义见 services/analytics.py 头部。
days 参数缺省取设置中心的 analytics_window_days。
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import User
from ..services import analytics as analytics_svc
from ..services import routing as routing_svc
from ..services.settings import get_settings

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/overview")
def overview(
    days: int | None = Query(default=None, ge=1, le=365),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    window = days or get_settings(db, user.tenant_id)["analytics_window_days"]
    return analytics_svc.overview(db, user.tenant_id, window)


@router.get("/knowledge-gaps")
def knowledge_gaps(
    days: int | None = Query(default=None, ge=1, le=365),
    min_count: int | None = Query(default=None, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    settings = get_settings(db, user.tenant_id)
    window = days or settings["analytics_window_days"]
    threshold = min_count or settings["knowledge_gap_min_count"]
    return analytics_svc.knowledge_gaps(db, user.tenant_id, window, threshold)


@router.get("/usage")
def usage(
    days: int | None = Query(default=None, ge=1, le=365),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """租户级用量汇总（阶段 4）：调用数/token 估算/估算成本/provider 分布。"""
    window = days or get_settings(db, user.tenant_id)["analytics_window_days"]
    return routing_svc.usage_summary(db, user.tenant_id, window)
