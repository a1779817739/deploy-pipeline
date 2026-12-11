# 实时日志查看 + 日志关键字查找 · 实现方案

日期：2026-12-11
状态：**已实现（P1）**，实现细节与偏差见 §14
适用：面板路径（`panel/panel.py` + `panel/frontend/`）

---

## 0. 摘要

给面板新增一个「实时日志」页。**每个服务的日志文件名/目录都不一样**（例如 `statistics-server` 的
info 日志是 `{root}/logs/statistics-server-info.log`，历史在
`{root}/logs/info/statistics-server-info-2026-12-10.0.log`），所以日志源**按项目配置**，
并且可以在**项目编辑弹窗里直接设置**日志文件路径、历史目录与通配。

| 能力 | 位置 | 作用范围 | 实现 |
| --- | --- | --- | --- |
| **实时看日志** | 「实时」页签 | 项目配置的当前日志文件（如 info / error） | SSH 远端 `tail -F` + SSE 滚动 |
| **看历史文件** | 「历史」页签 | 每个源对应的历史目录（如 `logs/info/`） | 远端目录列举（`find`）→ 按文件读末尾 N 行 |
| **实时筛选 / 高亮** | 日志页顶部输入框 | 当前浏览器已收到的缓冲行 | 纯前端 `useMemo` 过滤 + `<mark>` 高亮，零延迟 |
| **全文检索** | 「全文检索」弹窗 | 选中的任意日志文件（当前或历史） | 远端 `grep -n -m`，返回行号 + 上下文，点结果看片段 |

设计原则与仓库现有约定保持一致：**Python 标准库、零依赖、脚本走 stdin / 参数走 argv（绝不拼命令串）、
SSE 推送、日志源白名单（不允许前端传任意路径；历史文件只在配置的日志目录里按通配识别）**。

预计改动：后端 `panel.py` 约 +520 行，前端新增 1 个页面 + 3 个组件 + 1 个编辑器，测试约 +220 行。分三期落地（见 §11）。

---

## 1. 现状与差距

### 1.1 现有日志能力（都已存在，不要重复造）

| 能力 | 入口 | 说明 |
| --- | --- | --- |
| 部署作业实时日志 | `panel/frontend/src/components/log-drawer.tsx` + `GET /api/jobs/<id>/sse` | 运行中的发布/回滚/诊断输出，SSE 推送；作业结束后关闭 |
| 部署作业历史日志 | `panel/frontend/src/components/dialogs/job-log-dialog.tsx` + `GET /api/logs/<job-id>` | 读取 `data/logs/<job-id>.log`，纯 `<pre>`，无搜索/高亮 |
| 作业日志列表 | `panel/frontend/src/pages/activity-page.tsx` + `GET /api/logs` | 最近 200 个作业日志的元信息 |
| 远端日志片段（仅供诊断） | `panel.py` `runner_diagnose()` → `REMOTE_DIAG` | `tail -c 3000000 "$LOG_PATH"` 抓一段线程栈，不面向用户 |

### 1.2 缺口

1. **看不到目标服务器上的应用运行日志**。面板只能看「部署过程」的日志；服务跑起来之后的
   `{root}/logs/` 下那些按服务命名的 info/error 日志只能自己 SSH 上去 `tail -f`。
2. **轮转后的历史日志看不了**。例如 `{root}/logs/info/statistics-server-info-2026-12-10.0.log`，
   面板没有目录列举能力，既不能看也不能搜。
3. **日志不能检索**。作业日志弹窗和历史页都只能整段阅读，无法按关键字定位。
4. **每个服务的命名都不一样**（`app.log` / `statistics-server-info.log` / `xxx-error.log`…），
   写死文件名或目录都不可行，必须让项目自己配置。

### 1.3 相关代码锚点（实现时按这些位置改）

| 位置 | 作用 |
| --- | --- |
| `panel/panel.py:92` `DEFAULT_CONFIG` | 加 `logs` 全局参数 |
| `panel/panel.py:719` `normalize_project()` | 加 `log_sources` 归一化；`diag_log_path` 在 L782/L855/L862（诊断用，不参与实时日志） |
| `panel/panel.py:1048` `ssh_prefix()` | 远端命令统一入口（密钥库、端口、超时） |
| `panel/panel.py:1942` `remote_exec()` / `:1998` `run_remote_capture()` | 远端执行模板（脚本 stdin，参数 argv） |
| `panel/panel.py:4305` `Handler.route_get()` | 新接口挂载点；项目路由从 L4456 开始 |
| `panel/panel.py:4770` `Handler.stream_sse()` | SSE 响应头 + 写帧的现成范式 |
| `panel/panel.py:4911` `main()` | `ThreadingHTTPServer` + `daemon_threads=True`，长连接流可行 |
| `panel/frontend/src/lib/api.ts:528` `openJobStream()` | 前端 EventSource 封装范式（token 走 query） |
| `panel/frontend/src/lib/types.ts:137` `Project` | 加 `log_sources?: LogSourceConfig[]` |
| `panel/frontend/src/App.tsx:24` / `components/app-shell.tsx:24` | 加路由 / 导航 |

---

## 2. 需求与验收标准

### 2.1 用户故事

- 作为运维，我打开「实时日志」，选 `statistics-server`，默认看到
  `{root}/logs/statistics-server-info.log` 最近 200 行并持续滚动，切到 error 源同理；
- 我能在「历史」页签看到 `{root}/logs/info/statistics-server-info-2026-12-10.0.log` 这类轮转文件，
  按修改时间倒序，点开能看末尾内容并搜关键字；
- 我能在项目编辑弹窗里直接改「当前日志文件 / 历史目录 / 历史通配」，不用手改 `projects.json`；
- 我可以输入 `ERROR` 只看错误行（或让其他行变暗），命中的关键字高亮；
- 我可以对整份日志做「全文检索」，拿到行号和前后几行上下文，而不是只搜当前缓冲；
- 我可以暂停滚动去读历史，再一键回到最新；
- 我可以切换主机（多机部署时）、切换 info/error / 历史文件、清空缓冲、导出当前内容；
- 我关掉页面/切换项目后，服务器上的 `tail` 进程必须被清理，不留僵尸 SSH。

### 2.2 验收标准（DoD）

1. 每个项目能配置自己的日志源（当前文件路径 + 历史目录 + 历史通配），面板里可编辑；不配置时按项目 ID 推导。
2. 「历史」页签能列出每个源 `history_dir` 下符合 `history_glob` 的归档文件，按 mtime 倒序；点开显示末尾 N 行、能检索。
3. 目标机日志追加一行，浏览器 1 秒内出现（局域网 SSH 正常时）。
4. 日志文件被 `logrotate` 轮转（rename + 新建）后，实时流自动跟随新文件（`tail -F` 语义），不中断；新归档刷新后出现在历史列表。
5. 输入不存在的日志源/主机返回明确错误；非项目配置内的路径一律拒绝（不能读任意文件）。
6. 关键字含 `; rm -rf /`、`$(...)`、`-n`、正则特殊字符时，只当普通搜索词处理，不产生命令注入。
7. 同时打开 ≥ 6 条流时，第 6 条返回 429 与中文提示，而不是拖垮面板。
8. 关闭标签页 15 秒内，面板侧 `tail` 子进程退出（可用 `ps` 验证）。
9. `python -m unittest test_panel.py` 全绿；`pnpm typecheck && pnpm build` 通过。

---

## 3. 总体设计

### 3.1 架构

```
┌─────────────── 浏览器 ───────────────┐
│  实时日志页 LogsPage                  │
│   ├─ 实时：缓冲行 ── 前端筛选/高亮      │
│   ├─ 历史：文件列表 + 只读查看          │
│   └─ 全文检索弹窗 ─────────────┐        │
└──────────┬────────────────────│───────┘
           │ SSE (EventSource)  │ GET JSON
           ▼                    ▼
┌──────────────── panel.py ─────────────────┐
│ Handler.route_get                          │
│  ├─ /api/projects/<id>/log/sources (JSON) │
│  ├─ /api/projects/<id>/log/stream  (SSE)  │
│  ├─ /api/projects/<id>/log/read    (JSON) │
│  └─ /api/projects/<id>/log/search  (JSON) │
│                                            │
│ log_catalog_of() / find_log_source()       │
│   └─ 白名单：只认配置目录 + 两个当前文件     │
│      历史文件 = 目录里匹配 glob 的 basename  │
│                                            │
│ 子进程：ssh <目标机> bash -s -- <path> ... │
│         ├─ find <dir>（列历史）             │
│         ├─ tail -n 200 -F -- <path>        │
│         ├─ tail -n 500 -- <path>（历史读）  │
│         └─ grep -n -m 500 -e <pat> -- <f>  │
└──────────┬─────────────────────────────────┘
           │ SSH（复用 ssh_prefix / 密钥库）
           ▼
     目标服务器：bash + find + tail + grep
```

### 3.2 关键决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 传输协议 | **SSE**（不是 WebSocket） | 现有 `stream_sse()` 已验证；`ThreadingHTTPServer` 天然支持每连接一线程；WebSocket 要在标准库里手写握手/分帧，收益为零 |
| 实时读取 | 远端 `tail -F` | `-F` 能跨 logrotate（按文件名重开）；避免自己实现 inode/offset 追踪 |
| 是否复用 `Job` | **不复用** | `Job` 是「有限任务 + 落盘 data/logs + 作业状态机」；日志查看是无界流、不落盘、不产生发布历史。硬套会污染 `/api/jobs` 列表和保留策略 |
| 搜索在哪执行 | **远端 grep** | 日志可能上 GB，不能整份拉回面板；`grep -m` 提前停止，可控 |
| 搜索词怎么传 | `bash -s --` 的 **argv**，脚本内 `grep -e "$PAT"` | 与现有 `remote_exec` 同一套防注入范式；绝不把用户输入拼进命令行字符串 |
| 路径从哪来 | **只从项目配置**（`log_sources[].path` / `history_dir` / `history_glob`），API 只收 `source=<id>` | 防止「面板变任意文件读取器」；也避免路径里的空格/中文/特殊字符问题 |
| 前端筛选 vs 全文检索 | 两级并存，UI 明确标注范围 | 实时筛选零延迟但只看缓冲；全文检索慢一点但覆盖整个文件 |

### 3.3 明确不做的（本期）

- 不做日志聚合平台（ELK/Loki）；不引入任何第三方依赖。
- 不做 `journalctl`/Docker 日志（后续可作为独立日志源类型扩展，本期只做文件）。
- 不做多主机「同时看 N 台」的合并流（P3 可选，每台一个 tab）。
- 不把实时流内容落盘（面板重启即丢；与现有「实时日志只在内存」的约定一致）。

---

## 4. 数据模型与配置

### 4.1 每个服务配置自己的日志源（`log_sources`，面板可编辑）

不同服务的文件名/目录不一样。例如 `statistics-server`：

```
{root}/logs/statistics-server-info.log                         ← 当前 info（实时看）
{root}/logs/statistics-server-error.log                        ← 当前 error（实时看）
{root}/logs/info/statistics-server-info-2026-12-10.0.log       ← 历史 info（按日期+序号滚动）
{root}/logs/error/statistics-server-error-2026-12-10.0.log     ← 历史 error
```

