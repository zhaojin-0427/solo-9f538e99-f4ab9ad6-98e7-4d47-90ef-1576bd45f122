/* 手语窗配位台 — 前端逻辑（原生 JS，无构建依赖） */
'use strict';

/* ============================================================
 * 1. 通用工具
 * ============================================================ */
const $ = (id) => document.getElementById(id);
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const deepClone = (o) => JSON.parse(JSON.stringify(o));
const randId = (p) => `${p}_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}
function fmtClock(ms) {
  ms = Math.max(0, Math.round(Number(ms) || 0));
  const m = Math.floor(ms / 60000);
  const s = Math.floor((ms % 60000) / 1000);
  const mmm = ms % 1000;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}.${String(mmm).padStart(3, '0')}`;
}
function fmtSec(ms) { return `${(Number(ms) / 1000).toFixed(2)}s`; }
function fmtTick(ms) {
  if (ms >= 60000) return `${Math.floor(ms / 60000)}:${String(Math.round((ms % 60000) / 1000)).padStart(2, '0')}`;
  return `${(ms / 1000).toFixed(ms % 1000 ? 1 : 0)}s`;
}
function shortTime(iso) {
  try { const d = new Date(iso); return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`; }
  catch { return iso || ''; }
}
function hexA(hex, alpha) {
  let h = String(hex || '#ef4444').replace('#', '');
  if (h.length === 3) h = h.split('').map((c) => c + c).join('');
  const n = parseInt(h, 16);
  if (!Number.isFinite(n)) return `rgba(239,68,68,${alpha})`;
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`;
}
function toast(message, kind = 'info', timeout = 3600) {
  const host = $('toastHost');
  const el = document.createElement('div');
  el.className = `toast ${kind === 'ok' ? 'ok' : kind === 'error' ? 'error' : kind === 'warn' ? 'warn' : ''}`;
  el.textContent = message;
  host.appendChild(el);
  setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 260); }, timeout);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  });
  let data = null;
  try { data = await res.json(); } catch { /* 非 JSON */ }
  if (!res.ok) {
    const err = new Error(data?.message || `请求失败（HTTP ${res.status}）`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

/* ============================================================
 * 2. 几何（与 app/solver.py 同一套约定）
 * ============================================================ */
const RATIO_LARGE = 1 / 3;
const RATIO_SMALL = 0.25;
const CORNER_NAMES = { TL: '左上', TR: '右上', BL: '左下', BR: '右下' };
const PALETTE = ['#ef4444', '#f97316', '#8b5cf6', '#0ea5e9', '#22c55e', '#eab308', '#ec4899', '#14b8a6'];
const OVERLAP_EPS = 1e-9;

function windowRect(corner, ratio) {
  const r = Number(ratio);
  let x = 0, y = 0;
  if (corner === 'TR') x = 1 - r;
  else if (corner === 'BL') y = 1 - r;
  else if (corner === 'BR') { x = 1 - r; y = 1 - r; }
  return { x: round6(x), y: round6(y), w: round6(r), h: round6(r) };
}
function round6(v) { return Math.round(v * 1e6) / 1e6; }
function rectsOverlap(a, b) {
  const ox = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
  const oy = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
  return ox > OVERLAP_EPS && oy > OVERLAP_EPS;
}
function intersectionRect(a, b) {
  const x0 = Math.max(a.x, b.x), y0 = Math.max(a.y, b.y);
  const x1 = Math.min(a.x + a.w, b.x + b.w), y1 = Math.min(a.y + a.h, b.y + b.h);
  if (x1 - x0 > OVERLAP_EPS && y1 - y0 > OVERLAP_EPS)
    return { x: round6(x0), y: round6(y0), w: round6(x1 - x0), h: round6(y1 - y0) };
  return null;
}
function segmentAt(segs, t) {
  if (!segs || !segs.length) return null;
  for (const s of segs) if (t >= s.start_ms && t < s.end_ms) return s;
  return t >= segs[segs.length - 1].start_ms ? segs[segs.length - 1] : segs[0];
}
/* 与后端 find_conflicts 同构，用于本地实时叠框 */
function findConflicts(segments, boxes) {
  const out = [];
  (segments || []).forEach((seg, si) => {
    const rect = seg.rect || windowRect(seg.corner, seg.ratio);
    for (const b of boxes || []) {
      const t0 = Math.max(seg.start_ms, b.start_ms);
      const t1 = Math.min(seg.end_ms, b.end_ms);
      if (t1 - t0 <= 0) continue;
      const ov = intersectionRect(rect, b);
      if (!ov) continue;
      out.push({
        id: `cf_live_${out.length + 1}`, segment_index: si,
        start_ms: t0, end_ms: t1, jump_ms: t0 + Math.floor((t1 - t0) / 2),
        corner: seg.corner, corner_name: CORNER_NAMES[seg.corner], ratio: seg.ratio,
        window_rect: rect,
        box: { id: b.id, label: b.label, color: b.color, x: b.x, y: b.y, w: b.w, h: b.h, start_ms: b.start_ms, end_ms: b.end_ms },
        overlap_rect: ov,
      });
    }
  });
  return out;
}

/* ============================================================
 * 3. 全局状态
 * ============================================================ */
const state = {
  pid: null,
  boxes: [], cuts: [], tables: [],
  videoUrl: null, videoMode: null, activeVideoSrc: null,
  durationMs: 0, width: 0, height: 0,
  plan: null, planDirty: false,
  review: { kind: 'plan', tableId: null },   // 'plan' | 'table'
  rechecks: {},                              // tableId -> recheck payload
  panelConflicts: [],                        // 冲突面板当前展示
  focusConflictId: null,
  selectedBoxId: null,
  tool: 'draw',
  currentMs: 0,
  drag: null,
  scrubbing: false,
  invalidBoxIds: new Set(),
  saveTimer: null, recheckTimer: null,
  busy: false,
  /* 换片状态机：所有异步回调都靠 switchSeq 判定自己是否已过期 */
  switchSeq: 0,
  switching: false,
  pendingSave: null,   // { pid, name, boxes, cuts, seq } 切走前必须落回原工程的标记
  savedPids: new Set(),
  failedPids: new Set(),
  lastSwitch: null,    // 最近一次换片选择，供失败后「重试换片」重放
};

const video = $('video');
const canvas = $('overlay');
const ctx = canvas.getContext('2d');

/* ============================================================
 * 4. 工程载入 / 保存
 * ============================================================ */
function hasVideoSource() { return !!(state.videoUrl || state.pid && state.tables !== undefined && $('video').src); }

function updateVideoMeta() {
  const meta = $('videoMeta');
  $('timeDur').textContent = fmtClock(state.durationMs);
  if (state.durationMs || state.width) {
    meta.textContent = `原片 ${state.width || '?'}×${state.height || '?'} · 时长 ${fmtClock(state.durationMs)}`;
  } else {
    meta.textContent = '视频元信息读取中…';
  }
  const wrap = $('stageWrap');
  wrap.style.aspectRatio = state.width && state.height ? `${state.width} / ${state.height}` : '16 / 9';
}

function applyProjectData(p) {
  state.pid = p.id;
  state.boxes = deepClone(p.boxes || []);
  state.cuts = deepClone(p.cuts || []);
  state.tables = deepClone(p.tables || []);
  $('projectName').value = p.name || '';
}

async function loadProject(p, seq = state.switchSeq) {
  if (isStaleSwitch(seq)) return; // 过期的载入结果：不得改动当前画面与标记
  applyProjectData(p);
  state.plan = null;
  state.planDirty = false;
  state.review = { kind: 'plan', tableId: null };
  state.rechecks = {};
  state.panelConflicts = [];
  state.focusConflictId = null;
  state.selectedBoxId = null;
  state.invalidBoxIds.clear();
  state.pendingSave = null;

  const v = p.video || {};
  state.durationMs = v.duration_ms || 0;
  state.width = v.width || 0;
  state.height = v.height || 0;
  updateVideoMeta();
  state.currentMs = 0;
  updatePlayhead();
  $('timeCur').textContent = fmtClock(0);

  if (v.file) {
    if (state.videoUrl && String(state.videoUrl).startsWith('blob:')) URL.revokeObjectURL(state.videoUrl);
    state.videoMode = 'server';
    state.videoUrl = `/api/projects/${p.id}/video`;
    state.activeVideoSrc = video.src = state.videoUrl;
    video.pause();
    video.load();
    $('stageEmpty').hidden = true;
  } else if (state.videoMode === 'local' && state.videoUrl
             && String(state.videoUrl).startsWith('blob:')) {
    // 本地 ObjectURL：换片流程已预先把新 blob 挂到 video 上，这里只确认可见性
    state.activeVideoSrc = video.src || state.videoUrl;
    $('stageEmpty').hidden = true;
  } else {
    if (state.videoUrl && String(state.videoUrl).startsWith('blob:')) URL.revokeObjectURL(state.videoUrl);
    state.videoMode = null;
    state.videoUrl = null;
    state.activeVideoSrc = null;
    video.pause();
    video.removeAttribute('src');
    video.load();
    $('stageEmpty').hidden = false;
  }

  setSaveState('saved');
  renderAll();
  refreshAllRechecks(seq);
}

async function openProjectById(pid, seq = state.switchSeq) {
  const p = await api(`/api/projects/${encodeURIComponent(pid)}`);
  if (isStaleSwitch(seq)) return;
  await loadProject(p, seq);
}

/* ============================================================
 * 4b. 换片状态机
 *   规则：先把待存标记落回【原工程】→ 备好新片 → 一起切换 video 与标记；
 *   每次换片自增 switchSeq，所有晚到的回调（保存回执/复核/求解/载入）
 *   发现序号或工程已变就立刻作废，绝不触碰当前画面、标记与保存提示。
 * ============================================================ */
function isStaleSwitch(seq) { return seq !== state.switchSeq; }

function setSwitchingUI(on, detail) {
  state.switching = on;
  $('switchOverlay').hidden = !on;
  if (on) {
    $('switchOverlayText').textContent = detail || '正在保存当前工程并准备新视频…';
    $('switchError').hidden = true;
  }
  document.body.classList.toggle('switch-busy', on);
}

/* 换片失败：撤遮罩、给原因与重试入口；不撤当前 video 源，原片继续可播 */
function showSwitchError(message) {
  setSwitchingUI(false);
  $('switchErrorText').textContent = message;
  $('switchError').hidden = false;
}
function clearSwitchError() {
  $('switchError').hidden = true;
}

/* 取消尚未发出的防抖保存，取出必须落回【原工程】的标记快照 */
function takePendingSave() {
  clearTimeout(state.saveTimer);
  clearTimeout(state.recheckTimer);
  state.saveTimer = null;
  state.recheckTimer = null;
  if (!state.pid) return null;
  if (state.savedPids.has(state.pid)) return null; // 当前标记已确认存回
  const errors = validateBoxes();
  if (errors.size) return { blocked: true, errorCount: errors.size };
  return {
    blocked: false,
    pid: state.pid,
    name: $('projectName').value,
    boxes: deepClone(state.boxes),
    cuts: deepClone(state.cuts),
  };
}

/* 把旧标记存回旧工程；回执只记账，绝不 applyProjectData 覆盖当前画面 */
async function persistBeforeSwitch(snapshot, seq) {
  const p = await api(`/api/projects/${snapshot.pid}/state`, {
    method: 'PUT',
    body: JSON.stringify({ name: snapshot.name, boxes: snapshot.boxes, cuts: snapshot.cuts }),
  });
  if (isStaleSwitch(seq)) return; // 迟到的保存回执：静默丢弃
  state.savedPids.add(snapshot.pid);
  state.failedPids.delete(snapshot.pid);
  return p;
}

/* 用独立的游离 video 预读元信息，绝不提前替换正在播放的画面 */
function probeObjectUrl(url) {
  return new Promise((resolve, reject) => {
    const probe = document.createElement('video');
    probe.preload = 'metadata';
    const timer = setTimeout(() => {
      probe.removeAttribute('src');
      reject(new Error('读取视频元信息超时'));
    }, 20000);
    probe.onloadedmetadata = () => {
      clearTimeout(timer);
      const meta = {
        duration_ms: Math.round((probe.duration || 0) * 1000),
        width: probe.videoWidth || 0,
        height: probe.videoHeight || 0,
      };
      probe.removeAttribute('src');
      probe.load();
      resolve(meta);
    };
    probe.onerror = () => {
      clearTimeout(timer);
      reject(new Error('浏览器无法解码该视频（文件可能损坏或格式不受支持）'));
    };
    probe.src = url;
    probe.load();
  });
}

function currentBlobUrl() {
  return state.videoUrl && String(state.videoUrl).startsWith('blob:') ? state.videoUrl : null;
}

async function openLocalFile(file) {
  if (!file) return;
  if (!file.type.startsWith('video/') && !/\.(mp4|webm|mov|mkv|m4v|ogv)$/i.test(file.name)) {
    toast('请选择视频文件（mp4/webm/mov 等）', 'warn');
    return;
  }
  // 换片等待中允许重选：不拦截，新选择会拿到更新的 seq，旧流程自动作废
  const snapshot = takePendingSave();
  if (snapshot?.blocked) {
    setSaveState('error', `● 有 ${snapshot.errorCount} 个标记未通过校验，暂不能换片`);
    toast('当前工程有标记未通过校验，请先修正标红项再换片（当前视频与编辑内容保持原样）', 'error', 6000);
    return;
  }
  const seq = ++state.switchSeq;
  const oldBlob = currentBlobUrl();
  state.lastSwitch = { kind: 'local', file };
  setSwitchingUI(true, '正在保存当前工程的标记，并读取本地视频…');

  // 1) 先预读新片；此时原片仍在正常播放
  const url = URL.createObjectURL(file);
  let meta;
  try {
    meta = await probeObjectUrl(url);
  } catch (e) {
    URL.revokeObjectURL(url);
    if (!isStaleSwitch(seq)) {
      showSwitchError(`新视频打不开：${e.message}。当前视频仍可播放，编辑内容原样保留，可重新选择或重试。`);
    }
    return;
  }
  if (isStaleSwitch(seq)) { URL.revokeObjectURL(url); return; }

  // 2) 旧工程存好、新工程建好之前，不碰 video 元素与当前标记
  let project;
  try {
    if (snapshot) await persistBeforeSwitch(snapshot, seq);
    if (isStaleSwitch(seq)) { URL.revokeObjectURL(url); return; }
    project = await api('/api/projects', {
      method: 'POST',
      body: JSON.stringify({ name: file.name.replace(/\.[^.]+$/, ''), video: { name: file.name, source: 'local', ...meta } }),
    });
  } catch (e) {
    URL.revokeObjectURL(url);
    if (!isStaleSwitch(seq)) {
      if (snapshot) state.failedPids.add(snapshot.pid);
      setSaveState('error', `● 保存失败：${e.message}（当前视频仍可播放，可重试换片）`);
      showSwitchError(`换片失败：${e.message}。当前视频仍可播放，标记留在原处，可重试。`);
    }
    return;
  }
  if (isStaleSwitch(seq)) { URL.revokeObjectURL(url); return; }

  // 3) 旧工程已存好、新片已就绪：此刻才一起切换视频源与工程标记
  state.videoMode = 'local';
  state.videoUrl = url;
  if (oldBlob && oldBlob !== url) URL.revokeObjectURL(oldBlob);
  video.pause();
  state.activeVideoSrc = video.src = url;
  video.load();
  await loadProject(project, seq);
  if (isStaleSwitch(seq)) return;
  setSwitchingUI(false);
  toast(`已打开本地视频：${file.name}（${fmtClock(meta.duration_ms)}）；上一工程的禁挡区与剪口已保存`, 'ok', 5200);
}

async function loadDemo(reset = false) {
  // 换片等待中同样允许重选，后一次选择胜出
  const snapshot = takePendingSave();
  if (snapshot?.blocked) {
    setSaveState('error', `● 有 ${snapshot.errorCount} 个标记未通过校验，暂不能换片`);
    toast('当前工程有标记未通过校验，请先修正标红项再载入示例片（当前视频与编辑内容保持原样）', 'error', 6000);
    return;
  }
  const seq = ++state.switchSeq;
  const oldBlob = currentBlobUrl();
  state.lastSwitch = { kind: 'demo', reset };
  setSwitchingUI(true, reset ? '正在保存当前工程并重置示例片…' : '正在保存当前工程并载入示例片…');
  try {
    if (snapshot) await persistBeforeSwitch(snapshot, seq);
    if (isStaleSwitch(seq)) return;
    const p = await api('/api/demo', { method: 'POST', body: JSON.stringify({ reset }) });
    if (isStaleSwitch(seq)) return;
    // 新片（服务端视频）就绪后再撤掉本地 blob，避免失败时原片失去画面
    if (oldBlob) URL.revokeObjectURL(oldBlob);
    await loadProject(p, seq);
    if (isStaleSwitch(seq)) return;
    setSwitchingUI(false);
    toast(reset ? '演示工程已重置' : '示例工程已载入：4 个禁挡区、6 个剪口、旧表 v1；上一工程标记已保存', 'ok', 5200);
  } catch (e) {
    if (!isStaleSwitch(seq)) {
      if (snapshot) state.failedPids.add(snapshot.pid);
      setSaveState('error', `● 保存失败：${e.message}（示例片未载入，可重试）`);
      showSwitchError(`载入示例片失败：${e.message}。当前视频仍可播放，标记留在原处，可重试。`);
    }
  }
}

/* 换片失败后的重试：重放最后一次选择（文件对象由浏览器保留） */
function retryLastSwitch() {
  const last = state.lastSwitch;
  clearSwitchError();
  if (!last) return;
  if (last.kind === 'local' && last.file) openLocalFile(last.file);
  else if (last.kind === 'demo') loadDemo(!!last.reset);
}

function setSaveState(kind, text) {
  const el = $('saveState');
  el.dataset.state = kind;
  el.textContent = text || ({
    idle: '● 未修改', saving: '● 保存中…', saved: '● 已自动保存', error: '● 保存失败',
  }[kind] || '● 未修改');
}

function markDirty() {
  state.planDirty = true;
  state.savedPids.delete(state.pid);
  if (state.switching) return; // 换片流程自己接管保存，避免防抖回执乱入
  setSaveState('saving');
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(flushSave, 600);
  clearTimeout(state.recheckTimer);
  state.recheckTimer = setTimeout(() => refreshAllRechecks(state.switchSeq), 900);
}

async function flushSave(seq = state.switchSeq) {
  if (!state.pid) return;
  if (state.invalidBoxIds.size) {
    setSaveState('error', '● 有标记未通过校验，暂未保存');
    return;
  }
  const pid = state.pid;
  try {
    const p = await api(`/api/projects/${pid}/state`, {
      method: 'PUT',
      body: JSON.stringify({ name: $('projectName').value, boxes: state.boxes, cuts: state.cuts }),
    });
    // 换片或又改过：迟到的回执不得覆盖当前画面、标记与保存提示
    if (isStaleSwitch(seq) || state.pid !== pid) return;
    state.savedPids.add(pid);
    state.failedPids.delete(pid);
    applyProjectData(p);
    if (!state.switching) setSaveState('saved');
  } catch (e) {
    if (isStaleSwitch(seq) || state.pid !== pid) return;
    state.failedPids.add(pid);
    state.savedPids.delete(pid);
    setSaveState('error', `● 保存失败：${e.message}`);
  }
}

async function refreshAllRechecks(seq = state.switchSeq) {
  if (!state.pid || !state.tables.length) { if (!isStaleSwitch(seq)) renderVersions(); return; }
  const pid = state.pid;
  await Promise.all(state.tables.map(async (t) => {
    try {
      const rc = await api(`/api/projects/${pid}/tables/${encodeURIComponent(t.id)}/recheck`);
      if (!isStaleSwitch(seq) && state.pid === pid) state.rechecks[t.id] = rc;
    } catch { /* 忽略单次复核失败 */ }
  }));
  if (isStaleSwitch(seq) || state.pid !== pid) return; // 旧工程的复核结果不得渲染到新画面
  renderVersions();
  if (state.review.kind === 'table') {
    state.panelConflicts = state.rechecks[state.review.tableId]?.conflicts || [];
    renderConflictsPanel();
  }
  renderReviewBanner();
}

/* 冲突面板始终展示当前核看版本的复核结果（下载拦截/演示补标会直接注入） */
function syncPanelFromReview() {
  if (state.review.kind === 'table') {
    state.panelConflicts = state.rechecks[state.review.tableId]?.conflicts || state.panelConflicts || [];
  } else {
    state.panelConflicts = [];
  }
  renderConflictsPanel();
}

/* ============================================================
 * 5. 校验
 * ============================================================ */
function validateBoxes() {
  const errors = new Map();
  const D = state.durationMs || 0;
  for (const b of state.boxes) {
    const msgs = [];
    if (!b.label || !b.label.trim()) msgs.push('名称不能为空');
    if (!(b.w > 0 && b.h > 0)) msgs.push('框尺寸非法');
    if (!Number.isFinite(b.start_ms) || !Number.isFinite(b.end_ms)) msgs.push('时刻必须是数字');
    else {
      if (b.start_ms < 0 || b.end_ms > D) msgs.push(`时刻需在 0–${D}ms 内`);
      if (b.start_ms >= b.end_ms) msgs.push('生效时刻必须早于解除时刻');
    }
    if (msgs.length) errors.set(b.id, msgs.join('；'));
  }
  state.invalidBoxIds = new Set(errors.keys());
  return errors;
}

/* ============================================================
 * 6. 画面渲染（Canvas 叠框）
 * ============================================================ */
function roundRectPath(c, x, y, w, h, r) {
  r = Math.min(r, w / 2, h / 2);
  c.beginPath();
  c.moveTo(x + r, y);
  c.arcTo(x + w, y, x + w, y + h, r);
  c.arcTo(x + w, y + h, x, y + h, r);
  c.arcTo(x, y + h, x, y, r);
  c.arcTo(x, y, x + w, y, r);
  c.closePath();
}

function drawBox(c, b, W, H, t) {
  const x = b.x * W, y = b.y * H, w = b.w * W, h = b.h * H;
  const active = t >= b.start_ms && t < b.end_ms;
  const selected = b.id === state.selectedBoxId;
  const focus = state.focusConflictId && state.panelConflicts.find((cf) => cf.id === state.focusConflictId)?.box?.id === b.id;

  c.save();
  roundRectPath(c, x, y, w, h, 10);
  c.fillStyle = hexA(b.color, active ? 0.15 : 0.05);
  c.fill();
  c.setLineDash(active ? [] : [7, 5]);
  c.lineWidth = selected || focus ? 3.5 : 2;
  c.strokeStyle = focus ? '#dc2626' : active ? b.color : 'rgba(148,163,184,.8)';
  c.stroke();
  c.setLineDash([]);

  if (selected && state.tool === 'select') {
    const gx = x + w, gy = y + h;
    c.beginPath(); c.arc(gx, gy, 7, 0, Math.PI * 2);
    c.fillStyle = '#ffffff'; c.fill();
    c.lineWidth = 2.5; c.strokeStyle = '#4f46e5'; c.stroke();
  }

  // 标签
  const label = b.label || '禁挡区';
  c.font = '700 12.5px "PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif';
  const tw = c.measureText(label).width;
  const tagW = tw + 18, tagH = 22;
  let tx = clamp(x, 0, W - tagW);
  let ty = y - tagH - 5;
  if (ty < 2) ty = y + 6;
  roundRectPath(c, tx, ty, tagW, tagH, 7);
  c.fillStyle = active ? b.color : '#64748b';
  c.fill();
  c.fillStyle = '#fff';
  c.textBaseline = 'middle';
  c.fillText(label, tx + 9, ty + tagH / 2 + 0.5);
  c.restore();
}

function drawWindow(c, seg, W, H) {
  const rect = seg.rect || windowRect(seg.corner, seg.ratio);
  const x = rect.x * W, y = rect.y * H, w = rect.w * W, h = rect.h * H;
  c.save();
  roundRectPath(c, x, y, w, h, 8);
  c.fillStyle = 'rgba(34,211,238,.16)';
  c.fill();
  c.lineWidth = 3;
  c.strokeStyle = '#22d3ee';
  c.setLineDash([10, 6]);
  c.stroke();
  c.setLineDash([]);

  // 四角锚点强调
  c.fillStyle = '#22d3ee';
  const anchors = { TL: [x, y], TR: [x + w, y], BL: [x, y + h], BR: [x + w, y + h] };
  const [ax, ay] = anchors[seg.corner] || [x, y];
  c.beginPath(); c.arc(ax, ay, 4, 0, Math.PI * 2); c.fill();

  const sizeText = seg.ratio_key === 'L' || Math.abs(Number(seg.ratio) - RATIO_LARGE) < 1e-9 ? '1/3 大窗' : '1/4 小窗';
  const label = `手语窗·${CORNER_NAMES[seg.corner] || seg.corner}·${sizeText}`;
  c.font = '800 12.5px "PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif';
  const tw = c.measureText(label).width;
  const tagW = tw + 18, tagH = 22;
  let tx = clamp(x, 0, W - tagW);
  let ty = y - tagH - 5;
  if (ty < 2) ty = y + 6;
  roundRectPath(c, tx, ty, tagW, tagH, 7);
  c.fillStyle = 'rgba(8,47,73,.92)';
  c.fill();
  c.lineWidth = 1.5; c.strokeStyle = '#22d3ee'; c.stroke();
  c.fillStyle = '#a5f3fc';
  c.textBaseline = 'middle';
  c.fillText(label, tx + 9, ty + tagH / 2 + 0.5);
  c.restore();
}

function drawOverlay() {
  const rect = canvas.getBoundingClientRect();
  const W = rect.width, H = rect.height;
  if (W < 10 || H < 10) return;
  const dpr = window.devicePixelRatio || 1;
  const bw = Math.round(W * dpr), bh = Math.round(H * dpr);
  if (canvas.width !== bw || canvas.height !== bh) { canvas.width = bw; canvas.height = bh; }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);

  const t = state.currentMs;
  for (const b of state.boxes) drawBox(ctx, b, W, H, t);

  const segs = currentReviewSegments();
  const seg = segmentAt(segs, t);
  if (seg) drawWindow(ctx, seg, W, H);

  // 实时遮挡：当前时刻生效且与窗口相交的框
  if (seg) {
    const wr = seg.rect || windowRect(seg.corner, seg.ratio);
    for (const b of state.boxes) {
      const active = t >= b.start_ms && t < b.end_ms;
      if (!active) continue;
      const ov = intersectionRect(wr, b);
      if (!ov) continue;
      const ox = ov.x * W, oy = ov.y * H, ow = ov.w * W, oh = ov.h * H;
      ctx.save();
      roundRectPath(ctx, ox, oy, ow, oh, 4);
      ctx.fillStyle = 'rgba(220,38,38,.32)';
      ctx.fill();
      ctx.lineWidth = 2; ctx.strokeStyle = '#dc2626';
      ctx.stroke();
      ctx.restore();
    }
  }

  // 指定冲突的交集高亮（跳转后保持）
  const focus = state.panelConflicts.find((cf) => cf.id === state.focusConflictId);
  if (focus && focus.overlap_rect) {
    const o = focus.overlap_rect;
    ctx.save();
    roundRectPath(ctx, o.x * W, o.y * H, o.w * W, o.h * H, 4);
    ctx.fillStyle = 'rgba(220,38,38,.45)';
    ctx.fill();
    ctx.lineWidth = 3; ctx.strokeStyle = '#b91c1c'; ctx.stroke();
    ctx.restore();
  }
  // 跳转定位后，在被挡框上方补一个最上层的红色「被挡：名称」标签
  if (focus && focus.box) {
    const b = focus.box;
    const text = `⚠ 被挡：${b.label}`;
    ctx.save();
    ctx.font = '800 13px "PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif';
    const tagW = ctx.measureText(text).width + 18;
    const tagH = 24;
    let tx = clamp(b.x * W, 0, W - tagW);
    let ty = b.y * H - tagH - 6;
    if (ty < 2) ty = b.y * H + 6;
    roundRectPath(ctx, tx, ty, tagW, tagH, 7);
    ctx.fillStyle = '#dc2626';
    ctx.fill();
    ctx.lineWidth = 1.5; ctx.strokeStyle = '#fecaca'; ctx.stroke();
    ctx.fillStyle = '#ffffff';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, tx + 9, ty + tagH / 2 + 0.5);
    ctx.restore();
  }

  // 正在拖出新框的橡皮筋
  const d = state.drag;
  if (d && d.type === 'draw') {
    const x = Math.min(d.x0, d.x1) * W, y = Math.min(d.y0, d.y1) * H;
    const w = Math.abs(d.x1 - d.x0) * W, h = Math.abs(d.y1 - d.y0) * H;
    ctx.save();
    roundRectPath(ctx, x, y, w, h, 8);
    ctx.fillStyle = 'rgba(79,70,229,.14)';
    ctx.fill();
    ctx.setLineDash([8, 5]);
    ctx.lineWidth = 2.5; ctx.strokeStyle = '#4f46e5';
    ctx.stroke();
    ctx.restore();
  }
}

