# 架构图与流程图

两张图，分别回答两个问题：

| 图 | 回答什么 | 看它的时候想 |
|---|---|---|
| **整体技术架构** `architecture.png` | 有哪些组件、各用什么技术、边界在哪 | 「谁负责什么」 |
| **执行流程** `flow.png` | 一次发布具体走哪几步、失败在哪拦 | 「出问题时停在哪」 |

> 两张图默认讲 **面板极简路径**（`panel/panel.py`）。
> `server/deploy.sh` 那条路径（CI / local / selfhost）是另一套实现，图中用灰色卡片单独标注，细节见 [../design.md](../design.md)。

---

## 一、整体技术架构

![整体技术架构](architecture.png)

### 两条路径，先分清

| 路径 | 入口 | 服务器上的布局 | 适合 |
|---|---|---|---|
| **面板极简路径** | 浏览器 → `panel/panel.py` | `app/` + `bak/app/` + `bak/war/` + `temp/` | 日常多项目发布，服务器不想做任何初始化 |
| **服务器脚本路径** | `ci/` / `local/` / `selfhost/` → `server/deploy.sh` | `releases/` + `current` 软链 + `shared/` + `.state/` | 需要 CI 触发、systemd 托管、健康检查门禁 |

**两条路径不共用部署逻辑。** 面板把远端脚本内嵌在 `panel.py` 里；`server/deploy.sh` 是给 CI / 本地命令 / 自建 git 用的独立实现。

### 面板路径：构建机 → SSH → 服务器

```
构建机（你的电脑）                          SSH 单通道                     目标服务器
──────────────────────────                 ─────────────                  ─────────────────────────────
浏览器（项目卡片 / SSE 日志）
        │
        ▼
panel.py
  ├─ 读取 projects.json
  ├─ 跑 build_cmd（JDK/Maven 全局或项目覆盖）
  ├─ 打包 → data/pkg/<项目>-<版本>.tar.gz
  ├─ 算 sha256 + 写 .deploy-manifest.json
  └─ ssh 上传 → ROOT/temp/  ───────────────►  bash -s -- ROOT PKG
                                                  │
                                                  ├─ 停旧服务（可选）
                                                  ├─ app → bak/app/<时间戳>/
                                                  ├─ 解压到 temp/unpack.* → app/
                                                  ├─ chmod + 执行启动脚本
                                                  └─ 清理旧备份 + temp
```

### 面板的本地状态（都会落盘）

| 文件 / 目录 | 内容 | 重启面板后 |
|---|---|---|
| `panel/projects.json` | 项目配置、构建设置、SSH 密钥登记、`last_deploy` | **还在**（写盘用临时文件 + `os.replace`） |
| `panel/data/history.jsonl` | 发布 / 回滚历史，追加写 | **还在** |
| `panel/data/pkg/*.tar.gz` | 已构建的包 | **还在**（可清理） |
| 内存里的 `JOBS` | 运行中 / 排队中的作业、实时日志 | **丢失**；正在跑的发布会中断 |

> `projects.json` 和 `data/` 都在 [.gitignore](../../.gitignore) 里：本机重启没问题，
> 换机器或重新 clone 不会带过去，需要手动备份。

### 面板路径的远端目录

```
<remote_root>/
├── temp/                     上传的包 + 解压暂存（部署结束自动清理）
├── bak/
│   ├── app/<时间戳>/          上一版完整产物（回滚用）
│   └── war/<时间戳>/          旧 Tomcat war（仅 war 模式）
└── app/                      当前版本产物；启动脚本在这里执行
```

- 面板**不需要初始化服务器**：不装 systemd、不写 sudoers、不建部署用户、不写 `pipeline.env`。
- 目标机只要有 SSH、`bash`、`tar`、`mktemp` 和写目标目录的权限即可。
- 启动方式三选一：**启动脚本**（`program.sh start/stop`）、**启动命令**（`exec_start`）、**Tomcat**（`tc-restart.sh`）。

### 面板路径的边界（重要）

1. **发布只换代码，不迁移数据。** 每次发布整目录替换 `app/`，写在 `app/` 里的上传文件、日志、内嵌数据库都会留在旧备份里，不会进入新版本。
2. **回滚只回代码。** `bak/app/<时间戳>` 是当时产物的快照；数据库或外部数据要自己回滚。
3. **健康检查是项目配置出来的。** 发布后按 `health_method`（`http` / `cmd` / `port` / `process`）探一次；
   不通过且 `health_gate` 开着（默认）→ 回滚到上一版 + 重启，本次发布失败。什么都没配 = 只看启动脚本退出码。