所以日志源必须**按项目配置**，不能写死 `app.log`。`projects.json` 里每个项目：

```json
{
  "id": "statistics-server",
  "remote_root": "/opt/apps/statistics-server",
  "log_sources": [
    {
      "id": "info",
      "name": "info 日志",
      "path": "{root}/logs/statistics-server-info.log",
      "history_dir": "{root}/logs/info",
      "history_glob": "statistics-server-info-*.log",
      "encoding": "utf-8"
    },
    {
      "id": "error",
      "name": "error 日志",
      "path": "{root}/logs/statistics-server-error.log",
      "history_dir": "{root}/logs/error",
      "history_glob": "statistics-server-error-*.log"
    }
  ]
}
```

字段说明：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `id` | 否 | 源标识（URL 里用），小写字母/数字/`_`/`-`；不填自动 `info` / `error` / `log3`；同项目内必须唯一 |
| `name` | 否 | 页面展示名，如「info 日志」；不填取文件名 |
| `path` | 是 | **当前日志文件**的远端绝对路径；支持 `{root}`（= `remote_root`）和 `{id}`（= 项目 id）占位 |
| `history_dir` | 否 | **历史文件所在目录**，如 `{root}/logs/info`；不填则不做历史列举 |
| `history_glob` | 否 | 历史文件名的通配（只匹配 basename，不跨目录），如 `statistics-server-info-*.log`；不填时默认 `{id}-{source_id}-*.log` |
| `encoding` | 否 | 默认 `utf-8`；GBK 日志填 `gbk` |
| `max_history_files` | 否 | 该源历史文件列出上限；不填用全局 `logs.history_max_files` |

> `path` / `history_dir` 里的 `{id}` 会被替换成项目 `id`（如 `statistics-server`），
> 所以同一套模板可以复用到多个服务，也可以直接写死完整路径。

### 4.2 默认值：按项目 ID 自动推导

如果项目没有配置 `log_sources`，后端按项目 `id` 自动生成两个源（面板里点「按项目 ID 自动填充」也是同一套规则）：

| 源 | `path` | `history_dir` | `history_glob` |
| --- | --- | --- | --- |
| info | `{root}/logs/{id}-info.log` | `{root}/logs/info` | `{id}-info-*.log` |
| error | `{root}/logs/{id}-error.log` | `{root}/logs/error` | `{id}-error-*.log` |

对 `statistics-server` 来说，自动推导结果正好是：

- info：`{root}/logs/statistics-server-info.log`，历史 `{root}/logs/info/statistics-server-info-*.log`
- error：`{root}/logs/statistics-server-error.log`，历史 `{root}/logs/error/statistics-server-error-*.log`

> error 源只是按同一规则推导的（`<id>-error.log`）。如果某个服务没有 error 日志，或者名字不是这个，
> 在面板里删掉/改掉那一行即可；默认值只是省事，不强制。

**优先级**：项目里显式配置的 `log_sources` > 上面按 ID 推导的默认值。
字段缺失或 `null` = 没配置，走默认推导；显式保存 `[]` = 明确不要日志源（页面显示「去配置」）。
`diag_log_path` 只给运行时诊断用，**不参与实时日志**（不再回退到 `catalina.out`）。

### 4.3 历史文件识别规则

- 对每个日志源，列出它的 `history_dir`（`find -maxdepth 1 -type f`），用 `fnmatch` 按 `history_glob` 过滤 basename；
- 多个服务共用同一个历史目录（如 `logs/info/`）时，靠 `history_glob` 里的服务名前缀区分，不会串到别的服务；
- 如果 `history_dir` 和当前文件同目录，排除当前文件名本身；
- 按 mtime 倒序，取最近 `max_history_files` 个（项目/源级覆盖全局）；
- 历史文件是**只读归档**：只能「读末尾 N 行」和「全文检索」，不提供 `tail -F`（文件已定稿）；
- 文件大小/mtime 展示在历史列表里，方便按日期定位；
- 目录不存在、无权限、文件被删：`/log/sources` 对应源返回 `error` 文案，页面显示提示而不是 500。

### 4.4 面板中怎么设置（项目配置 →「实时日志」）

项目编辑弹窗新增「实时日志」小节，不用手改 `projects.json`：

```
┌ 实时日志 ──────────────────────────────────────────────────────────┐
│ 日志源                                            [按项目 ID 自动填充] │
│ 名称  │ 当前日志文件            │ 历史目录         │ 历史通配    │ 编码 │ 删除 │
│ info  │ {root}/logs/statistics-server-info.log │ {root}/logs/info │ statistics-server-info-*.log │ utf-8 │ ✕ │
│ error │ {root}/logs/statistics-server-error.log│ {root}/logs/error│ statistics-server-error-*.log│ utf-8 │ ✕ │
│ [+ 添加日志源]   支持 {root}（部署根目录）和 {id}（项目 ID）占位       │
└───────────────────────────────────────────────────────────────────┘
```

- 每行可编辑：名称、当前文件路径、历史目录、历史文件通配、编码；行尾「删除」；
- 「按项目 ID 自动填充」= 按 §4.2 生成两行（info/error），用户再改成实际名称即可；
- 「添加日志源」用于一个服务有多份日志（如 info / error / gc / access）；
- 保存前校验：替换占位后必须是绝对路径、`id` 唯一、`history_glob` 不能含 `/`；
- P2 可加「测试」按钮：保存后调 `/log/sources?fresh=1`，显示「找到当前文件 / 历史 N 个 / 目录不存在」。

> 老项目没有 `log_sources` 也能用（自动推导）；面板保存一次后就会把生成的两行写进 `projects.json`，
> 之后每个项目的日志命名独立维护。把两行都删掉并保存 = 明确不要日志源，不会再自动加回来。

### 4.5 全局参数 `DEFAULT_CONFIG["logs"]`

```python
DEFAULT_CONFIG["logs"] = {
    "tail_lines": 200,            # 实时首屏回看的行数（1..5000）
    "read_tail_lines": 500,       # 历史文件默认读取的末尾行数（1..5000）
    "max_line_bytes": 8192,       # 单行截断，防止超长行撑爆浏览器
    "max_buffer_lines": 5000,     # 前端缓冲上限（后端队列同用）
    "max_streams": 5,             # 面板全局同时打开的流
    "max_stream_minutes": 60,     # 单条流最长存活（到点发 end 让前端重连）
    "ping_seconds": 15,           # SSE 心跳
    "history_max_files": 50,      # 每个项目历史文件列出上限（项目可覆盖）
    "dir_list_timeout_seconds": 15,  # 列日志目录的超时
    "search_timeout_seconds": 20, # 远端 grep 超时
    "search_max_matches": 500,    # -m
    "search_max_bytes": 5242880,  # 返回内容上限 5 MB
    "search_context_max": 10,     # before/after 各自上限
    "max_download_bytes": 104857600  # 下载整份日志的上限 100 MB（P2）
}
```

这些值统一从 `CFG["logs"]` 读，钳制方式沿用 `_retention_int` 的思路（`panel.py:3877`），
但它是写死读 `retention` 段的，所以新增一个通用小工具：

```python
def _cfg_int(section, key, default, low=0, high=None):
    raw = (CFG.get(section) or {}).get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    value = max(low, value)
    return min(value, high) if high is not None else value


def log_cfg():
    """读取并钳制实时日志参数；每次取 CFG，改配置后无需重启逻辑。"""
    return {
        "tail_lines": _cfg_int("logs", "tail_lines", 200, 1, 5000),
        "read_tail_lines": _cfg_int("logs", "read_tail_lines", 500, 1, 5000),
        "max_line_bytes": _cfg_int("logs", "max_line_bytes", 8192, 256, 65536),
        "max_buffer_lines": _cfg_int("logs", "max_buffer_lines", 5000, 100, 20000),
        "max_streams": _cfg_int("logs", "max_streams", 5, 1, 20),
        "max_stream_minutes": _cfg_int("logs", "max_stream_minutes", 60, 1, 240),
        "ping_seconds": _cfg_int("logs", "ping_seconds", 15, 5, 55),
        "history_max_files": _cfg_int("logs", "history_max_files", 50, 1, 500),
        "dir_list_timeout_seconds": _cfg_int("logs", "dir_list_timeout_seconds", 15, 3, 60),
        "search_timeout_seconds": _cfg_int("logs", "search_timeout_seconds", 20, 3, 120),
        "search_max_matches": _cfg_int("logs", "search_max_matches", 500, 1, 2000),
        "search_max_bytes": _cfg_int("logs", "search_max_bytes", 5 * 1024 * 1024, 65536, 50 * 1024 * 1024),
        "search_context_max": _cfg_int("logs", "search_context_max", 10, 0, 50),
        "max_download_bytes": _cfg_int("logs", "max_download_bytes", 100 * 1024 * 1024, 1048576, 1024 * 1024 * 1024),
    }
```

> 下文代码里的 `LOG_CFG` 表示「进入一次请求时取好的 `log_cfg()` 快照」，避免在逐行循环里反复读配置；
> 写成 `cfg = log_cfg()` 再取 `cfg["max_streams"]` 即可，语义完全等价。

### 4.6 前端类型（`types.ts`）

```ts
/** 项目里保存的日志源配置（面板「实时日志」小节编辑这份数据） */
export interface LogSourceConfig {
  id: string;
  name?: string;
  /** 当前日志文件的绝对路径，支持 {root}/{id} 占位 */
  path: string;
  /** 历史文件所在目录 */
  history_dir?: string;
  /** 历史文件名通配（basename） */
  history_glob?: string;
  encoding?: string;
  max_history_files?: number;
}

export interface LogSource {
  id: string;
  name: string;
  /** current = 当前日志（可实时）；history = 轮转归档（只读） */
  kind: 'current' | 'history';
  /** 所属配置源 id：历史项指向它的父源，页面按源分组 */
  source: string;
  /** 已做 {root}/{id} 替换后的绝对路径（后端返回） */
  path: string;
  encoding?: string;
  /** 文件大小（history 列表用） */
  size?: number;
  /** 文件 mtime（epoch 秒，history 排序用） */
  mtime?: number;
}

/** GET /api/projects/<id>/log/sources */
export interface LogSourcesResponse {
  current: LogSource[];
  history: LogSource[];
  /** 单个源目录不存在/无权限等；有值时前端在该源下展示提示 */
  errors?: Array<{ source: string; message: string }>;
}

/** GET /api/projects/<id>/log/read（历史/当前文件的只读末尾） */
export interface LogReadResponse {
  source: string;
  host: string;
  path: string;
  lines: string[];
  size: number;
  truncated: boolean;
}

export interface LogStreamHello {
  stream_id: string;
  project: string;
  source: string;
  host: string;
  path: string;
  started: string;
}

export interface LogStreamLine {
  seq: number;
  line: string;
}

export interface LogSearchItem {
  line: number;
  text: string;
  before: string[];
  after: string[];
}

export interface LogSearchResponse {
  project: string;
  source: string;
  host: string;
  path: string;
  query: string;
  mode: 'fixed' | 'regex';
  ignore_case: boolean;
  matched: number;
  truncated: boolean;
  scanned_bytes: number;
  duration_ms: number;
  items: LogSearchItem[];
  error?: string;
}
```

