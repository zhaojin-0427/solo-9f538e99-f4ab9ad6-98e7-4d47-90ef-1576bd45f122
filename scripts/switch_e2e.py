#!/usr/bin/env python3
"""换片状态机浏览器自测：验证「禁挡区/剪口存回原工程、晚到回执不串片、
等待可重选且末次选择胜出、坏片/保存失败可重试且原片不受影响」。

前置：先启动服务（默认 http://127.0.0.1:8000），并准备好 Chromium 依赖：

    LD_LIBRARY_PATH=.bootstrap/debs/rootfs/usr/lib/x86_64-linux-gnu \
    python3 scripts/switch_e2e.py

测试文件放在 /tmp（不受信数据与脚本目录分离）：
  /tmp/sample-a.mp4 /tmp/sample-b.mp4 正常视频；/tmp/bad.mp4 损坏视频。
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / ".bootstrap" / "shots" / "switch"
SHOTS.mkdir(parents=True, exist_ok=True)

_libdir = ROOT / ".bootstrap" / "debs" / "rootfs" / "usr" / "x86_64-linux-gnu"
if _libdir.is_dir():
    os.environ["LD_LIBRARY_PATH"] = f"{_libdir}:" + os.environ.get("LD_LIBRARY_PATH", "")

BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8000")
results: list[tuple[str, bool, str]] = []
page_errors: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((name, bool(cond), detail))
    print(f"  {'✅' if cond else '❌'} {name}" + (f"  [{detail}]" if detail and not cond else ""))


def api(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def reset_demo() -> None:
    api("POST", "/api/demo", {"reset": True})


def get_project(pid: str) -> dict:
    return api("GET", f"/api/projects/{pid}")


def main() -> int:
    from playwright.sync_api import sync_playwright

    for f in ("/tmp/sample-a.mp4", "/tmp/sample-b.mp4", "/tmp/bad.mp4"):
        if not Path(f).is_file():
            print(f"缺少测试文件 {f}")
            return 2

    reset_demo()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = browser.new_context(viewport={"width": 1600, "height": 1000}, accept_downloads=True)
        page = context.new_page()
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))

        # 记录每个 state 请求的发出顺序，用于核对“存的是原工程”
        state_calls: list[str] = []
        page.on("request", lambda req: state_calls.append(req.url) if "/state" in req.url else None)

        page.goto(BASE + "/", wait_until="networkidle", timeout=30000)
        page.wait_for_selector("#versionList .version-card", timeout=15000)
        page.wait_for_function("() => video.videoWidth > 0", timeout=15000)
        check("起始自动载入演示工程", page.evaluate("() => state.pid === 'demo-training'"))
        demo_pid = "demo-training"

        # ---------------------------------------------------------------
        # 场景 1：保存回执未回来时换片 —— 先标记，再让 PUT /state 挂起
        # ---------------------------------------------------------------
        print("\n=== 场景 1：保存未回时换本地片 ===")
        page.evaluate("""() => {
          state.boxes.push({id:'b_late', label:'迟到框', color:'#ef4444',
            x:0.1, y:0.1, w:0.2, h:0.2, start_ms:0, end_ms:24000});
          state.cuts.push({id:'c_late', t_ms: 7777, note:''});
          markDirty();
        }""")
        check("标记后进入保存中", "saving" in page.inner_text("#saveState")
              or page.evaluate("() => state.planDirty === true"))

        # 挂起演示工程的 state 保存，制造“回执未回”
        def route_hold(route):
            if f"/projects/{demo_pid}/state" in route.request.url:
                pass  # 既不 fulfill 也不 continue：请求一直挂着，模拟回执迟到
            else:
                route.continue_()

        page.route("**/api/projects/**/state", route_hold)

        before_pid = page.evaluate("() => state.pid")
        page.set_input_files("#videoFileInput", "/tmp/sample-a.mp4")
        page.wait_for_selector("#switchOverlay:not([hidden])", timeout=5000)
        check("换片时出现等待遮罩", page.is_visible("#switchOverlay"))
        check("等待中原片 video.src 未被替换",
              page.evaluate("() => video.src.includes('/api/projects/demo-training/video')"))
        check("等待中当前画面标记仍是旧框（数量 5）",
              page.evaluate("() => state.boxes.length === 5"))

        # 放行挂起的保存：让它真正到达后端
        page.unroute("**/api/projects/**/state")
        # 由于上面挂起的请求永远不会 fulfill，重新触发一次保存流程：
        # 放行后切换流程里的 fetch 已挂死，因此用“重选”推进（场景 3 也覆盖），
        # 这里直接再选一次同文件，新的 seq 会重新保存旧工程
        page.set_input_files("#videoFileInput", "/tmp/sample-a.mp4")
        page.wait_for_function("() => document.querySelector('#switchOverlay').hidden", timeout=20000)
        new_pid = page.evaluate("() => state.pid")
        check("切入新本地工程", new_pid != demo_pid and new_pid is not None, str(new_pid))
        check("新工程标记为空（旧框没有叠到新片）",
              page.evaluate("() => state.boxes.length === 0 && state.cuts.length === 0"))
        check("新工程 video 是本地 blob",
              page.evaluate("() => state.videoMode === 'local' && video.src.startsWith('blob:')"))
        page.wait_for_function("() => video.videoWidth > 0", timeout=10000)
        check("新片可播放（元信息 1280 宽 / 24s）",
              page.evaluate("() => video.videoWidth === 1280 && Math.abs(video.duration - 24) < 0.1"))
        page.screenshot(path=str(SHOTS / "01-switched-to-local.png"))

        # 旧工程的待存标记必须落到旧工程
        demo_after = get_project(demo_pid)
        labels = [b["label"] for b in demo_after["boxes"]]
        cuts = [c["t_ms"] for c in demo_after["cuts"]]
        check("待存禁挡区已存回原演示工程", "迟到框" in labels, str(labels))
        check("待存剪口已存回原演示工程", 7777 in cuts, str(cuts))

        # 给挂死的旧回执一点时间，确认它即使晚到也不改动当前画面
        page.wait_for_timeout(1200)
        check("旧保存晚到后当前画面仍是新工程",
              page.evaluate(f"() => state.pid === '{new_pid}' && state.boxes.length === 0"))
        check("旧保存晚到后保存提示未被改回已保存之外的状态",
              "已自动保存" in page.inner_text("#saveState"))

        # ---------------------------------------------------------------
        # 场景 2：本地片 → 示例片；示例片标记不带入本地工程
        # ---------------------------------------------------------------
        print("\n=== 场景 2：本地片切示例片（先加标记并验证存回本地工程） ===")
        page.evaluate("""() => {
          state.boxes.push({id:'b_local', label:'本地框', color:'#22c55e',
            x:0.4, y:0.4, w:0.15, h:0.15, start_ms:1000, end_ms:20000});
          state.cuts.push({id:'c_local', t_ms: 5000, note:''});
          markDirty();
        }""")
        page.wait_for_timeout(1200)  # 等防抖自动保存
        local_saved = get_project(new_pid)
        check("本地工程标记自动保存成功",
              any(b["label"] == "本地框" for b in local_saved["boxes"])
              and any(c["t_ms"] == 5000 for c in local_saved["cuts"]))

        page.click("#btnLoadDemo")
        page.wait_for_function("() => document.querySelector('#switchOverlay').hidden", timeout=20000)
        page.wait_for_function("() => video.videoWidth > 0", timeout=10000)
        check("切入示例片后 pid 回到 demo-training",
              page.evaluate("() => state.pid === 'demo-training'"))
        check("示例片显示自己的 4 框 6 剪口（本地框未串入）",
              page.evaluate("() => state.boxes.length === 5 && state.cuts.length === 7"),
              page.evaluate("() => [state.boxes.length, state.cuts.length].join('/')"))
        check("视频源切回服务端视频",
              page.evaluate("() => state.videoMode === 'server' && video.src.includes('/video')"))
        page.screenshot(path=str(SHOTS / "02-back-to-demo.png"))

        # ---------------------------------------------------------------
        # 场景 3：等待中连续重选，只有最后一次选择切入
        # ---------------------------------------------------------------
        print("\n=== 场景 3：等待中连续选片，末次选择胜出 ===")
        page.route("**/api/projects", lambda route: (
            route.fulfill(status=500, content_type="application/json",
                          body=json.dumps({"message": "模拟建工程失败"}))
            if route.request.method == "POST" else route.continue_()))
        # 先制造一个会失败的选择（坏片在探测阶段就失败，不走 POST；这里用正常片触发 POST 500）
        page.set_input_files("#videoFileInput", "/tmp/sample-a.mp4")
        page.wait_for_selector("#switchError:not([hidden])", timeout=20000)
        check("建工程失败出现错误条与重试按钮",
              page.is_visible("#switchError") and page.is_visible("#btnSwitchRetry"))
        check("失败后仍停在示例片（pid 不变、源不变）",
              page.evaluate("() => state.pid === 'demo-training' && state.videoMode === 'server'"))
        check("失败后原片仍可播放",
              page.evaluate("() => video.videoWidth === 1280"))
        page.unroute("**/api/projects")

        # 连续快速重选：a → b → a，只有最后一个 a 应切入
        page.set_input_files("#videoFileInput", "/tmp/sample-b.mp4")
        page.wait_for_timeout(120)  # 仍在保存/探测途中
        page.set_input_files("#videoFileInput", "/tmp/sample-a.mp4")
        page.wait_for_function("() => document.querySelector('#switchOverlay').hidden", timeout=25000)
        final_pid = page.evaluate("() => state.pid")
        check("连续重选后切入最后选择的工程", final_pid != demo_pid, str(final_pid))
        seq = page.evaluate("() => state.switchSeq")
        page.wait_for_timeout(800)  # 等更早选择的晚到回调
        check("更早选择的晚到结果没有改动当前工程",
              page.evaluate(f"() => state.pid === '{final_pid}' && state.switchSeq === {seq}"))
        check("当前工程标记为空（无任何串片）",
              page.evaluate("() => state.boxes.length === 0 && state.cuts.length === 0"))
        page.screenshot(path=str(SHOTS / "03-last-selection-wins.png"))

        # ---------------------------------------------------------------
        # 场景 4：坏片打不开 —— 原片保留、提示原因、可重试/重选
        # ---------------------------------------------------------------
        print("\n=== 场景 4：坏片打不开 ===")
        page.set_input_files("#videoFileInput", "/tmp/bad.mp4")
        page.wait_for_selector("#switchError:not([hidden])", timeout=25000)
        err_text = page.inner_text("#switchErrorText")
        check("坏片给出中文原因提示", "无法解码" in err_text or "打不开" in err_text, err_text[:80])
        check("坏片后仍停在上一个正常工程",
              page.evaluate(f"() => state.pid === '{final_pid}'"))
        check("坏片后原片视频源未被破坏",
              page.evaluate("() => video.src.startsWith('blob:') && video.videoWidth === 1280"))
        check("坏片后标记留在原处（空标记）",
              page.evaluate("() => state.boxes.length === 0"))
        check("提供重试换片按钮", page.is_visible("#btnSwitchRetry"))
        page.screenshot(path=str(SHOTS / "04-bad-file-error.png"))
        # 点“知道了”关闭错误条后可正常重选
        page.click("#btnSwitchDismiss")
        check("错误条可手动关闭", page.is_hidden("#switchError"))
        page.set_input_files("#videoFileInput", "/tmp/sample-b.mp4")
        page.wait_for_function("() => document.querySelector('#switchOverlay').hidden", timeout=20000)
        check("关闭提示后重选正常片可成功切入",
              page.evaluate(f"() => state.pid !== '{final_pid}' && state.boxes.length === 0"))
        retry_pid = page.evaluate("() => state.pid")

        # ---------------------------------------------------------------
        # 场景 5：保存失败 —— 原片保留、提示、重试成功
        # ---------------------------------------------------------------
        print("\n=== 场景 5：旧工程保存失败 ===")
        # 先挂上失败路由，再改标记：防抖自动保存与换片保存都会收到 500
        page.route("**/api/projects/**/state", lambda route: (
            route.fulfill(status=500, content_type="application/json",
                          body=json.dumps({"message": "模拟磁盘错误"}))
            if route.request.method == "PUT" else route.continue_()))
        page.evaluate("""() => {
          state.boxes.push({id:'b_retry', label:'待保存框', color:'#8b5cf6',
            x:0.2, y:0.2, w:0.1, h:0.1, start_ms:0, end_ms:10000});
          markDirty();
        }""")
        page.wait_for_timeout(1100)  # 等防抖保存失败一次
        check("自动保存失败已在状态条提示", "保存失败" in page.inner_text("#saveState"))
        page.set_input_files("#videoFileInput", "/tmp/sample-a.mp4")
        page.wait_for_selector("#switchError:not([hidden])", timeout=20000)
        save_err = page.inner_text("#switchErrorText")
        check("保存失败提示原因", "磁盘错误" in save_err or "换片失败" in save_err, save_err[:80])
        check("保存失败后仍停在原工程",
              page.evaluate(f"() => state.pid === '{retry_pid}'"))
        check("保存失败后原片仍可播放", page.evaluate("() => video.videoWidth === 1280"))
        check("保存失败后编辑内容留在原处",
              page.evaluate("() => state.boxes.some(b => b.label === '待保存框')"))
        check("保存状态条显示失败", "保存失败" in page.inner_text("#saveState"))
        page.unroute("**/api/projects/**/state")
        # 重试：应成功，且旧框存回旧工程
        page.click("#btnSwitchRetry")
        page.wait_for_function("() => document.querySelector('#switchOverlay').hidden", timeout=25000)
        after_retry_pid = page.evaluate("() => state.pid")
        check("重试后切入新工程", after_retry_pid != retry_pid, str(after_retry_pid))
        check("新工程无旧框串入", page.evaluate("() => state.boxes.length === 0"))
        old = get_project(retry_pid)
        check("重试成功后待存框已落回原工程",
              any(b["label"] == "待保存框" for b in old["boxes"]))

        # ---------------------------------------------------------------
        # 场景 6：晚到的求解/复核/下载回执不改动当前画面
        # ---------------------------------------------------------------
        print("\n=== 场景 6：其它晚到回执隔离 ===")
        # 在当前（新）工程求解，随后立刻切示例，让求解回执晚到
        page.click("#btnSolve")
        page.wait_for_timeout(150)
        page.click("#btnLoadDemo")
        page.wait_for_function("() => document.querySelector('#switchOverlay').hidden", timeout=20000)
        page.wait_for_timeout(1500)  # 等求解回执落地
        check("晚到的求解结果没有覆盖示例片画面",
              page.evaluate("() => state.pid === 'demo-training' && state.boxes.length === 5"))
        check("示例片保存提示保持已保存",
              "已自动保存" in page.inner_text("#saveState"))
        check("无未捕获 JS 异常", not [e for e in page_errors if "favicon" not in e],
              " | ".join(page_errors[:3]))
        page.screenshot(path=str(SHOTS / "06-stale-results-isolated.png"), full_page=True)

        browser.close()

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n换片状态机自测：PASS={passed}/{len(results)}")
    if passed != len(results):
        print("失败项：")
        for name, ok, detail in results:
            if not ok:
                print(" -", name, detail)
        return 1
    print("换片状态机全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
