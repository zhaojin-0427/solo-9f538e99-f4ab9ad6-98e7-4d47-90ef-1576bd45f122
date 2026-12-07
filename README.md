# 手语窗配位台（Sign-Window Coordinator）

给培训片剪辑师用的 Flask 配位页：打开本地视频，在画面上拖出**禁挡区**并填写各自的
**生效 / 解除时刻（毫秒）**，标出允许挪窗的**剪口**；系统把手语小窗（贴四角、
宽高取原画面的 **1/3（大窗）或 1/4（小窗）**）排进全片，保证任何时刻都不压到
生效的禁挡区，且只在剪口换角/改尺寸、相邻两次变动至少隔 **2000ms**；
在所有能排满全片的方案中，用动态规划选出**大窗显示总时长最长**的一种。
支持拖进度叠框核看、历史旧表复核、冲突跳转、带闸门的整片配位表下载，
以及 Docker Compose 一键启动。

![旧表叠框核看](docs/screenshots/01-review-old-table-overlay.png)

![冲突面板](docs/screenshots/02-conflict-panel.png)

![点冲突跳转画面并高亮被挡框](docs/screenshots/03-jump-blocked-highlight.png)

![重新求解与下载](docs/screenshots/04-resolved-and-download.png)

---

## 1. 需求与实现对照

| 需求 | 实现 | 验证 |
| --- | --- | --- |
| Flask 配位页 | `app/`（Flask 蓝图 + 原生 JS 单页，无构建） | `GET /` 200，浏览器冒烟无 JS 异常 |
| 打开本地视频 | 顶栏/空态「打开本地视频」→ `<input type=file>` + `URL.createObjectURL`；也可拖文件到画面；可选上传到服务器 | Playwright `set_input_files` 实测打开 `sample.mp4`（1280×720/24s） |
| 画面上拖框 | Canvas 指针拖拽画框；选择工具可移动、拖右下角缩放；坐标按原片归一化存储 | 浏览器真实拖拽后禁挡区 4→5 |
| 填各禁挡区生效/解除时刻（ms） | 右侧每框两个毫秒输入（含校验、标红、坐标/像素读数），服务端 `normalize_box` 二次校验 | 自测：生效≥解除返回 400 |
| 标出允许挪窗的剪口 | 时间轴菱形标记 + 右侧剪口列表（毫秒可改/定位/删除）+「在播放位置加剪口」；相邻剪口<2s 给出提示 | 浏览器添加 7321ms 剪口成功 |
| 小窗贴四角、比例 1/3 或 1/4 | 8 种状态（4 角 × 2 比例），几何见 `solver.window_rect` | 单测覆盖四角矩形 |
| 必须避开生效的框 | 原子时间轴（剪口+框起止切分）上逐状态做正面积相交判定；半开区间 `[start,end)`，相切不算挡 | 69 个单测 + 55 项端到端自测 |
| 只在剪口换角/改尺寸 | DP 候选边界 = `[0]+剪口+[D]`，输出变动点必须落在剪口 | 自测断言所有 change 时间∈剪口 |
| 相邻两次变动 ≥2 秒 | DP 以「上一次实际变动边界」为状态，违例转移剪枝；结果再经 `validate_table` 自检 | 随机对拍 60 例 + 间隔违例单测 |
| 排满全片且大窗总时长最长 | 分层 DP，目标字典序 `(大窗毫秒, -变动次数)`，带父指针回溯；与暴力枚举 60 组随机小例结果一致 | `tests/test_solver.py::test_dp_matches_brute_force` |
| 拖进度看叠在原片上的占位框 | 自定义时间轴 scrub + `requestAnimationFrame` 渲染 Canvas：禁挡区（生效实线/未生效虚线）、手语窗、实时遮挡红交集、橡皮筋、选中手柄 | 浏览器拖到 10s/12s 断言 |
| 下载整片配位表 | `GET /api/projects/<pid>/download?table=current\|&lt;tid&gt;&format=csv\|json`；CSV 带 BOM、中文表头、逐段坐标；JSON 含标记快照 | 浏览器真实下载并校验内容 |
| 补标后仍能核看合规的旧窗位 | 每次「保存当前方案」生成版本，内含当时 boxes/cuts 快照与分段；版本列表可「核看旧窗位」，叠框按旧表渲染并显示复核横幅 | 自测保留 v1 并可读取；浏览器核看 v1 |
| 旧表挡住内容→暂停下载，点冲突跳画面看哪个框被挡 | 下载旧表时按**当前标记**复核，有冲突返回 409 `CONFLICTS` + 明细（`jump_ms`、被挡框、窗口/交集矩形）；前端渲染冲突列表，点击暂停并 seek 到冲突中点，Canvas 红交集 + 粗红框 + 「⚠ 被挡：名称」标签 | 自测 409/字段齐全；浏览器点击跳转后 t≈1.25s、焦点高亮 |
| 排不满全片不能下载 | 求解 `feasible=false`；`table=current` 下载返回 409 `INFEASIBLE`；不可行也不能保存版本 | 全屏框工程实测 |
| Docker Compose 启动并演示 | `Dockerfile`（python:3.12-slim + waitress）、`docker-compose.yml`（端口 8000、命名卷、健康检查、`SEED_DEMO=1` 自动播种） | Compose YAML 校验通过；同一入口本机实跑验证（见第 6 节环境说明） |

