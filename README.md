# 运维部署流水线（Web 面板 / CI / 本地 / 自建）

一套可直接落地的部署工具集。

## 项目功能简介

一句话：**把「改完代码 → 上线」这件事，从一串手工 SSH 命令收成一个网页按钮或一次 `git push`，
并且失败能自己退回去。**

| 功能 | 能做什么 |
| --- | --- |
| **Web 部署面板** | 一个网页管 N 个项目：一键发布 / 演练 / 仅打包 / 回滚 / 执行启动脚本 / 性能诊断，统一看板 + 实时日志。 |
| **两条部署路径** | 面板路径（服务器零初始化，只做 `备份 → 解压 → 执行脚本`）与脚本路径（`releases/` + `current` 软链的原子切换 + systemd + 健康检查门禁）。 |
| **一键发布** | 本地构建 → 打包 → 算 sha256 + 写 manifest → 上传 → 备份旧目录 → 解压 → 执行启动脚本，全流程带步骤日志，网页实时可见。 |
| **失败自动回滚** | 启动脚本失败或健康检查不通过 → 自动换回 `bak/app/<时间戳>` 并重启，本次发布判定为失败；脚本路径则切回上一版软链。 |
| **手动版本回滚** | 列出所有历史版本，回到任意一版；`current` 是软链，回滚只需改指向，秒级完成，不需重新构建或传输。 |
| **多项目管理** | 每个项目独立配置构建命令、产物、目标主机（可多台）、目录结构、保留份数，互不干扰；同一项目一把作业锁，不会并发发布。 |
| **三种启动方式** | 启动脚本（`program.sh start/stop`）、启动命令（`exec_start`）、外部 Tomcat（war 包 + `tc-restart.sh`）。 |
| **四种健康检查** | `http` / `cmd` / `port` / `process`，Web 与非 Web 项目都能探；作为发布门禁，不通过即回滚。 |
| **实时日志** | 每个项目自配日志源（当前文件 + 历史目录 + 通配），网页 `tail -F`、看轮转历史、按关键字检索，不用再 SSH 上去 `tail -f`。 |
| **SSH 密钥库** | 登记一次多项目复用；面板可直接生成密钥对、显示公钥指纹、试连测试与引用统计；**只存路径不存私钥内容**。 |
| **运行时诊断（JVM）** | 对运行中的 JVM 按需采集内存 / GC / CPU / 线程 / 系统指标，做线程栈分析、对象直方图与锁竞争分析，规则引擎给出结论，可选 LLM 解读。 |
| **CI / 本地 / 自建触发** | GitHub Actions、GitLab CI、本机构建发布（`local/`）、自建裸仓库 `git push` 与 webhook / 轮询（`selfhost/`）——部署逻辑只有 `server/deploy.sh` 一套。 |
| **数据安全与保留** | 部署包校验（拒绝 `../`、绝对路径、指向包外的软链），解压不带原属主；历史、日志、构建包按天自动清理并设份数下限。 |
| **离线自测** | 全套端到端测试用假产物模拟服务器，覆盖打包、部署、失败回滚、手动回滚、保留策略、恶意包拒绝，**不需要真服务器**。 |
| **零重依赖** | 后端只用 Python 标准库（无 `pip install`）；服务器只要 SSH、`bash`、`tar`、`mktemp`。 |

**不适合的**：多机编排、数据库迁移、Docker 镜像化、全方位监控。详见文末「设计取舍」。

仓库里有**两条部署路径**，先选一条再用：

| 路径 | 入口 | 服务器上长什么样 | 适合 |
| --- | --- | --- | --- |
| **A. Web 面板（推荐日常用）** | 浏览器 → `panel/panel.py` | `app/` + `bak/app/` + `bak/war/` + `temp/` | 多项目管理，网页点「发布」，服务器零初始化 |
| **B. 服务器脚本（CI / 本地 / 自建）** | `ci/` / `local/` / `selfhost/` → `server/deploy.sh` | `releases/` + `current` 软链 + `shared/` + `.state/` | 想 git push 即部署，或需要 systemd + 健康检查门禁 |

> **两条路径不共用部署逻辑。** 面板把远端脚本内嵌在 `panel.py` 里；`server/deploy.sh` 是给
> GitHub Actions / GitLab CI / 本机命令 / 自建 git 用的独立实现。文档会明确标注每条路径。

