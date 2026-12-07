#!/usr/bin/env python3
"""配位页换片修复演示截图：等待遮罩、成功切换、坏片错误条与重试入口。

    LD_LIBRARY_PATH=.bootstrap/debs/rootfs/usr/lib/x86_64-linux-gnu \
    python3 scripts/switch_demo_shots.py
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / ".bootstrap" / "shots" / "switch-demo"
SHOTS.mkdir(parents=True, exist_ok=True)

_libdir = ROOT / ".bootstrap" / "debs" / "rootfs" / "usr" / "x86_64-linux-gnu"
if _libdir.is_dir():
    os.environ["LD_LIBRARY_PATH"] = f"{_libdir}:" + os.environ.get("LD_LIBRARY_PATH", "")

BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8000")


def reset_demo() -> None:
    req = urllib.request.Request(
        f"{BASE}/api/demo", data=json.dumps({"reset": True}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=30).read()


def main() -> int:
    from playwright.sync_api import sync_playwright

    reset_demo()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        page.goto(BASE + "/", wait_until="networkidle", timeout=30000)
        page.wait_for_selector("#versionList .version-card", timeout=15000)
        page.wait_for_function("() => video.videoWidth > 0", timeout=15000)

        # 1) 起始演示工程
        page.locator("#stageCard").screenshot(path=str(SHOTS / "1-demo-loaded.png"))

        # 2) 先挂起保存路由，再新增禁挡区（待存内容），确保换片时的 PUT 被挂住
        def hold(route):
            if "/state" in route.request.url and route.request.method == "PUT":
                return  # 挂起
            route.continue_()
        page.route("**/api/projects/**/state", hold)
        page.evaluate("""() => {
          state.boxes.push({id:'b_demo_new', label:'新增禁挡区', color:'#ef4444',
            x:0.45, y:0.45, w:0.18, h:0.18, start_ms:0, end_ms:24000});
          markDirty();
        }""")
        page.wait_for_timeout(900)

        # 3) 换片：保存被挂起，截到“等待遮罩”（原片与旧标记保持不动）
        page.set_input_files("#videoFileInput", "/tmp/sample-a.mp4")
        page.wait_for_selector("#switchOverlay:not([hidden])", timeout=8000)
        page.wait_for_timeout(600)
        page.locator("#stageCard").screenshot(path=str(SHOTS / "2-switching-overlay.png"))
        page.unroute("**/api/projects/**/state")

        # 4) 重选一次推进流程，成功切入
        page.set_input_files("#videoFileInput", "/tmp/sample-a.mp4")
        page.wait_for_function("() => document.querySelector('#switchOverlay').hidden", timeout=20000)
        page.wait_for_function("() => video.videoWidth > 0", timeout=10000)
        page.wait_for_timeout(500)
        page.locator("#stageCard").screenshot(path=str(SHOTS / "3-switched-local.png"))

        # 5) 坏片：错误条
        page.set_input_files("#videoFileInput", "/tmp/bad.mp4")
        page.wait_for_selector("#switchError:not([hidden])", timeout=20000)
        page.wait_for_timeout(400)
        page.locator("#stageCard").screenshot(path=str(SHOTS / "4-bad-file.png"))

        browser.close()
    print("演示截图已保存到", SHOTS)
    for f in sorted(SHOTS.iterdir()):
        print(" -", f.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