---

## 2. 快速开始（Docker Compose，推荐）

```bash
# 在项目根目录（本目录）
docker compose up --build
# 首次构建约 1–3 分钟（安装 Flask/Pillow/imageio-ffmpeg/waitress）
# 启动后浏览器打开：
open http://localhost:8000        # Linux: xdg-open http://localhost:8000
```

- 容器启动时会自动创建内置演示工程 `demo-training`：24s、1280×720 的
  示例培训片（`assets/sample.mp4`，由 `scripts/make_sample_video.py` 生成，
  画面含演示动作/柱状图/字幕/时间码）、4 个禁挡区、6 个剪口，以及一张
  补标前完全合规的「旧配位表 v1」。页面首次打开会自动载入它。
- 数据保存在命名卷 `sign-window-coord-data`（容器内 `/app/data`）。
- 健康检查：`curl http://localhost:8000/api/health`。
- 停止：`docker compose down`；连数据一起清空：`docker compose down -v`。
- 端口被占用时改 `docker-compose.yml` 的 `8000:8000` 左侧宿主端口即可。

### 不走 Docker 的本地运行

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python run.py            # 默认 0.0.0.0:8000，可用 PORT / HOST / DATA_DIR / SERVER 调整
# 或用 Flask 调试服务器：SERVER=flask python run.py
```

重新生成示例片（可选；仓库已附带生成好的 `assets/sample.mp4`）：

```bash
python scripts/make_sample_video.py --out assets/sample.mp4
```

> 说明：页面上的中文由**浏览器所在机器**的字体渲染；Docker 镜像不需要
> 安装中文字体即可提供服务。示例片内的中文烧录字体仅在重新生成视频时
> 使用（脚本会依次尝试文泉驿/Noto CJK，找不到则回退默认字体）。

---

## 3. 推荐演示脚本（补标闭环）

1. 打开 `http://localhost:8000`，自动进入「培训片示例 · 手语窗配位演示」。
2. 在右侧「历史配位表」点 v1 的 **核看旧窗位**：横幅显示基于 4 框/6 剪口、
   当前标记复核通过；拖动时间轴或按播放，可看到旧表三段窗位：
   `0–2.5s 左下 1/3 大窗 → 2.5–18s 右上 1/4 小窗 → 18–24s 左上 1/3 大窗`
   （大窗累计 8.5s，两次变动相隔 15.5s）。
3. **手动标记**（可跳过，用第 4 步一键补标）：选「✛ 拖框画禁挡区」在画面
   拖框 → 右侧填生效/解除毫秒；在时间轴拖到目标时刻点「＋ 在播放位置加剪口」。
4. 点右侧「🧪 演示补标（触发旧表冲突拦截）」：系统会针对 v1 首段窗位追加
   一个同矩形的禁挡区「补标·新增禁挡区」，冲突面板出现 1 条冲突。
5. 点冲突项的 **🎯 跳转对应画面**：视频暂停并跳到 `00:01.250`，画面左下
   出现红色交集/粗框与「⚠ 被挡：补标·新增禁挡区」标签。
6. 此时在「最优配位方案」面板点 **下载整片配位表 (CSV)**（当前核看的是旧表）：
   下载被暂停，出现红色闸门提示；也可在版本卡片上点「下载此表」复现 409。
7. 点 **⚙ 生成最优配位**：调度器按含补标的新标记重排，得到
   `右下 1/3 → 右上 1/4 → 左上 1/3`（首段改到原本空闲的右下角）；
   点「保存当前方案」生成 v2，再下载 CSV/JSON 即成功。
