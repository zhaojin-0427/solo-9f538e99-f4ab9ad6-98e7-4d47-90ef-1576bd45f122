"""HTTP 路由：配位页页面、工程/标记/求解/版本/复核/下载/视频。"""

from __future__ import annotations

import csv
import io
import json
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import (
    Blueprint, Response, current_app, jsonify, render_template, request,
)

from . import solver
from .media import probe_video, send_video_file
from .storage import ProjectStore, now_iso

bp = Blueprint("coord", __name__)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, payload: dict | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.payload = payload or {}


def store() -> ProjectStore:
    return current_app.config["STORE"]


def ok(data: Any, status: int = 200) -> Response:
    return jsonify(data), status


def error_response(err: ApiError) -> Response:
    body = {"error": err.code, "message": err.message, **err.payload}
    return jsonify(body), err.status


@bp.app_errorhandler(ApiError)
def _handle_api_error(err: ApiError):  # pragma: no cover - 简单透传
    return error_response(err)


@bp.app_errorhandler(KeyError)
def _handle_key_error(err: KeyError):
    return jsonify({"error": "NOT_FOUND", "message": f"资源不存在: {err.args[0]}"}), 404


@bp.app_errorhandler(solver.CoordError)
def _handle_coord_error(err: solver.CoordError):
    return jsonify({"error": "INVALID_MARKS", "message": str(err)}), 400


# ---------------------------------------------------------------------------
# 页面与配置
# ---------------------------------------------------------------------------

@bp.get("/")
def index():
    return render_template("index.html")


@bp.get("/api/health")
def health():
    return {"ok": True, "service": "sign-window-coord", "time": now_iso()}


@bp.get("/api/config")
def config():
    return {
        "min_change_gap_ms": solver.MIN_CHANGE_GAP_MS,
        "ratios": {"L": solver.RATIO_LARGE, "S": solver.RATIO_SMALL},
        "ratio_labels": {"L": "1/3（大窗）", "S": "1/4（小窗）"},
        "corners": [
            {"code": c, "name": solver.CORNER_NAMES[c]} for c in solver.CORNERS
        ],
    }


# ---------------------------------------------------------------------------
# 工程
# ---------------------------------------------------------------------------

@bp.get("/api/projects")
def list_projects():
    return {"projects": store().list_summaries()}


@bp.post("/api/projects")
def create_project():
    st = store()
    if request.content_type and request.content_type.startswith("multipart/form-data"):
        name = request.form.get("name") or "上传的培训片"
        video_meta = {
            "name": (request.files["video"].filename if "video" in request.files else name),
            "source": "upload",
            "duration_ms": int(request.form.get("duration_ms") or 0),
            "width": int(request.form.get("width") or 0),
            "height": int(request.form.get("height") or 0),
        }
        p = st.create(name=name, video=video_meta)
        f = request.files.get("video")
        if f is not None:
            tmp_dir = Path(current_app.config["DATA_DIR"]) / "tmp_uploads"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = tmp_dir / f"{p['id']}_{f.filename}"
            f.save(tmp_path)
            probed = probe_video(tmp_path)
            video_info = st.replace_video_file(p["id"], tmp_path, f.filename or "video.mp4")
            if not video_info.get("duration_ms"):
                p = st.get(p["id"])
                p["video"].update({k: v for k, v in probed.items() if v})
                p = st.save(p)
            else:
                p = st.get(p["id"])
            tmp_path.unlink(missing_ok=True)
        return jsonify(p), 201

    body = request.get_json(silent=True) or {}
    name = body.get("name") or "本地培训片"
    v = body.get("video") or {}
    video_meta = {
        "name": v.get("name") or name,
        "source": v.get("source") or "local",
        "duration_ms": int(v.get("duration_ms") or 0),
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
    }
    p = st.create(name=name, video=video_meta)
    return jsonify(p), 201


@bp.post("/api/demo")
def demo_project():
    body = request.get_json(silent=True) or {}
    p = store().ensure_demo(reset=bool(body.get("reset")))
    return jsonify(p)


