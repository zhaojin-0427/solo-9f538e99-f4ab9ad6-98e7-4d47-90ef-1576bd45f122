"""调度器单元测试：几何、约束、DP 最优性（与暴力枚举对拍）。"""

import itertools
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import solver  # noqa: E402


# ---------------------------------------------------------------- geometry

def test_window_rect_corners_and_ratios():
    tl = solver.window_rect("TL", 1 / 3)
    assert tl == {"x": 0.0, "y": 0.0, "w": pytest.approx(1 / 3), "h": pytest.approx(1 / 3)}
    tr = solver.window_rect("TR", 0.25)
    assert tr["x"] == pytest.approx(0.75) and tr["y"] == 0
    bl = solver.window_rect("BL", 1 / 3)
    assert bl["x"] == 0 and bl["y"] == pytest.approx(2 / 3)
    br = solver.window_rect("BR", 0.25)
    assert br == {"x": 0.75, "y": 0.75, "w": 0.25, "h": 0.25}


def test_touching_edges_do_not_overlap():
    a = {"x": 0, "y": 0, "w": 1 / 3, "h": 1 / 3}
    b = {"x": 1 / 3, "y": 0, "w": 0.2, "h": 0.2}  # 左边恰好相切
    assert solver.rects_overlap(a, b) is False
    c = {"x": 0.33, "y": 0, "w": 0.2, "h": 0.2}
    assert solver.rects_overlap(a, c) is True


def test_invalid_marks_rejected():
    with pytest.raises(solver.CoordError):
        solver.normalize_box({"label": "x", "x": 0, "y": 0, "w": 0.2, "h": 0.2,
                              "start_ms": 100, "end_ms": 100}, 10000)
    with pytest.raises(solver.CoordError):
        solver.normalize_cut({"t_ms": 0}, 10000)
    with pytest.raises(solver.CoordError):
        solver.normalize_cut({"t_ms": 10000}, 10000)


# ---------------------------------------------------------------- basic solve

def test_no_marks_picks_all_large():
    r = solver.solve_schedule(10000, [], [])
    assert r["feasible"]
    assert len(r["segments"]) == 1
    assert r["segments"][0]["ratio_key"] == "L"
    assert r["stats"]["big_ms"] == 10000
    assert r["stats"]["change_count"] == 0
    assert r["segments"][0]["start_ms"] == 0 and r["segments"][0]["end_ms"] == 10000


def test_full_frame_box_makes_infeasible():
    boxes = [{"id": "full", "label": "全屏", "x": 0, "y": 0, "w": 1, "h": 1,
              "start_ms": 0, "end_ms": 10000}]
    r = solver.solve_schedule(10000, boxes, [{"id": "c1", "t_ms": 5000}])
    assert not r["feasible"]
    assert r["segments"] == []


def test_outer_strips_force_small_window():
    """四个大窗角位的远端条带挡住 1/3 大窗，但不碰同角 1/4 小窗 → 全部用小窗。"""
    t = 1 / 3
    strips = [
        # TL 大窗 [0,t]^2：沿远边 x=t 的竖条
        {"x": t - 0.033, "y": 0.0, "w": 0.033, "h": t},
        # TR 大窗 [1-t,1]×[0,t]：沿远边 x=1-t 的竖条
        {"x": 1 - t, "y": 0.0, "w": 0.033, "h": t},
        # BL 大窗 [0,t]×[1-t,1]：沿远边 y=1-t 的横条
        {"x": 0.0, "y": 1 - t, "w": t, "h": 0.033},
        # BR 大窗 [1-t,1]×[1-t,1]：沿远边 y=1-t 的横条
        {"x": 1 - t, "y": 1 - t, "w": t, "h": 0.033},
    ]
    boxes = [
        {"id": f"s{i}", "label": f"strip{i}", **s,
         "start_ms": 0, "end_ms": 10000}
        for i, s in enumerate(strips)
    ]
    # 先断言几何前提：四个大窗都被挡、四个小窗都安全
    for corner in solver.CORNERS:
        assert any(solver.rects_overlap(solver.window_rect(corner, solver.RATIO_LARGE), b) for b in boxes)
        assert not any(solver.rects_overlap(solver.window_rect(corner, solver.RATIO_SMALL), b) for b in boxes)
    r = solver.solve_schedule(10000, boxes, [])
    assert r["feasible"], r.get("reason")
    assert r["stats"]["big_ms"] == 0
    assert r["stats"]["small_ms"] == 10000
    for s in r["segments"]:
        assert s["ratio_key"] == "S"


def test_changes_respect_cuts_and_gap():
    boxes = [
        {"id": "b1", "label": "A", "x": 0.0, "y": 0.0, "w": 0.30, "h": 0.30,
         "start_ms": 0, "end_ms": 12000},
        {"id": "b2", "label": "B", "x": 0.70, "y": 0.70, "w": 0.30, "h": 0.30,
         "start_ms": 0, "end_ms": 12000},
    ]
    cuts = [{"id": f"c{i}", "t_ms": t} for i, t in enumerate([3000, 5000, 9000, 12000, 15000])]
    r = solver.solve_schedule(20000, boxes, cuts)
    assert r["feasible"], r.get("reason")
    check = solver.validate_table(r["segments"], boxes, 20000, cuts=cuts)
    assert check["ok"], check["issues"]
    times = [c["t_ms"] for c in r["changes"]]
    for a, b in zip(times, times[1:]):
        assert b - a >= 2000
    for t in times:
        assert any(c["t_ms"] == t for c in cuts)