4. **失败自动还原只保证目录。** 启动脚本失败时会把 `bak/app/<时间戳>` 换回 `app/`，但不会自动重新拉起旧进程——需要重新发布或点「执行脚本」；
   健康检查失败触发的回滚则会自动重启一次旧版本。

### 服务器脚本路径（另一条）

```
<APP_ROOT>/
├── releases/<时间戳>-<sha7>/   每次发布一个不可变目录
├── current -> releases/...     唯一会变的软链
├── shared/{config,logs,uploads,data}   跨版本持久
├── .state/                     previous / last_good / history.tsv / deploy.lock
└── bin/                        deploy.sh / rollback.sh / healthcheck.sh
```

- 由 `server/install-server.sh` 一次性初始化目录、`deployer` 用户、sudoers 和 systemd 单元。
- `deploy.sh` 负责校验包、解压、切 `current`、重启、健康检查、失败自动回滚。
- 适合 [GitHub Actions / GitLab CI](../../README.md)、[local/](../../local/README.md)、[selfhost/](../../selfhost/README.md)。

---

## 二、执行流程（面板路径）

![执行流程](flow.png)

### 14 个步骤，分三段

**构建机（STEP 1–5）**：点击发布 → 执行构建 → 收集产物 → 确定性打包 → 算指纹

**传输（STEP 6–8）**：上传到 `ROOT/temp` → 双端 sha256 比对 → 执行远端脚本

**服务器（STEP 9–14）**：停旧服务（可选）→ 备份旧 `app/` → 解压新产物 → 补执行位 → 执行启动脚本 → 清理并记账

### 三条失败路径

| 失败点 | 拦在哪 | 服务器状态 | 代价 |
|---|---|---|---|
| 构建报错 / 产物不存在 / 打包失败 | STEP 2–4 | **完全没动** | 最小，本地就失败了 |
| sha256 不一致（重试 3 次仍失败） | STEP 7 | **完全没动** | 小，重试或放弃 |
| 启动脚本失败 | STEP 13 | **还原到上一版目录** | 中；旧进程可能已停，需要手动重启 |

> 首次部署没有旧备份：启动脚本失败后 `app/` 会为空，修好配置后重新发布即可。

### Tomcat 模式额外一步

`deploy_mode=tomcat` 时，服务器在解压后不会直接执行普通启动脚本，而是：

1. 把 `webapps/` 里现有的 `DEPLOY_AS`（默认 `ROOT.war`）备份到 `ROOT/bak/war/<时间戳>/`
2. 删掉同名解包目录（否则 Tomcat 继续跑旧代码）
3. 把新 war 原子替换进 `webapps/`
4. 执行 `sh ROOT/bin/tc-restart.sh`

`tc-restart.sh` 由面板每次部署自动安装，按 `catalina.base` 精确匹配 PID，只重启本实例。

### 两个容易看漏的细节

**1. 先备份，再替换**

```bash
mv "$ROOT/app" "$ROOT/bak/app/$TS"     # 旧版本先落地
mv "$WORK/app" "$ROOT/app"             # 新版本再进来
```

面板不做 `current` 软链，所以没有「原子切换」的承诺；它承诺的是**先备份、失败可还原**。
发布过程中会有很短的重启窗口，介意的话请用 `server/deploy.sh` 那条路径。

**2. 回滚不等于数据回滚**

见上文「面板路径的边界」：数据库变更、上传文件、配置修改都不在部署流水线里。
数据库变更要写成**向后兼容**的（expand-contract），事故预案里要写清「什么情况下回滚也没用，得前滚修」。

---

## 三、怎么重新生成这两张图

图是 HTML 渲染的，改文字或配色后重新截图即可。Windows 上 Edge 的路径通常是：

```powershell
$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

& $edge --headless=new --disable-gpu --hide-scrollbars `
  --window-size=1520,1080 --virtual-time-budget=3000 `
  --screenshot=architecture.png architecture.html

& $edge --headless=new --disable-gpu --hide-scrollbars `
  --window-size=1560,1190 --virtual-time-budget=3000 `
  --screenshot=flow.png flow.html
```

> 截图必须在**非沙箱进程**里跑（浏览器需要命名管道）；如果 PowerShell 沙箱拦截，改用桌面终端执行。
> 配色变量在 `<style>` 顶部，与面板的 `static/style.css` 保持一致，改主题时两边一起改。

---

## 四、一页纸总结

> **面板负责把代码变成带指纹的包，SSH 把包送到项目目录，服务器先备份旧版本、再解压新版本、执行启动脚本；失败就把备份换回来。**

四个动作，没有第五个。