@bp.post("/api/projects/<pid>/demo-supplement")
def demo_supplement(pid: str):
    body = request.get_json(silent=True) or {}
    table_id = body.get("table_id") or request.args.get("table_id")
    try:
        p, table = store().add_supplement_box(pid, table_id)
    except KeyError as exc:
        raise ApiError(404, "TABLE_NOT_FOUND", str(exc.args[0] if exc.args else exc))
    recheck = _recheck_table(p, table)
    return jsonify({"project": p, "table_id": table["id"], "recheck": recheck})


@bp.get("/api/projects/<pid>")
def get_project(pid: str):
    return jsonify(store().get(pid))


@bp.put("/api/projects/<pid>/state")
def update_state(pid: str):
    body = request.get_json(silent=True) or {}
    try:
        p = store().update_state(
            pid,
            name=body.get("name"),
            boxes=body.get("boxes") if "boxes" in body else None,
            cuts=body.get("cuts") if "cuts" in body else None,
        )
    except solver.CoordError as exc:
        raise ApiError(400, "INVALID_MARKS", str(exc))
    return jsonify(p)


@bp.get("/api/projects/<pid>/video")
def project_video(pid: str):
    path = store().video_path(pid)
    if path is None:
        raise ApiError(404, "NO_SERVER_VIDEO", "该工程使用浏览器本地视频，服务器没有视频文件")
    return send_video_file(path, request.headers.get("Range"))


# ---------------------------------------------------------------------------
# 求解 / 版本 / 复核
# ---------------------------------------------------------------------------

@bp.post("/api/projects/<pid>/solve")
def solve(pid: str):
    p = store().get(pid)
    D = int((p.get("video") or {}).get("duration_ms") or 0)
    try:
        result = solver.solve_schedule(D, p.get("boxes", []), p.get("cuts", []))
    except solver.CoordError as exc:
        raise ApiError(400, "INVALID_MARKS", str(exc))
    return jsonify(result)


@bp.post("/api/projects/<pid>/tables")
def save_table(pid: str):
    body = request.get_json(silent=True) or {}
    try:
        table, p = store().add_table(pid, name=body.get("name"))
    except solver.CoordError as exc:
        raise ApiError(409, "INFEASIBLE", f"当前标记排不满全片，不能保存配位表：{exc}")
    return jsonify({"table": table, "project": p}), 201


def _recheck_table(project: dict, table: dict) -> dict[str, Any]:
    D = int((project.get("video") or {}).get("duration_ms") or 0)
    return solver.validate_table(
        table.get("segments", []),
        project.get("boxes", []),
        D,
        cuts=(table.get("basis") or {}).get("cuts"),
    )


@bp.get("/api/projects/<pid>/tables/<tid>/recheck")
def recheck_table(pid: str, tid: str):
    p = store().get(pid)
    table = store().get_table(pid, tid)
    check = _recheck_table(p, table)
    return jsonify({
        "table_id": tid,
        "table_name": table.get("name"),
        "created_at": table.get("created_at"),
        "basis_box_count": len((table.get("basis") or {}).get("boxes", [])),
        "basis_cut_count": len((table.get("basis") or {}).get("cuts", [])),
        **check,
    })


# ---------------------------------------------------------------------------
# 下载（带闸门）
# ---------------------------------------------------------------------------

def _csv_bytes(project: dict, table_name: str, segments: list[dict]) -> bytes:
    buf = io.StringIO()
    buf.write("﻿")  # UTF-8 BOM，方便 Excel 直接打开中文
    w = csv.writer(buf)
    w.writerow([
        "段号", "开始时刻_ms", "结束时刻_ms", "时长_ms",
        "角位", "角位代码", "尺寸", "窗宽占原画面比例", "窗高占原画面比例",
        "窗口x_归一化", "窗口y_归一化", "窗口宽_归一化", "窗口高_归一化",
    ])
    for i, s in enumerate(segments, start=1):
        ratio_label = "1/3" if abs(float(s["ratio"]) - solver.RATIO_LARGE) < 1e-9 else "1/4"
        rect = s["rect"]
        w.writerow([
            i, s["start_ms"], s["end_ms"],
            s.get("duration_ms", int(s["end_ms"]) - int(s["start_ms"])),
            s.get("corner_name", solver.CORNER_NAMES[s["corner"]]),
            s["corner"], ratio_label,
            f"{float(s['ratio']):.6f}", f"{float(s['ratio']):.6f}",
            rect["x"], rect["y"], rect["w"], rect["h"],
        ])
    return buf.getvalue().encode("utf-8")