# ---------------------------------------------------------------- brute force

def brute_force_optimum(D, boxes, cuts):
    cut_times = sorted(c["t_ms"] for c in cuts if 0 < c["t_ms"] < D)
    B = [0] + cut_times + [D]
    K = len(B) - 1
    states = [(c, r) for c in solver.CORNERS for r in (solver.RATIO_LARGE, solver.RATIO_SMALL)]

    def safe(k, si):
        corner, ratio = states[si]
        rect = solver.window_rect(corner, ratio)
        s, e = B[k], B[k + 1]
        for b in boxes:
            if min(e, b["end_ms"]) - max(s, b["start_ms"]) > 0 and solver.rects_overlap(rect, b):
                return False
        return True

    best = None
    for assign in itertools.product(range(8), repeat=K):
        if not all(safe(k, assign[k]) for k in range(K)):
            continue
        changes = [B[k] for k in range(1, K) if assign[k] != assign[k - 1]]
        if any(changes[i + 1] - changes[i] < solver.MIN_CHANGE_GAP_MS for i in range(len(changes) - 1)):
            continue
        big = sum(B[k + 1] - B[k] for k in range(K) if states[assign[k]][1] == solver.RATIO_LARGE)
        key = (big, -len(changes))
        if best is None or key > best[0]:
            best = (key, assign)
    return best


@pytest.mark.parametrize("seed", range(60))
def test_dp_matches_brute_force(seed):
    rnd = random.Random(seed)
    D = rnd.choice([8000, 12000, 20000, 24000])
    boxes = []
    for i in range(rnd.randint(0, 4)):
        w = rnd.uniform(0.12, 0.45)
        h = rnd.uniform(0.12, 0.45)
        x = rnd.uniform(0, 1 - w)
        y = rnd.uniform(0, 1 - h)
        s = rnd.randint(0, D - 1000)
        e = min(D, s + rnd.randint(1000, D))
        boxes.append({"id": f"b{i}", "label": f"框{i}", "x": x, "y": y, "w": w, "h": h,
                      "start_ms": s, "end_ms": e})
    cuts = []
    for i in range(rnd.randint(0, 3)):  # K<=4 → 8^4 暴力可承受
        t = rnd.randint(500, D - 500)
        if not any(abs(t - c["t_ms"]) < 200 for c in cuts):
            cuts.append({"id": f"c{i}", "t_ms": t})
    cuts.sort(key=lambda c: c["t_ms"])

    r = solver.solve_schedule(D, boxes, cuts)
    brute = brute_force_optimum(D, boxes, cuts)
    if brute is None:
        assert not r["feasible"], "暴力枚举无解时 DP 也应无解"
    else:
        assert r["feasible"], r.get("reason")
        assert r["stats"]["big_ms"] == brute[0][0], (seed, r["stats"]["big_ms"], brute[0][0])
        assert r["stats"]["change_count"] == -brute[0][1], seed
        check = solver.validate_table(r["segments"], boxes, D, cuts=cuts)
        assert check["ok"], (seed, check["issues"], check["conflicts"])


# ---------------------------------------------------------------- conflicts

def test_find_conflicts_and_jump_fields():
    seg = {"start_ms": 1000, "end_ms": 5000, "corner": "BR", "ratio": 1 / 3,
           "ratio_key": "L", "rect": solver.window_rect("BR", 1 / 3)}
    box = {"id": "b1", "label": "字幕", "color": "#ef4444",
           "x": 0.70, "y": 0.80, "w": 0.30, "h": 0.20,
           "start_ms": 2000, "end_ms": 4000}
    cf = solver.find_conflicts([seg], [box])
    assert len(cf) == 1
    c = cf[0]
    assert c["jump_ms"] == 3000  # 重叠中点
    assert c["box"]["id"] == "b1"
    assert c["overlap_rect"]["x"] == pytest.approx(0.7)  # max(窗 x=2/3, 框 x=0.7)
    assert c["overlap_rect"]["w"] == pytest.approx(0.3, abs=1e-6)
    # 时间不重叠
    box2 = {**box, "start_ms": 6000, "end_ms": 9000}
    assert solver.find_conflicts([seg], [box2]) == []


def test_validate_table_detects_spacing_violation():
    segs = [
        {"start_ms": 0, "end_ms": 3000, "corner": "TL", "ratio": 1 / 4},
        {"start_ms": 3000, "end_ms": 4000, "corner": "TR", "ratio": 1 / 4},
        {"start_ms": 4000, "end_ms": 10000, "corner": "BL", "ratio": 1 / 4},
    ]
    cuts = [{"t_ms": 3000}, {"t_ms": 4000}]
    check = solver.validate_table(segs, [], 10000, cuts=cuts)
    assert check["coverage_ok"]
    assert check["spacing_ok"] is False
    assert any("1000ms 小于 2000ms" in i for i in check["issues"])
