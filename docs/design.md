# 运维部署流水线 · 设计说明

日期：2026-12-07
状态：现行（覆盖面板极简路径与服务器脚本路径）

## 1. 意图（为什么做这件事）

现在每改一次代码，更新服务器上的包都要人手动打包、上传、解压、重启。想让这件事自动化，人力只负责验收。

真正的目标不是「自动化」，而是**敢自动化**：失败时能停住、能回滚、能看到为什么挂。

## 2. 两条部署路径

仓库里同时存在两套实现。它们解决的问题相同，但复杂度与适用场景不同，**不要混着理解**。

| | **面板极简路径** | **服务器脚本路径** |
|---|---|---|
| 入口 | `panel/panel.py` + 浏览器 | `ci/` / `local/` / `selfhost/` → `server/deploy.sh` |
| 服务器初始化 | **不需要**（不装 systemd / sudoers / 用户） | `server/install-server.sh` 一次性初始化 |
| 服务器布局 | `app/`、`bak/app/`、`bak/war/`、`temp/` | `releases/`、`current` 软链、`shared/`、`.state/` |
| 版本切换 | 整目录：旧 `app/` → `bak/app/<ts>`，新包解压到 `app/` | 原子软链：临时软链 + `rename(2)` |
| 进程托管 | 启动脚本 `program.sh start/stop` 或 `exec_start`；Tomcat 用 `tc-restart.sh` | systemd 单元 `Restart=on-failure` |
| 健康检查 | 面板驱动：`http` / `cmd` / `port` / `process`，失败自动回滚 | `healthcheck.sh` + `HEALTH_RETRIES × HEALTH_INTERVAL` |
| 失败处理 | 启动脚本失败 或 健康检查失败 → 还原 `bak/app/<ts>` 目录 | 健康检查失败 → 切回上一版 + 重启 |
| 适合 | 日常多项目、快速发布、服务器不想做初始化 | CI 触发、需要 systemd / 健康检查 / 严格回滚 |

> 面板不是 `server/deploy.sh` 的 UI。它内嵌自己的远端脚本，走 `app/` + `bak/` 的极简流程。

## 3. 面板极简路径

### 3.1 组件

```
浏览器（HTML/CSS/原生 JS + SSE）
        │ HTTP / SSE
        ▼
panel.py（Python 3 标准库）
  ├─ HTTP 服务：ThreadingHTTPServer
  ├─ 作业调度：Job + 线程 + 按项目锁
  ├─ 打包器：tarfile + hashlib
  ├─ 传输器：subprocess 调 ssh（脚本 stdin，参数 argv）
  └─ 状态：projects.json + data/history.jsonl + data/pkg/
        │ SSH 单通道
        ▼
目标服务器：bash + tar + mktemp
```

### 3.2 服务器目录

```
<remote_root>/
├── temp/                    上传包 + 解压暂存（结束后清理）
├── bak/
│   ├── app/<时间戳>/         上一版完整产物（回滚用）
│   └── war/<时间戳>/         旧 Tomcat war（仅 war 模式）
└── app/                     当前版本产物
```

### 3.3 一次发布的步骤

1. 面板创建 Job，按项目加锁（同一项目不并发）。
2. 在 `workdir` 执行构建命令：项目 `build_cmd` → 全局 `default_build_cmd` → 都不填则跳过。
3. 收集产物：文件 / 目录 / glob；Tomcat 模式自动挑目录里最新的 `.war`。
4. 确定性打包：`app/` + `.deploy-manifest.json`，uid/gid 归零、mtime 固定、条目排序。
5. 版本号 = 北京时间戳（`YYYYMMDD-HHMMSS`）+ git commit（无 git 用内容摘要前 7 位）；包名 `<项目>-<版本>.tar.gz`。
6. 通过 SSH 把包上传到 `ROOT/temp/`，双端 sha256 比对（失败重试 3 次）。
7. 远端脚本：执行停止命令（可选）→ `app` 移入 `bak/app/<ts>` → 解压到 `temp/unpack.*` → 移入 `app/` → 补执行位 → 执行启动脚本。
8. 健康检查（`health_method` = `http` / `cmd` / `port` / `process`）：按 `health_retries × health_interval` 轮询；
   通过才算发布成功。`health_gate` 打开时（默认）不通过 → 还原 `bak/app/<ts>` + 重启 → 回滚后复探 → 本次发布失败。
   项目总开关 `health_enabled=false` 时不探测、不做门禁；什么都没配 = 跳过（只记录「未配置」）。
