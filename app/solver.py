"""手语窗配位调度核心（纯 Python，无 Web 依赖，可独立测试）。

约定
----
* 所有坐标均为相对于原画面宽/高的归一化坐标 ``[0, 1]``。
  窗口宽 = ``ratio * 画面宽``，窗口高 = ``ratio * 画面高``，
  因此在归一化空间里窗口是 ``ratio × ratio`` 的方块（像素中保持画面宽高比）。
* 时间单位统一为毫秒（整数）。禁挡区区间为半开区间 ``[start_ms, end_ms)``，
  即生效时刻包含、解除时刻不包含。
* 小窗只能贴四个角，尺寸比例只能取 ``1/3``（大窗）或 ``1/4``（小窗）。
* 换角/改尺寸（一次“变动”）只能发生在用户标出的剪口时刻；
  相邻两次实际变动之间至少相隔 ``MIN_CHANGE_GAP_MS``（2000ms）。
* 目标：在能覆盖全片 ``[0, duration_ms]`` 的所有方案中，
  最大化大窗（1/3）显示的总时长；平手时变动次数更少者优先。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

RATIO_LARGE = 1.0 / 3.0
RATIO_SMALL = 0.25
RATIO_KEYS = {"L": RATIO_LARGE, "S": RATIO_SMALL}
RATIO_BY_VALUE = {RATIO_LARGE: "L", RATIO_SMALL: "S"}

CORNER_NAMES = {
    "TL": "左上",
    "TR": "右上",
    "BL": "左下",
    "BR": "右下",
}
CORNERS = ("TL", "TR", "BL", "BR")

MIN_CHANGE_GAP_MS = 2000

# 归一化坐标重叠判定的容差（仅消除浮点误差，边界相切不算遮挡）
_OVERLAP_EPS = 1e-9


class CoordError(ValueError):
    """输入标记不合法。"""


# ---------------------------------------------------------------------------
# 几何与归一化
# ---------------------------------------------------------------------------


def window_rect(corner: str, ratio: float) -> dict[str, float]:
    """返回贴指定角、比例为 ratio 的窗口归一化矩形 {x,y,w,h}。"""
    if corner not in CORNER_NAMES:
        raise CoordError(f"未知角位: {corner!r}")
    r = float(ratio)
    if not (0.0 < r < 1.0):
        raise CoordError(f"非法窗口比例: {ratio!r}")
    if corner == "TL":
        x, y = 0.0, 0.0
    elif corner == "TR":
        x, y = 1.0 - r, 0.0
    elif corner == "BL":
        x, y = 0.0, 1.0 - r
    else:  # BR
        x, y = 1.0 - r, 1.0 - r
    return {"x": round(x, 12), "y": round(y, 12), "w": round(r, 12), "h": round(r, 12)}


def rects_overlap(a: dict[str, float], b: dict[str, float]) -> bool:
    """两个归一化矩形是否有正面积交集（边/角相切不算）。"""
    ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    oy = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    return ox > _OVERLAP_EPS and oy > _OVERLAP_EPS


def intersection_rect(a: dict[str, float], b: dict[str, float]) -> dict[str, float] | None:
    """返回交集矩形；无正面积交集返回 None。"""
    x0 = max(a["x"], b["x"])
    y0 = max(a["y"], b["y"])
    x1 = min(a["x"] + a["w"], b["x"] + b["w"])
    y1 = min(a["y"] + a["h"], b["y"] + b["h"])
    if x1 - x0 > _OVERLAP_EPS and y1 - y0 > _OVERLAP_EPS:
        return {"x": round(x0, 9), "y": round(y0, 9),
                "w": round(x1 - x0, 9), "h": round(y1 - y0, 9)}
    return None


def _as_int_ms(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise CoordError(f"{field} 必须是毫秒数")
    try:
        if isinstance(value, str):
            value.strip()
            if value == "":
                raise ValueError
        iv = int(round(float(value)))
    except (TypeError, ValueError):
        raise CoordError(f"{field} 不是有效的毫秒数: {value!r}") from None
    if iv < 0:
        raise CoordError(f"{field} 不能为负: {iv}")
    return iv


def normalize_box(raw: dict[str, Any], duration_ms: int, index: int = 0) -> dict[str, Any]:
    """校验并规范化一个禁挡区。坐标裁剪到 [0,1]，时间裁剪到 [0,D]。"""
    if not isinstance(raw, dict):
        raise CoordError(f"第 {index + 1} 个禁挡区格式错误")
    bid = str(raw.get("id") or f"b_{index + 1}")
    label = str(raw.get("label") or f"禁挡区 {index + 1}").strip()[:40] or f"禁挡区 {index + 1}"
    color = str(raw.get("color") or "#ef4444")

    def num(key: str, default: float) -> float:
        try:
            return float(raw.get(key, default))
        except (TypeError, ValueError):
            raise CoordError(f"禁挡区「{label}」的 {key} 不是数字") from None

    x = num("x", 0.1)
    y = num("y", 0.1)
    w = num("w", 0.2)
    h = num("h", 0.2)
    if w <= 0 or h <= 0:
        raise CoordError(f"禁挡区「{label}」的宽高必须大于 0")
    # 裁剪到画面内（拖框一般不会越界，这里容错）
    x = min(max(x, 0.0), 1.0)
    y = min(max(y, 0.0), 1.0)
    w = min(w, 1.0 - x)
    h = min(h, 1.0 - y)
    if w <= _OVERLAP_EPS or h <= _OVERLAP_EPS:
        raise CoordError(f"禁挡区「{label}」尺寸过小")

    start = _as_int_ms(raw.get("start_ms", 0), f"禁挡区「{label}」生效时刻")
    end = _as_int_ms(raw.get("end_ms", duration_ms), f"禁挡区「{label}」解除时刻")
    start = min(start, duration_ms)
    end = min(end, duration_ms)
    if start >= end:
        raise CoordError(
            f"禁挡区「{label}」的生效时刻({start}ms)必须早于解除时刻({end}ms)"
        )
    return {
        "id": bid,
        "label": label,
        "color": color,
        "x": round(x, 6), "y": round(y, 6),
        "w": round(w, 6), "h": round(h, 6),
        "start_ms": start,
        "end_ms": end,
    }


def normalize_cut(raw: dict[str, Any], duration_ms: int, index: int = 0) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise CoordError(f"第 {index + 1} 个剪口格式错误")
    cid = str(raw.get("id") or f"c_{index + 1}")
    t = _as_int_ms(raw.get("t_ms"), f"第 {index + 1} 个剪口时刻")
    if not (0 < t < duration_ms):
        raise CoordError(f"剪口时刻 {t}ms 必须在 0 与片长 {duration_ms}ms 之间")
    note = str(raw.get("note") or "").strip()[:60]
    return {"id": cid, "t_ms": t, "note": note}


def normalize_marks(boxes: Iterable[dict[str, Any]], cuts: Iterable[dict[str, Any]],
                    duration_ms: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    D = _as_int_ms(duration_ms, "片长 duration_ms")
    if D <= 0:
        raise CoordError("视频时长必须大于 0")
    norm_boxes = [normalize_box(b, D, i) for i, b in enumerate(boxes or [])]
    norm_cuts = [normalize_cut(c, D, i) for i, c in enumerate(cuts or [])]
    # 剪口按时刻排序并去重（同一时刻只保留一个，优先保留有备注的）
    by_time: dict[int, dict[str, Any]] = {}
    for c in sorted(norm_cuts, key=lambda c: (c["t_ms"], c["id"])):
        old = by_time.get(c["t_ms"])
        if old is None or (not old["note"] and c["note"]):
            by_time[c["t_ms"]] = c
    cuts_sorted = [by_time[t] for t in sorted(by_time)]
    return norm_boxes, cuts_sorted


# ---------------------------------------------------------------------------
# 冲突检测
# ---------------------------------------------------------------------------


def find_conflicts(segments: list[dict[str, Any]], boxes: list[dict[str, Any]],
                   duration_ms: int | None = None,
                   table_id: str | None = None) -> list[dict[str, Any]]:
    """对一张配位表（分段方案）与当前禁挡区做逐段复核。

    返回冲突记录列表，每条包含可用于“跳转画面”的 jump_ms 与双方矩形。
    """
    conflicts: list[dict[str, Any]] = []
    for si, seg in enumerate(segments):
        rect = seg.get("rect") or window_rect(seg["corner"], seg["ratio"])
        s = int(seg["start_ms"])
        e = int(seg["end_ms"])
        for b in boxes:
            ov_t0 = max(s, int(b["start_ms"]))
            ov_t1 = min(e, int(b["end_ms"]))
            if ov_t1 - ov_t0 <= 0:
                continue  # 时间上无正长度交集
            overlap = intersection_rect(rect, b)
            if overlap is None:
                continue  # 空间上不相交
            jump = ov_t0 + (ov_t1 - ov_t0) // 2
            conflicts.append({
                "id": f"cf_{len(conflicts) + 1:03d}",
                "table_id": table_id,
                "segment_index": si,
                "start_ms": ov_t0,
                "end_ms": ov_t1,
                "jump_ms": jump,
                "corner": seg["corner"],
                "corner_name": CORNER_NAMES[seg["corner"]],
                "ratio": seg["ratio"],
                "ratio_key": seg.get("ratio_key") or RATIO_BY_VALUE.get(round(float(seg["ratio"]), 6), ""),
                "window_rect": {k: rect[k] for k in ("x", "y", "w", "h")},
                "box": {
                    "id": b["id"], "label": b["label"], "color": b.get("color", "#ef4444"),
                    "x": b["x"], "y": b["y"], "w": b["w"], "h": b["h"],
                    "start_ms": b["start_ms"], "end_ms": b["end_ms"],
                },
                "overlap_rect": overlap,
            })
    return conflicts


def validate_table(segments: list[dict[str, Any]], boxes: list[dict[str, Any]],
                   duration_ms: int, cuts: list[dict[str, Any]] | None = None,
                   min_gap_ms: int = MIN_CHANGE_GAP_MS) -> dict[str, Any]:
    """结构 + 合规复核。用于下载闸门与旧表复核。"""
    issues: list[str] = []
    D = int(duration_ms)
    if not isinstance(segments, list) or not segments:
        return {"ok": False, "coverage_ok": False, "spacing_ok": False,
                "cuts_ok": False, "conflicts": [], "issues": ["配位表为空"]}

    normalized_segs: list[dict[str, Any]] = []
    for i, seg in enumerate(segments):
        try:
            corner = seg["corner"]
            ratio = float(seg["ratio"])
            if corner not in CORNER_NAMES:
                raise CoordError(f"角位非法 {corner!r}")
            if abs(ratio - RATIO_LARGE) > 1e-9 and abs(ratio - RATIO_SMALL) > 1e-9:
                raise CoordError(f"比例只能是 1/3 或 1/4，收到 {ratio}")
            s, e = int(seg["start_ms"]), int(seg["end_ms"])
        except (KeyError, TypeError, ValueError, CoordError) as exc:
            issues.append(f"第 {i + 1} 段结构非法: {exc}")
            continue
        if e <= s:
            issues.append(f"第 {i + 1} 段时长非正: [{s},{e})")
        normalized_segs.append({"start_ms": s, "end_ms": e, "corner": corner, "ratio": ratio})

    coverage_ok = False
    if normalized_segs and not issues:
        ordered = sorted(normalized_segs, key=lambda z: z["start_ms"])
        if ordered[0]["start_ms"] != 0:
            issues.append(f"配位表未从 0ms 开始（首段开始于 {ordered[0]['start_ms']}ms）")
        if ordered[-1]["end_ms"] != D:
            issues.append(f"配位表未覆盖全片（末段结束于 {ordered[-1]['end_ms']}ms，片长 {D}ms）")
        contiguous = all(
            ordered[i]["end_ms"] == ordered[i + 1]["start_ms"]
            for i in range(len(ordered) - 1)
        )
        if not contiguous:
            issues.append("配位表分段之间存在空隙或重叠")
        coverage_ok = (ordered[0]["start_ms"] == 0 and ordered[-1]["end_ms"] == D and contiguous)

    # 变动点：相邻段状态不同的边界
    change_times: list[int] = []
    cuts_set = {int(c["t_ms"]) for c in (cuts or [])}
    cuts_ok = True
    spacing_ok = True
    if coverage_ok:
        ordered = sorted(normalized_segs, key=lambda z: z["start_ms"])
        for i in range(len(ordered) - 1):
            a, b = ordered[i], ordered[i + 1]
            if (a["corner"], a["ratio"]) != (b["corner"], b["ratio"]):
                t = a["end_ms"]
                change_times.append(t)
                if cuts is not None and t not in cuts_set:
                    cuts_ok = False
                    issues.append(f"变动发生在 {t}ms，但该时刻不是标出的剪口")
        for i in range(1, len(change_times)):
            gap = change_times[i] - change_times[i - 1]
            if gap < min_gap_ms:
                spacing_ok = False
                issues.append(
                    f"相邻变动间隔 {gap}ms 小于 {min_gap_ms}ms"
                    f"（{change_times[i - 1]}ms → {change_times[i]}ms）"
                )

    conflicts = find_conflicts(
        [dict(s, rect=window_rect(s["corner"], s["ratio"])) for s in normalized_segs],
        boxes, D,
    )
    return {
        "ok": not issues and not conflicts,
        "coverage_ok": coverage_ok,
        "spacing_ok": spacing_ok,
        "cuts_ok": cuts_ok,
        "conflicts": conflicts,
        "issues": issues,
        "change_times": change_times,
    }


# ---------------------------------------------------------------------------
# 最优调度 DP
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WindowState:
    key: str          # "TL-L"
    corner: str
    ratio_key: str    # "L" / "S"
    ratio: float
    big: bool
    rect: dict[str, float]


def _all_states() -> list[WindowState]:
    states: list[WindowState] = []
    for corner in CORNERS:
        for rk, rv in (("L", RATIO_LARGE), ("S", RATIO_SMALL)):
            states.append(WindowState(
                key=f"{corner}-{rk}", corner=corner, ratio_key=rk,
                ratio=rv, big=(rk == "L"), rect=window_rect(corner, rv),
            ))
    return states


STATES: list[WindowState] = _all_states()
STATE_BY_KEY = {s.key: s for s in STATES}


def solve_schedule(duration_ms: Any, raw_boxes: Iterable[dict[str, Any]],
                   raw_cuts: Iterable[dict[str, Any]],
                   min_gap_ms: int = MIN_CHANGE_GAP_MS) -> dict[str, Any]:
    """求覆盖全片、大窗总时长最大的合法方案。

    返回 dict：feasible / segments / changes / stats / reason / diagnostics。
    """
    boxes, cuts = normalize_marks(raw_boxes, raw_cuts, duration_ms)
    D = int(duration_ms)

    cut_times = [c["t_ms"] for c in cuts]
    # 候选边界：0、全部剪口、D（剪口已去重且严格在 (0,D)）
    boundaries = [0] + cut_times + [D]
    K = len(boundaries) - 1  # 区间数

    # 事件轴：剪口 + 禁挡区起止，原子区间内生效集合恒定
    events = sorted({0, D, *cut_times,
                     *[b["start_ms"] for b in boxes],
                     *[b["end_ms"] for b in boxes]})
    events = [t for t in events if 0 <= t <= D]
    event_index = {t: i for i, t in enumerate(events)}
    atom_count = len(events) - 1

    active_boxes: list[list[dict[str, Any]]] = []
    for i in range(atom_count):
        t = events[i]  # 半开区间起点
        active_boxes.append([b for b in boxes if b["start_ms"] <= t < b["end_ms"]])

    ns = len(STATES)
    # safe_atom[atom_i][state_i]
    safe_atom: list[list[bool]] = [[True] * ns for _ in range(atom_count)]
    for ai, active in enumerate(active_boxes):
        for si, st in enumerate(STATES):
            for b in active:
                if rects_overlap(st.rect, b):
                    safe_atom[ai][si] = False
                    break

    # safe_seg[k][si]：第 k 个剪口区间 [B[k], B[k+1]) 内全程安全
    safe_seg: list[list[bool]] = [[False] * ns for _ in range(K)]
    for k in range(K):
        i0 = event_index[boundaries[k]]
        i1 = event_index[boundaries[k + 1]]
        for si in range(ns):
            safe_seg[k][si] = all(safe_atom[i][si] for i in range(i0, i1))

    lengths = [boundaries[k + 1] - boundaries[k] for k in range(K)]
    rewards_big = [
        [lengths[k] if STATES[si].big else 0 for si in range(ns)]
        for k in range(K)
    ]

    # DP 层 dp[k]：已覆盖 [0, B[k])（即前 k 个区间）。
    # 键 (state_i, last_change_boundary)：
    #   last_change_boundary = q 表示最近一次变动发生在边界 B[q]（q∈[1,k-1]）；
    #   -1 表示尚未发生过变动（首段初始状态）。
    # 值节点：cand=(大窗毫秒, -变动次数) 用于字典序最大化；parent 用于回溯。
    #
    # 初始化：区间 0 选择初始状态（初始摆放不算“变动”，不受 2s 间隔约束）
    dp: list[dict[tuple[int, int], dict[str, Any]]] = [{} for _ in range(K + 1)]
    for si in range(ns):
        if not safe_seg[0][si]:
            continue
        dp[1][(si, -1)] = {
            "cand": (rewards_big[0][si], 0),
            "parent": None,  # 根：区间 0 的状态就是 si
            "interval_state": si,
        }

    for k in range(1, K):  # 接下来分配区间 k（dp[k] -> dp[k+1]）
        layer: dict[tuple[int, int], dict[str, Any]] = {}
        for (p, q), node in dp[k].items():
            for si in range(ns):
                if not safe_seg[k][si]:
                    continue
                if si == p:
                    nq = q
                    n_changes = -node["cand"][1]
                else:
                    # 在边界 B[k] 发生一次实际变动
                    if q != -1 and boundaries[k] - boundaries[q] < min_gap_ms:
                        continue
                    nq = k
                    n_changes = -node["cand"][1] + 1
                cand = (node["cand"][0] + rewards_big[k][si], -n_changes)
                key = (si, nq)
                existing = layer.get(key)
                if existing is None or cand > existing["cand"]:
                    layer[key] = {
                        "cand": cand,
                        "parent_key": (p, q),
                        "parent_layer": k,  # 父节点在 dp[k]
                        "interval_state": si,
                    }
        dp[k + 1] = layer

    final_layer = dp[K]
    if not final_layer:
        global_safe = [STATES[si].key for si in range(ns)
                       if all(safe_seg[k][si] for k in range(K))]
        reason = (
            "无法排出覆盖全片的合法方案：没有任何角位/尺寸组合能在所有时刻"
            "避开生效的禁挡区，或剪口间距无法满足相邻变动≥2秒。"
        )
        return {
            "feasible": False,
            "reason": reason,
            "duration_ms": D,
            "segments": [],
            "changes": [],
            "stats": {"total_ms": D, "big_ms": 0, "small_ms": 0, "change_count": 0},
            "cut_times": cut_times,
            "global_safe_states": global_safe,
            "min_change_gap_ms": min_gap_ms,
        }

    best_key = max(final_layer.keys(), key=lambda key: final_layer[key]["cand"])
    best_node = final_layer[best_key]
    best_big, neg_changes = best_node["cand"]
    change_count = -neg_changes

    # 回溯每个区间选用的状态
    interval_states: list[int] = [0] * K
    cur_key = best_key
    cur_layer = K
    # 最终层节点记录了区间 K-1 的状态
    node = final_layer[cur_key]
    interval_states[K - 1] = node["interval_state"]
    while cur_layer > 1:
        parent_key = node["parent_key"]
        parent_layer = node["parent_layer"]
        parent_node = dp[parent_layer][parent_key]
        interval_states[parent_layer - 1] = parent_node["interval_state"]
        cur_key = parent_key
        cur_layer = parent_layer
        node = parent_node

    # 合并相邻同状态区间 → 输出分段（边界只可能是剪口/0/D）
    raw_segments: list[dict[str, Any]] = []
    for k in range(K):
        st = STATES[interval_states[k]]
        s, e = boundaries[k], boundaries[k + 1]
        if raw_segments and raw_segments[-1]["corner"] == st.corner \
                and raw_segments[-1]["ratio_key"] == st.ratio_key:
            raw_segments[-1]["end_ms"] = e
        else:
            raw_segments.append({
                "start_ms": s, "end_ms": e,
                "corner": st.corner, "corner_name": CORNER_NAMES[st.corner],
                "ratio_key": st.ratio_key, "ratio": st.ratio,
                "big": st.big, "rect": dict(st.rect),
            })

    segments = [{
        "start_ms": seg["start_ms"],
        "end_ms": seg["end_ms"],
        "duration_ms": seg["end_ms"] - seg["start_ms"],
        "corner": seg["corner"],
        "corner_name": seg["corner_name"],
        "ratio_key": seg["ratio_key"],
        "ratio": seg["ratio"],
        "rect": seg["rect"],
    } for seg in raw_segments]

    changes: list[dict[str, Any]] = []
    for i in range(1, len(segments)):
        prev, cur = segments[i - 1], segments[i]
        if (prev["corner"], prev["ratio_key"]) != (cur["corner"], cur["ratio_key"]):
            changes.append({
                "t_ms": prev["end_ms"],
                "from_corner": prev["corner"], "from_corner_name": prev["corner_name"],
                "from_ratio_key": prev["ratio_key"], "from_ratio": prev["ratio"],
                "to_corner": cur["corner"], "to_corner_name": cur["corner_name"],
                "to_ratio_key": cur["ratio_key"], "to_ratio": cur["ratio"],
            })

    big_ms = sum(s["duration_ms"] for s in segments if s["ratio_key"] == "L")
    small_ms = D - big_ms

    # 自检：产出的方案必须满足全部硬约束（防御性）
    check = validate_table(segments, boxes, D, cuts=cuts, min_gap_ms=min_gap_ms)
    if not check["ok"]:
        # 理论上不会发生；若发生说明 DP 有 bug，抛出便于自测暴露
        raise RuntimeError(f"求解结果未通过自检: {check['issues']} / {check['conflicts']}")

    return {
        "feasible": True,
        "reason": None,
        "duration_ms": D,
        "segments": segments,
        "changes": changes,
        "stats": {
            "total_ms": D,
            "big_ms": big_ms,
            "small_ms": small_ms,
            "big_seconds": round(big_ms / 1000, 3),
            "small_seconds": round(small_ms / 1000, 3),
            "big_ratio": round(big_ms / D, 4) if D else 0,
            "change_count": len(changes),
            "min_change_gap_ms": min(
                [changes[i]["t_ms"] - changes[i - 1]["t_ms"] for i in range(1, len(changes))],
                default=None,
            ),
        },
        "cut_times": cut_times,
        "min_change_gap_ms": min_gap_ms,
    }


def best_plan_or_raise(duration_ms: Any, boxes: Iterable[dict[str, Any]],
                       cuts: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """求解；不可行时抛出 DownloadBlocked 风格的 ValueError。"""
    result = solve_schedule(duration_ms, boxes, cuts)
    if not result["feasible"]:
        raise CoordError(result["reason"])
    return result
