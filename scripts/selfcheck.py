#!/usr/bin/env python3
"""端到端自测：用 Flask 测试客户端跑通完整业务链路。

覆盖：
  1. 健康检查 / 页面与静态资源
  2. 建工程 → 存禁挡区(毫秒区间)与剪口 → 求解（全覆盖、约束、大窗最优）
  3. 保存旧表 v1 → 下载 CSV/JSON 成功
  4. 模拟“补标”：新增一个压住旧表首窗位的框
  5. 旧表复核出现冲突；下载旧表被 409 拦截，冲突含 jump_ms / 被挡框 / 交集
  6. 重新求解得到新的全片方案；保存 v2；下载 v2 与当前表成功
  7. 不可能排满的工程：求解 infeasible，当前表下载被 409 INFEASIBLE 拦截
  8. 上传真实示例 mp4 → 元信息探测 → Range 206 拖播放支持
  9. 内置演示工程：初始旧表可下载；一键补标后旧表下载被拦截

用法：
    PYTHONPATH=.pydeps python3 scripts/selfcheck.py
退出码 0 表示全部通过。
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / ".pydeps"):
    if p.is_dir() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app import create_app  # noqa: E402
from app import solver  # noqa: E402

PASS, FAIL = 0, 0
FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} :: {detail}")
        print(f"  ❌ {name}  {detail}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> int:
    data_dir = Path(tempfile.mkdtemp(prefix="coord-selfcheck-"))
    app = create_app(data_dir=data_dir)
    client = app.test_client()

    # 1. 基础
    section("1. 健康检查与页面")
    r = client.get("/api/health")
    check("GET /api/health 200", r.status_code == 200, str(r.status_code))
    r = client.get("/")
    check("GET / 返回配位页 HTML", r.status_code == 200 and "手语窗配位台" in r.get_data(as_text=True))
    r = client.get("/static/app.js")
    check("app.js 可访问", r.status_code == 200 and "solve" in r.get_data(as_text=True)[:200000])
    r = client.get("/static/app.css")
    check("app.css 可访问", r.status_code == 200)
    r = client.get("/api/config")
    cfg = r.get_json()
    check("配置含 2000ms 间隔与 1/3、1/4",
          cfg["min_change_gap_ms"] == 2000 and abs(cfg["ratios"]["L"] - 1 / 3) < 1e-9)

    # 2. 建工程 + 标记（与演示同构，但独立数据目录）
    section("2. 建工程、写入禁挡区与剪口")
    r = client.post("/api/projects", json={
        "name": "自测培训片",
        "video": {"name": "self.mp4", "source": "local", "duration_ms": 24000,
                  "width": 1280, "height": 720},
    })
    check("创建工程 201", r.status_code == 201, r.get_data(as_text=True)[:200])
    pid = r.get_json()["id"]

    boxes = [
        {"id": "b_action", "label": "主讲演示区", "color": "#f97316",
         "x": 0.18, "y": 0.26, "w": 0.38, "h": 0.40, "start_ms": 0, "end_ms": 15000},
        {"id": "b_sub", "label": "字幕条", "color": "#ef4444",
         "x": 0.10, "y": 0.80, "w": 0.80, "h": 0.13, "start_ms": 5000, "end_ms": 23000},
        {"id": "b_chart", "label": "图表", "color": "#8b5cf6",
         "x": 0.72, "y": 0.26, "w": 0.22, "h": 0.32, "start_ms": 0, "end_ms": 24000},
        {"id": "b_logo", "label": "台标", "color": "#0ea5e9",
         "x": 0.02, "y": 0.02, "w": 0.16, "h": 0.10, "start_ms": 0, "end_ms": 4000},
    ]
    cuts = [{"id": f"c{i}", "t_ms": t} for i, t in enumerate([2500, 6000, 10000, 14000, 18000, 21500])]
    r = client.put(f"/api/projects/{pid}/state", json={"name": "自测培训片", "boxes": boxes, "cuts": cuts})
    check("PUT state 200 并规范化", r.status_code == 200 and len(r.get_json()["boxes"]) == 4,
          r.get_data(as_text=True)[:300])

    # 非法标记应 400
    r = client.put(f"/api/projects/{pid}/state", json={"boxes": [{
        "id": "bad", "label": "坏框", "x": 0, "y": 0, "w": .2, "h": .2,
        "start_ms": 9000, "end_ms": 1000} ]})
    check("生效晚于解除返回 400", r.status_code == 400 and r.get_json()["error"] == "INVALID_MARKS")
    # 恢复正确状态
    client.put(f"/api/projects/{pid}/state", json={"boxes": boxes, "cuts": cuts})

    # 3. 求解
    section("3. 最优求解")
    r = client.post(f"/api/projects/{pid}/solve")
    plan = r.get_json()
    check("求解可行", plan.get("feasible") is True, plan.get("reason", ""))
    if plan.get("feasible"):
        segs = plan["segments"]
        check("首段从 0 开始、末段到 24000",
              segs[0]["start_ms"] == 0 and segs[-1]["end_ms"] == 24000)
        check("分段无缝覆盖", all(segs[i]["end_ms"] == segs[i + 1]["start_ms"] for i in range(len(segs) - 1)))
        check("比例只可能是 1/3 或 1/4",
              all(abs(s["ratio"] - solver.RATIO_LARGE) < 1e-9 or abs(s["ratio"] - solver.RATIO_SMALL) < 1e-9 for s in segs))
        check("变动都在剪口上", all(ch["t_ms"] in {c["t_ms"] for c in cuts} for ch in plan["changes"]))
        gaps = [plan["changes"][i + 1]["t_ms"] - plan["changes"][i]["t_ms"] for i in range(len(plan["changes"]) - 1)]
        check("相邻变动间隔 ≥2000ms", all(g >= 2000 for g in gaps), str(gaps))
        v = solver.validate_table(segs, boxes, 24000, cuts=cuts)
        check("服务端结果通过独立复核", v["ok"], str(v["issues"]))
        check("大窗时长 + 小窗时长 = 全片",
              plan["stats"]["big_ms"] + plan["stats"]["small_ms"] == 24000)
        print(f"    方案：{len(segs)} 段，大窗 {plan['stats']['big_seconds']}s，"
              f"小窗 {plan['stats']['small_seconds']}s，变动 {plan['stats']['change_count']} 次")

    # 4. 保存 v1 + 下载
    section("4. 保存旧表 v1 并下载")
    r = client.post(f"/api/projects/{pid}/tables", json={"name": "自测旧表 v1"})
    check("保存版本 201", r.status_code == 201, r.get_data(as_text=True)[:200])
    t1 = r.get_json()["table"]
    tid1 = t1["id"]
    check("版本带标记快照", len(t1["basis"]["boxes"]) == 4 and len(t1["basis"]["cuts"]) == 6)

    r = client.get(f"/api/projects/{pid}/download?table=current&format=csv")
    check("下载当前 CSV 200", r.status_code == 200 and "段号".encode() in r.data)
    check("CSV 带 UTF-8 BOM", r.data.startswith(b"\xef\xbb\xbf"))
    check("Content-Disposition 含文件名", "attachment" in r.headers.get("Content-Disposition", ""))
    r = client.get(f"/api/projects/{pid}/download?table={tid1}&format=json")
    check("下载旧表 JSON 200", r.status_code == 200 and r.get_json()["segments"])

    # 5. 补标
    section("5. 补标（新增压住旧表首窗位的框）")
    r = client.post(f"/api/projects/{pid}/demo-supplement", json={"table_id": tid1})
    check("补标接口 200", r.status_code == 200, r.get_data(as_text=True)[:300])
    sup = r.get_json()
    new_box = sup["project"]["boxes"][-1]
    rc = sup["recheck"]
    check("补标后旧表出现冲突", len(rc["conflicts"]) >= 1, json.dumps(rc.get("issues"), ensure_ascii=False))
    cf0 = rc["conflicts"][0]
    check("冲突含跳转时刻 jump_ms", isinstance(cf0.get("jump_ms"), int) and 0 <= cf0["jump_ms"] <= 24000)
    check("冲突指明被挡框", cf0["box"]["id"] == new_box["id"] and cf0["box"]["label"])
    check("冲突含窗口与交集矩形", "window_rect" in cf0 and "overlap_rect" in cf0)
    check("跳转中点确实落在重叠区间内",
          cf0["start_ms"] <= cf0["jump_ms"] <= cf0["end_ms"])

    r = client.get(f"/api/projects/{pid}/tables/{tid1}/recheck")
    check("复核接口返回冲突明细", r.status_code == 200 and len(r.get_json()["conflicts"]) >= 1)

    # 6. 下载闸门拦截旧表
    section("6. 旧表挡内容 → 下载暂停")
    r = client.get(f"/api/projects/{pid}/download?table={tid1}&format=csv")
    check("旧表下载被 409 拦截", r.status_code == 409, f"status={r.status_code}")
    body = r.get_json()
    check("错误码 CONFLICTS", body.get("error") == "CONFLICTS", str(body.get("error")))
    check("拦截响应带回冲突列表", len(body.get("conflicts", [])) >= 1)
    check("拦截消息为中文且说明暂停", "暂停" in body.get("message", ""))

    # 7. 重新求解 + v2 下载
    section("7. 补标后重新排片并下载新表")
    r = client.post(f"/api/projects/{pid}/solve")
    plan2 = r.get_json()
    check("补标后仍可排出全片", plan2.get("feasible") is True, plan2.get("reason", ""))
    if plan2.get("feasible"):
        v2 = solver.validate_table(plan2["segments"], sup["project"]["boxes"], 24000,
                                   cuts=sup["project"]["cuts"])
        check("新方案对新标记完全合规", v2["ok"], str(v2["conflicts"]))
    r = client.post(f"/api/projects/{pid}/tables", json={"name": "自测新表 v2"})
    tid2 = r.get_json()["table"]["id"]
    r = client.get(f"/api/projects/{pid}/download?table={tid2}")
    check("新表 v2 下载 200", r.status_code == 200)
    r = client.get(f"/api/projects/{pid}/download?table=current")
    check("当前方案下载 200", r.status_code == 200)

    # 旧表仍可核看（数据仍在）
    r = client.get(f"/api/projects/{pid}")
    p = r.get_json()
    check("旧表 v1 仍保留在版本列表", any(t["id"] == tid1 for t in p["tables"]))
    check("旧表分段仍可读取用于核看", len(next(t for t in p["tables"] if t["id"] == tid1)["segments"]) > 0)

    # 8. 排不满 → 下载拦截
    section("8. 排不满全片时禁止下载")
    r = client.post("/api/projects", json={"name": "不可能工程",
        "video": {"name": "x.mp4", "duration_ms": 10000, "width": 1280, "height": 720}})
    pid_bad = r.get_json()["id"]
    full = [{"id": "full", "label": "全屏遮挡", "x": 0, "y": 0, "w": 1, "h": 1,
             "start_ms": 0, "end_ms": 10000}]
    client.put(f"/api/projects/{pid_bad}/state", json={"boxes": full, "cuts": []})
    r = client.post(f"/api/projects/{pid_bad}/solve")
    check("全屏框导致不可行", r.get_json().get("feasible") is False)
    r = client.get(f"/api/projects/{pid_bad}/download?table=current")
    check("不可行工程下载返回 409 INFEASIBLE",
          r.status_code == 409 and r.get_json().get("error") == "INFEASIBLE",
          f"{r.status_code} {r.get_data(as_text=True)[:120]}")
    r = client.post(f"/api/projects/{pid_bad}/tables", json={"name": "不该存在"})
    check("不可行时不允许保存版本", r.status_code == 409)

    # 9. 上传真实示例视频 + Range
    section("9. 上传示例 mp4 与 Range 拖放")
    sample = ROOT / "assets" / "sample.mp4"
    check("assets/sample.mp4 存在", sample.is_file() and sample.stat().st_size > 100_000)
    if sample.is_file():
        with sample.open("rb") as f:
            r = client.post("/api/projects", data={
                "name": "上传示例",
                "video": (io.BytesIO(f.read()), "sample.mp4"),
            }, content_type="multipart/form-data")
        check("multipart 上传 201", r.status_code == 201, r.get_data(as_text=True)[:200])
        pid_up = r.get_json()["id"]
        p = client.get(f"/api/projects/{pid_up}").get_json()
        check("探测到时长 24000ms / 1280×720",
              p["video"]["duration_ms"] == 24000 and p["video"]["width"] == 1280 and p["video"]["height"] == 720,
              str(p["video"]))
        r = client.get(f"/api/projects/{pid_up}/video", headers={"Range": "bytes=0-1023"})
        check("Range 请求返回 206", r.status_code == 206, str(r.status_code))
        check("Content-Range 正确", r.headers.get("Content-Range", "").startswith("bytes 0-1023/"))
        check("返回 1024 字节", len(r.data) == 1024, str(len(r.data)))
        r = client.get(f"/api/projects/{pid_up}/video")
        check("无 Range 返回 200 全片", r.status_code == 200 and r.headers.get("Accept-Ranges") == "bytes")

    # 10. 内置演示工程全链路
    section("10. 内置演示工程（Docker 首页自动载入）")
    r = client.post("/api/demo", json={"reset": True})
    check("POST /api/demo 重置并返回工程", r.status_code == 200 and r.get_json()["id"] == "demo-training")
    demo = r.get_json()
    check("演示工程含 4 框 6 剪口 1 旧表",
          len(demo["boxes"]) == 4 and len(demo["cuts"]) == 6 and len(demo["tables"]) == 1)
    dv1 = demo["tables"][0]["id"]
    r = client.get(f"/api/projects/demo-training/download?table={dv1}")
    check("初始旧表 v1 下载 200（补标前合规）", r.status_code == 200, f"status={r.status_code}")
    r = client.post("/api/projects/demo-training/demo-supplement", json={"table_id": dv1})
    dsup = r.get_json()
    check("演示补标产生冲突", len(dsup["recheck"]["conflicts"]) >= 1)
    r = client.get(f"/api/projects/demo-training/download?table={dv1}")
    check("演示旧表补标后下载 409", r.status_code == 409 and r.get_json()["error"] == "CONFLICTS")
    r = client.get("/api/projects")
    check("工程列表包含 demo-training", any(p["id"] == "demo-training" for p in r.get_json()["projects"]))

    # 汇总
    print(f"\n{'='*60}")
    print(f"自测结果：PASS={PASS}  FAIL={FAIL}  数据目录={data_dir}")
    if FAILURES:
        print("\n失败项：")
        for f in FAILURES:
            print(" -", f)
        return 1
    print("全部通过 ✅")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
