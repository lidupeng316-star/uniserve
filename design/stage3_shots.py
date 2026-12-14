"""阶段 3 三档截图：workbench / queue(390) / analytics / settings。

用法：先起服务（临时库）：
  UNISERVE_DATABASE_URL=sqlite:////tmp/uniserve-shot.db \
    .venv/bin/uvicorn app.main:app --port 8765
再跑：.venv/bin/python design/stage3_shots.py design/screenshots/stage3/round1
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:8765"

with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, label in [(1440, "desktop-1440"), (768, "tablet-768"), (390, "mobile-390")]:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.goto(BASE)
        page.fill("#password", "demo123456")
        page.click("#loginBtn")
        page.wait_for_selector(".conv", timeout=10000)
        page.wait_for_timeout(600)
        # 打开待人工第一条（详情含摘要四段 + 快捷回复）
        page.click(".conv.urgent")
        page.wait_for_selector("#summary .sum-line", timeout=10000)
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / f"workbench-{label}.png"))
        if width == 390:
            page.click("#backBtn")
            page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / f"queue-{label}.png"))
        # 数据分析
        page.click("#navAnalytics")
        page.wait_for_selector(".kpi-row", timeout=10000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(OUT / f"analytics-{label}.png"))
        # 设置
        page.click("#navSettings")
        page.wait_for_selector("#settingsSaveBtn", timeout=10000)
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / f"settings-{label}.png"))
        page.close()
    browser.close()
print("done", OUT)
