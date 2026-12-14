"""阶段 4 三档截图：analytics 用量成本 / settings 路由+合规 / workbench 草稿。

用法：先起服务（临时库）：
UNISERVE_DATABASE_URL=sqlite:////tmp/uniserve-stage4.db \
    .venv/bin/uvicorn app.main:app --port 8766
再跑：.venv/bin/python design/stage4_shots.py design/screenshots/stage4/round1
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:8766"

with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, label in [(1440, "desktop-1440"), (768, "tablet-768"),
                         (390, "mobile-390")]:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.goto(BASE)
        page.fill("#password", "demo123456")
        page.click("#loginBtn")
        page.wait_for_selector(".conv", timeout=10000)
        page.wait_for_timeout(600)
        # 工作台：AI 草稿（带用量行）
        page.click(".conv.urgent")
        page.wait_for_selector("#summary .sum-line", timeout=10000)
        page.click("#draftBtn")
        page.wait_for_selector("#draftBox .draft-text", timeout=10000)
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / f"workbench-{label}.png"))
        # 数据分析：滚到用量与成本区（手机端先返回队列，详情页遮导航）
        if width == 390:
            page.click("#backBtn")
            page.wait_for_timeout(300)
        page.click("#navAnalytics")
        page.wait_for_selector(".kpi-row", timeout=10000)
        page.wait_for_timeout(500)
        page.evaluate(
            "document.querySelector('.analytics').scrollTop = "
            "document.querySelector('.analytics').scrollHeight")
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / f"analytics-{label}.png"))
        # 设置：滚到模型路由/合规区
        page.click("#navSettings")
        page.wait_for_selector("#settingsSaveBtn", timeout=10000)
        page.wait_for_timeout(400)
        page.evaluate(
            "document.querySelector('.settings-view').scrollTop = "
            "document.querySelector('.settings-view').scrollHeight")
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / f"settings-{label}.png"))
        page.close()
    browser.close()
print("done", OUT)
