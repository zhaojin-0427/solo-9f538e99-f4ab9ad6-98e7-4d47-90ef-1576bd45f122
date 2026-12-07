#!/usr/bin/env python3
"""生成内置演示用培训片 sample.mp4（无需系统 ffmpeg/字体）。

画面按演示工程预置的禁挡区坐标绘制：主讲演示区、底部字幕条、
右侧数据图表、片头台标，并有随时间运动的演示动作与时间码，
便于“试播”和冲突跳转时直观看到被挡内容。

用法：
    python scripts/make_sample_video.py --out assets/sample.mp4
"""

from __future__ import annotations

import argparse
import math
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent

# 与 app/storage.py 中演示工程 seed 坐标保持一致（归一化）
ZONES = [
    ("b_logo", "片头台标", (0.02, 0.02, 0.16, 0.10), (14, 165, 233)),
    ("b_chart", "右侧数据图表", (0.72, 0.26, 0.22, 0.32), (139, 92, 246)),
    ("b_action", "主讲演示区", (0.18, 0.26, 0.38, 0.40), (249, 115, 22)),
    ("b_subtitle", "底部字幕条", (0.10, 0.80, 0.80, 0.13), (239, 68, 68)),
]

# 区域名称默认不烧录进样片：配位页的 Canvas 叠框会绘制权威标签，
# 避免演示时“片内标签 + 叠框标签”重影。需要纯片带标签时置 True。
BAKED_ZONE_TAGS = False

SUBTITLE_LINES = [
    (0.0, "大家好，今天我们讲解手语窗配位规范。"),
    (4.0, "小窗固定在画面四角，尺寸取原画面的三分之一或四分之一。"),
    (8.0, "所有窗口位置必须避开标注的禁挡区域。"),
    (12.0, "换角或调整尺寸只能在剪口处进行，两次变动间隔不少于两秒。"),
    (16.0, "系统会在排满全片的方案中，优先保证大窗显示时间最长。"),
    (20.0, "补标之后要重新复核旧表，冲突未处理前不能下载配位表。"),
]