---

## 一、面板路径（推荐：日常多项目发布）

一个网页管 N 个项目：**点一下「发布」= 本地构建 → 打包 → 上传 → 备份旧目录 → 解压 → 执行启动脚本**。

```bash
cd deploy-pipeline/panel
cp projects.example.json projects.json     # 或者留空，用页面里的「新建项目」
python panel.py
# → http://127.0.0.1:8770
```

面板的特点：

- **服务器不需要初始化**：不装 systemd、不写 sudoers、不建部署用户、不写 `pipeline.env`。
  目标机只要有 SSH、`bash`、`tar`、`mktemp` 和写目标目录的权限。
- **启动方式三选一**：启动脚本（`program.sh start/stop`）、启动命令（`exec_start`）、Tomcat（`tc-restart.sh`）。
- **失败自动还原**：启动脚本失败 → 把 `bak/app/<时间戳>` 换回 `app/`。
- **实时日志**：每个项目自己配日志源（当前文件 + 历史目录 + 通配），网页实时 `tail -F`、
  看轮转历史、按关键字检索；不再需要 SSH 上去手工 `tail -f`。
- **本地状态落盘**：项目配置在 `panel/projects.json`，发布历史在 `panel/data/history.jsonl`，
  构建产物在 `panel/data/pkg/`。重启面板不丢；但运行中的作业和实时日志只在内存，会丢。
- **数据边界**：发布只换代码，不迁移数据库/上传文件；不要把需要保留的数据写进 `app/`。

完整说明见 **[panel/README.md](panel/README.md)**。

### 面板路径怎么工作

```
浏览器（项目卡片 / SSE 日志）
      │
      ▼
panel.py ── 构建 + 打包 + 算 sha256 + 写 manifest
      │ ssh 上传到 ROOT/temp/
      ▼
目标服务器：停旧服务（可选）→ app → bak/app/<时间戳> → 解压新包 → app/ → 执行启动脚本
                                                       │
                                          成功 ◄───────┴───────► 失败
                                           │                     │
                                     清理旧备份 + 记账       还原 bak/app 目录
```

### 面板路径的数据持久化

| 文件 / 目录 | 内容 | 重启面板后 |
| --- | --- | --- |
| `panel/projects.json` | 项目、构建设置、SSH 密钥登记、`last_deploy` | **还在**（原子写盘） |
| `panel/data/history.jsonl` | 发布 / 回滚历史 | **还在**（追加写） |
| `panel/data/pkg/*.tar.gz` | 已构建的包 | **还在**（可清理） |
| 内存里的 `JOBS` | 运行中 / 排队中的作业、实时日志 | **丢失** |

> `projects.json` 和 `data/` 都在 `.gitignore` 里：本机重启没问题，换机器或重新 clone 不会带过去，
> 需要手动备份 `panel/projects.json`、`panel/data/` 和 `.ssh-deploy/`。

---

## 二、服务器脚本路径（CI / 本地命令 / 自建 git）

这条路径的部署逻辑在 `server/deploy.sh`：**校验 → 解压到新目录 → 原子切换 `current` 软链 → 重启 → 健康检查 → 失败自动回滚**。

**不绑定 GitHub**。触发方式可以换，干活的部署逻辑只有这一套：

| 触发方式 | 说明 | 文档 |
| --- | --- | --- |
| **本机构建发布** | 不用任何平台：本机构建 → scp → 服务器切换。服务器上不装 git/编译器 | **[local/README.md](local/README.md)** |
| 自建 git + push | 服务器建裸仓库，`git push` 即部署，完全自持 | [selfhost/README.md](selfhost/README.md) 方案 A |
| webhook / 轮询 | 代码放 GitHub/Gitee，但构建部署全在自己服务器 | [selfhost/README.md](selfhost/README.md) 方案 B |
| GitHub Actions / GitLab CI | 用托管 CI 构建，服务器只接收 | 本文档下方 |

### 它是怎么工作的

