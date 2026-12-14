"""合规预检 API（阶段 4）：发送前检查一段话术是否违规。

工作台发送与 AI 草稿生成在服务端已强制过检；本接口供前端在发送前
即时提示、商家在设置中心调试自定义禁用短语。需登录、按租户设置判定。
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import User
from ..schemas import ComplianceCheckIn
from ..services import compliance as compliance_svc
from ..services.settings import get_settings

router = APIRouter(prefix="/api", tags=["compliance"])


@router.post("/compliance/check")
def check(body: ComplianceCheckIn, user: User = Depends(current_user),
          db: Session = Depends(get_db)):
    if not body.text.strip() or len(body.text) > 5000:
        raise HTTPException(status_code=422, detail="文本不能为空且不超过 5000 字")
    settings = get_settings(db, user.tenant_id)
    return compliance_svc.check_outbound(
        body.text, settings, channel=body.channel)