def find_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        ROOT / ".bootstrap" / "font" / "extracted" / "usr" / "share" / "fonts"
        / "truetype" / "wqy" / "wqy-zenhei.ttc",
        Path("/workspace/.bootstrap/font/extracted/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    ]
    for c in candidates:
        if c.is_file():
            try:
                return ImageFont.truetype(str(c), size)
            except Exception:
                continue
    return ImageFont.load_default()


def lerp(a, b, t):
    return a + (b - a) * t


def draw_frame(t: float, duration: float, W: int, H: int, fps: int,
               font_big, font_mid, font_small) -> Image.Image:
    img = Image.new("RGB", (W, H), (15, 23, 42))
    d = ImageDraw.Draw(img)

    # 背景纵向渐变
    for y in range(H):
        k = y / H
        r = int(lerp(15, 30, k))
        g = int(lerp(23, 41, k))
        b = int(lerp(42, 59, k))
        d.line([(0, y), (W, y)], fill=(r, g, b))

    # 网格
    for x in range(0, W, 40):
        d.line([(x, 0), (x, H)], fill=(30, 41, 59), width=1)
    for y in range(0, H, 40):
        d.line([(0, y), (W, y)], fill=(30, 41, 59), width=1)

    # 顶部标题（居中，避开左上片头台标与右上时间码）
    title = "培训片 · 手语窗配位演示样片"
    tw_title = d.textlength(title, font=font_big)
    d.text(((W - tw_title) / 2, 20), title, font=font_big, fill=(226, 232, 240))

    # 时间码（右上）
    total_ms = int(t * 1000)
    hh = total_ms // 3_600_000
    mm = (total_ms % 3_600_000) // 60_000
    ss = (total_ms % 60_000) // 1000
    ms = total_ms % 1000
    tc = f"T+{hh:02d}:{mm:02d}:{ss:02d}.{ms:003d}"
    tw = d.textlength(tc, font=font_mid)
    d.rounded_rectangle([W - tw - 40, 14, W - 20, 52], radius=8,
                         fill=(2, 6, 23, 220), outline=(56, 189, 248), width=2)
    d.text((W - tw - 30, 21), tc, font=font_mid, fill=(125, 211, 252))

    # 预置禁挡区（半透明填充 + 边框 + 标签）
    for _zid, name, (nx, ny, nw, nh), color in ZONES:
        x0, y0 = int(nx * W), int(ny * H)
        x1, y1 = int((nx + nw) * W), int((ny + nh) * H)
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        od.rounded_rectangle([x0, y0, x1, y1], radius=14,
                             fill=(*color, 38), outline=(*color, 235), width=3)
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        d = ImageDraw.Draw(img)
        if BAKED_ZONE_TAGS:
            tag = f"■ {name}"
            tag_w = d.textlength(tag, font=font_mid)
            tag_h = 30
            if y0 - tag_h - 6 >= 4:
                # 标签放在框上方
                tag_box = [x0, y0 - tag_h - 6, x0 + tag_w + 24, y0 - 6]
                tag_pos = (x0 + 12, y0 - tag_h - 2)
            else:
                # 靠近画面顶部时标签放进框内
                tag_box = [x0 + 6, y0 + 6, x0 + tag_w + 30, y0 + 6 + tag_h]
                tag_pos = (x0 + 18, y0 + 10)
            d.rounded_rectangle(tag_box, radius=8, fill=(*color, 255))
            d.text(tag_pos, tag, font=font_mid, fill=(255, 255, 255))

    # 主讲演示区内的运动“演示动作”卡片（沿椭圆/正弦轨迹移动）
    ax0, ay0, aw, ah = ZONES[2][2]
    cx = (ax0 + aw / 2) * W
    cy = (ay0 + ah / 2) * H
    phase = t * 1.4
    mx = cx + math.cos(phase) * aw * W * 0.30
    my = cy + math.sin(phase * 1.7) * ah * H * 0.28
    card_w, card_h = 150, 110
    d.rounded_rectangle([mx - card_w / 2, my - card_h / 2,
                         mx + card_w / 2, my + card_h / 2], radius=18,
                        fill=(255, 237, 213), outline=(249, 115, 22), width=4)
    # 简化的“人物/动作”图形
    d.ellipse([mx - 22, my - 34, mx + 22, my + 10], fill=(120, 53, 15))
    d.rounded_rectangle([mx - 34, my + 6, mx + 34, my + 44], radius=16,
                         fill=(194, 65, 12))
    d.text((mx - 44, my + card_h / 2 + 8), "演示动作", font=font_small,
           fill=(254, 215, 170))

    # 右侧图表的动态柱状图
    gx0, gy0, gw, gh = ZONES[1][2]
    bx0 = int(gx0 * W) + 24
    by1 = int((gy0 + gh) * H) - 40
    bw_total = int(gw * W) - 48
    bar_n = 6
    gap = 10
    bar_w = (bw_total - gap * (bar_n - 1)) // bar_n
    for i in range(bar_n):
        h_ratio = 0.25 + 0.65 * (0.5 + 0.5 * math.sin(t * 1.1 + i * 0.9))
        bh = int((by1 - int(gy0 * H) - 70) * h_ratio)
        x = bx0 + i * (bar_w + gap)
        d.rounded_rectangle([x, by1 - bh, x + bar_w, by1], radius=6,
                            fill=(167, 139, 250))
        d.text((x + 2, by1 + 6), str(i + 1), font=font_small, fill=(196, 181, 253))

    # 底部字幕条：随时间切换文案
    sub = SUBTITLE_LINES[0][1]
    for start, text in SUBTITLE_LINES:
        if t >= start:
            sub = text
    # 字幕背景条内文字（自动缩号）
    sub_font = font_mid
    while d.textlength(sub, font=sub_font) > 0.74 * W and sub_font.size > 18:
        sub_font = ImageFont.truetype(sub_font.path, sub_font.size - 2) \
            if hasattr(sub_font, "path") else font_small
    sw = d.textlength(sub, font=sub_font)
    sx = (W - sw) / 2
    d.text((sx, int(0.80 * H) + 26), sub, font=sub_font, fill=(255, 255, 255))

    # 底部进度条
    pb_y = H - 14
    d.rounded_rectangle([40, pb_y, W - 40, pb_y + 6], radius=3, fill=(51, 65, 85))
    prog = min(t / duration, 1.0)
    d.rounded_rectangle([40, pb_y, 40 + int((W - 80) * prog), pb_y + 6],
                        radius=3, fill=(34, 211, 238))

    # 帧号角标
    d.text((W - 150, H - 40), f"frame {int(t * fps):05d}", font=font_small,
           fill=(100, 116, 139))
    return img


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "assets" / "sample.mp4"))
    ap.add_argument("--duration", type=float, default=24.0)
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--fps", type=int, default=25)
    args = ap.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    import imageio_ffmpeg
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

    font_big = find_font(30)
    font_mid = find_font(24)
    font_small = find_font(18)

    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{args.width}x{args.height}", "-r", str(args.fps),
        "-i", "-",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(out),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n_frames = int(args.duration * args.fps)
    try:
        for i in range(n_frames):
            t = i / args.fps
            frame = draw_frame(t, args.duration, args.width, args.height,
                               args.fps, font_big, font_mid, font_small)
            proc.stdin.write(frame.tobytes())
            if i % 100 == 0:
                print(f"  frame {i}/{n_frames}", flush=True)
        proc.stdin.close()
    except BrokenPipeError:
        proc.wait()
        print("ffmpeg pipe broken", file=sys.stderr)
        return 1
    rc = proc.wait()
    if rc != 0:
        print(f"ffmpeg failed rc={rc}", file=sys.stderr)
        return rc
    size_kb = out.stat().st_size / 1024
    print(f"wrote {out} ({size_kb:.0f} KB, {n_frames} frames)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
