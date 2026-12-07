"""工程持久化：每个工程一个目录，project.json 原子写入。"""

from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import solver

SCHEMA_VERSION = 1
DEMO_PID = "demo-training"

# 同一进程内对同一工程的写操作串行化，避免并发保存互相覆盖临时文件
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _project_lock(pid: str) -> threading.RLock:
    with _LOCKS_GUARD:
        lock = _LOCKS.get(pid)
        if lock is None:
            lock = threading.RLock()  # 可重入：save() 也会获取同一把锁
            _LOCKS[pid] = lock
        return lock


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class ProjectStore:
    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        self.projects_dir = self.data_dir / "projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ paths
    def project_dir(self, pid: str) -> Path:
        if not pid or "/" in pid or ".." in pid:
            raise KeyError(pid)
        return self.projects_dir / pid

    def project_json(self, pid: str) -> Path:
        return self.project_dir(pid) / "project.json"

    def video_path(self, pid: str) -> Path | None:
        p = self.get(pid)
        vf = (p.get("video") or {}).get("file")
        if not vf:
            return None
        path = self.project_dir(pid) / vf
        return path if path.is_file() else None

    # ------------------------------------------------------------------ CRUD
    def list_summaries(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for d in self.projects_dir.iterdir():
            jf = d / "project.json"
            if not d.is_dir() or not jf.is_file():
                continue
            try:
                p = json.loads(jf.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            out.append({
                "id": p.get("id"),
                "name": p.get("name"),
                "updated_at": p.get("updated_at"),
                "created_at": p.get("created_at"),
                "duration_ms": (p.get("video") or {}).get("duration_ms"),
                "has_server_video": bool((p.get("video") or {}).get("file")),
                "box_count": len(p.get("boxes", [])),
                "cut_count": len(p.get("cuts", [])),
                "table_count": len(p.get("tables", [])),
                "is_demo": p.get("id") == DEMO_PID,
            })
        out.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
        return out

    def exists(self, pid: str) -> bool:
        return self.project_json(pid).is_file()

    def get(self, pid: str) -> dict[str, Any]:
        jf = self.project_json(pid)
        if not jf.is_file():
            raise KeyError(pid)
        return json.loads(jf.read_text(encoding="utf-8"))

    def save(self, project: dict[str, Any]) -> dict[str, Any]:
        pid = project["id"]
        with _project_lock(pid):
            project["schema"] = SCHEMA_VERSION
            project["updated_at"] = now_iso()
            jf = self.project_json(pid)
            jf.parent.mkdir(parents=True, exist_ok=True)
            # 每个写入者用唯一名，避免并发保存共用同一 .tmp 导致 os.replace 找不到文件
            tmp = jf.with_name(f"{jf.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
            try:
                tmp.write_text(json.dumps(project, ensure_ascii=False, indent=2),
                               encoding="utf-8")
                os.replace(tmp, jf)
            finally:
                tmp.unlink(missing_ok=True)
        return project

    def create(self, name: str, video: dict[str, Any] | None = None,
               pid: str | None = None) -> dict[str, Any]:
        pid = pid or new_id("p")
        if self.exists(pid):
            raise FileExistsError(pid)
        project = {
            "schema": SCHEMA_VERSION,
            "id": pid,
            "name": name or "未命名培训片",
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "video": video or {
                "name": "本地视频", "source": "local",
                "duration_ms": 0, "width": 0, "height": 0,
            },
            "boxes": [],
            "cuts": [],
            "tables": [],
        }
        self.save(project)
        return project

    def replace_video_file(self, pid: str, src: Path, filename: str) -> dict[str, Any]:
        """把上传/示例视频复制进工程目录，返回 video 元信息片段。"""
        with _project_lock(pid):
            p = self.get(pid)
            ext = Path(filename).suffix.lower() or ".mp4"
            dest_name = f"video{ext}"
            dest = self.project_dir(pid) / dest_name
            shutil.copyfile(src, dest)
            p["video"] = {
                **(p.get("video") or {}),
                "name": filename,
                "file": dest_name,
                "source": "upload",
            }
            self.save(p)
            return p["video"]

    def update_state(self, pid: str, *, name: str | None = None,
                     boxes: list[dict] | None = None,
                     cuts: list[dict] | None = None) -> dict[str, Any]:
        with _project_lock(pid):
            p = self.get(pid)
            if name is not None:
                p["name"] = str(name).strip()[:80] or p["name"]
            duration = int((p.get("video") or {}).get("duration_ms") or 0)
            if boxes is not None or cuts is not None:
                if duration <= 0:
                    raise solver.CoordError("视频时长未知，请先加载视频元信息")
                nb, nc = solver.normalize_marks(
                    boxes if boxes is not None else p.get("boxes", []),
                    cuts if cuts is not None else p.get("cuts", []),
                    duration,
                )
                p["boxes"] = nb
                p["cuts"] = nc
            return self.save(p)

    def add_table(self, pid: str, name: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        """按当前标记重新求解并保存为一个历史配位表版本。"""
        with _project_lock(pid):
            p = self.get(pid)
            duration = int((p.get("video") or {}).get("duration_ms") or 0)
            result = solver.solve_schedule(duration, p.get("boxes", []), p.get("cuts", []))
            if not result["feasible"]:
                raise solver.CoordError(result["reason"])
            idx = len(p.get("tables", [])) + 1
            table = {
                "id": new_id("t"),
                "name": (name or "").strip()[:60] or f"配位表 v{idx}",
                "created_at": now_iso(),
                "basis": {
                    "boxes": json.loads(json.dumps(p.get("boxes", []), ensure_ascii=False)),
                    "cuts": json.loads(json.dumps(p.get("cuts", []), ensure_ascii=False)),
                },
                "segments": result["segments"],
                "changes": result["changes"],
                "stats": result["stats"],
            }
            p.setdefault("tables", []).append(table)
            self.save(p)
            return table, p

    def get_table(self, pid: str, tid: str) -> dict[str, Any]:
        p = self.get(pid)
        for t in p.get("tables", []):
            if t["id"] == tid:
                return t
        raise KeyError(tid)

    # ------------------------------------------------------------------ demo
    def ensure_demo(self, reset: bool = False) -> dict[str, Any]:
        """创建（或重置）内置演示工程：示例片 + 预置禁挡区/剪口 + 旧表 v1。"""
        with _project_lock(DEMO_PID):
            if self.exists(DEMO_PID):
                if not reset:
                    return self.get(DEMO_PID)
                shutil.rmtree(self.project_dir(DEMO_PID), ignore_errors=True)

            assets_video = Path(__file__).resolve().parent.parent / "assets" / "sample.mp4"
            if not assets_video.is_file():
                # 兜底：现场生成示例片（Docker 构建时通常已生成）
                import subprocess
                import sys
                gen = Path(__file__).resolve().parent.parent / "scripts" / "make_sample_video.py"
                subprocess.run([sys.executable, str(gen), "--out", str(assets_video)],
                               check=True, timeout=300)

            project = self.create(
                name="培训片示例 · 手语窗配位演示",
                video={
                    "name": "sign-coord-sample.mp4",
                    "source": "sample",
                    "duration_ms": 24000,
                    "width": 1280,
                    "height": 720,
                },
                pid=DEMO_PID,
            )
            dest = self.project_dir(DEMO_PID) / "video.mp4"
            shutil.copyfile(assets_video, dest)
            project["video"]["file"] = "video.mp4"

            project["boxes"] = [
                {"id": "b_action", "label": "主讲演示区", "color": "#f97316",
                 "x": 0.18, "y": 0.26, "w": 0.38, "h": 0.40,
                 "start_ms": 0, "end_ms": 15000},
                {"id": "b_subtitle", "label": "底部字幕条", "color": "#ef4444",
                 "x": 0.10, "y": 0.80, "w": 0.80, "h": 0.13,
                 "start_ms": 5000, "end_ms": 23000},
                {"id": "b_chart", "label": "右侧数据图表", "color": "#8b5cf6",
                 "x": 0.72, "y": 0.26, "w": 0.22, "h": 0.32,
                 "start_ms": 0, "end_ms": 24000},
                {"id": "b_logo", "label": "片头台标", "color": "#0ea5e9",
                 "x": 0.02, "y": 0.02, "w": 0.16, "h": 0.10,
                 "start_ms": 0, "end_ms": 4000},
            ]
            project["cuts"] = [
                {"id": "c_1", "t_ms": 2500, "note": "片头结束"},
                {"id": "c_2", "t_ms": 6000, "note": "进入字幕段"},
                {"id": "c_3", "t_ms": 10000, "note": "动作切换"},
                {"id": "c_4", "t_ms": 14000, "note": "演示高潮"},
                {"id": "c_5", "t_ms": 18000, "note": "图表讲解"},
                {"id": "c_6", "t_ms": 21500, "note": "收尾"},
            ]
            self.save(project)

            # 用初始标记求最优表，作为“旧表 v1”存档（补标前完全合规）
            table, project = self.add_table(DEMO_PID, name="旧配位表 v1（初始标记）")
            table["id"] = "t_demo_v1"
            self.save(project)
            return self.get(DEMO_PID)

    def add_supplement_box(self, pid: str, table_id: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        """演示/自测用“补标”：针对某张旧表的第一段，补一个与其窗位同矩形的禁挡框。

        真实使用中由剪辑师手动拖框+填时间；这个方法让“补标→旧表冲突→拦截下载”
        的链路可以一键复现，也被自测脚本调用。幂等：同一旧表只补一个框。
        """
        with _project_lock(pid):
            p = self.get(pid)
            if table_id is None:
                if not p.get("tables"):
                    raise KeyError("该工程还没有保存过配位表")
                table = p["tables"][-1]
                table_id = table["id"]
            table = self.get_table(pid, table_id)
            add_id = f"b_supp_{table['id'][-8:]}"
            if not any(b.get("id") == add_id for b in p["boxes"]):
                seg = table["segments"][0]
                rect = seg["rect"]
                p["boxes"].append({
                    "id": add_id,
                    "label": "补标·新增禁挡区",
                    "color": "#f43f5e",
                    "x": rect["x"], "y": rect["y"], "w": rect["w"], "h": rect["h"],
                    "start_ms": int(seg["start_ms"]),
                    "end_ms": int(seg["end_ms"]),
                })
                p = self.save(p)
            return p, table