def _json_bytes(project: dict, table_name: str, segments: list[dict],
                stats: dict | None) -> bytes:
    payload = {
        "schema": 1,
        "exported_at": now_iso(),
        "project_id": project["id"],
        "project_name": project["name"],
        "video": project.get("video"),
        "table_name": table_name,
        "marks": {
            "boxes": project.get("boxes", []),
            "cuts": project.get("cuts", []),
        },
        "stats": stats,
        "segments": segments,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def _download_response(project: dict, table_name: str, segments: list[dict],
                       stats: dict | None, fmt: str):
    safe_name = "".join(ch for ch in project["name"] if ch not in '\\/:*?"<>|').strip() or "配位表"
    safe_table = "".join(ch for ch in table_name if ch not in '\\/:*?"<>|').strip() or "配位表"
    stem = f"{safe_name}-{safe_table}"
    if fmt == "json":
        data = _json_bytes(project, table_name, segments, stats)
        mime = "application/json; charset=utf-8"
        ext = "json"
    else:
        data = _csv_bytes(project, table_name, segments)
        mime = "text/csv; charset=utf-8"
        ext = "csv"
    ascii_fallback = f"coord-table.{ext}"
    quoted = urllib.parse.quote(f"{stem}.{ext}")
    headers = {
        "Content-Type": mime,
        "Content-Disposition":
            f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quoted}",
        "Content-Length": str(len(data)),
        "Cache-Control": "no-store",
    }
    return Response(data, headers=headers)


@bp.get("/api/projects/<pid>/download")
def download(pid: str):
    st = store()
    p = st.get(pid)
    D = int((p.get("video") or {}).get("duration_ms") or 0)
    ref = request.args.get("table", "current")
    fmt = (request.args.get("format") or "csv").lower()
    if fmt not in ("csv", "json"):
        raise ApiError(400, "BAD_FORMAT", "format 只支持 csv 或 json")

    if ref == "current":
        result = solver.solve_schedule(D, p.get("boxes", []), p.get("cuts", []))
        if not result["feasible"]:
            # 闸门一：排不满全片 → 禁止下载
            raise ApiError(409, "INFEASIBLE", result["reason"], {
                "duration_ms": D,
                "global_safe_states": result.get("global_safe_states", []),
            })
        return _download_response(p, "当前最优配位表", result["segments"],
                                 result["stats"], fmt)

    # 历史版本：按“当前最新标记”复核
    try:
        table = st.get_table(pid, ref)
    except KeyError:
        raise ApiError(404, "TABLE_NOT_FOUND", f"配位表版本不存在: {ref}")
    check = _recheck_table(p, table)
    if check["conflicts"]:
        # 闸门二：旧表挡住当前内容 → 暂停下载，并回传可跳转的冲突明细
        raise ApiError(409, "CONFLICTS",
                       f"旧表「{table.get('name')}」与当前禁挡标记存在 "
                       f"{len(check['conflicts'])} 处遮挡，下载已暂停。"
                       f"请在冲突列表中跳转核对，或重新生成配位表。",
                       {"table_id": table["id"], "table_name": table.get("name"),
                        "conflicts": check["conflicts"]})
    if not check["ok"]:
        raise ApiError(409, "INVALID_TABLE",
                       "该配位表结构不合规（覆盖/剪口/间隔），不能下载："
                       + "；".join(check["issues"]),
                       {"issues": check["issues"]})
    return _download_response(p, table.get("name", "配位表"),
                              table["segments"], table.get("stats"), fmt)