```
git push main
      │
      ▼
┌─────────────────┐   ci/build.sh + package.sh
│ CI 构建 & 打包   │──► dist-pkg/app-<版本>.tar.gz
└─────────────────┘     ├── app/                  ← 你的产物
      │                 └── .deploy-manifest.json ← commit / 时间 / 来源
      │ scp（传完校验 sha256）
      ▼
┌─────────────────┐
│ 服务器 .incoming │
└─────────────────┘
      │ deploy.sh
      ▼
 校验 → 解压 releases/<时间戳>-<sha7> → 切 current 软链 → restart → 健康检查
                                                        │
                                          成功 ◄────────┴────────► 失败
                                            │                      │
                                     保留 N 个旧版本        切回上一版 + 重启
                                                            再次健康检查 + 非 0 退出
```

关键点：**`current` 是软链**。切版本只改一个指向，回滚也一样，秒级完成，不需要重新构建或传输。

### 5 分钟跑起来

#### 1) 服务器初始化

```bash
# 把 server/ 目录传到服务器后
sudo bash server/install-server.sh
sudo vi /opt/app/pipeline.env          # 改端口、健康检查地址、服务名
```

`install-server.sh` 会做：创建 `deployer` 用户、建 `/opt/app` 目录树、装脚本到 `/opt/app/bin`、
写 sudoers 白名单、写 systemd 单元。

#### 2) 配 CI 密钥

```bash
ssh-keygen -t ed25519 -f ./ci_deploy -N ''
cat ci_deploy.pub     # → 追加到服务器的 /home/deployer/.ssh/authorized_keys
cat ci_deploy         # → 存进 CI 的 SSH_PRIVATE_KEY
```

GitHub 需要在 **Settings → Secrets and variables → Actions** 加：

| Secret | 值 |
| --- | --- |
| `SSH_HOST` | 服务器 IP / 域名 |
| `SSH_PORT` | 22（可选，默认 22） |
| `SSH_USER` | deployer（可选，默认 deployer） |
| `SSH_PRIVATE_KEY` | 上一步的私钥全文 |
| `SSH_KNOWN_HOSTS` | `ssh-keyscan <host>` 的内容（可选但推荐） |

#### 3) 把模板改成你的项目

复制到你的仓库，然后只改 3 个环境变量（在 workflow / `.gitlab-ci.yml` 的 `env` 段）：

```yaml
APP_NAME: app
ARTIFACT_PATH: target/app.jar        # 产物：文件或目录
BUILD_CMD: "mvn -B -DskipTests package"
```

同时别忘了把 `ci/` 与 `server/` 一起提交（CI 会调用 `ci/*.sh`）。

#### 4) 推一次

```bash
git push origin main
```

Actions 里会出现 `Deploy`。跑完去服务器验证：

```bash
readlink -f /opt/app/current
cat /opt/app/current/.deploy-manifest.json
/opt/app/bin/healthcheck.sh
```

### 日常操作

```bash
# 回滚到上一版
sudo -u deployer /opt/app/bin/rollback.sh

# 看有哪些版本
sudo -u deployer /opt/app/bin/rollback.sh --list

# 回到指定版本
sudo -u deployer /opt/app/bin/rollback.sh 20261022-120000-abc1234

# 手动跑一次部署（不上 CI）
sudo -u deployer /opt/app/bin/deploy.sh /opt/app/releases/.incoming/app-xxx.tar.gz

# 只演练（解压 + 校验，不切换不重启）
sudo -u deployer /opt/app/bin/deploy.sh --dry-run /opt/app/releases/.incoming/app-xxx.tar.gz

# 查看部署历史
cat /opt/app/.state/history.tsv

# 看部署日志
tail -f /var/log/app-deploy.log
```

---

## 架构图与流程图

- **[架构图](docs/diagrams/architecture.png)** —— 面板路径 + 服务器脚本路径，各组件、技术、边界
- **[流程图](docs/diagrams/flow.png)** —— 面板路径 14 个步骤，三条失败路径各拦在哪
- 说明见 [docs/diagrams/README.md](docs/diagrams/README.md)

## 运行时诊断（后端 + 前端 + LLM 已接）

面板支持对运行中的 JVM 做按需诊断：内存 / GC / CPU / 线程 / 系统指标、线程栈分析、
对象直方图，以及可选的 LLM 解读。设计稿见
[docs/runtime-diagnostics.md](docs/runtime-diagnostics.md)；**采集、解析、报告、API、保留、
「性能诊断」弹窗、五标签报告页、历史诊断（回看 / 过滤 / 与上次对比）、AI 模型设置页和
AI 解读已实现**；heap dump、Actuator 数据源待接。
LLM 默认需要 Key（侧边栏「AI 模型」页配置，落到 `panel/llm.key`），未配置时不会发送任何证据。