`Project` 接口（`types.ts:137`）补一行：

```ts
  /** 每个服务自己的日志源；不配置时后端按项目 id 自动推导 info/error 两行 */
  log_sources?: LogSourceConfig[];
```

---

## 5. 后端接口设计

统一挂在 `/api/projects/<pid>/log/*` 下（单数 `log`，避免和现有 `/api/logs/<job-id>` 冲突）。
所有接口都走现有 `_auth_ok()`（`panel.py:4185`）；SSE 的 token 从 query 取（EventSource 不能带 header，
与 `/api/jobs/<id>/sse` 完全一致）。

### 5.1 接口总表

| 方法 | 路径 | 用途 | 返回 |
| --- | --- | --- | --- |
| GET | `/api/projects/<pid>/log/sources` | 列出项目配置的当前日志源 + 各源的历史文件（一次 SSH 列完） | `LogSourcesResponse` |
| GET | `/api/projects/<pid>/log/stream` | 实时流（SSE，仅 `kind=current`） | `text/event-stream` |
| GET | `/api/projects/<pid>/log/read` | 读某个日志文件的末尾 N 行（历史/当前都可） | `LogReadResponse` |
| GET | `/api/projects/<pid>/log/search` | 全文检索（任一 source，含历史） | `LogSearchResponse` |
| GET | `/api/projects/<pid>/log/download` | 下载整份日志（P2） | `application/octet-stream` |

`/log/sources` 响应示例（`statistics-server`，默认配置）：

```json
{
  "current": [
    {
      "id": "info", "name": "info 日志", "kind": "current", "source": "info",
      "path": "/opt/apps/statistics-server/logs/statistics-server-info.log",
      "encoding": "utf-8"
    },
    {
      "id": "error", "name": "error 日志", "kind": "current", "source": "error",
      "path": "/opt/apps/statistics-server/logs/statistics-server-error.log",
      "encoding": "utf-8"
    }
  ],
  "history": [
    {
      "id": "info@hist-statistics-server-info-2026-12-10-0-log",
      "name": "statistics-server-info-2026-12-10.0.log",
      "kind": "history", "source": "info",
      "path": "/opt/apps/statistics-server/logs/info/statistics-server-info-2026-12-10.0.log",
      "size": 18432011, "mtime": 1765372740
    }
  ],
  "errors": []
}
```

### 5.2 实时流 `GET /api/projects/<pid>/log/stream`

**查询参数**

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `source` | 否 | 日志源 id（必须 `kind=current`，如 `info` / `error` / 项目自定义）；省略 = 第一个 current 源 |
| `host` | 否 | 目标主机；省略 = `project.hosts[0]`（`local` 模式为 `localhost`） |
| `tail` | 否 | 首屏回看行数，默认 200，范围 1–5000 |
| `token` | 视配置 | 面板开了 `server.token` 时必填 |

> 历史文件（`kind=history`）不能开实时流：请求会返回 400，并提示改用 `/log/read` 查看。

**响应头**

```
HTTP/1.1 200 OK
Content-Type: text/event-stream; charset=utf-8
Cache-Control: no-cache, no-transform
Connection: close
X-Accel-Buffering: no
```

**事件协议**

```text
retry: 3000

event: hello
data: {"stream_id":"a1b2c3","project":"statistics-server","source":"info","host":"10.0.0.5","path":"/opt/apps/statistics-server/logs/statistics-server-info.log","started":"2026-12-11 14:30:00"}

data: {"seq":1,"line":"2026-12-11 14:29:59.812  INFO 1 --- [main] c.e.StatisticsApplication : Started"}
data: {"seq":2,"line":"2026-12-11 14:30:01.033 ERROR 1 --- [http-nio-8080-exec-1] c.e.StatisticsController : boom"}

event: notice
data: {"code":"file_missing","text":"日志文件暂时不存在，等待创建：/opt/apps/statistics-server/logs/statistics-server-info.log"}

: ping

event: end
data: {"reason":"timeout","stream_id":"a1b2c3"}
```

约定：

- 普通行用默认事件（无 `event:` 行）→ 前端 `onmessage`；`seq` 每条连接从 1 递增；
- `notice` 用于「文件不存在/等待创建」「读取慢，已丢弃 N 行」这类系统提示；
- `error` 用于流建立后的致命错误（SSH 断开、tail 启动失败、tail 非 0 退出），payload `{message, code}`；
- 心跳是 SSE 注释行 `: ping`，15 秒一次，防代理 60s 空闲断连；
- **HTTP 层错误在建流前返回 JSON**：400（没配日志源/路径非法/参数错）、404（项目/源不存在）、429（流太多）。

**curl 自测**

```bash
curl -N "http://127.0.0.1:8770/api/projects/statistics-server/log/stream?source=info&tail=50&token=$TOKEN"
```

### 5.3 全文检索 `GET /api/projects/<pid>/log/search`

**查询参数**

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `source` | 第一个 current 源 | 日志源 id（`current` 或 `history` 都行，历史文件同样可搜） |
| `host` | 第一台 | 目标主机 |
| `q` | 必填 | 关键字，长度 1–200 |
| `mode` | `fixed` | `fixed` = `grep -F`（普通字符串）；`regex` = `grep -E` |
| `ignore_case` | `1` | `0/1` |
| `before` / `after` | `2` / `2` | 上下文行数，0–10 |
| `limit` | `500` | 最多返回多少条命中，1–2000 |

**成功响应**

```json
{
  "project": "statistics-server",
  "source": "info",
  "host": "10.0.0.5",
  "path": "/opt/apps/statistics-server/logs/statistics-server-info.log",
  "query": "ERROR",
  "mode": "fixed",
  "ignore_case": true,
  "matched": 12,
  "truncated": false,
  "scanned_bytes": 8421376,
  "duration_ms": 84,
  "items": [
    {
      "line": 1234,
      "text": "2026-12-11 14:30:01.033 ERROR 1 --- [http-nio-8080-exec-1] c.e.StatisticsController : boom",
      "before": ["2026-12-11 14:30:00.998  INFO ..."],
      "after": ["java.lang.IllegalStateException: ...", "\tat com.example..."]
    }
  ]
}
```

`truncated=true` 表示命中超过 `limit` 或输出超过 `search_max_bytes`，前端提示「结果已截断，请缩小关键字」。

### 5.4 读取末尾 `GET /api/projects/<pid>/log/read`

**历史文件查看**和「实时页签的初始片段」都用它；不建立长连接、不留进程。

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `source` | 必填 | 日志源 id（`current` 或 `history`） |
| `host` | 第一台 | 目标主机 |
| `tail` | 500 | 返回末尾多少行，1–5000 |
| `token` | 视配置 | 面板 token |

响应：

```json
{
  "source": "info@hist-statistics-server-info-2026-12-10-0-log",
  "host": "10.0.0.5",
  "path": "/opt/apps/statistics-server/logs/info/statistics-server-info-2026-12-10.0.log",
  "lines": ["2026-12-10 00:00:01.001  INFO ...", "..."],
  "size": 18432011,
  "truncated": true
}
```

- `truncated=true` 表示文件行数超过 `tail`，只返回末尾部分；
- 读取的是完整行的末尾（`tail -n`），不会切断行中间；
- 空文件返回 `lines: []`，不是错误。

### 5.5 下载 `GET /api/projects/<pid>/log/download`（P2）

- 参数同上（`source`/`host`/`token`）；
- 响应头 `Content-Disposition: attachment; filename="<project>-<source>-<时间戳>.log"`；
- 按 64KB 分块从远端 `cat` 流回，不整份进内存；上限 `max_download_bytes`（默认 100MB），超限截断并在文件尾写提示。

---

## 6. 后端实现要点

### 6.1 日志源解析（纯函数，先测后用）