/* ============================================================
 * 7. Canvas 指针交互（拖框 / 移动 / 缩放）
 * ============================================================ */
function normPoint(e) {
  const r = canvas.getBoundingClientRect();
  return {
    x: clamp((e.clientX - r.left) / r.width, 0, 1),
    y: clamp((e.clientY - r.top) / r.height, 0, 1),
    px: e.clientX - r.left, py: e.clientY - r.top,
    cw: r.width, ch: r.height,
  };
}

canvas.addEventListener('pointerdown', (e) => {
  if (!state.pid || !state.durationMs) return;
  canvas.setPointerCapture(e.pointerId);
  const p = normPoint(e);

  if (state.tool === 'draw') {
    state.drag = { type: 'draw', x0: p.x, y0: p.y, x1: p.x, y1: p.y };
    return;
  }

  // 选择工具：先看选中框的 SE 缩放手柄
  const sel = state.boxes.find((b) => b.id === state.selectedBoxId);
  if (sel) {
    const gx = (sel.x + sel.w) * p.cw, gy = (sel.y + sel.h) * p.ch;
    if (Math.hypot(p.px - gx, p.py - gy) < 16) {
      state.drag = { type: 'resize', id: sel.id };
      return;
    }
  }
  // 自顶向下命中
  for (let i = state.boxes.length - 1; i >= 0; i--) {
    const b = state.boxes[i];
    if (p.x >= b.x - 0.004 && p.x <= b.x + b.w + 0.004 && p.y >= b.y - 0.004 && p.y <= b.y + b.h + 0.004) {
      state.selectedBoxId = b.id;
      renderBoxList();
      state.drag = { type: 'move', id: b.id, offX: p.x - b.x, offY: p.y - b.y, moved: false };
      return;
    }
  }
  state.selectedBoxId = null;
  renderBoxList();
});