## 目录结构

```
deploy-pipeline/
├── .github/workflows/deploy.yml   GitHub Actions 流水线
├── .gitlab-ci.yml                 GitLab CI 等价实现
├── ci/
│   ├── build.sh                   执行项目构建命令
│   ├── package.sh                 打成固定结构的 tar.gz
│   ├── remote-deploy.sh           上传 + 校验 + 远端触发
│   ├── selfcheck.sh               语法与模板自检
│   └── test-deploy-local.sh       本地端到端测试（46 项断言）
├── local/                         零平台依赖：本机构建发布
│   ├── deploy-here.sh             本机一键：构建+打包+上传+部署
│   ├── bootstrap.sh               服务器一次性初始化（不装 git）
│   ├── deploy.env.example         本机配置样例
│   ├── test-local-deploy.sh       端到端测试（26 项，假 ssh/scp 模拟服务器）
│   └── README.md                  方案 D 详解
├── selfhost/                      不依赖 GitHub 的自建方案
│   ├── install-selfhost.sh        装裸仓库 + push 钩子（方案 A）
│   ├── build-and-deploy.sh        服务器上构建+打包+部署
│   ├── post-receive.template      git push 钩子模板
│   ├── webhook-server.py          HTTP webhook / 轮询接收器（方案 B）
│   ├── deploy.conf.example        自建方案的配置样例
│   ├── systemd/webhook.service    webhook 的 systemd 单元
│   ├── test-selfhost-local.sh     方案 A 端到端测试（35 项）
│   ├── test-webhook.py            方案 B 单元测试（18 项）
│   ├── test-webhook-e2e.py        方案 B 真实 HTTP 测试（17 项）
│   └── README.md                  三种自建方案详解
├── panel/                         多项目 Web 管理面板
│   ├── panel.py                   后端主服务（仅标准库）：作业调度 + SSE 日志
│   ├── diagnostics.py             运行时诊断的解析 / 聚合 / 规则
│   ├── llm.py                     诊断证据包 / 脱敏 / 模型调用
│   ├── projects.example.json      项目配置样例（多项目/多主机）
│   ├── static/                    页面（无构建步骤，原生 JS）
│   ├── data/                      本地运行数据（历史 + 产物包 + 诊断报告，已 gitignore）
│   ├── test_panel.py              单元/接口测试（220 项）
│   ├── test_diagnostics.py        运行时诊断解析测试（15 项）
│   ├── test_llm.py                LLM 证据包 / 脱敏 / 输出解析（9 项）
│   ├── test_simple_e2e.py         真跑发布链路的端到端测试（7 项）
│   └── README.md                  面板使用说明
├── server/
│   ├── install-server.sh          服务器首次初始化（一次）
│   ├── deploy.sh                  部署主逻辑（含失败自动回滚）
│   ├── rollback.sh                手动回滚
│   ├── healthcheck.sh             健康检查
│   ├── pipeline.env.example       服务器配置样例
│   ├── systemd/app.service        systemd 单元模板
│   ├── nginx/app.conf             Nginx 反向代理模板
│   └── sudoers/deployer           sudo 白名单
├── examples/                      CI 接法：Java / Node / Go
└── docs/
    ├── deployment-plan.md         一个具体项目的完整部署方案（面板路径）
    ├── war-deployment.md          部署 war 包到外部 Tomcat（面板 Tomcat 模式）
    ├── diagrams/                  架构图 + 流程图（HTML 源文件 + PNG）
    ├── design.md                  设计说明与取舍（两条路径）
    ├── runtime-diagnostics.md     运行时诊断设计（内存 / GC / 线程栈，P0+P1 已实现）
    └── runbook.md                 排错手册（两条路径）
```

## 本地验证（不需要服务器）

模板自带端到端测试，用假产物覆盖打包、部署、失败回滚、手动回滚、保留策略、恶意包拒绝：