```python
LOG_SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def _expand_log_path(project, value):
    """展开 {root} / {id} 占位，统一反斜杠。"""
    root = str(project.get("remote_root") or "").replace("\\", "/").rstrip("/")
    text = str(value or "").strip().replace("\\", "/")
    return text.replace("{root}", root).replace("{id}", str(project.get("id") or ""))


def _default_log_sources(project):
    """没配置 log_sources 时，按项目 id 推导 info/error 两行。

    statistics-server 会推导出：
      {root}/logs/statistics-server-info.log
      {root}/logs/statistics-server-error.log
    历史目录分别是 {root}/logs/info 和 {root}/logs/error。
    """
    pid = str(project.get("id") or "")
    if not pid:
        return []
    return [
        {"id": "info", "name": "info 日志",
         "path": "{root}/logs/{id}-info.log",
         "history_dir": "{root}/logs/info",
         "history_glob": "{id}-info-*.log"},
        {"id": "error", "name": "error 日志",
         "path": "{root}/logs/{id}-error.log",
         "history_dir": "{root}/logs/error",
         "history_glob": "{id}-error-*.log"},
    ]


def log_source_configs(project):
    """项目实际生效的日志源配置（显式 log_sources 优先，否则按 id 推导）。

    字段缺失 / null = 没配置，按 id 推导；
    显式空数组 [] = 用户明确不要日志源，页面显示「去配置」。
    """
    raw = project.get("log_sources")
    if raw is None:
        raw = _default_log_sources(project)
    out, seen = [], set()
    for index, item in enumerate(raw):
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            continue
        path = _expand_log_path(project, item.get("path"))
        if not path.startswith("/"):
            continue  # 路径不合法就跳过，页面显示「没有可用日志源」
        sid = str(item.get("id") or ("info" if index == 0 else "log%d" % (index + 1))).strip().lower()
        if not LOG_SOURCE_ID_RE.match(sid):
            sid = "log%d" % (index + 1)
        base, n = sid, 2
        while sid in seen:
            sid = "%s-%d" % (base, n)
            n += 1
        seen.add(sid)
        glob = str(item.get("history_glob") or "").strip()
        if not glob or "/" in glob:
            glob = "%s-%s-*.log" % (project.get("id") or "", sid)
        try:
            max_history = int(item.get("max_history_files") or log_cfg()["history_max_files"])
        except (TypeError, ValueError):
            max_history = log_cfg()["history_max_files"]
        history_dir = _expand_log_path(project, item.get("history_dir"))
        if history_dir and not history_dir.startswith("/"):
            history_dir = ""   # 历史目录必须是绝对路径，否则不做历史列举
        out.append({
            "id": sid,
            "name": str(item.get("name") or os.path.basename(path) or sid),
            "path": path,
            "history_dir": history_dir,
            "history_glob": glob,
            "encoding": str(item.get("encoding") or "utf-8"),
            "max_history_files": max_history,
        })
    return out


def _history_id(name):
    sid = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")
    if len(sid) > 60:
        # 文件名太长时保留可读前缀 + 短摘要，避免截断后两个文件撞 id
        sid = sid[:48] + "-" + hashlib.sha1(name.encode("utf-8", "replace")).hexdigest()[:8]
    return "hist-" + (sid or "log")


def log_catalog_of(project, listings=None, errors=None):
    """current + history 两类源。

    listings: {source_id: 远端 find 输出}，每行 "文件名<TAB>mtime<TAB>size"；
    errors:   {source_id: 错误文案}（目录不存在/无权限）。
    两者都为空时只返回 current（保存配置后预览用）。
    """
    listings = listings or {}
    errors = errors or {}
    current, history, failures = [], [], []
    for conf in log_source_configs(project):
        current.append({
            "id": conf["id"], "name": conf["name"], "kind": "current",
            "source": conf["id"], "path": conf["path"],
            "encoding": conf["encoding"],
        })
        if conf["id"] in errors:
            failures.append({"source": conf["id"], "message": errors[conf["id"]]})
            continue
        if not conf["history_dir"]:
            continue
        found = []
        for line in listings.get(conf["id"], "").splitlines():
            parts = line.split("\t")
            name = parts[0].strip()
            if not name or "/" in name or name in (".", "..") or name == os.path.basename(conf["path"]):
                continue
            if not fnmatch.fnmatch(name, conf["history_glob"]):
                continue
            try:
                mtime = float(parts[1])
            except (IndexError, ValueError):
                mtime = 0.0
            try:
                size = int(parts[2])
            except (IndexError, ValueError):
                size = 0
            found.append({
                "id": "%s@%s" % (conf["id"], _history_id(name)),
                "name": name, "kind": "history", "source": conf["id"],
                "path": conf["history_dir"].rstrip("/") + "/" + name,
                "encoding": conf["encoding"], "mtime": mtime, "size": size,
            })
        found.sort(key=lambda item: item["mtime"], reverse=True)
        history.extend(found[: conf["max_history_files"]])
    history.sort(key=lambda item: item["mtime"], reverse=True)
    return {"current": current, "history": history, "errors": failures}


def find_log_source(project, source_id, catalog=None):
    """按 id 找当前或历史源；只认 catalog 里的条目。"""
    catalog = catalog or log_catalog_of(project)
    for item in catalog["current"] + catalog["history"]:
        if item["id"] == source_id:
            return item
    raise ValueError("日志源不存在：%s（请先刷新日志列表）" % source_id)


def find_current_source(project, source_id=""):
    """实时流专用：不列历史目录，直接从配置解析 current 源（少一次 SSH）。"""
    configs = log_source_configs(project)
    if not configs:
        raise ValueError("项目没有配置日志源（项目配置 → 实时日志）")
    chosen = configs[0]
    if source_id:
        chosen = next((c for c in configs if c["id"] == source_id), None)
        if chosen is None:
            raise ValueError("日志源不存在：%s" % source_id)
    return {"id": chosen["id"], "name": chosen["name"], "kind": "current",
            "source": chosen["id"], "path": chosen["path"],
            "encoding": chosen["encoding"]}


def validate_log_sources(project):
    """保存前严格校验；非法直接 ValueError（POST /api/projects 返回 400）。"""
    raw = project.get("log_sources")
    if raw is None:
        return True          # 没配置 = 用默认推导，合法
    if not isinstance(raw, list):
        raise ValueError("log_sources 必须是数组")
    seen = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError("log_sources[%d] 必须是对象" % index)
        path = _expand_log_path(project, item.get("path"))
        if not path.startswith("/"):
            raise ValueError("log_sources[%d].path 必须是绝对路径：%r" % (index, path))
        history_dir = _expand_log_path(project, item.get("history_dir"))
        if history_dir and not history_dir.startswith("/"):
            raise ValueError("log_sources[%d].history_dir 必须是绝对路径：%r"
                             % (index, history_dir))
        glob = str(item.get("history_glob") or "").strip()
        if glob and "/" in glob:
            raise ValueError("log_sources[%d].history_glob 只能是文件名通配：%r"
                             % (index, glob))
        sid = str(item.get("id") or "").strip().lower()
        if sid:
            if not LOG_SOURCE_ID_RE.match(sid):
                raise ValueError("log_sources[%d].id 不合法：%r" % (index, sid))
            if sid in seen:
                raise ValueError("log_sources id 重复：%r" % sid)
            seen.add(sid)
    return True
```

远端目录列举脚本（**一次 SSH 列完所有源的历史目录**，用 `@@DIR` 标记分段）：

```bash
# REMOTE_LS：argv 是成对的 "源id 目录"，每个目录输出 "文件名<TAB>mtime<TAB>size"
set -u
[ "$#" -ge 2 ] || { echo "@@ERR 没有配置历史目录"; exit 3; }
while [ "$#" -ge 2 ]; do
  SID="$1"; DIR="$2"; shift 2
  echo "@@DIR $SID"
  if [ ! -d "$DIR" ]; then
    echo "@@ERR 日志目录不存在：$DIR"
    continue
  fi
  find "$DIR" -maxdepth 1 -type f -printf '%f\t%T@\t%s\n' 2>&1
done
```

```python
CATALOG_CACHE = {}          # (project_id, host) -> (fetched_at, catalog)
CATALOG_TTL = 30            # 秒；避免每次搜索都多一次目录列举 SSH
CATALOG_LOCK = threading.Lock()


def _parse_listings(out):
    """把 @@DIR 分段输出拆成 {sid: 行文本} 和 {sid: 错误文案}。"""
    listings, errors, current = {}, {}, ""
    for line in out.splitlines():
        if line.startswith("@@DIR "):
            current = line.split(" ", 1)[1].strip()
            listings.setdefault(current, [])
        elif line.startswith("@@ERR "):
            errors[current] = line.split("@@ERR ", 1)[1].strip()
        elif current:
            listings[current].append(line)
    return {k: "\n".join(v) for k, v in listings.items()}, errors


def list_log_catalog(project, host, force=False):
    """一次 SSH 列全部历史目录；失败只影响对应的源。"""
    key = (project["id"], host)
    now = time.time()
    with CATALOG_LOCK:
        hit = CATALOG_CACHE.get(key)
        if hit and not force and now - hit[0] < CATALOG_TTL:
            return hit[1]
    pairs = []
    for conf in log_source_configs(project):
        if conf["history_dir"]:
            pairs += [conf["id"], conf["history_dir"]]
    listings, errors = {}, {}
    if pairs:
        rc, out = run_remote_capture(None, project, host, REMOTE_LS, pairs,
                                     timeout=log_cfg()["dir_list_timeout_seconds"])
        listings, errors = _parse_listings(out)
    catalog = log_catalog_of(project, listings, errors)
    with CATALOG_LOCK:
        CATALOG_CACHE[key] = (now, catalog)
    return catalog
```

> 安全边界：`path` / `history_dir` 只来自项目配置；`history_glob` 只匹配远端 `find` 的
> **basename**（`*` 不跨目录），最后拼回配置的 `history_dir`，不存在 `../` 逃逸路径。
> API 只收 `source` id，不接受路径参数，面板不会变成任意文件读取器。

### 6.2 远端 tail 脚本（仅 current 源）

> 只有 `kind=current` 的源（如项目配置的 info / error）允许开 `tail -F`；历史文件走 §6.4 的 `read`。

```bash
# REMOTE_TAIL：参数 $1=文件  $2=回看行数
set -u
FILE="$1"; LINES="${2:-200}"
if [ ! -e "$FILE" ]; then
  echo "@@NOTICE file_missing 日志文件暂时不存在，等待创建：$FILE" >&2
fi
exec tail -n "$LINES" -F -- "$FILE" 2>&1
```

- 用 `exec` 让 tail 成为 ssh 会话的主进程，断开时随 SSH 一起退出；
- `-F`（大写）跨轮转；BusyBox 老版本若不支持，退回 `-f` 并接受轮转后需重连（文档里注明）；
- 错误统一进 stdout（`2>&1`），由面板识别 `@@NOTICE` 前缀转成 `notice` 事件。

启动子进程（远端）：

```python
def spawn_log_tail(project, host, path, lines, encoding="utf-8"):
    args = [path, str(lines)]
    if is_local(project):
        return subprocess.Popen(
            [bash(), "-c", REMOTE_TAIL, "_"] + args,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding=encoding, errors="replace", bufsize=1,
        )
    cmd = "bash -s -- " + " ".join(shlex.quote(a) for a in args)
    proc = subprocess.Popen(
        ssh_prefix(project, host) + [cmd],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding=encoding, errors="replace", bufsize=1,
    )
    proc.stdin.write(REMOTE_TAIL)
    proc.stdin.close()
    return proc
```

> `encoding` 取 `log_sources[].encoding`（默认 utf-8）；`errors="replace"` 保证坏字节不会让读线程抛异常。

配套的进程收尾函数（SSE `finally` 里调用，保证任何退出路径都不留 `tail`）：

```python
def stop_process(proc):
    if not proc or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
    except OSError:
        pass
```

### 6.3 SSE 流处理器（核心线程模型）

新增 `Handler.stream_project_log(project, source, host, tail_lines)`，放在 `stream_sse()` 旁边：

```python
def _sse_write(self, event, payload):
    """写一帧 SSE；event=None 表示普通 data 帧（前端 onmessage）。"""
    head = ("event: %s\n" % event) if event else ""
    body = json.dumps(payload, ensure_ascii=False)
    self.wfile.write((head + "data: " + body + "\n\n").encode("utf-8"))
    self.wfile.flush()


def stream_project_log(self, project, source, host, tail_lines):
    cfg = log_cfg()
    key = "%s|%s|%s" % (project["id"], host, source["id"])
    if not _acquire_log_stream(key, cfg["max_streams"]):
        return self._json({"error": "同时打开的日志流太多，请先关闭其他标签页"}, 429)

    proc = None
    try:
        proc = spawn_log_tail(project, host, source["path"], tail_lines,
                              encoding=source.get("encoding") or "utf-8")
    except Exception as exc:
        _release_log_stream(key)
        return self._json({"error": "无法启动日志流：%s" % exc}, 502)

    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
    self.send_header("Cache-Control", "no-cache, no-transform")
    self.send_header("Connection", "close")
    self.send_header("X-Accel-Buffering", "no")
    self.end_headers()
    self.close_connection = True

    q = queue.Queue(maxsize=cfg["max_buffer_lines"])

    def pump():
        try:
            for line in proc.stdout:
                q.put(line.rstrip("\r\n"))
        finally:
            q.put(None)

    threading.Thread(target=pump, daemon=True).start()
    hello = {"stream_id": uuid.uuid4().hex[:12], "project": project["id"],
             "source": source["id"], "host": host, "path": source["path"],
             "started": bj_str(time.time())}
    self._sse_write("hello", hello)
    deadline = time.time() + cfg["max_stream_minutes"] * 60
    seq = 0
    try:
        while time.time() < deadline:
            try:
                item = q.get(timeout=cfg["ping_seconds"])
            except queue.Empty:
                self.wfile.write(b": ping\n\n")
                self.wfile.flush()
                continue
            if item is None:
                if proc.poll() not in (0, None):
                    self._sse_write("error", {"code": "tail_exit",
                                              "message": "tail 异常退出（code=%s）" % proc.poll()})
                break
            if item.startswith("@@NOTICE "):
                _, code, text = item.split(" ", 2)
                self._sse_write("notice", {"code": code, "text": text})
                continue
            seq += 1
            self._sse_write(None, {"seq": seq, "line": item[:cfg["max_line_bytes"]]})
        self._sse_write("end", {"reason": "timeout" if time.time() >= deadline else "eof"})
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        stop_process(proc)      # terminate → wait 3s → kill
        _release_log_stream(key)
```