8. **排不满闸门**：新建工程（打开任意视频），画一个覆盖全画面、全程生效的框，
   求解会报无解；此时下载当前表返回 `409 INFEASIBLE`，无法下载。

打开自己的培训片：点「📂 打开本地视频」选择文件（或把视频拖到画面），
视频只在浏览器本地以 ObjectURL 播放，配位数据通过 API 存到服务器
`data/projects/<id>/project.json`；示例/上传视频则由 Flask 提供带
Range 支持的 `/api/projects/<id>/video`（拖动进度依赖 206）。

---

## 4. 调度算法概要（`app/solver.py`）

- 坐标全部归一化到画面宽/高；窗口矩形在归一化空间为 `r×r`
  （像素中即 `r·W × r·H`，保持原片宽高比）。角位锚点：
  TL `(0,0)`、TR `(1-r,0)`、BL `(0,1-r)`、BR `(1-r,1-r)`。
- 把 `{0, D} ∪ 剪口 ∪ 所有禁挡区起止` 排成事件轴；每个原子区间内生效框集合
  恒定，先算出 8 种窗位在每个原子区间是否安全；再聚合到每个剪口区间。
- 动态规划：边界 `B=[0]+剪口+[D]`，区间数 `K`；状态
  `dp[k][(窗位 si, 最近一次实际变动边界 q)]`，值为
  `(大窗毫秒累计, -变动次数)`。
  - 同窗位延续：`q` 不变；
  - 换窗位（在边界 `B[k]` 变动）：要求 `q=-1`（首段初始摆放不算变动）
    或 `B[k]-B[q] ≥ 2000ms`，新 `q=k`。
  - 回溯父指针得到每区间窗位，合并相邻同态段，输出分段与变动事件。
- 求解后用独立的 `validate_table` 复核覆盖连续性、比例/角位合法性、
  变动是否都在剪口、变动间距、与当前框的冲突；任一不通过会抛错（防御性自检）。
- 下载闸门与旧表复核复用同一套 `find_conflicts / validate_table`，
  前后端几何约定一致（`app/static/app.js` 内有同构实现用于实时叠框）。

---

## 5. HTTP API

| 方法与路径 | 说明 |
| --- | --- |
| `GET /` | 配位页 |
| `GET /api/health`、`GET /api/config` | 健康检查 / 常量（2000ms、比例、角位） |
| `GET /api/projects` | 工程列表 |
| `POST /api/projects` | JSON 建本地工程；或 `multipart/form-data` 上传视频（自动探测时长/分辨率） |
| `POST /api/demo`（`{"reset":true}`） | 获取/重置内置演示工程 |
| `GET /api/projects/<pid>` | 工程完整状态（框、剪口、版本） |
| `PUT /api/projects/<pid>/state` | 保存工程名/框/剪口（服务端规范化与校验） |
| `POST /api/projects/<pid>/solve` | 按当前标记求最优方案（不可行返回 `feasible:false`） |
| `POST /api/projects/<pid>/tables` | 重新求解并保存为历史版本（含标记快照）；不可行 409 |
| `GET /api/projects/<pid>/tables/<tid>/recheck` | 用**当前**标记复核旧版本，返回冲突明细 |
| `POST /api/projects/<pid>/demo-supplement` | 一键补一个压住指定旧表首段窗位的框（演示/自测用，幂等） |
| `GET /api/projects/<pid>/download?table=current\|&lt;tid&gt;&format=csv\|json` | 下载闸门：冲突 409 `CONFLICTS`；排不满 409 `INFEASIBLE` |
| `GET /api/projects/<pid>/video` | 示例/上传视频，支持 `Range`（206） |

---

## 6. 目录结构与验证结果

```
/workspace
├── Dockerfile                 # python:3.12-slim + waitress，预置示例片与健康检查
├── docker-compose.yml         # 8000 端口 + 命名卷 + healthcheck + SEED_DEMO
├── requirements.txt
├── run.py                     # 入口（waitress/flask，启动时可选播种演示工程）
├── app/
│   ├── __init__.py            # 应用工厂
│   ├── solver.py              # 几何/校验/冲突检测/DP 最优调度（纯函数）
│   ├── storage.py             # project.json 原子持久化 + 演示工程播种/补标
│   ├── media.py               # ffmpeg 元信息探测 + Range 响应
│   ├── routes.py              # 全部 HTTP API 与下载闸门（CSV/JSON）
│   ├── templates/index.html   # 单页结构（中文 UI）
│   └── static/app.css, app.js # 样式与全部前端交互（Canvas 叠框/时间轴/状态机）
├── assets/sample.mp4          # 生成的 24s 1280×720 示例培训片（已随交付生成）
├── scripts/
│   ├── make_sample_video.py   # Pillow 帧 + imageio-ffmpeg/libx264 编码
│   ├── selfcheck.py           # 55 项 Flask 测试客户端端到端自测
│   └── browser_smoke.py       # 16 项 Playwright 真实浏览器冒烟（可选）
├── tests/test_solver.py       # 69 个测试（含 60 组 DP↔暴力对拍）
└── docs/screenshots/          # 本 README 使用的验证截图
```

