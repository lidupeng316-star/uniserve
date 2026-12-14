"""AI 模型接入 + 渠道自助表单三档截图。

用法：先起服务（临时库）：
UNISERVE_DATABASE_URL=sqlite:////tmp/uniserve-shots.db \
    .venv/bin/uvicorn app.main:app --port 8767
再跑：.venv/bin/python design/ai_settings_shots.py design/screenshots/ai-settings/round1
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
        # 设置页 AI 模型接入
        page.click("#navSettings")
        page.wait_for_selector(".ai-preset", timeout=10000)
        page.wait_for_timeout(500)
        page.evaluate(
            "document.getElementById('aiModelPanel').scrollIntoView({block:'start'})")
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / f"ai-settings-{label}.png"))
        # 接入中心渠道自助表单（邮箱卡片）
        page.click("#navChannels")
        page.wait_for_selector(".channel-form", timeout=10000)
        page.wait_for_timeout(500)
        page.evaluate(
            "document.querySelector('.channel-form[data-kind=\"email\"]')"
            ".scrollIntoView({block:'center'})")
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / f"channels-{label}.png"))
        page.close()
    browser.close()
print("done", OUT)