关键点：

1. **读线程 + 队列**：主线程要能每 15 秒写一次心跳并感知浏览器断开；Windows 上 `select` 不能用于管道，
   所以不能用 `select`，用队列是跨平台最稳的。
2. **断开清理**：写 `wfile` 抛 `BrokenPipeError` → `finally` 里杀子进程。SSE 客户端断开时，
   Python 侧不一定立刻知道（要等下一次写），心跳保证最迟 15 秒发现。
3. **背压**：队列满时读线程阻塞（相当于让远端 `tail` 等着），不会无限吃内存；如果担心阻塞 SSH，
   可改成丢弃最旧行并累计 `dropped`，每 1000 行发一次 `notice`。建议 P1 先阻塞，简单可靠。
4. **超时**：到 `max_stream_minutes` 主动发 `end` 并关闭；前端看到 `end` 后自动重连（新连接重新 `tail -n 200`）。

### 6.4 读取历史文件（read）

```python
REMOTE_READ = r"""
set -u
FILE="$1"; LINES="${2:-500}"
if [ ! -f "$FILE" ]; then echo "@@ERR 文件不存在：$FILE"; exit 3; fi
SIZE=$(wc -c < "$FILE" 2>/dev/null || echo 0)
echo "@@SIZE $SIZE"
tail -n "$LINES" -- "$FILE" 2>&1
"""


def read_log_tail(project, host, source, lines):
    rc, out = run_remote_capture(None, project, host, REMOTE_READ,
                                 [source["path"], str(lines)],
                                 timeout=log_cfg()["dir_list_timeout_seconds"] + 10,
                                 encoding=source.get("encoding") or "utf-8")
    if "@@ERR " in out:
        raise ValueError(out.split("@@ERR ", 1)[1].strip())
    size, body = 0, []
    for line in out.splitlines():
        if line.startswith("@@SIZE "):
            try:
                size = int(line.split(" ", 1)[1])
            except ValueError:
                size = 0
        else:
            body.append(line)
    # 只做「还有更早内容」的提示，不追求精确行数
    enc = source.get("encoding") or "utf-8"
    truncated = size > sum(len(line.encode(enc, "replace")) + 1 for line in body) + 1
    return {"source": source["id"], "host": host, "path": source["path"],
            "lines": body, "size": size, "truncated": truncated}
```

- 历史文件可能几十 ~ 几百 MB，`tail -n 500` 只回传最后 500 行，体量可控；
- 「看更早的内容」= 调大 `tail`（上限 5000）；整份下载放 P2；
- 空文件返回 `lines: []`，不报错。

### 6.5 全文检索实现

```python
REMOTE_GREP = r"""
set -u
FILE="$1"; PAT="$2"; MODE="$3"; IGN="$4"; BEFORE="$5"; AFTER="$6"; LIMIT="$7"; MAXB="$8"; LOCALE="${9:-}"
if [ ! -f "$FILE" ]; then echo "@@ERR 日志文件不存在：$FILE"; exit 3; fi
# Git Bash 的 GNU grep 3.0 在 C locale 下带 -i 会 abort；只在「本机 Windows + local」时传 C.UTF-8
[ -n "$LOCALE" ] && export LC_ALL="$LOCALE"
SIZE=$(wc -c < "$FILE" 2>/dev/null || echo 0)
echo "@@SIZE $SIZE"
set -- -n
if [ "$MODE" = "regex" ]; then set -- "$@" -E; else set -- "$@" -F; fi
[ "$IGN" = "1" ] && set -- "$@" -i
[ "$BEFORE" -gt 0 ] && set -- "$@" -B "$BEFORE"
[ "$AFTER" -gt 0 ] && set -- "$@" -A "$AFTER"
# 不用 timeout：Git Bash 里 Windows 的 timeout.exe 会抢先命中且参数不兼容。
# 超时由面板侧 subprocess timeout 兜底；grep -m 本身也会提前停止。
grep "$@" -m "$LIMIT" -e "$PAT" -- "$FILE" 2>&1 | head -c "$MAXB"
"""
```

Python 侧：

```python
def search_project_log(project, host, source, query, mode="fixed", ignore_case=True,
                       before=2, after=2, limit=500):
    cfg = log_cfg()
    args = [source["path"], query, mode, "1" if ignore_case else "0",
            str(before), str(after), str(limit), str(cfg["search_max_bytes"])]
    rc, out = run_remote_capture(None, project, host, REMOTE_GREP, args,
                                 timeout=cfg["search_timeout_seconds"] + 5,
                                 encoding=source.get("encoding") or "utf-8")
    # 说明：run_remote_capture 当前实现不使用 job 参数（只做 subprocess 调用），传 None 即可；
    # 若以后重构给它加了 job 依赖，这里需要改成一个轻量哑对象。
    ...
```

解析要点：

- 先摘掉 `@@SIZE n` 和 `@@ERR ...` 行；
- grep 输出：命中行 `行号:内容`，上下文行 `行号-内容`，组间 `--`；
- 用「pending 队列」收集 `-B` 行，遇到命中行时取最近 `before` 条作为 `before`；
  命中之后、下一条命中之前的 `-` 行作为 `after`（严格按行号比较，避免把下一条命中的前置上下文算错）；
- `matched` = 解析出的条数；`truncated` = 条数 ≥ limit 或 `len(out) >= search_max_bytes`；
- **不要依赖管道退出码判断有无命中**：`grep | head` 的 `$?` 是 `head` 的 0；统一靠 `@@ERR` 标记判断错误，
  输出为空即「无命中」。GNU grep 的 1（无命中）/2（错误）在这里都被管道吞掉，不影响解析。

> 为什么不用「下载整个文件到面板再搜」：日志动辄几百 MB，每次搜索都传一遍会拖死面板和 SSH；
> `grep -m` 在服务器本地扫盘，通常几十毫秒级。

### 6.6 路由挂载

在 `route_get()` 的项目路由区（`panel.py:4456` 附近）加：

```python
def _log_host(project, qs):
    host = (qs.get("host") or [""])[0] or (hosts_of(project) or ["localhost"])[0]
    if project.get("hosts") and host not in project["hosts"]:
        # 防止拿部署密钥去连任意主机（host 必须来自项目配置）
        raise ValueError("主机不在项目配置里：%s" % host)
    return host


def _log_source(project, qs, kind="any", live=False):
    """解析 host + source，返回 (host, source)。

    live=True：走 find_current_source，不列历史目录（实时流不该多等一次 SSH）。
    否则列目录（30s 缓存），以便解析历史文件 id。
    """
    host = _log_host(project, qs)
    source_id = (qs.get("source") or [""])[0]
    if live:
        return host, find_current_source(project, source_id)
    fresh = (qs.get("fresh") or [""])[0].lower() in ("1", "true", "yes")
    catalog = list_log_catalog(project, host, force=fresh)
    if not source_id:
        # 省略 source 时用第一个 current 源（不写死 "info"，项目可能自定义）
        source_id = (catalog["current"] or [{"id": "info"}])[0]["id"]
    src = find_log_source(project, source_id, catalog)
    if kind == "current" and src["kind"] != "current":
        raise ValueError("历史文件不支持实时流，请在「历史」页签查看")
    return host, src


def route_project_log(self, path, qs):
    """在 Handler.route_get() 的项目路由区调用；返回 True 表示已处理。"""
    m = re.match(r"^/api/projects/([^/]+)/log/sources$", path)
    if m:
        p = find_project(m.group(1))
        if not p:
            self._json({"error": "项目不存在"}, 404)
            return True
        try:
            self._json(list_log_catalog(p, _log_host(p, qs)))
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
        return True

    m = re.match(r"^/api/projects/([^/]+)/log/stream$", path)
    if m:
        p = find_project(m.group(1))
        if not p:
            self._json({"error": "项目不存在"}, 404)
            return True
        try:
            host, src = _log_source(p, qs, live=True)
            tail = max(1, min(int((qs.get("tail") or ["200"])[0]), 5000))
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
            return True
        self.stream_project_log(p, src, host, tail)
        return True

    m = re.match(r"^/api/projects/([^/]+)/log/read$", path)
    if m:
        p = find_project(m.group(1))
        if not p:
            self._json({"error": "项目不存在"}, 404)
            return True
        try:
            host, src = _log_source(p, qs)
            default_tail = str(log_cfg()["read_tail_lines"])
            lines = max(1, min(int((qs.get("tail") or [default_tail])[0]), 5000))
            self._json(read_log_tail(p, host, src, lines))
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
        return True

    m = re.match(r"^/api/projects/([^/]+)/log/search$", path)
    if m:
        p = find_project(m.group(1))
        if not p:
            self._json({"error": "项目不存在"}, 404)
            return True
        try:
            host, src = _log_source(p, qs)
            query = (qs.get("q") or [""])[0]
            if not query or len(query) > 200:
                raise ValueError("关键字长度必须在 1–200 之间")
            mode = (qs.get("mode") or ["fixed"])[0]
            if mode not in ("fixed", "regex"):
                raise ValueError("mode 只支持 fixed / regex")
            self._json(search_project_log(p, host, src, query, mode=mode))
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
        return True

    return False
```

在 `Handler.route_get()` 的最前面加一行：

```python
def route_get(self, path, qs):
    if self.route_project_log(path, qs):
        return
    # ... 原有路由
```

注意：

- `/log/sources` 默认走 30 秒缓存；页面「刷新」按钮带 `fresh=1` 强制重新列目录；
- 所有路由都必须在最后那个 `return self._json({"error": "not found"}, 404)` 之前；
- 现有代码都是显式正则，顺序按「越具体越靠前」即可（`/log/stream` 等不会被别的模式误匹配）。

### 6.7 全局状态与生命周期

```python
LOG_STREAM_LOCK = threading.Lock()
LOG_STREAMS = {}          # "pid|host|source" -> 连接数


def _acquire_log_stream(key, limit):
    with LOG_STREAM_LOCK:
        if sum(LOG_STREAMS.values()) >= limit:
            return False
        LOG_STREAMS[key] = LOG_STREAMS.get(key, 0) + 1
        return True


def _release_log_stream(key):
    with LOG_STREAM_LOCK:
        left = LOG_STREAMS.get(key, 0) - 1
        if left > 0:
            LOG_STREAMS[key] = left
        else:
            LOG_STREAMS.pop(key, None)
```

- 进程退出：`ThreadingHTTPServer.daemon_threads=True`（`panel.py:4942`）保证不阻塞退出；
  子进程在 `finally` 里 `terminate()`，SSH 断开会带走远端 `tail`。
- 面板重启：所有流自然断开，前端 EventSource 重连失败显示「面板已重启，点击重连」，不自动无限重试。
- 缓存失效：保存项目配置（`POST /api/projects`）后，清掉 `CATALOG_CACHE` 里该项目的所有条目，
  否则改了日志路径后最多 30 秒内仍返回旧历史列表。