已实际执行的验证（本沙箱 Python 3.11 + 本地依赖目录 `.pydeps`，
服务以 `PYTHONPATH=.pydeps python3 run.py`（waitress）在 8000 端口实跑）：

- `python -m pytest tests/ -q` → **69 passed**。
  其中 `test_dp_matches_brute_force` 对 60 组随机标记（≤3 剪口）枚举
  全部 `8^(K)` 种状态序列与变动间距约束，DP 的大窗总时长与变动次数
  均与暴力最优一致。
- `python scripts/selfcheck.py` → **PASS=55 FAIL=0**，覆盖：页面/静态/配置、
  标记校验 400、求解约束、版本快照、CSV BOM 与内容、补标冲突字段、
  旧表下载 409、重新求解与 v2 下载、全屏框 INFEASIBLE 闸门、
  mp4 上传探测（24000ms/1280×720）、Range `bytes=0-1023` → 206/1024 字节、
  演示工程初始可下载与补标后 409。
- `node --check app/static/app.js` 通过。
- `python scripts/browser_smoke.py`（Playwright 1.65 + 无头 Chromium，
  本地解包 Debian 依赖库）→ **PASS=16/16，无未捕获 JS 异常、无控制台错误**：
  自动载入演示工程、核看旧表、scrub、**真实鼠标拖框建区**、演示补标、
  冲突跳转（t≈1.25s 且焦点高亮）、旧表下载被拦、重新求解、
  **浏览器真实下载 CSV**、视频实际播放前进、倍速、时间轴 scrub、添加剪口。
- 额外浏览器验证：UI 保存新版本（2 张版本卡、复核通过、卡片下载文件名正确）、
  经文件选择器打开**本地** `sample.mp4` 建新工程并求解/下载
  （无标记时正确给出全片左上 1/3 大窗 24s）。
- HTTP 手工核对：`GET /` 200、`/static/app.js` 200、
  视频 Range 返回 `206 Content-Range: bytes 1000-1999/440122`、
  下载 CSV 内容与 DP 方案逐段一致。
- 截图证据：`docs/screenshots/`（另有完整运行截图在 `.bootstrap/shots/`）。

---

## 7. 待补事项 / 已知边界（如实说明）

1. **本构建沙箱没有安装 `docker`/`docker compose` 二进制，也没有 root**，
   因此未能在本机真正执行 `docker compose up --build`；已完成
   `docker-compose.yml` YAML 解析校验、Dockerfile 语法/命令审查，
   并使用与容器内相同的入口（`run.py` → waitress + `app.create_app()`，
   相同的 `DATA_DIR/SEED_DEMO` 语义）在本机实跑全部链路。
   在装有 Docker 的交付环境执行第 2 节命令即可启动；如构建环境无外网，
   需先配置 PyPI 镜像或预装依赖。
2. 无头浏览器截图最初缺少中文字体导致截图里中文呈方框（仅影响本沙箱截图，
   不影响应用逻辑；已通过把文泉驿字体装入用户字体目录后复拍验证）。
   最终用户浏览器通常自带中文字体；Docker 服务端不渲染页面文字。
3. 禁挡区为**轴对齐矩形**（需求即「拖框」），不支持旋转/多边形；
   窗口为保持原片宽高比的同比例矩形（宽 `r·W`、高 `r·H`）。
4. 视频不做服务端转码/抽帧缩略图；本地视频仅在浏览器内播放，
   服务器不持有该文件（配位表/标记仍持久化）；服务器视频支持 Range，
   已验证拖动进度所需的 206。
5. 单用户本地/小团队工具：工程以 JSON 文件存储，无登录/权限/多人锁；
   生产多实例部署需把 `DATA_DIR` 换成共享卷或数据库（Compose 已用命名卷）。
6. 前端为零构建原生 JS；`scripts/browser_smoke.py` 依赖可选的 Playwright
   与 Chromium 系统库，不属于容器运行依赖（`requirements.txt` 不含它）。
