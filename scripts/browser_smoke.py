#!/usr/bin/env python3
"""浏览器级冒烟自测（可选的交付验证脚本）。

用 Playwright 驱动真实 Chromium 打开正在运行的 Flask 服务，
验证：页面无 JS 报错、示例工程自动载入、旧表叠框核看、拖框建区、
补标冲突面板、点冲突跳转、旧表下载被拦截、重新求解、CSV 真实下载、视频播放。

运行前先启动服务（默认 http://127.0.0.1:8000），并准备好 Chromium
及其系统库（本仓库环境把 Debian 依赖解包到 .bootstrap/debs/rootfs）：

    LD_LIBRARY_PATH=.bootstrap/debs/rootfs/usr/lib/x86_64-linux-gnu \
    PYTHONPATH=.pydeps python3 scripts/browser_smoke.py
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / ".bootstrap" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)

# 本地解包的 Chromium 依赖库（若存在）
_libdir = ROOT / ".bootstrap" / "debs" / "rootfs" / "usr" / "x86_64-linux-gnu"
if _libdir.is_dir():
    os.environ["LD_LIBRARY_PATH"] = f"{_libdir}:" + os.environ.get("LD_LIBRARY_PATH", "")

BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8000")
results: list[tuple[str, bool, str]] = []
console_errors: list[str] = []
page_errors: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((name, bool(cond), detail))
    print(f"  {'✅' if cond else '❌'} {name}" + (f"  [{detail}]" if detail and not cond else ""))


def reset_demo() -> None:
    req = urllib.request.Request(
        f"{BASE}/api/demo", data=json.dumps({"reset": True}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        json.loads(r.read())
    print("demo reset via API")


def main() -> int:
    from playwright.sync_api import sync_playwright

    reset_demo()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        page.goto(BASE + "/", wait_until="networkidle", timeout=30000)
        page.wait_for_selector("#versionList .version-card", timeout=15000)
        page.wait_for_function("() => document.querySelector('#video').videoWidth > 0", timeout=15000)
        meta = page.evaluate("() => ({w: video.videoWidth, h: video.videoHeight, d: video.duration})")
        check("示例视频元信息载入 1280x720/24s", meta["w"] == 1280 and abs(meta["d"] - 24) < 0.1, str(meta))
        page.wait_for_timeout(800)
        page.screenshot(path=str(SHOTS / "01-loaded.png"), full_page=False)

        # 核看旧表 v1（初始合规）
        page.click('.version-card[data-id="t_demo_v1"] [data-act="review"]')
        page.wait_for_selector("#reviewBanner:not([hidden])", timeout=5000)
        page.wait_for_timeout(600)
        banner = page.inner_text("#reviewBannerText")
        check("旧表核看横幅出现且显示复核通过", "t_demo_v1" not in banner and "复核通过" in banner, banner[:120])
        page.locator("#stageCard").screenshot(path=str(SHOTS / "02-v1-t0-bl.png"))

        # 跳到 10s：v1 中段为右上 1/4 小窗
        page.evaluate("() => { video.currentTime = 10; }")
        page.wait_for_timeout(700)
        t = page.evaluate("() => video.currentTime")
        check("拖进度到 10s 生效", abs(t - 10) < 0.5, str(t))
        page.locator("#stageCard").screenshot(path=str(SHOTS / "03-v1-at10s-tr-small.png"))

        # 在画布空白间隙拖一个新禁挡框（归一化 x .60-.68, y .50-.58，
        # 位于主讲区与图表之间的空隙，且避开顶部核看横幅）
        box = page.locator("#overlay").bounding_box()
        x0 = box["x"] + box["width"] * 0.60
        y0 = box["y"] + box["height"] * 0.50
        x1 = box["x"] + box["width"] * 0.68
        y1 = box["y"] + box["height"] * 0.58
        page.mouse.move(x0, y0)
        page.mouse.down()
        for i in range(1, 6):
            page.mouse.move(x0 + (x1 - x0) * i / 5, y0 + (y1 - y0) * i / 5)
        page.mouse.up()
        page.wait_for_selector('#boxList .box-item', timeout=5000)
        n_boxes = page.locator('#boxList .box-item').count()
        check("画布拖框后禁挡区数量变为 5", n_boxes == 5, str(n_boxes))
        page.wait_for_timeout(1200)  # 等自动保存
        page.screenshot(path=str(SHOTS / "04-after-drag-box.png"))

        # 演示补标 → 冲突面板
        page.click("#btnDemoSupplement")
        page.wait_for_selector("#conflictCard:not([hidden]) .conflict-item", timeout=15000)
        n_conf = page.locator(".conflict-item").count()
        check("补标后冲突列表至少 1 条", n_conf >= 1, str(n_conf))
        gate_text_before = page.inner_text("#conflictList")[:200]
        check("冲突文案包含被挡框与时刻", "补标" in gate_text_before and "跳转" in page.inner_text("#conflictList"))
        page.screenshot(path=str(SHOTS / "05-supplement-conflicts.png"), full_page=True)

        # 点第一条冲突的跳转
        page.locator('[data-jump]').first.click()
        page.wait_for_timeout(900)
        jump_t = page.evaluate("() => video.currentTime")
        focus = page.locator(".conflict-item.is-focus").count()
        check("跳转后播放头位于冲突中点附近(~1.25s)", 0.8 < jump_t < 2.0 and focus == 1, f"t={jump_t},focus={focus}")
        page.locator("#stageCard").screenshot(path=str(SHOTS / "06-jump-conflict-highlight.png"))

        # 旧表下载应被拦截（主下载按钮当前上下文=核看中的旧表）
        page.click("#btnDownloadCsv")
        page.wait_for_selector("#downloadGate:not([hidden])", timeout=8000)
        gate = page.inner_text("#downloadGate")
        check("旧表下载被闸门拦截并提示暂停", "暂停" in gate and "冲突" in gate, gate[:160])
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS / "07-download-blocked.png"), full_page=True)

        # 重新求解（含补标与手拖框）
        page.click("#btnSolve")
        page.wait_for_selector("#solveSummary.is-ok", timeout=20000)
        stats = page.inner_text("#solveSummary")
        check("重新求解成功并显示大窗时长", "大窗累计" in stats and "已排满全片" in stats, stats[:160])
        page.wait_for_timeout(400)
        page.screenshot(path=str(SHOTS / "08-resolved.png"), full_page=True)

        # 真实下载当前 CSV
        csv_path = ROOT / ".bootstrap" / "browser-download.csv"
        if csv_path.exists():
            csv_path.unlink()
        with page.expect_download(timeout=15000) as dl_info:
            page.click("#btnDownloadCsv")
        download = dl_info.value
        download.save_as(str(csv_path))
        content = csv_path.read_text(encoding="utf-8-sig")
        check("浏览器真实下载 CSV 且含配位段", csv_path.exists() and "段号" in content and "BL" in content or "TR" in content or "TL" in content)

        # 试播：播放 1.5s
        page.click("#btnPlay")
        page.wait_for_timeout(1600)
        playing = page.evaluate("() => ({paused: video.paused, t: video.currentTime, rate: video.playbackRate})")
        check("视频可实际播放（currentTime 前进）", playing["paused"] is False and playing["t"] > 1, str(playing))
        page.click("#btnPlay")
        page.wait_for_timeout(200)

        # 倍速
        page.select_option("#rateSelect", "2")
        rate = page.evaluate("() => video.playbackRate")
        check("倍速切换生效", abs(rate - 2) < 1e-6, str(rate))
        page.select_option("#rateSelect", "1")

        # 时间轴 scrub：点标尺轨道中部（点配位段条会按设计跳到该段起点）
        ruler = page.locator(".tl-ruler-row .tl-lane").bounding_box()
        page.mouse.click(ruler["x"] + ruler["width"] * 0.5, ruler["y"] + ruler["height"] / 2)
        page.wait_for_timeout(400)
        scrub_t = page.evaluate("() => video.currentTime")
        check("拖动时间轴标尺可 scrub 到中部(~12s)", 11 < scrub_t < 13, str(scrub_t))

        # 剪口添加
        page.evaluate("() => { video.currentTime = 7.321; }")
        page.wait_for_timeout(300)
        page.click("#btnAddCutAtPlay")
        page.wait_for_timeout(500)
        cut_count = page.locator("#cutList .cut-item").count()
        check("在播放位置添加剪口（7 个）", cut_count == 7, str(cut_count))

        page.screenshot(path=str(SHOTS / "09-final.png"), full_page=True)
        browser.close()

    # 控制台/页面错误（favicon 等资源 404 不算）
    real_page_errors = [e for e in page_errors if "favicon" not in e]
    check("浏览器无未捕获 JS 异常", not real_page_errors, " | ".join(real_page_errors[:3]))
    bad_console = [e for e in console_errors if "favicon" not in e and "Failed to load resource" not in e]
    check("控制台无严重 error", not bad_console, " | ".join(bad_console[:3]))

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n浏览器冒烟：PASS={passed}/{len(results)}，截图目录 {SHOTS}")
    if passed != len(results):
        print("失败项：")
        for name, ok, detail in results:
            if not ok:
                print(" -", name, detail)
        return 1
    print("浏览器冒烟全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