- 缓存清理：每次 `list_log_catalog()` 顺手丢弃超过 `CATALOG_TTL` 的条目，避免项目/主机多时无限增长。

---

## 7. 前端实现

### 7.1 路由与导航

`App.tsx` 增加：

```tsx
<Route path="/logs" element={<LogsPage />} />
```

`app-shell.tsx` 的 `navigation` 增加一项（放在「最近活动」之后）：

```tsx
{ to: '/logs', label: '实时日志', icon: ScrollText },
```

### 7.2 页面结构（实时 / 历史两个页签）

```
┌──────────────────────────────────────────────────────────────────┐
│ 实时日志                                                          │
│ 看项目里配置的日志文件；历史页签看每个源的轮转目录。                  │
├──────────────────────────────────────────────────────────────────┤
│ [项目 ▼]   [ 实时 ] [ 历史 ]        ● 已连接 · 14:30:02 · 1,234 行 │
│                                                                  │
│ 实时页签： [日志源：info 日志（statistics-server-info.log） ▼] [主机 ▼] │
│ 历史页签： [源：全部 ▼] [文件名筛选 ______]                          │
│                                                                  │
│ [🔍 筛选当前缓冲 ________] [Aa] [仅显示命中|变暗非命中|关闭]         │
│                    [暂停滚动] [清空] [导出] [全文检索…] [停止]       │
├──────────────────────────────────────────────────────────────────┤
│ 14:29:59.812  INFO  ...                                           │
│ 14:30:01.033  ERROR ...   ← 命中词 <mark> 高亮                     │
│ ...                                                               │
├──────────────────────────────────────────────────────────────────┤
│ 缓冲 5,000 行（上限）· 已丢弃 128 行 · 自动跟随                    │
└──────────────────────────────────────────────────────────────────┘
```

「历史」页签按**源分组**展示（每个源的 `history_dir` 可能不同）：

```
┌────────────────────┬──────────────────────────────────────────────┐
│ 历史文件（12）       │ statistics-server-info-2026-12-10.0.log      │
│ [源：全部 ▼]         │ 18.4 MB · 修改于 2026-12-10 23:59 · 共 N 行   │
│ [文件名筛选 ______]  │ [读取行数 500 ▼] [搜索本文件…] [下载]          │
│                    │ ──────────────────────────────────────────── │
│ ▾ info 日志（6）     │ 2026-12-10 23:59:58.001  INFO ...             │
│   ▸ ...-12-10.0.log │ 2026-12-10 23:59:59.002  ERROR ...            │
│   ▸ ...-12-09.0.log │ ...                                           │
│ ▾ error 日志（6）    │                                               │
│   ▸ ...-error-12-10 │                                               │
│   ▸ ...-error-12-09 │                                               │
└────────────────────┴──────────────────────────────────────────────┘
```

空状态：

- 项目没有配置日志源 / 路径非法 → 「项目没有可用的日志源」+「去项目配置里设置」按钮；
- 某个源的历史目录不存在或没有权限 → 在该源分组下显示 `/log/sources` 返回的 `errors` 文案；
- 历史为空 → 「该源还没有轮转历史」；
- 当前文件不存在 → 实时页显示「等待文件创建」，历史列表正常展示。

### 7.3 组件拆分

| 文件 | 职责 |
| --- | --- |
| `pages/logs-page.tsx` | 页面骨架：项目选择、实时/历史页签、顶部工具栏、空状态 |
| `components/log-viewer.tsx` | 实时终端：行渲染、高亮、跟随/暂停、缓冲上限、导出 |
| `components/log-history-panel.tsx` | 历史文件列表（按源分组）+ 只读查看（读取行数、搜索本文件、下载） |
| `components/dialogs/log-search-dialog.tsx` | 全文检索表单 + 结果列表 + 上下文片段（接收任意 source） |
| `components/log-sources-editor.tsx` | 项目编辑弹窗里的「实时日志」小节：日志源表格 + 自动填充 + 校验 |
| `lib/log-utils.ts` | `escapeRegExp`、`highlightSegments`、`detectLevel`、`formatBytes`（可单测的纯函数） |

复用现有 UI：`Card`、`Select`、`Input`、`Button`、`Badge`、`Switch`、`Dialog`、`Spinner`；
深色终端样式参考 `log-drawer.tsx` 的 `bg-[#0b0f17]` / `font-mono text-[11.5px] leading-6`。

### 7.4 API 客户端新增

```ts
export function openLogStream(
  projectId: string,
  options: { source?: string; host?: string; tail?: number },
  handlers: LogStreamHandlers = {},
): EventSource {
  const params = new URLSearchParams();
  if (options.source) params.set('source', options.source);
  if (options.host) params.set('host', options.host);
  if (options.tail) params.set('tail', String(options.tail));
  const source = new EventSource(
    withToken(`/api/projects/${encodeURIComponent(projectId)}/log/stream?${params.toString()}`),
  );
  source.addEventListener('hello', (event) => {
    handlers.onHello?.(JSON.parse((event as MessageEvent<string>).data));
  });
  source.addEventListener('notice', (event) => {
    handlers.onNotice?.(JSON.parse((event as MessageEvent<string>).data));
  });
  source.addEventListener('end', (event) => {
    // 关不关流、要不要重连，交给页面按 reason 决定（timeout 重连，stopped 不重连）
    handlers.onEnd?.(JSON.parse((event as MessageEvent<string>).data));
  });
  source.onmessage = (event) => {
    try {
      const payload = JSON.parse(event.data) as LogStreamLine;
      if (typeof payload.line === 'string') handlers.onLine?.(payload);
    } catch { /* ignore malformed frame */ }
  };
  source.onerror = () => handlers.onError?.(new Error('日志流连接中断'));
  return source;
}

export async function searchProjectLog(
  projectId: string,
  options: { source?: string; host?: string; q: string; mode?: 'fixed' | 'regex';
             ignoreCase?: boolean; before?: number; after?: number; limit?: number },
  signal?: AbortSignal,
): Promise<LogSearchResponse> { /* GET /api/projects/<id>/log/search */ }

/** 列项目配置的日志源 + 各源历史文件；页面进入/刷新时调用。 */
export async function loadLogSources(
  projectId: string,
  options: { host?: string; fresh?: boolean } = {},
  signal?: AbortSignal,
): Promise<LogSourcesResponse> { /* GET /api/projects/<id>/log/sources */ }

/** 读某个日志文件末尾 N 行（历史文件主要用它）。 */
export async function readProjectLog(
  projectId: string,
  options: { source: string; host?: string; tail?: number },
  signal?: AbortSignal,
): Promise<LogReadResponse> { /* GET /api/projects/<id>/log/read */ }
```

### 7.5 实时缓冲与渲染性能（关键）

日志可能是每秒几千行，**不能每行一次 `setState`**：

```tsx
const pendingRef = useRef<string[]>([]);
const [lines, setLines] = useState<string[]>([]);

// onLine: 只进 ref，不触发渲染
onLine: (item) => {
  pendingRef.current.push(item.line);
  if (pendingRef.current.length > BUFFER_LIMIT) {
    pendingRef.current.splice(0, pendingRef.current.length - BUFFER_LIMIT);
  }
}

// 每 200ms 批量刷一次；组件卸载时清定时器
useEffect(() => {
  const timer = window.setInterval(() => {
    if (!pendingRef.current.length) return;
    const batch = pendingRef.current.splice(0);
    setLines((prev) => [...prev, ...batch].slice(-BUFFER_LIMIT));
  }, 200);
  return () => window.clearInterval(timer);
}, []);
```

- 缓冲上限默认 5000 行（`LOG_BUFFER_LIMIT`），超出丢弃最早的行，底部显示「已丢弃 N 行」；
- 行组件用 `memo`；容器加 `content-visibility: auto` 降低离屏行渲染成本；
- 若后续单页超过 1 万行再引入虚拟列表（react-window），本期不增加依赖。

### 7.6 跟随 / 暂停 / 过滤 / 高亮

- **跟随**：`follow=true` 时每个渲染批次后 `scrollTop = scrollHeight`；用户手动向上滚动超过 40px
  自动把 `follow` 置 false（显示「跟随最新」按钮）；「暂停滚动」只是冻结视图，流仍在收。
- **过滤模式**：
  - `off`：全部显示；
  - `dim`：非命中行 `opacity-35`，命中行正常（推荐默认，保留上下文）；
  - `only`：只渲染命中行（行数少时好用）。
- **高亮**：`escapeRegExp(keyword)` → `new RegExp(..., 'gi')` → `split` 成片段，
  命中片段包 `<mark className="bg-amber-300/30 text-amber-100 rounded px-0.5">`。
- **级别快捷过滤器**：`ERROR|WARN|INFO|DEBUG` 四个 chip，等价于把关键字设为 `\b(ERROR|WARN)\b`
  （正则模式，纯前端）；与关键字互斥，点「全部」清空。
- **大小写**：`Aa` 开关，默认不敏感。

> 注意：前端筛选**只作用于已收到的缓冲**（最多 5000 行），不是整个文件。UI 文案必须写清楚，
> 否则用户会以为「搜不到 = 日志里没有」。整文件搜索统一走「全文检索」弹窗。

### 7.7 全文检索弹窗

- **搜索目标 = 当前页签选中的日志文件**：实时页签搜当前源文件；历史页签搜选中的归档文件；
  弹窗标题显示文件名，避免搜错对象；
- 表单：关键字、模式（固定串/正则）、忽略大小写、上下文行数（0–10）、上限（100/500/1000）；
- 搜索中显示 `Spinner`；结果头部显示「12 条 · 扫描 8.4 MB · 84 ms · 已截断」；
- 结果列表：行号（等宽）+ 命中行（高亮）+ 前后上下文（灰色小字）；
- 空结果：「未找到匹配；若日志很大，可能是匹配超过上限，请加长关键字」；
- 错误（文件不存在/SSH 失败）直接展示后端 `error`；
- 点击某条结果：实时页签里若该行还在缓冲中，滚动定位并闪烁 1 秒；否则展开上下文只读查看；
- 每次搜索用 `AbortController`，切换项目/文件/关闭弹窗时取消。

### 7.8 状态机

实时页签：

```
idle ──选项目/源──► connecting ──hello──► streaming ──用户停止──► stopped
                         │                    │
                         │ error              ├─ 网络断 ─► reconnecting（3s 后重连，最多 5 次）
                         ▼                    └─ end(timeout) ─► 自动重连
                       error（显示原因 + 重试按钮）
```

历史页签：

```
idle ──选文件──► loading（/log/read） ──► ready
                        │
                        └─ error（文件不存在/无权限，显示重试）
```

- 切换项目/源/主机：先 `source.close()`，清空缓冲，再建新流；
- 同一页面同时只保留一条 EventSource（HTTP/1.1 浏览器同域连接数有限，别开一堆）；
- `end` 事件按 `reason` 处理：`timeout` → 3 秒后自动重连；`eof` → 显示「日志文件已结束」+ 重试按钮；
  用户点「停止」→ `reason=stopped`，不重连；
- 重连时服务端会重新 `tail -n 200`，可能出现重复行：前端在 `hello` 事件里插入一条
  `── 重新连接 14:35:02 ──` 分隔，不做去重（日志重复比丢行可接受）。