```bash
bash ci/selfcheck.sh                   # 语法（bash + python）+ 模板占位符
bash ci/test-deploy-local.sh           # 部署核心 46 项断言
bash local/test-local-deploy.sh        # 本机构建发布 26 项断言
bash selfhost/test-selfhost-local.sh   # 自建 git push 流程 35 项断言
python3 selfhost/test-webhook.py       # webhook 签名/配置 18 项
python3 selfhost/test-webhook-e2e.py   # webhook 真实 HTTP 17 项

# 面板（注意先 cd 进去：test_panel.py 直接 import 同目录的 panel.py）
(cd panel && python3 -m unittest test_panel.py)       # 打包/配置/HTTP/历史/诊断接口 220 项
(cd panel && python3 -m unittest test_diagnostics.py) # 运行时诊断解析/报告 15 项
(cd panel && python3 -m unittest test_llm.py)         # LLM 证据包/脱敏/解析 9 项
(cd panel && python3 test_simple_e2e.py)              # 端到端真跑发布链路 7 项
```

在 Windows 的 Git Bash 下也能跑（脚本里已设 `MSYS=winsymlinks:native`，否则 `ln -s` 会被模拟成复制；
webhook 测试会自动找 Git Bash，因为 Windows 自带的 `bash` 是 WSL 占位程序）。

## 接你自己的项目

**想直接照着一份清单做完一个项目？看 [docs/deployment-plan.md](docs/deployment-plan.md)** —— 以 Spring Boot 为例，
从零到上线、失败演练、日常发布、排障，每步都有可复制命令和预期输出。

语言/框架的具体接法：

- **Java / Spring Boot（面板）** → [docs/deployment-plan.md](docs/deployment-plan.md)
- **Java war 包（外部 Tomcat，面板）** → [docs/war-deployment.md](docs/war-deployment.md)
- **CI 的 Java / Node / Go 接法** → [examples/java-maven.md](examples/java-maven.md)、
  [examples/node-frontend.md](examples/node-frontend.md)、[examples/go-binary.md](examples/go-binary.md)

## 安全边界

### 面板路径

- 默认只监听 `127.0.0.1`；要对外开，先设 `server.token`，再改 `bind`。
- 私钥只被面板读取用于 SSH，不会出现在日志里；密钥库**只存路径不存内容**。
- 项目 ID 强制正则 `^[a-z][a-z0-9-]{1,30}$`，防止路径穿越。
- 每个项目一把作业锁，同一项目不会并发发布。
- 面板**不会**在服务器上创建用户、改 sudoers、装 systemd。

### 服务器脚本路径

- CI 用的 `deployer` 用户**不是** sudo 组用户；`/etc/sudoers.d/deployer` 只放行
  `systemctl restart|stop|start|status|is-active <service>` 和 `ln -sfn releases/* current`。
- 私钥只存在 CI Secret，服务器上不落盘。
- 服务器配置在 `/opt/app/pipeline.env`（640），不进仓库。
- 部署包会被校验：非法 tar、含 `../`、含绝对路径、**指向包外的软链**一律拒绝；
  包内相对软链（如 `app.jar -> app-1.2.3.jar`）正常放行。
- 解压用 `--no-same-owner`，包内 uid 不会带到服务器上。
- 服务以 `deployer` 身份运行，`NoNewPrivileges=true`、`PrivateTmp=true`。

## 设计取舍（先说清楚，避免期待落空）

- **两条路径，单机部署**：多台服务器需要各自部署或另加编排，第一版不做。
- **不做数据库迁移**：面板和服务器脚本都不编排数据库变更；数据要放在应用目录之外。
- **回滚只回代码**：如果新版本已经写了不兼容的数据，回滚后仍需人工处理。
- **两条路径都有健康检查，但驱动方不同**：面板用项目配置的 `http` / `cmd` / `port` / `process` 探一次，
  不通过自动回滚；`server/deploy.sh` 用 `healthcheck.sh`。非 web 项目（worker / jar / 二进制）用 `cmd` 或 `process`。
  都不是"全方位监控"——只看你配置的那一个判据。
- **没有 Docker**：包是 tar.gz。要镜像化的话，替换打包与切换段即可，其余（上传、校验、回滚框架）可复用。

详细设计见 [docs/design.md](docs/design.md)，排错见 [docs/runbook.md](docs/runbook.md)。
