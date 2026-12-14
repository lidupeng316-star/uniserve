"""开通向导 + 演示站 API（阶段 5）。"""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import User
from ..schemas import (
    OnboardingAutoReplyIn,
    OnboardingChannelsIn,
    OnboardingKnowledgeIn,
    OnboardingStartIn,
    MerchantSelectChannelIn,
    MerchantTestMessageIn,
)
from ..services import demo as demo_svc
from ..services import onboarding as svc

router = APIRouter(prefix="/api", tags=["onboarding"])


@router.post("/onboarding/start")
def start(body: OnboardingStartIn, user: User = Depends(current_user),
          db: Session = Depends(get_db)):
    """第一步：建租户+管理员（管理员陪跑开通，幂等键防重复建）。"""
    return svc.start_onboarding(
        db, user, tenant_name=body.tenant_name, admin_email=body.admin_email,
        admin_password=body.admin_password, admin_name=body.admin_name,
        plan=body.plan, idempotency_key=body.idempotency_key)


@router.get("/onboarding/status")
def status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return svc.status_out(db, svc.get_state(db, user))


@router.post("/onboarding/steps/knowledge")
def step_knowledge(body: OnboardingKnowledgeIn,
                   user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    return svc.step_knowledge(
        db, user, title=body.title, content=body.content,
        source_type=body.source_type, skip=body.skip)


@router.post("/onboarding/steps/channels")
def step_channels(body: OnboardingChannelsIn,
                  user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    return svc.step_channels(db, user, body.kinds)


@router.post("/onboarding/steps/auto-reply")
def step_auto_reply(body: OnboardingAutoReplyIn,
                    user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    return svc.step_auto_reply(
        db, user, shadow_mode=body.shadow_mode,
        auto_reply_enabled=body.auto_reply_enabled,
        allowed_intents=body.allowed_intents,
        confidence_threshold=body.confidence_threshold)


@router.get("/demo/status")
def demo_status(user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    return demo_svc.demo_status(db, user)


@router.post("/demo/reset")
def demo_reset(user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    """演示数据一键重置：仅商家管理员 + 演示开关开启时可用。"""
    return demo_svc.reset_demo_data(db, user)


# ---- 商家接入引导（零基础自助接入） ----

@router.get("/onboarding/merchant-progress")
def merchant_progress(user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    """接入进度清单：四步状态由真实数据自动检测。"""
    return svc.merchant_progress(db, user)


@router.post("/onboarding/merchant/select-channel")
def merchant_select_channel(body: MerchantSelectChannelIn,
                            user: User = Depends(current_user),
                            db: Session = Depends(get_db)):
    return svc.merchant_select_channel(db, user, body.kind)


@router.post("/onboarding/merchant/test-message")
def merchant_test_message(body: MerchantTestMessageIn,
                          user: User = Depends(current_user),
                          db: Session = Depends(get_db)):
    """模拟买家测试：消息真实进入工作台队列并生成 AI 拟回复。"""
    return svc.merchant_test_message(db, user, body.preset_id)


@router.post("/onboarding/merchant/enable-shadow")
def merchant_enable_shadow(user: User = Depends(current_user),
                           db: Session = Depends(get_db)):
    return svc.merchant_enable_shadow(db, user)


@router.post("/onboarding/merchant/dismiss-guide")
def merchant_dismiss_guide(user: User = Depends(current_user),
                           db: Session = Depends(get_db)):
    return svc.merchant_dismiss_guide(db, user)


@router.post("/onboarding/merchant/embed-code")
def merchant_embed_code(request: Request,
                        user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    """生成独立站嵌入代码（含新建店铺 API Key，明文只回一次）。"""
    origin = str(request.base_url).rstrip("/")
    return svc.merchant_embed_code(db, user, origin)