9. 成功：清理旧备份（保留 `keep_releases` 个）、删临时包、向 `data/history.jsonl` 追加记录。
10. 失败：启动脚本非 0，或健康检查不通过且无备份可回滚 → 任务失败并保留日志。

### 3.4 启动方式

| 方式 | 配置 | 实际执行 |
|---|---|---|
| 启动脚本（推荐） | `service_script: "program.sh"`，可选 `service_start` / `service_stop` | 部署前 `./program.sh stop`，解压后 `./program.sh start` |
| 启动命令 | `exec_start: "sh bin/startup.sh"` | 在 `{root}/app`（可用 `exec_cwd` 覆盖）执行 |
| Tomcat | `deploy_mode: "tomcat"` + `tomcat_home` | 自动安装 `ROOT/bin/tc-restart.sh`，替换 `webapps` 里的 war 后重启 |

### 3.5 本地状态与持久化

| 数据 | 文件 | 说明 |
|---|---|---|
| 项目 / 构建设置 / SSH 密钥登记 / 最近部署 | `panel/projects.json` | 每次保存用 `.tmp` + `os.replace` 原子替换 |
| 发布与回滚历史 | `panel/data/history.jsonl` | 每次成功发布 / 回滚追加一行 JSON |
| 构建产物包 | `panel/data/pkg/*.tar.gz` | 按 `retention.keep_pkg_days` 天 + 每项目保底 `keep_pkg_copies` 个自动清理；历史详情会显示「已清理」 |
| 作业输出（构建 / 部署全过程） | `panel/data/logs/<作业 id>.log` + `.json` | 每行带北京时间时分秒；留最近 200 个，单个超 4 MB 停止追加；历史详情「查看日志」可回看 |
| 运行中的作业 / 排队状态 / SSE 流 | 内存 `JOBS` | 面板重启即丢失；发布中途重启会中断任务（已产出的日志仍在 `data/logs/`） |

> **记录保留**：`data/logs/` 与 `data/history.jsonl` 默认只留最近 7 天（`retention.days`，0 = 不清理）；
> 构建包 `data/pkg/` 默认超过 7 天删、但每个项目最新 3 个永远保留（`keep_pkg_days` / `keep_pkg_copies`）。
> 面板启动时清一次、之后每 6 小时清一次，也可在「构建环境 → 记录保留」立即清理。

> `projects.json` 和 `data/` 都在 `.gitignore` 中：本机重启保留，换机器或重新 clone 不保留。
> 备份 / 迁移面板时复制 `panel/projects.json`、`panel/data/`、`.ssh-deploy/`。

### 3.6 数据边界

- 发布只替换 `app/` 目录，**不迁移数据库**，也不挂载 `shared/`。
- 上传文件、日志、内嵌数据库等应放在 `app/` 之外（独立目录或外部服务）。
- 回滚只回代码；新版本已写入的不兼容数据需要人工处理。

## 4. 服务器脚本路径

### 4.1 组件

- `server/install-server.sh`：创建 `deployer` 用户、目录树、sudoers、systemd 单元。
- `server/deploy.sh`：校验包 → 解压到 `releases/<时间戳>-<sha7>/` → 挂载 `shared/{config,logs,uploads,data}` → 原子切换 `current` → `systemctl restart` → `healthcheck.sh` → 失败切回上一版。
- `server/rollback.sh`：按 `previous` 或指定版本切换 `current`。
- `server/healthcheck.sh`：HTTP 轮询或命令退出码。

### 4.2 目录

```
<APP_ROOT>/
├── releases/
│   ├── <时间戳>-<sha7>/        每次发布一个完整目录（不可变）
│   └── .incoming/              上传暂存
├── current -> releases/...     唯一会变的软链
├── shared/{config,logs,uploads,data}
├── .state/{previous,last_good,history.tsv,deploy.lock}
└── bin/{deploy.sh,rollback.sh,healthcheck.sh}
```

### 4.3 与面板路径的关键差异

- 有 `shared/` 跨版本目录：配置 / 日志 / 上传 / 数据可以软链进每个 release。
- 有真正原子切换：`ln -s tmp + mv -Tf`，不存在 `current` 短暂缺失窗口。
- 有健康检查门禁：检查不过 = 没发布，自动回滚并重启。
- 需要 systemd 与受限 sudoers，服务器必须做一次性初始化。

