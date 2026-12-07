"""视频元信息探测与 HTTP Range 支持（视频拖进度/拖动播放依赖 Range）。"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from flask import Response


def probe_video(path: str | Path) -> dict[str, Any]:
    """用 imageio-ffmpeg 自带的 ffmpeg 解析时长与分辨率（无需系统 ffprobe）。"""
    import imageio_ffmpeg

    exe = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [exe, "-hide_banner", "-i", str(path)],
        capture_output=True, text=True, timeout=90,
    )
    # ffmpeg 把媒体信息打印到 stderr
    err = proc.stderr or ""
    duration_ms = 0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if m:
        h, mm, ss = int(m.group(1)), int(m.group(2)), float(m.group(3))
        duration_ms = int(round((h * 3600 + mm * 60 + ss) * 1000))
    width = height = 0
    m = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", err)
    if m:
        width, height = int(m.group(1)), int(m.group(2))
    return {"duration_ms": duration_ms, "width": width, "height": height}


def send_video_file(path: str | Path, range_header: str | None) -> Response:
    """支持 Range 请求的视频响应（206 Partial Content）。"""
    path = Path(path)
    file_size = path.stat().st_size
    content_type = "video/mp4"

    if not range_header or not range_header.startswith("bytes="):
        with path.open("rb") as f:
            data = f.read()
        return Response(
            data, status=200, mimetype=content_type,
            headers={"Accept-Ranges": "bytes", "Content-Length": str(file_size)},
        )

    try:
        spec = range_header.split("=", 1)[1].split(",")[0].strip()
        start_s, end_s = spec.split("-")
        start = int(start_s) if start_s else 0
        end = int(end_s) if end_s else file_size - 1
    except (ValueError, IndexError):
        return Response("Invalid Range", status=416,
                        headers={"Content-Range": f"bytes */{file_size}"})

    if start > end or start >= file_size:
        return Response("Range Not Satisfiable", status=416,
                        headers={"Content-Range": f"bytes */{file_size}"})
    end = min(end, file_size - 1)
    length = end - start + 1

    def generate():
        with path.open("rb") as f:
            f.seek(start)
            remaining = length
            chunk = 1024 * 1024
            while remaining > 0:
                buf = f.read(min(chunk, remaining))
                if not buf:
                    break
                remaining -= len(buf)
                yield buf

    return Response(
        generate(), status=206, mimetype=content_type,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(length),
            "Cache-Control": "no-cache",
        },
    )