canvas.addEventListener('pointermove', (e) => {
  const d = state.drag;
  if (!d) return;
  const p = normPoint(e);
  if (d.type === 'draw') { d.x1 = p.x; d.y1 = p.y; return; }
  const b = state.boxes.find((x) => x.id === d.id);
  if (!b) return;
  d.moved = true;
  if (d.type === 'move') {
    b.x = round6(clamp(p.x - d.offX, 0, 1 - b.w));
    b.y = round6(clamp(p.y - d.offY, 0, 1 - b.h));
  } else if (d.type === 'resize') {
    b.w = round6(clamp(p.x - b.x, 0.02, 1 - b.x));
    b.h = round6(clamp(p.y - b.y, 0.02, 1 - b.y));
  }
});

canvas.addEventListener('pointerup', (e) => {
  const d = state.drag;
  state.drag = null;
  if (!d) return;
  if (d.type === 'draw') {
    const x = Math.min(d.x0, d.x1), y = Math.min(d.y0, d.y1);
    const w = Math.abs(d.x1 - d.x0), h = Math.abs(d.y1 - d.y0);
    if (w > 0.012 && h > 0.012) {
      const color = PALETTE[state.boxes.length % PALETTE.length];
      const b = {
        id: randId('b'), label: `禁挡区 ${state.boxes.length + 1}`, color,
        x: round6(x), y: round6(y), w: round6(w), h: round6(h),
        start_ms: 0, end_ms: state.durationMs,
      };
      state.boxes.push(b);
      state.selectedBoxId = b.id;
      validateBoxes();
      renderAll();
      markDirty();
      toast(`已创建「${b.label}」，请在右侧填写生效 / 解除毫秒时刻`, 'ok');
      const item = document.querySelector(`.box-item[data-id="${b.id}"] .box-label-input`);
      item?.focus(); item?.select();
    } else {
      toast('拖框范围太小，请重新拖出更大的区域', 'warn');
    }
  } else if (d.type === 'move' || d.type === 'resize') {
    validateBoxes();
    renderBoxList();
    renderTimelineTracks();
    markDirty();
  }
});
canvas.addEventListener('pointercancel', () => { state.drag = null; });