---

## 8. 改动清单

### 8.1 后端（`panel/panel.py`）

| 位置 | 改动 | 估算 |
| --- | --- | --- |
| 文件头 import（L21–42） | 增加 `queue`、`uuid`、`fnmatch`（`fnmatch` 已在 L23，确认即可） | +2 行 |
| `DEFAULT_CONFIG`（L92） | 增加 `"logs": {...}` 默认参数 | +14 行 |
| `normalize_project()`（L719，函数末尾 remote_root 计算之后） | `log_sources` 归一化：占位展开、id 去重、`history_glob` 兜底、绝对路径校验 | +25 行 |
| `validate_project()`（L877） | 调 `validate_log_sources()`：路径绝对、glob 不含 `/`、id 合法且唯一，非法返回 400 | +4 行 |
| `POST /api/projects` 保存分支（L4708 附近） | `log_sources` 缺省时沿用旧项目的配置（避免老前端/脚本编辑项目把日志配置冲掉）；保存成功后清 `CATALOG_CACHE` 里该项目的条目 | +12 行 |
| 新增「实时日志」区块（建议放在 `run_remote_capture` 之后，L2020 附近） | `_expand_log_path` / `_default_log_sources` / `log_source_configs` / `log_catalog_of` / `_parse_listings` / `find_log_source` / `find_current_source` / `validate_log_sources` / `list_log_catalog` / `REMOTE_LS` / `REMOTE_TAIL` / `REMOTE_READ` / `REMOTE_GREP` / `spawn_log_tail` / `read_log_tail` / `search_project_log` / `LOG_STREAMS` / `CATALOG_CACHE` | +350 行 |
| `run_remote_capture()`（L1998） | 加可选 `encoding="utf-8"` 参数（默认值保持原行为），供日志读取/检索按源编码解码 | +3 行 |
| `Handler.route_get()`（L4305，项目路由区 L4456 后） | `/log/sources`、`/log/stream`、`/log/read`、`/log/search` 四条路由 | +60 行 |
| `Handler` 新增 `stream_project_log()` / `_sse_write()`（`stream_sse` 旁，L4770） | SSE 流处理 | +80 行 |
| `public_project()`（L4809） | 返回 `log_sources` 原样（供编辑弹窗回显，保留 `{root}`/`{id}` 占位） | +4 行 |

### 8.2 前端

| 文件 | 改动 |
| --- | --- |
| `panel/frontend/src/lib/types.ts` | `Project.log_sources` + §4.6 新类型（`LogSourceConfig` / `LogSource` / `LogSourcesResponse` / `LogReadResponse`） |
| `panel/frontend/src/lib/api.ts` | `openLogStream` / `loadLogSources` / `readProjectLog` / `searchProjectLog` |
| `panel/frontend/src/lib/log-utils.ts` | 新增纯函数：转义、高亮切片、级别识别、字节格式化 |
| `panel/frontend/src/pages/logs-page.tsx` | 新增页面（实时/历史页签） |
| `panel/frontend/src/components/log-viewer.tsx` | 新增实时终端组件 |
| `panel/frontend/src/components/log-history-panel.tsx` | 新增历史文件列表（按源分组）+ 只读查看组件 |
| `panel/frontend/src/components/dialogs/log-search-dialog.tsx` | 新增检索弹窗（接收任意 source） |
| `panel/frontend/src/components/log-sources-editor.tsx` | 新增「日志源」编辑器（项目弹窗里用） |
| `panel/frontend/src/App.tsx` | 加 `/logs` 路由 |
| `panel/frontend/src/components/app-shell.tsx` | 加导航项（`ScrollText` 图标） |
| `panel/frontend/src/components/dialogs/project-dialog.tsx` | **P1**：新增「实时日志」小节（日志源表格：名称/路径/历史目录/通配/编码 + 自动填充 + 校验） |

### 8.3 配置与文档

| 文件 | 改动 |
| --- | --- |
| `panel/projects.example.json` | 增加 `log_sources` 示例（statistics-server 的 info/error + 历史目录/通配） |
| `panel/README.md` | 新章节「实时日志」：每个服务怎么配日志源、`{root}`/`{id}` 占位、历史目录与通配、常见问题（轮转/GBK/权限） |
| `docs/runbook.md` | 「看日志」段落加面板入口（现在只有 `tail -f`） |
| `README.md` | 面板特性列表加一条 |

### 8.4 测试

`panel/test_panel.py` 新增 `LiveLogTests`：

1. `_expand_log_path()`：`{root}` / `{id}` 替换、反斜杠统一；
2. `_default_log_sources()`：`statistics-server` → `{root}/logs/statistics-server-info.log`、历史目录 `{root}/logs/info`、通配 `statistics-server-info-*.log`；
3. `log_source_configs()`：显式配置优先、id 去重、缺失 `history_glob` 的兜底、非法路径跳过、`max_history_files` 覆盖；
4. `log_catalog_of()`：current 数量 = 配置源数；历史按各源 `history_glob` 过滤、排除当前文件名、按 mtime 倒序、按源截断；
5. `_parse_listings()`：`@@DIR` / `@@ERR` 分段解析正确；
6. `find_log_source()`：未知 id 抛错；`kind=history` 不能被当作实时源；
7. `list_log_catalog()`：mock `run_remote_capture` 返回某个源 `@@ERR 日志目录不存在` 时，该源进入 `errors` 且其余源正常；
8. 命令构造：`spawn_log_tail` 的 argv 里路径含空格/中文/引号时不出现拼接错误（mock `Popen`）；
9. `REMOTE_GREP` 参数注入：`query = "x; rm -rf /"` 时，mock 的 argv 中它只出现在 `-e` 后面；
10. SSE 帧格式：用 `io.BytesIO` 模拟 `wfile`，喂 2 行 + `None`，断言 `data: {...}` 与 `event: end`；
11. `read_log_tail()`：解析 `@@SIZE` + 末尾行；`@@ERR` 转为 ValueError；空文件返回空数组；
12. `search_project_log` 解析：构造带 `-B/-A` 的 grep 输出，断言 `before/after/line` 正确；
13. 路由：用现有 `http.client` 冒烟测试 400/404/429（可 mock `spawn_log_tail` / `run_remote_capture`）。

前端：`pnpm typecheck && pnpm build`；手工验收清单见 §13。

---

## 9. 安全与边界

| 风险 | 处置 |
| --- | --- |
| 命令注入 | 用户输入只作为 `bash -s --` 的 argv；脚本内用 `grep -e "$PAT"`；**任何地方不拼字符串**；`mode` 只接受固定枚举 |
| 任意文件读取 | API 只收 `source` id；路径来自项目 `log_sources`（面板保存时校验绝对路径）；不提供 `path` 参数 |
| 历史文件名穿越 | 历史文件名只取远端 `find` 的 basename；拒绝含 `/`、`.`、`..`；拼回配置目录后再校验前缀 |
| SSH 跳板/SSRF | `host` 必须在 `project.hosts` 里（P1 就做）；不允许用部署密钥连配置外主机 |
| Token 泄露 | SSE 与现有 `/api/jobs/<id>/sse` 一致用 query token；面板默认 `bind=127.0.0.1`；如需公网访问，建议反代 + HTTPS + 强 token |
| 资源耗尽 | `max_streams=5`；`max_stream_minutes=60`；`max_line_bytes=8KB`；搜索 `-m` + `head -c 5MB` + Python 侧 subprocess 超时 |
| 日志含敏感信息 | 日志内容只在浏览器内存中；不写 `data/logs`、不写面板日志；搜索关键字不落盘 |
| 日志文件权限 | 用项目现有 SSH 用户（`deployer`）读取；读不到时 `notice` 提示「Permission denied」，不重试轰炸 |
| 日志轮转 | `tail -F`；轮转后自动跟随新 inode；若老 `tail` 不支持 `-F`，前端会看到 EOF → 自动重连 |
| 编码 | `source.encoding` 可配；默认 UTF-8 + `errors=replace`，不会因坏字节中断 |
| 超长行/二进制 | 单行截断 8KB；NUL 字符替换为 `�`（或直接过滤） |
| 多标签页 | 每个标签页一条流；超过 5 条返回 429，页面提示先关其他标签页 |
| 代理超时 | SSE 心跳 15s；nginx 需 `proxy_buffering off; proxy_read_timeout 3600s;`（写进 README） |

---

## 10. 测试方案

### 10.1 自动化

```bash
cd panel
python -m unittest -v test_panel.py

cd frontend
pnpm typecheck
pnpm build
```

### 10.2 本地联调（不碰服务器）

`transport: "local"` 的项目指向本机文件即可测完整链路：

```json
{
  "id": "statistics-server",
  "transport": "local",
  "remote_root": "/tmp/statistics-server",
  "log_sources": [
    {
      "id": "info",
      "name": "info 日志",
      "path": "{root}/logs/{id}-info.log",
      "history_dir": "{root}/logs/info",
      "history_glob": "{id}-info-*.log"
    },
    {
      "id": "error",
      "name": "error 日志",
      "path": "{root}/logs/{id}-error.log",
      "history_dir": "{root}/logs/error",
      "history_glob": "{id}-error-*.log"
    }
  ]
}
```

```bash
mkdir -p /tmp/statistics-server/logs/info /tmp/statistics-server/logs/error
touch /tmp/statistics-server/logs/statistics-server-info.log \
      /tmp/statistics-server/logs/statistics-server-error.log
# 造两个历史文件（和线上同样的命名：<服务>-info-<日期>.<序号>.log）
echo "2026-12-10 10:00:00 ERROR old boom" \
  > /tmp/statistics-server/logs/info/statistics-server-info-2026-12-10.0.log
echo "2026-12-10 11:00:00 ERROR old error" \
  > /tmp/statistics-server/logs/error/statistics-server-error-2026-12-10.0.log
# 另开终端持续写 info + error
while true; do
  echo "$(date '+%F %T') INFO tick" >> /tmp/statistics-server/logs/statistics-server-info.log
  echo "$(date '+%F %T') ERROR boom" >> /tmp/statistics-server/logs/statistics-server-error.log
  sleep 1
done
```

页面应每秒各出现一行；`mv statistics-server-info.log statistics-server-info-2026-12-11.0.log && touch statistics-server-info.log`
后继续写，验证 `-F` 跟随；刷新后新归档出现在「历史」的 info 分组里，可点开查看末尾 500 行。

### 10.3 手工验收清单

