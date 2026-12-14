"""阶段 5 三档截图：渠道状态页 / 设置新区域（自动回复+演示）/ 开通向导。

用法：先起服务（临时库）：
UNISERVE_DATABASE_URL=sqlite:////tmp/uniserve-stage5-shots.db \
    .venv/bin/uvicorn app.main:app --port 8767
再跑：.venv/bin/python design/stage5_shots.py design/screenshots/stage5/round1
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:8767"

with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, label in [(1440, "desktop-1440"), (768, "tablet-768"),
                         (390, "mobile-390")]:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.goto(BASE)
        page.fill("#password", "demo123456")
        page.click("#loginBtn")
        page.wait_for_selector(".conv", timeout=10000)
        page.wait_for_timeout(500)
        # 渠道状态页
        page.click("#navChannels")
        page.wait_for_selector(".channel-row", timeout=10000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(OUT / f"channels-{label}.png"))
        # 开通向导（滚到向导面板）
        page.evaluate(
            "document.querySelector('.channels-view').scrollTop = "
            "document.querySelector('.channels-view').scrollHeight")
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / f"wizard-{label}.png"))
        # 设置新区域：自动回复策略 + 演示站与网页组件
        page.click("#navSettings")
        page.wait_for_selector("#settingsSaveBtn", timeout=10000)
        page.wait_for_timeout(400)
        page.evaluate(
            "const el=[...document.querySelectorAll('.settings-view .panel h3')]"
            ".find(h=>h.textContent.includes('自动回复'));"
            "if(el) el.scrollIntoView({block:'start'});")
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / f"settings-{label}.png"))
        page.close()
    browser.close()
print("done", OUT)