/* 双击画面切换播放 */
$('stageWrap').addEventListener('dblclick', (e) => {
  if (e.target === canvas || e.target === video) togglePlay();
});

/* 拖放视频文件到画面 */
const stageWrap = $('stageWrap');
['dragenter', 'dragover'].forEach((ev) => stageWrap.addEventListener(ev, (e) => {
  e.preventDefault(); stageWrap.classList.add('drag-over');
}));
['dragleave', 'drop'].forEach((ev) => stageWrap.addEventListener(ev, (e) => {
  e.preventDefault(); stageWrap.classList.remove('drag-over');
}));
stageWrap.addEventListener('drop', (e) => {
  const f = e.dataTransfer?.files?.[0];
  if (f) openLocalFile(f);
});

/* ============================================================
 * 8. 播放 / 进度
 * ============================================================ */
function seek(ms) {
  if (!state.durationMs) return;
  const t = clamp(Number(ms) || 0, 0, state.durationMs);
  state.currentMs = t;
  if (Number.isFinite(video.duration) && video.src) video.currentTime = t / 1000;
  updatePlayhead();
  $('timeCur').textContent = fmtClock(t);
}
function togglePlay() {
  if (!state.pid || !video.src) { toast('请先打开或载入视频', 'warn'); return; }
  if (video.paused) video.play().catch((err) => toast(`播放失败：${err.message}`, 'error'));
  else video.pause();
}
video.addEventListener('loadedmetadata', () => {
  // 换片瞬间旧源可能迟到触发本事件：只接受当前工程登记的视频源
  if (state.activeVideoSrc && video.src !== state.activeVideoSrc) return;
  if (Number.isFinite(video.duration) && video.duration > 0) state.durationMs = Math.round(video.duration * 1000);
  if (video.videoWidth) { state.width = video.videoWidth; state.height = video.videoHeight; }
  updateVideoMeta();
  renderRuler();
  $('stageEmpty').hidden = true;
});
video.addEventListener('play', () => { $('btnPlay').textContent = '⏸'; });
video.addEventListener('pause', () => { $('btnPlay').textContent = '▶'; });
video.addEventListener('ended', () => { $('btnPlay').textContent = '▶'; });

$('btnPlay').addEventListener('click', togglePlay);
$('btnStepBack').addEventListener('click', () => seek(state.currentMs - 100));
$('btnStepFwd').addEventListener('click', () => seek(state.currentMs + 100));
$('rateSelect').addEventListener('change', (e) => { video.playbackRate = Number(e.target.value); });
window.addEventListener('keydown', (e) => {
  const tag = (e.target.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'select' || tag === 'textarea' || e.target.isContentEditable) return;
  if (e.code === 'Space') { e.preventDefault(); togglePlay(); }
  else if (e.code === 'ArrowLeft') { e.preventDefault(); seek(state.currentMs - 500); }
  else if (e.code === 'ArrowRight') { e.preventDefault(); seek(state.currentMs + 500); }
});