- [ ] 项目弹窗里能在「实时日志」小节增删/编辑日志源，保存后 `/log/sources` 立即按新配置返回
- [ ] 不配置 `log_sources` 的新项目，按项目 ID 自动得到 info/error 两行（statistics-server 示例路径正确）
- [ ] 选项目 → 日志源下拉显示配置的源（名称 + 文件名）；默认第一个源最近 200 行
- [ ] 新增一行日志，1 秒内滚动出现（info 与 error 各测一次）
- [ ] 「历史」页签按源分组，列出 `statistics-server-info-2026-12-10.0.log` 这类文件，按时间倒序
- [ ] 某个源的历史目录不存在时，只在该源分组下提示错误，其他源正常
- [ ] 点历史文件 → 显示末尾 500 行，大小/修改时间正确；调大读取行数生效
- [ ] 历史文件不能开实时流（请求返回 400，UI 不展示「实时」按钮）
- [ ] 关键字 `ERROR` → `dim` 模式：其他行变暗、命中高亮；`only` 模式只剩命中行
- [ ] 大小写开关、级别 chip 生效
- [ ] 上滚后自动取消跟随；「跟随最新」回到底部
- [ ] 「暂停滚动」后画面不动，恢复后一次性补上积压
- [ ] 全文检索：当前源文件、历史文件各搜一次；返回行号 + 上下文
- [ ] 搜索 `x; rm -rf /`：正常当作字符串，无命令执行、无 500
- [ ] 切项目/切文件/关页面：旧流关闭（`ps -ef | grep tail` 无残留）
- [ ] 第 6 个标签页提示「流太多」
- [ ] 当前文件不存在：显示等待创建；历史目录不存在：显示目录不存在，不报红屏
- [ ] `logrotate` 轮转后：当前流继续出日志，新归档出现在「历史」列表（刷新后）
- [ ] GBK 日志（`log_sources[].encoding: "gbk"`）中文不乱码
- [ ] 面板重启后，页面提示重连并可恢复

---

## 11. 分阶段实施

| 阶段 | 内容 | 交付 | 工作量 |
| --- | --- | --- | --- |
| **P1 MVP** | 每项目 `log_sources`（面板「实时日志」小节可增删改）、按项目 ID 自动填充、`/log/sources`（按源列历史）、`/log/stream`（当前源实时）、`/log/read`（历史只读）、`/log/search`（固定串，选中文件）、前端实时/历史两个页签 + 检索弹窗 + 客户端筛选/高亮 | **每服务自己的日志：实时看 + 看历史 + 关键字查找**（核心诉求） | 后端 2.5 天 + 前端 2.5 天 + 测试 0.5 天 |
| **P2 完整** | 搜索增强（正则/上下文行数/上限）、下载、GBK/编码、主机切换、「测试」按钮（保存后探测当前文件/历史数量） | 完整功能 | 后端 1 天 + 前端 1.5 天 + 测试 0.5 天 |
| **P3 增强** | 历史文件跨文件搜索、按日期范围搜索、ANSI 颜色、`journal` 源、多主机 tab、保存常用搜索 | 体验优化 | 按需 |

建议 **P1 先合**，用一周真实日志验证 `tail -F` 在目标机（含 logrotate）与历史文件列举的行为，再做 P2 的搜索增强（正则/上下文/上限）；
避免一次性改太多，出问题难定位。

---

## 12. 风险与备选

| 风险 | 影响 | 备选 |
| --- | --- | --- |
| 目标机 `tail` 不支持 `-F`（极老 BusyBox） | 轮转后断流 | 检测后改用 `-f`；或前端 `end` 自动重连（重新打开文件） |
| 目标机 `find` 不支持 `-printf`（BusyBox） | 历史列表为空 | 改用 `ls -l --time-style=+%s` + `awk` 解析，或 `stat` 循环 |
| 历史文件被压缩（`.log.gz`） | `tail`/`grep` 读到二进制 | 本期不支持；P3 用 `zcat`/`zgrep` 分支处理 |
| 服务命名差异大（大小写、日期格式） | 默认推导不命中 | 全部通过面板配置 `log_sources` 解决，不需要改代码 |
| SSH 连接数限制（`MaxSessions`） | 打不开新流 | 每项目复用一条 SSH？本期不做；限制 `max_streams` 并提示 |
| 日志太大，grep 慢 | 检索超时 | `-m` + `head -c` + Python 侧 subprocess 超时；提示「缩小关键字」；P3 支持按时间范围 |
| 浏览器渲染卡顿 | 页面无响应 | 200ms 批量更新 + 5000 行上限；P3 上虚拟列表 |
| SSE 被反向代理缓冲 | 看起来不实时 | `X-Accel-Buffering: no` + README 的 nginx 配置 |
| 多实例面板同时流同一文件 | 无冲突（只读） | 无需处理 |

---

## 13. 附录

### 13.1 nginx 反代配置（公网访问时）

```nginx
location /api/projects/ {
    proxy_pass http://127.0.0.1:8770;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_buffering off;          # SSE 必须
    proxy_cache off;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
}
```

### 13.2 关键代码位置速查

| 想改什么 | 去哪 |
| --- | --- |
| 加日志配置 | `panel.py:719` `normalize_project()` + `panel.py:877` `validate_project()` + `panel.py:92` `DEFAULT_CONFIG`；前端 `project-dialog.tsx` 的「实时日志」小节 |
| 改 SSH 连接参数 | `panel.py:1048` `ssh_prefix()` |
| 改远端脚本 | 本方案 §6.2 / §6.4 / §6.5，新常量放在 `run_remote_capture` 后 |
| 改 SSE 帧格式 | `panel.py:4770` `stream_sse()` 参考；新 `stream_project_log()` |
| 前端流封装 | `panel/frontend/src/lib/api.ts:528` `openJobStream()` |
| 终端样式 | `panel/frontend/src/components/log-drawer.tsx` |
| 导航/路由 | `app-shell.tsx:24` / `App.tsx:24` |

### 13.3 一句话总结

**每个服务在项目里配置自己的日志源（当前文件 + 历史目录 + 历史通配）：
实时看用 `tail -F` + SSE，历史用目录列举 + 读末尾 N 行，整文件搜用远端 `grep -m`；
路径只从项目配置来、参数只走 argv，前端用 200ms 批量渲染 + 5000 行缓冲兜住性能。**

---

## 14. 落地记录（P1，2026-12-11）

### 14.1 已完成

后端 `panel/panel.py`：

- `DEFAULT_CONFIG["logs"]` 全局参数 + `log_cfg()` 钳制；
- 日志源解析：`_expand_log_path` / `_default_log_sources` / `log_source_configs` / `validate_log_sources`；
- 历史列举：`REMOTE_LS`（一次 SSH 列完所有源）+ `_parse_listings` + `log_catalog_of` + `list_log_catalog`（30s 缓存）；
- 实时流：`REMOTE_TAIL` + `spawn_log_tail` + `Handler.stream_project_log`（SSE hello / notice / stream_error / end）；
- 读取与检索：`REMOTE_READ` / `read_log_tail`、`REMOTE_GREP` / `search_project_log`；
- 接口：`/log/sources`、`/log/stream`、`/log/read`、`/log/search`；
- 项目保存：`validate_project()` 调 `validate_log_sources()`；缺省 `log_sources` 沿用旧配置；保存后清目录缓存；
- `run_remote_capture()` 支持 `encoding=`，供 GBK 日志读取/检索；
- 资源限制：最多 5 条流、单条 60 分钟、8KB 单行、5000 行队列/缓冲、搜索 `-m` + `head -c` + Python 超时。

前端：

- `pages/logs-page.tsx`：项目/主机选择、实时/历史页签、刷新日志列表；
- `components/log-viewer.tsx`：SSE 实时终端、跟随/暂停、清空、导出、筛选/高亮、变暗/仅命中；
- `components/log-history-panel.tsx`：按源分组的历史文件、末尾 N 行读取、搜索入口；
- `components/dialogs/log-search-dialog.tsx`：固定串/正则、大小写、上下文行数、命中/上下文展示；
- `components/log-sources-editor.tsx`：项目弹窗「日志」页签里的日志源表格；
- `lib/log-utils.ts`、`lib/types.ts`、`lib/api.ts`、`App.tsx`、`app-shell.tsx`、`project-dialog.tsx`。

### 14.2 与方案的差异（实现时踩到的真实问题）

| 问题 | 处理 |
| --- | --- |
| 后端改了代码但页面仍报 `not found` | Python 面板不会热加载：必须用 `stop-panel` + `start-panel` 重启进程；前端已把 404 提示改成「面板后端可能还是旧进程」 |
| Git Bash 里 `command -v timeout` 命中 Windows 的 `timeout.exe`，参数不兼容、grep 不执行 | 去掉 `timeout` 命令，改用 `grep -m` + `head -c` + Python `subprocess` 超时 |
| Git Bash 的 GNU grep 3.0 在 C locale 下带 `-i` 会 abort（exit 134/1536） | 仅「本机 Windows + local 模式」给搜索脚本传 `LC_ALL=C.UTF-8`；远端 Linux 不动服务器 locale |
| **Windows 文本模式把 SSH stdin 的 `\n` 写成 `\r\n`**，远端 bash 报 `$'\r'`，`tail` 实际没启动 | `proc.stdin.reconfigure(newline="\n")` 后再写脚本 |
| OpenSSH 10 的「后量子告警」混进 SSE 日志流 | `pump()` 里用 `is_ssh_noise()` 过滤，和面板其它路径一致 |
| SSE 命名事件用 `error` 会和 EventSource 原生 `onerror` 混淆 | 服务端致命错误改用 `event: stream_error` |
| 历史文件 ID 截断可能撞车 | 超长名保留 48 字符前缀 + sha1 前 8 位 |
| `log_sources` 缺省 vs 显式 `[]` | 缺省/null = 按项目 ID 推导；`[]` = 明确不要日志源 |
| grep 正则非法时只输出错误行，容易被当成 0 命中 | 搜索结果无命中且首行是 `grep:` 时转 400 |
| `find` 的权限/`-printf` 报错混进文件列表 | `_parse_listings` 把 `find:` / `Permission denied` 收进该源 `errors` |
| `run_remote_capture` 原本硬编码 UTF-8 | 增加 `encoding` 参数（默认 utf-8，保持老行为） |

### 14.3 验证结果

- 后端：`python -m unittest test_panel` → **210 tests OK**（新增 17 个实时日志用例）；
- 前端：`tsc -b --pretty false` 通过；`vite build` 成功输出到 `panel/static/`；
- 本地 HTTP 冒烟：`/log/sources` 返回 current/history、`/log/read` 读末尾、`/log/search` 返回行号+上下文、`/log/stream` 收到 hello 与日志行；
- 页面冒烟：headless Edge 渲染 `#/logs`（注入假 EventSource）通过，页面出现项目/日志源/实时终端/历史页签/筛选/检索按钮，伪造的 `ERROR smoke boom` 正确着色；
- 真实服务器（2026-12-11）：
  - `statistics-server`（10.0.2.12）：自动推导的 info/error 路径正确，`/log/sources` 返回 2 个当前源 + 39 个历史文件；
  - `video3g`（10.0.2.11，Tomcat）：配置为 `.../logs/catalina.out` + 历史 `catalina.*.log`，SSE 实时行、末尾读取、`ERROR` 检索均验证通过；
  - 实际重启进程后确认新路由生效（旧进程会返回 `not found`）。

### 14.4 尚未验证 / 后续

- **真实 SSH 目标机**上的 `tail -F` 跨 logrotate、BusyBox `find` 兼容性：需要一台可连的服务器实测；
- GBK 日志的端到端验证（代码已按 `encoding` 解码，但本地演示只用 UTF-8）；
- P2：下载整份日志、历史「测试」按钮、按时间范围搜索；
- P3：跨历史文件搜索、虚拟列表、ANSI 颜色、journalctl 源。