## 5. 关键决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 构建在哪 | 面板 / CI / 本机 | 服务器不装 JDK/Node/编译工具链，攻击面小 |
| 产物怎么传 | tar.gz + SSH，传完校验 sha256 | 一次传输，校验能抓住截断/磁盘满/换包 |
| 包结构 | 固定 `app/` + `.deploy-manifest.json` | 部署布局恒定，版本可追溯 |
| 面板版本切换 | 整目录备份 + 解压 | 服务器零初始化，逻辑最少；接受短暂重启窗口 |
| 服务器脚本版本切换 | `releases/` + `current` 软链 | 蓝绿式并存，回滚 = 改指针，秒级 |
| 服务托管 | 面板用启动脚本；服务器脚本用 systemd | 面板不碰系统配置；CI 场景需要开机自启/日志 |
| 认证 | SSH 公钥 + 受限 sudoers（仅服务器脚本路径） | CI 只有「能部署这个服务」的权限 |
| 状态 | 文件系统，无数据库 | 面板用 JSON/JSONL；服务器脚本用 `.state/` |

## 6. 非目标（第一版刻意不做）

- 不做多服务器集群 / 负载均衡下的灰度发布。
- 不做 K8s。
- 不做数据库迁移编排（面板和服务器脚本都只保证留了操作边界）。
- 不做代码扫描、单测门禁之外的质量体系（单测由项目已有命令承担）。
- 面板不安装服务器环境、不托管进程（进程由启动脚本/Tomcat 管）。
  健康检查是面板自己探的：`http`（URL）/ `cmd`（命令退出码）/ `port`（TCP）/ `process`（pgrep），
  非 web 项目用后三种，通过 `health_gate` 决定失败是否自动回滚；
  项目级的 `health_enabled` 总开关关掉后不探测、不做门禁（卡片显示「检查已关闭」）。

## 7. 安全边界

### 面板路径

- 默认只监听 `127.0.0.1`；对外开先设 `server.token`，再改 `bind`。
- 私钥只被面板读取用于 SSH，不写日志；密钥库只存路径，不存私钥内容。
- 项目 ID 强制 `^[a-z][a-z0-9-]{1,30}$`，防止路径穿越。
- 每个项目一把作业锁，同一项目不会并发发布。
- 不在服务器创建用户、改 sudoers、装 systemd。

### 服务器脚本路径

- `deployer` 不在 sudo 组，`/etc/sudoers.d/deployer` 只放行 `systemctl restart|stop|start|status|is-active <service>` 和 `ln -sfn releases/* current`。
- 私钥只存在 CI Secret，服务器上不落盘。
- `pipeline.env` 权限 640，不进仓库。
- 包校验拒绝非法 tar、`../`、绝对路径、指向包外的软链。

## 8. 已知取舍

- **单机**：多台服务器需要各自部署或另加编排。
- **面板没有原子切换**：`mv app → bak` 与解压到 `app` 之间有短暂窗口；在意可用性请用服务器脚本路径。
- **健康检查只有四种判据**（http / cmd / port / process），不是监控系统：只看你配置的那一个信号，
  探不过默认回滚；不配就不检查。
- **回滚不等于数据回滚**：若新版本已写过不兼容数据，切回旧代码可能仍需人工处理。
- **Nginx 静态站点（服务器脚本路径）**：`root` 指向 `current` 软链可即时生效，但开启 `open_file_cache` 时需 reload。

## 9. 验收标准

- [x] 面板：发布、演练、仅打包、回滚、执行脚本、服务器备份六个动作可用
- [x] 面板：构建失败 / sha256 失败 → 服务器完全没动
- [x] 面板：启动脚本失败 → 自动还原上一版目录
- [x] 面板：同一项目不会并发发布
- [x] 面板：重启面板后项目配置、历史、包仍在
- [x] 服务器脚本：健康检查失败自动回滚，`deploy.sh` 非 0 退出
- [x] 服务器脚本：`rollback.sh` 可回上一版 / 指定版本
- [x] 服务器脚本：含 `../`、绝对路径、损坏 tar 的包被拒绝
- [x] 服务器脚本：`--dry-run` 只解压校验，不切换、不重启

测试入口见 [../README.md](../README.md) 的「本地验证」。