function updatePlayhead() {
  const p = state.durationMs ? clamp(state.currentMs / state.durationMs, 0, 1) : 0;
  $('tlPlayheadLine').style.left = `${p * 100}%`;
}
function startLoop() {
  function frame() {
    if (video.currentTime && Number.isFinite(video.currentTime)) state.currentMs = video.currentTime * 1000;
    $('timeCur').textContent = fmtClock(state.currentMs);
    updatePlayhead();
    drawOverlay();
    // 时间轴分段高亮
    const segs = currentReviewSegments();
    const seg = segmentAt(segs, state.currentMs);
    const idx = seg ? segs.indexOf(seg) : -1;
    document.querySelectorAll('#tlSegLane .tl-seg-bar').forEach((el, i) => el.classList.toggle('is-active', i === idx));
    document.querySelectorAll('#tlBoxRows .tl-box-bar').forEach((el) => el.classList.toggle('is-selected', el.dataset.boxId === state.selectedBoxId));
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}

/* ============================================================
 * 9. 时间轴
 * ============================================================ */
function niceStep(D) {
  const raw = D / 12;
  const pow = Math.pow(10, Math.floor(Math.log10(raw)));
  const n = raw / pow;
  const step = n < 1.5 ? 1 : n < 3 ? 2 : n < 7 ? 5 : 10;
  return step * pow;
}
function renderRuler() {
  const lane = $('tlRuler');
  const D = state.durationMs || 1;
  lane.innerHTML = '';
  const step = niceStep(D);
  for (let t = 0; t <= D + 1; t += step) {
    if (t > D) break;
    const tick = document.createElement('div');
    tick.className = 'tick' + (t % (step * 2) === 0 ? ' major' : '');
    tick.style.left = `${(t / D) * 100}%`;
    const span = document.createElement('span');
    span.textContent = fmtTick(t);
    tick.appendChild(span);
    lane.appendChild(tick);
  }
}

function renderTimelineTracks() {
  const D = state.durationMs || 1;
  // 禁挡区行
  const rows = $('tlBoxRows');
  rows.innerHTML = '';
  for (const b of state.boxes) {
    const row = document.createElement('div');
    row.className = 'tl-grid-row tl-box-row';
    const p0 = clamp(b.start_ms / D, 0, 1) * 100;
    const pw = Math.max(clamp((b.end_ms - b.start_ms) / D, 0, 1) * 100, 0.5);
    row.innerHTML = `
      <span class="tl-row-label" title="${esc(b.label)}（${fmtClock(b.start_ms)}–${fmtClock(b.end_ms)}）">
        <i class="color-dot" style="background:${esc(b.color)}"></i>${esc(b.label)}
      </span>
      <div class="tl-lane">
        <div class="tl-box-bar ${b.id === state.selectedBoxId ? 'is-selected' : ''}"
             data-box-id="${esc(b.id)}"
             style="left:${p0}%;width:${pw}%;background:${hexA(b.color, .2)};border-color:${esc(b.color)};color:${esc(b.color)}"
             title="${esc(b.label)}｜生效 ${b.start_ms}ms 解除 ${b.end_ms}ms｜点击跳到生效时刻">
          ${pw > 9 ? esc(b.label) : ''}
        </div>
      </div>`;
    rows.appendChild(row);
  }
  // 剪口
  const cutLane = $('tlCutLane');
  cutLane.innerHTML = '';
  for (const c of state.cuts) {
    const m = document.createElement('div');
    m.className = 'tl-cut-marker';
    m.dataset.cutId = c.id;
    m.dataset.t = c.t_ms;
    m.style.left = `${(c.t_ms / D) * 100}%`;
    m.title = `剪口 ${c.t_ms}ms（${fmtClock(c.t_ms)}）${c.note ? '｜' + c.note : ''}｜点击跳转`;
    cutLane.appendChild(m);
  }
  // 配位分段（当前核看来源）
  const segLane = $('tlSegLane');
  segLane.innerHTML = '';
  const segs = currentReviewSegments();
  segs.forEach((s, i) => {
    const bar = document.createElement('div');
    const big = s.ratio_key === 'L' || Math.abs(Number(s.ratio) - RATIO_LARGE) < 1e-9;
    bar.className = `tl-seg-bar ${big ? 'big' : 'small'}`;
    bar.dataset.segIdx = i;
    bar.style.left = `${(s.start_ms / D) * 100}%`;
    bar.style.width = `${Math.max(((s.end_ms - s.start_ms) / D) * 100, 0.6)}%`;
    bar.title = `段${i + 1} ${fmtSec(s.start_ms)}–${fmtSec(s.end_ms)}｜${CORNER_NAMES[s.corner]}｜${big ? '1/3 大窗' : '1/4 小窗'}`;
    bar.textContent = `${CORNER_NAMES[s.corner]}·${big ? '1/3' : '1/4'}`;
    segLane.appendChild(bar);
  });
}

function renderTimeline() { renderRuler(); renderTimelineTracks(); updatePlayhead(); }

/* scrub */
const timelineEl = $('timeline');
function rulerLaneRect() { return document.querySelector('.tl-ruler-row .tl-lane').getBoundingClientRect(); }
function ratioFromClientX(clientX) {
  const r = rulerLaneRect();
  return clamp((clientX - r.left) / r.width, 0, 1);
}
timelineEl.addEventListener('pointerdown', (e) => {
  if (!state.durationMs) return;
  state.scrubbing = true;
  timelineEl.classList.add('scrubbing');
  seek(ratioFromClientX(e.clientX) * state.durationMs);
});
window.addEventListener('pointermove', (e) => {
  if (state.scrubbing) seek(ratioFromClientX(e.clientX) * state.durationMs);
});
window.addEventListener('pointerup', () => { state.scrubbing = false; timelineEl.classList.remove('scrubbing'); });

timelineEl.addEventListener('click', (e) => {
  const boxBar = e.target.closest('[data-box-id]');
  if (boxBar) { selectBox(boxBar.dataset.boxId, true); return; }
  const marker = e.target.closest('[data-cut-id]');
  if (marker) { seek(Number(marker.dataset.t)); highlightCut(marker.dataset.cutId); return; }
  const segBar = e.target.closest('[data-seg-idx]');
  if (segBar) {
    const segs = currentReviewSegments();
    const s = segs[Number(segBar.dataset.segIdx)];
    if (s) seek(s.start_ms);
  }
});

/* ============================================================
 * 10. 右侧：禁挡区列表
 * ============================================================ */
function renderBoxList() {
  $('boxCount').textContent = state.boxes.length;
  const list = $('boxList');
  const errors = validateBoxes();
  if (!state.boxes.length) {
    list.innerHTML = '<div class="list-empty">还没有禁挡区。<br>在左侧画面上拖框，或点「＋ 新建框」。</div>';
    return;
  }
  const D = state.durationMs || 0;
  list.innerHTML = state.boxes.map((b, i) => {
    const err = errors.get(b.id);
    return `
    <div class="box-item ${b.id === state.selectedBoxId ? 'is-selected' : ''} ${err ? 'is-invalid' : ''}" data-id="${esc(b.id)}">
      <div class="box-item-head">
        <span class="color-dot" style="background:${esc(b.color)}"></span>
        <input class="box-label-input" data-field="label" value="${esc(b.label)}" maxlength="40" aria-label="禁挡区名称">
        <button class="mini-btn" data-act="locate" type="button">定位</button>
        <button class="mini-btn danger" data-act="delete" type="button">删除</button>
      </div>
      <div class="box-coords">归一化 x ${b.x.toFixed(3)} y ${b.y.toFixed(3)} w ${b.w.toFixed(3)} h ${b.h.toFixed(3)}
        ｜约 ${Math.round(b.w * state.width)}×${Math.round(b.h * state.height)} px${state.width ? '' : '（加载视频后显示像素）'}</div>
      <div class="ms-row">
        <label class="ms-field">生效
          <input type="number" data-field="start_ms" min="0" max="${D}" step="100" value="${b.start_ms}" aria-label="生效时刻毫秒">
          ms
        </label>
        <label class="ms-field">解除
          <input type="number" data-field="end_ms" min="0" max="${D}" step="100" value="${b.end_ms}" aria-label="解除时刻毫秒">
          ms
        </label>
      </div>
      ${err ? `<div class="field-error">${esc(err)}</div>` : ''}
    </div>`;
  }).join('');
}

$('boxList').addEventListener('input', (e) => {
  const item = e.target.closest('.box-item');
  if (!item) return;
  const b = state.boxes.find((x) => x.id === item.dataset.id);
  if (!b) return;
  const field = e.target.dataset.field;
  if (field === 'label') b.label = e.target.value;
});
$('boxList').addEventListener('change', (e) => {
  const item = e.target.closest('.box-item');
  if (!item) return;
  const b = state.boxes.find((x) => x.id === item.dataset.id);
  if (!b) return;
  const field = e.target.dataset.field;
  if (field === 'start_ms' || field === 'end_ms') {
    const v = Number(e.target.value);
    if (Number.isFinite(v)) b[field] = Math.max(0, Math.round(v));
  }
  validateBoxes();
  renderBoxList();
  renderTimelineTracks();
  markDirty();
});
$('boxList').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-act]');
  const item = e.target.closest('.box-item');
  if (!btn || !item) return;
  const id = item.dataset.id;
  if (btn.dataset.act === 'delete') {
    state.boxes = state.boxes.filter((b) => b.id !== id);
    if (state.selectedBoxId === id) state.selectedBoxId = null;
    renderAll(); markDirty();
    toast('已删除禁挡区', 'info');
  } else if (btn.dataset.act === 'locate') {
    selectBox(id, true);
  }
});
$('btnAddBox').addEventListener('click', () => {
  if (!state.pid) { toast('请先打开视频', 'warn'); return; }
  const b = {
    id: randId('b'), label: `禁挡区 ${state.boxes.length + 1}`,
    color: PALETTE[state.boxes.length % PALETTE.length],
    x: 0.32, y: 0.30, w: 0.26, h: 0.24,
    start_ms: 0, end_ms: state.durationMs,
  };
  state.boxes.push(b);
  state.selectedBoxId = b.id;
  state.tool = 'select'; syncToolButtons();
  renderAll(); markDirty();
  document.querySelector(`.box-item[data-id="${b.id}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  toast('已在画面中央新建框，可在「选择 / 移动」工具下拖动调整', 'info');
});
function selectBox(id, seekStart) {
  state.selectedBoxId = id;
  renderBoxList();
  renderTimelineTracks();
  const b = state.boxes.find((x) => x.id === id);
  if (seekStart && b) seek(b.start_ms);
  document.querySelector(`.box-item[data-id="${id}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

/* ============================================================
 * 11. 右侧：剪口列表
 * ============================================================ */
function renderCutList() {
  $('cutCount').textContent = state.cuts.length;
  const list = $('cutList');
  if (!state.cuts.length) {
    list.innerHTML = '<div class="list-empty">还没有剪口。<br>把进度拖到目标时刻，点「＋ 在播放位置加剪口」。</div>';
    return;
  }
  const sorted = [...state.cuts].sort((a, b) => a.t_ms - b.t_ms);
  list.innerHTML = sorted.map((c, i) => {
    const prev = sorted[i - 1];
    const gapWarn = prev && c.t_ms - prev.t_ms < 2000
      ? `<span class="cut-gap-warn">与上一剪口仅 ${c.t_ms - prev.t_ms}ms：两处不能都作为变动点</span>` : '';
    return `
    <div class="cut-item ${state.focusCutId === c.id ? 'is-active' : ''}" data-id="${esc(c.id)}">
      <span class="cut-index">${i + 1}</span>
      <input class="cut-ms" type="number" min="1" max="${state.durationMs - 1}" step="100" value="${c.t_ms}" data-field="t_ms" aria-label="剪口时刻毫秒">
      <span class="cut-time-label">${fmtClock(c.t_ms)}</span>
      ${gapWarn}
      <span class="spacer"></span>
      <button class="mini-btn" data-act="locate" type="button">定位</button>
      <button class="mini-btn danger" data-act="delete" type="button">删除</button>
    </div>`;
  }).join('');
}
let focusCutId = null;
function highlightCut(id) { focusCutId = id; renderCutList(); }

$('cutList').addEventListener('change', (e) => {
  const item = e.target.closest('.cut-item');
  if (!item || e.target.dataset.field !== 't_ms') return;
  const c = state.cuts.find((x) => x.id === item.dataset.id);
  if (!c) return;
  const t = Math.round(Number(e.target.value));
  if (!Number.isFinite(t) || t <= 0 || t >= state.durationMs) { toast(`剪口必须在 0–${state.durationMs}ms 之间`, 'error'); renderCutList(); return; }
  if (state.cuts.some((x) => x.id !== c.id && x.t_ms === t)) { toast('该时刻已有剪口', 'warn'); renderCutList(); return; }
  c.t_ms = t;
  renderAll(); markDirty();
});
$('cutList').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-act]');
  const item = e.target.closest('.cut-item');
  if (!btn || !item) return;
  const id = item.dataset.id;
  const c = state.cuts.find((x) => x.id === id);
  if (btn.dataset.act === 'delete') {
    state.cuts = state.cuts.filter((x) => x.id !== id);
    renderAll(); markDirty();
  } else if (btn.dataset.act === 'locate' && c) {
    seek(c.t_ms); highlightCut(id);
  }
});
$('btnAddCutAtPlay').addEventListener('click', () => {
  if (!state.pid || !state.durationMs) { toast('请先打开视频', 'warn'); return; }
  const t = Math.round(state.currentMs);
  if (t <= 0 || t >= state.durationMs) { toast('剪口不能设在片头 0ms 或片尾', 'warn'); return; }
  if (state.cuts.some((c) => c.t_ms === t)) { toast(`当前位置 ${t}ms 已有剪口`, 'warn'); return; }
  state.cuts.push({ id: randId('c'), t_ms: t, note: '' });
  state.cuts.sort((a, b) => a.t_ms - b.t_ms);
  renderAll(); markDirty();
  toast(`已在 ${t}ms（${fmtClock(t)}）添加剪口`, 'ok');
});

/* 工具切换 */
function syncToolButtons() {
  document.querySelectorAll('.tool-btn').forEach((b) => b.classList.toggle('is-active', b.dataset.tool === state.tool));
  canvas.className = state.tool === 'draw' ? 'tool-draw' : 'tool-select';
  $('stageHint').textContent = state.tool === 'draw'
    ? '在画面上按住左键拖出禁挡框；框坐标按原片归一化记录。'
    : '拖动框体可移动位置，拖右下角圆点可缩放；点击框选中后可在右侧改时刻。';
}
document.querySelectorAll('.tool-btn').forEach((b) => b.addEventListener('click', () => {
  state.tool = b.dataset.tool; syncToolButtons();
}));
syncToolButtons();

/* 工程名自动保存 */
$('projectName').addEventListener('change', markDirty);

/* ============================================================
 * 12. 求解 / 方案展示
 * ============================================================ */
function currentReviewSegments() {
  if (state.review.kind === 'table') {
    const t = state.tables.find((x) => x.id === state.review.tableId);
    if (t) return t.segments || [];
  }
  return state.plan?.segments || [];
}

function renderSolveResult(r) {
  const summary = $('solveSummary');
  const errBox = $('solveError');
  const wrap = $('segTableWrap');
  if (!r.feasible) {
    summary.className = 'solve-summary is-empty';
    summary.textContent = '求解未得到覆盖全片的方案。';
    errBox.hidden = false;
    errBox.innerHTML = `❌ ${esc(r.reason || '无法排满全片')}<br>
      <span style="font-weight:600">可能原因：某个时刻所有四角 × 1/3、1/4 窗位都被生效禁挡区覆盖；或剪口间距无法满足 2 秒变动间隔。请补剪口、缩小/调整禁挡区或调整生效时段后重试。</span>`;
    wrap.hidden = true;
    $('segTbody').innerHTML = '';
    return;
  }
  errBox.hidden = true;
  const st = r.stats;
  summary.className = 'solve-summary is-ok';
  summary.innerHTML = `
    <div style="font-weight:800;color:#065f46">✓ 已排满全片 ${fmtSec(st.total_ms)}，大窗时长最大化</div>
    <div class="solve-stats">
      <div class="stat-chip big"><div class="k">1/3 大窗累计</div><div class="v">${st.big_seconds.toFixed(2)}s</div></div>
      <div class="stat-chip small"><div class="k">1/4 小窗累计</div><div class="v">${st.small_seconds.toFixed(2)}s</div></div>
      <div class="stat-chip"><div class="k">变动次数（均≥2s）</div><div class="v">${st.change_count}</div></div>
      <div class="stat-chip"><div class="k">最短变动间隔</div><div class="v">${st.min_change_gap_ms == null ? '—' : (st.min_change_gap_ms / 1000).toFixed(1) + 's'}</div></div>
    </div>`;
  wrap.hidden = false;
  $('segTbody').innerHTML = r.segments.map((s, i) => `
    <tr data-seg-row="${i}">
      <td>${i + 1}</td>
      <td>${fmtSec(s.start_ms)}–${fmtSec(s.end_ms)}</td>
      <td><span class="tag-corner">${esc(s.corner_name || CORNER_NAMES[s.corner])}</span></td>
      <td><span class="${s.ratio_key === 'L' ? 'tag-size-big' : 'tag-size-small'}">${s.ratio_key === 'L' ? '1/3 大窗' : '1/4 小窗'}</span></td>
    </tr>`).join('');
}

$('segTbody').addEventListener('click', (e) => {
  const tr = e.target.closest('[data-seg-row]');
  if (!tr || !state.plan) return;
  const s = state.plan.segments[Number(tr.dataset.segRow)];
  if (s) seek(s.start_ms);
});

async function runSolve() {
  if (!state.pid) { toast('请先打开视频', 'warn'); return null; }
  if (state.switching) return null;
  const seq = state.switchSeq;
  const pid = state.pid;
  const errors = validateBoxes();
  if (errors.size) { toast('禁挡区时刻/坐标有误，请先修正标红项', 'error'); renderBoxList(); return null; }
  await flushSave(seq);
  if (isStaleSwitch(seq) || state.pid !== pid) return null;
  const btn = $('btnSolve');
  btn.disabled = true; btn.textContent = '求解中…';
  try {
    const r = await api(`/api/projects/${pid}/solve`, { method: 'POST' });
    if (isStaleSwitch(seq) || state.pid !== pid) return null; // 旧工程的求解结果不得渲染
    state.plan = r;
    state.planDirty = false;
    state.review = { kind: 'plan', tableId: null };
    state.panelConflicts = [];
    $('conflictCard').hidden = true;
    renderSolveResult(r);
    renderVersions();
    renderReviewBanner();
    renderTimelineTracks();
    if (r.feasible) toast(`最优方案：大窗累计 ${r.stats.big_seconds}s（全片 ${(r.stats.total_ms / 1000).toFixed(0)}s）`, 'ok', 4200);
    else toast('排不满全片，下载将被阻止', 'error', 5000);
    return r;
  } catch (e) {
    if (!isStaleSwitch(seq) && state.pid === pid) toast(`求解失败：${e.message}`, 'error');
    return null;
  } finally {
    if (!isStaleSwitch(seq) && state.pid === pid) {
      btn.disabled = false; btn.textContent = '⚙ 生成最优配位（大窗总时长最长）';
    }
  }
}
$('btnSolve').addEventListener('click', runSolve);

/* ============================================================
 * 13. 版本保存 / 核看 / 复核
 * ============================================================ */
function renderVersions() {
  const list = $('versionList');
  if (!state.tables.length) {
    list.innerHTML = '<div class="list-empty">还没有保存过配位表。<br>求解后点「保存当前方案」生成版本，补标后仍可随时核看旧窗位。</div>';
    return;
  }
  list.innerHTML = [...state.tables].reverse().map((t) => {
    const rc = state.rechecks[t.id];
    const n = rc?.conflicts?.length;
    let status;
    if (!rc) status = '<span class="version-status checking">复核中…</span>';
    else if (n > 0) status = `<span class="version-status bad">按当前标记复核：${n} 处遮挡</span>`;
    else if (rc.ok) status = '<span class="version-status ok">按当前标记复核通过 ✓</span>';
    else status = `<span class="version-status bad">结构问题 ${rc.issues?.length || 0} 项</span>`;
    const active = state.review.kind === 'table' && state.review.tableId === t.id;
    return `
    <div class="version-card ${active ? 'is-active' : ''}" data-id="${esc(t.id)}">
      <div class="version-title">${esc(t.name || '配位表')}</div>
      <div class="version-meta">${shortTime(t.created_at)} ｜ 大窗 ${(t.stats?.big_seconds ?? (t.stats?.big_ms / 1000 ?? 0)).toFixed?.(2) ?? '—'}s ｜ 变动 ${t.stats?.change_count ?? '?'} 次</div>
      ${status}
      <div class="version-actions">
        <button class="btn btn-ghost btn-small" data-act="review" type="button">${active ? '核看中…' : '核看旧窗位'}</button>
        <button class="btn btn-primary btn-small" data-act="download" type="button">下载此表</button>
      </div>
    </div>`;
  }).join('');
}

$('versionList').addEventListener('click', async (e) => {
  const btn = e.target.closest('[data-act]');
  const card = e.target.closest('.version-card');
  if (!btn || !card) return;
  const tid = card.dataset.id;
  if (btn.dataset.act === 'review') {
    const seq = state.switchSeq;
    const pid = state.pid;
    state.review = { kind: 'table', tableId: tid };
    state.focusConflictId = null;
    if (!state.rechecks[tid]) {
      try {
        const rc = await api(`/api/projects/${pid}/tables/${encodeURIComponent(tid)}/recheck`);
        if (isStaleSwitch(seq) || state.pid !== pid) return; // 旧工程的复核结果不得渲染
        state.rechecks[tid] = rc;
      } catch (err) {
        if (!isStaleSwitch(seq) && state.pid === pid) toast(`复核失败：${err.message}`, 'error');
        return;
      }
    }
    state.panelConflicts = state.rechecks[tid]?.conflicts || [];
    renderVersions();
    renderReviewBanner();
    renderTimelineTracks();
    renderConflictsPanel();
    const rc = state.rechecks[tid];
    if (rc?.conflicts?.length) {
      toast(`旧表与当前标记有 ${rc.conflicts.length} 处冲突，可点冲突跳转`, 'warn', 4200);
      $('conflictCard').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } else {
      toast('正在核看该旧表的合规窗位（叠框显示）', 'ok');
    }
  } else if (btn.dataset.act === 'download') {
    downloadTable(tid, 'csv');
  }
});

$('btnBackToPlan').addEventListener('click', () => {
  state.review = { kind: 'plan', tableId: null };
  state.focusConflictId = null;
  state.panelConflicts = [];
  renderVersions(); renderReviewBanner(); renderTimelineTracks(); renderConflictsPanel();
});

$('btnSaveTable').addEventListener('click', async () => {
  if (!state.pid) { toast('请先打开视频', 'warn'); return; }
  if (state.switching) return;
  const seq = state.switchSeq;
  const pid = state.pid;
  if (!state.plan || state.planDirty) {
    const r = await runSolve();
    if (!r || !r.feasible || isStaleSwitch(seq) || state.pid !== pid) return;
  }
  const name = $('versionName').value.trim();
  const btn = $('btnSaveTable');
  btn.disabled = true; btn.textContent = '保存中…';
  try {
    const r = await api(`/api/projects/${pid}/tables`, { method: 'POST', body: JSON.stringify({ name }) });
    if (isStaleSwitch(seq) || state.pid !== pid) return; // 旧工程的版本回执不得覆盖新画面
    applyProjectData(r.project);
    $('versionName').value = '';
    renderAll();
    await refreshAllRechecks(seq);
    if (!isStaleSwitch(seq) && state.pid === pid) toast(`已保存版本「${r.table.name}」，可在历史列表核看`, 'ok');
  } catch (e) {
    if (!isStaleSwitch(seq) && state.pid === pid) toast(`保存失败：${e.message}`, 'error');
  } finally {
    if (!isStaleSwitch(seq) && state.pid === pid) {
      btn.disabled = false; btn.textContent = '保存当前方案';
    }
  }
});

function renderReviewBanner() {
  const banner = $('reviewBanner');
  if (state.review.kind !== 'table') { banner.hidden = true; return; }
  const t = state.tables.find((x) => x.id === state.review.tableId);
  if (!t) { banner.hidden = true; return; }
  const rc = state.rechecks[t.id];
  const n = rc?.conflicts?.length || 0;
  banner.hidden = false;
  banner.classList.toggle('has-conflict', n > 0);
  $('reviewBannerText').textContent =
    `核看旧表「${t.name}」· ${shortTime(t.created_at)} 保存 · 基于 ${t.basis?.boxes?.length ?? '?'} 框 / ${t.basis?.cuts?.length ?? '?'} 剪口`
    + (rc ? (n ? ` · 当前标记复核 ${n} 处遮挡` : ' · 当前标记复核通过') : ' · 复核中…');
}

/* ============================================================
 * 14. 冲突面板 + 跳转
 * ============================================================ */
function renderConflictsPanel() {
  const card = $('conflictCard');
  const list = $('conflictList');
  const conflicts = state.panelConflicts;
  $('conflictCount').textContent = conflicts.length;
  if (!conflicts.length) { card.hidden = true; list.innerHTML = ''; return; }
  card.hidden = false;
  list.innerHTML = conflicts.map((c) => {
    const big = c.ratio_key === 'L' || Math.abs(Number(c.ratio) - RATIO_LARGE) < 1e-9;
    return `
    <div class="conflict-item ${state.focusConflictId === c.id ? 'is-focus' : ''}" data-cf="${esc(c.id)}">
      <div class="conflict-top">
        <span class="conflict-time">⏱ ${fmtClock(c.jump_ms)}</span>
        <span class="conflict-desc">第 ${c.segment_index + 1} 段 · ${c.corner_name || CORNER_NAMES[c.corner]} · ${big ? '1/3 大窗' : '1/4 小窗'}</span>
      </div>
      <div class="conflict-desc">窗口与禁挡区
        <span class="conflict-box"><i class="color-dot" style="background:${esc(c.box.color)}"></i>「${esc(c.box.label)}」</span>
        在 ${fmtSec(c.start_ms)}–${fmtSec(c.end_ms)} 发生重叠
      </div>
      <div class="conflict-actions">
        <button class="btn-jump" data-jump="${esc(c.id)}" type="button">🎯 跳转对应画面</button>
      </div>
    </div>`;
  }).join('');
}

$('conflictList').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-jump]');
  if (!btn) return;
  const c = state.panelConflicts.find((x) => x.id === btn.dataset.jump);
  if (c) jumpToConflict(c);
});
$('btnClearConflict').addEventListener('click', () => {
  state.focusConflictId = null;
  renderConflictsPanel();
});

function jumpToConflict(c) {
  if (c.table_id && state.review.tableId !== c.table_id) {
    state.review = { kind: 'table', tableId: c.table_id };
    if (!state.rechecks[c.table_id]) state.rechecks[c.table_id] = { conflicts: state.panelConflicts };
    renderVersions(); renderReviewBanner(); renderTimelineTracks();
  }
  video.pause();
  seek(c.jump_ms);
  state.focusConflictId = c.id;
  renderConflictsPanel();
  drawOverlay();
  $('stageCard').scrollIntoView({ behavior: 'smooth', block: 'center' });
  toast(`已跳到 ${fmtClock(c.jump_ms)}：手语窗被「${c.box.label}」挡住（红框为冲突区）`, 'warn', 5200);
}

/* ============================================================
 * 15. 下载闸门
 * ============================================================ */
function showDownloadGate(message, kind = 'bad') {
  const gate = $('downloadGate');
  gate.hidden = false;
  gate.className = `download-gate ${kind === 'ok' ? 'ok' : ''}`;
  gate.textContent = message;
}

async function downloadTable(ref, fmt) {
  if (!state.pid) { toast('请先打开视频并生成方案', 'warn'); return; }
  if (state.switching) return;
  const seq = state.switchSeq;
  const pid = state.pid;
  if (ref === 'current') await flushSave(seq);
  if (isStaleSwitch(seq) || state.pid !== pid) return;
  let res;
  try {
    res = await fetch(`/api/projects/${pid}/download?table=${encodeURIComponent(ref)}&format=${fmt}`);
  } catch (e) {
    if (!isStaleSwitch(seq) && state.pid === pid) toast(`下载请求失败：${e.message}`, 'error');
    return;
  }
  // 换片后晚到的下载回执（无论成功失败）都不得改动当前画面/标记/提示
  if (isStaleSwitch(seq) || state.pid !== pid) {
    if (res.ok) { try { await res.blob(); } catch { /* 消费掉即可 */ } }
    return;
  }

  if (!res.ok) {
    let data = {};
    try { data = await res.json(); } catch { /* ignore */ }
    if (res.status === 409 && data.code === 'CONFLICTS') {
      state.panelConflicts = data.conflicts || [];
      state.focusConflictId = null;
      if (data.table_id) {
        state.review = { kind: 'table', tableId: data.table_id };
        state.rechecks[data.table_id] = { conflicts: data.conflicts || [], ok: false };
      }
      renderVersions(); renderReviewBanner(); renderTimelineTracks(); renderConflictsPanel();
      $('conflictCard').classList.remove('pulse');
      void $('conflictCard').offsetWidth;
      $('conflictCard').classList.add('pulse');
      showDownloadGate(`⛔ ${data.message || '旧表挡住内容，下载已暂停'}`, 'bad');
      toast('旧表挡住当前内容，下载已暂停 — 请点冲突跳转核对', 'warn', 5200);
      $('conflictCard').scrollIntoView({ behavior: 'smooth', block: 'start' });
      refreshAllRechecks(seq);
    } else if (res.status === 409 && data.code === 'INFEASIBLE') {
      showDownloadGate(`⛔ ${data.message || '全片排不满，不能下载'}`, 'bad');
      toast('全片排不满，下载被阻止', 'error', 5000);
      $('solveError').hidden = false;
      $('solveError').innerHTML = `❌ ${esc(data.message || '当前标记下无法排满全片')}`;
      $('solveSummary').className = 'solve-summary is-empty';
      $('solveSummary').textContent = '当前标记下不存在覆盖全片的合法方案。';
    } else {
      showDownloadGate(`⛔ ${data.message || `下载失败（HTTP ${res.status}）`}`, 'bad');
      toast(data.message || '下载失败', 'error');
    }
    return;
  }

  const blob = await res.blob();
  if (isStaleSwitch(seq) || state.pid !== pid) return;
  const cd = res.headers.get('Content-Disposition') || '';
  let name = `coord-table.${fmt}`;
  const star = /filename\*=UTF-8''([^;]+)/i.exec(cd);
  if (star) name = decodeURIComponent(star[1]);
  else { const m = /filename="?([^";]+)"?/i.exec(cd); if (m) name = m[1]; }
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  showDownloadGate(`✅ 已下载 ${name}`, 'ok');
  toast(`配位表已下载：${name}`, 'ok');
}

$('btnDownloadCsv').addEventListener('click', () => {
  const ref = state.review.kind === 'table' ? state.review.tableId : 'current';
  downloadTable(ref, 'csv');
});
$('btnDownloadJson').addEventListener('click', () => {
  const ref = state.review.kind === 'table' ? state.review.tableId : 'current';
  downloadTable(ref, 'json');
});

/* ============================================================
 * 16. 演示补标 / 重置 / 顶部按钮 / 初始化
 * ============================================================ */
$('btnOpenLocal').addEventListener('click', () => $('videoFileInput').click());
$('btnEmptyOpen').addEventListener('click', () => $('videoFileInput').click());
$('videoFileInput').addEventListener('change', (e) => {
  const f = e.target.files?.[0];
  if (f) openLocalFile(f);
  e.target.value = '';
});
$('btnLoadDemo').addEventListener('click', () => loadDemo(false));
$('btnEmptyDemo').addEventListener('click', () => loadDemo(false));
$('btnResetDemo').addEventListener('click', async () => {
  if (!window.confirm('确定重置演示工程？将清除你添加的标记、补标与版本，恢复初始示例。')) return;
  await loadDemo(true);
});
$('btnSwitchRetry').addEventListener('click', retryLastSwitch);
$('btnSwitchDismiss').addEventListener('click', clearSwitchError);

$('btnDemoSupplement').addEventListener('click', async () => {
  if (!state.pid) { await loadDemo(false); return; }
  if (state.switching) return;
  const seq = state.switchSeq;
  const pid = state.pid;
  const tid = state.review.kind === 'table' ? state.review.tableId : (state.tables[0]?.id || null);
  const btn = $('btnDemoSupplement');
  btn.disabled = true; btn.textContent = '补标中…';
  try {
    const r = await api(`/api/projects/${pid}/demo-supplement`, {
      method: 'POST', body: JSON.stringify({ table_id: tid }),
    });
    if (isStaleSwitch(seq) || state.pid !== pid) return; // 旧工程的补标回执不得叠到新片
    applyProjectData(r.project);
    state.savedPids.add(pid);
    state.rechecks[r.table_id] = r.recheck;
    state.review = { kind: 'table', tableId: r.table_id };
    state.panelConflicts = r.recheck.conflicts || [];
    state.focusConflictId = null;
    renderAll();
    renderConflictsPanel();
    toast(`已补标「${r.project.boxes[r.project.boxes.length - 1].label}」：旧表发现 ${r.recheck.conflicts.length} 处冲突，下载已暂停`, 'warn', 5600);
    $('conflictCard').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (e) {
    if (!isStaleSwitch(seq) && state.pid === pid) toast(`演示补标失败：${e.message}`, 'error');
  } finally {
    if (!isStaleSwitch(seq) && state.pid === pid) {
      btn.disabled = false; btn.textContent = '🧪 演示补标（触发旧表冲突拦截）';
    }
  }
});

function renderAll() {
  renderBoxList();
  renderCutList();
  renderVersions();
  renderSolveResult(state.plan || { feasible: false });
  if (!state.plan) {
    const summary = $('solveSummary');
    summary.className = 'solve-summary is-empty';
    summary.textContent = '尚未求解。点击按钮，调度器将在所有覆盖全片的合法方案中选出 1/3 大窗显示最久的一种。';
    $('solveError').hidden = true;
    $('segTableWrap').hidden = true;
  }
  renderReviewBanner();
  renderTimeline();
  renderConflictsPanel();
}

async function init() {
  startLoop();
  try {
    const h = await fetch('/api/health');
    const data = await h.json();
    const fh = $('footerHealth');
    fh.textContent = `API 正常 · ${data.time || ''}`;
    fh.className = 'footer-health ok';
  } catch {
    $('footerHealth').textContent = 'API 不可达';
    $('footerHealth').className = 'footer-health bad';
  }
  // 首次打开：若已有演示工程则自动载入，否则停在空状态引导
  const bootSeq = state.switchSeq;
  try {
    const list = await api('/api/projects');
    if (isStaleSwitch(bootSeq)) return; // 启动期间用户已手动选片，自动载入让位
    const demo = (list.projects || []).find((p) => p.id === 'demo-training') || (list.projects || [])[0];
    if (demo) await openProjectById(demo.id, bootSeq);
  } catch { /* 后端未启动时页面仍可静态展示 */ }
}

init();
