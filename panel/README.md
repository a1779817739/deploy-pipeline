# 部署面板（Web 管理多个项目）

一个网页，管 N 个项目：**点一下「发布」 = 本地构建 → 打包 → 上传 → 备份旧目录 → 解压 → 执行启动脚本**。

服务器端**只做三件事**：接收包、备份旧目录、解压并执行你的脚本。
**不装 systemd、不写 sudoers、不写任何环境变量文件、不建部署用户。**

```
┌──────────────┐    HTTP     ┌──────────────┐   bash    ┌────────────────┐   ssh   ┌────────────────────────┐
│   浏览器      │ ──────────► │  panel.py    │ ────────► │ 本地构建机       │ ──────► │ 目标服务器              │
│  项目卡片/日志 │ ◄────────── │  (stdlib)    │           │ 你配置的构建命令 │         │ 备份 → 解压 → 执行脚本  │
└──────────────┘    SSE      └──────────────┘           └────────────────┘         └────────────────────────┘
```

## SSH 密钥库（登记一次，多项目复用）

点右上角 **🔑 密钥** 打开密钥库。适合「多台服务器用不同密钥」或「一个密钥部署多个项目」的场景。

每条密钥记录这些字段：

| 字段 | 说明 |
| --- | --- |
| 密钥 ID `*` | 小写字母/数字/下划线，如 `prod-key`；项目里靠它引用 |
| 别名 | 给人看的名字，如「生产机密钥」 |
| 私钥路径 `*` | **绝对路径**，支持 `~`，如 `~/.ssh/deploy_key_prod` |
| 默认 SSH 用户 | 引用此密钥的项目默认用它（项目自己填了则以项目为准） |
| 默认端口 | 同上 |
| 备注 | 如「华东区，运维共用」 |
| 测试主机 | 可选，填过一次会随密钥保存；之后点「测试」直接用，不用再输 IP |

**只在面板里登记路径，不保存私钥内容**，私钥始终留在你本机磁盘上。

### 密钥存在哪

面板生成的密钥放在**仓库内**的 `.ssh-deploy/`：

```
deploy-pipeline/
└── .ssh-deploy/
    ├── deploy_key        ← 私钥（已在 .gitignore，不会被提交）
    └── deploy_key.pub    ← 公钥
```

这跟仓库既有约定一致（`install-deploy-key.ps1`、`docs/ssh-key-setup.md` 用的就是它），
**不会写到 `~/.ssh` 污染你的个人密钥**。

如果 `.ssh-deploy/deploy_key` 已存在，面板启动时会自动登记为 `repo-deploy`，
不用手工添加。你手工登记的密钥同时保留。

列表里每条会显示：

- **可用性徽标**：`可用` / `缺少 .pub` / `私钥缺失`
- **公钥指纹**：`SHA256:...`，与 `ssh-keygen -lf` 一致，可用来核对是不是同一把钥匙
- **引用统计**：被哪几个项目使用，方便判断能不能删

四个操作：

| 操作 | 行为 |
| --- | --- |
| **编辑** | 改别名/路径/用户/端口；ID 不可改 |
| **公钥** | 查看并一键复制公钥，同时给出可直接粘到服务器执行的命令 |
| **测试** | 优先用密钥里保存的「测试主机」试连一次（`BatchMode`，不会挂住）；没填过才询问，并会记住这次填的主机 |
| **删除** | 只从面板移除登记，**不删磁盘上的文件**；若仍被项目引用会拒绝（409），先改项目 |

列表顶部还有 **「＋ 生成新密钥」**：面板在仓库的 `.ssh-deploy/` 下直接生成一对
空口令密钥并自动登记，省掉手动跑 `ssh-keygen`。

### 完整流程（面板内自带教程）

密钥库弹窗底部有「完整流程教程」，6 个可折叠步骤，每步都标注执行位置
（<span>本机</span> / <span>服务器</span>）：

1. **准备密钥**（本机）—— 面板生成，或登记已有私钥
2. **装公钥到服务器**（服务器）—— 复制公钥 → `authorized_keys`，或本机 `ssh-copy-id`
3. **验证免密**（本机）—— `ssh -i 密钥 root@IP 'echo ok'`，或面板「测试」
4. **新建项目并引用密钥**（本机）
5. **发布**（本机→服务器）—— 服务器上只有 `temp/` `bak/` `app/` 三个目录
6. **排查顺序** —— 连不上 / 传不上 / 启动失败 / 私钥缺失各自怎么查

关键约束：密钥**必须没有口令**。面板用 `BatchMode=yes`，带口令的密钥无法自动解锁。

在项目配置的「服务器凭据」里，用**「使用密钥库中的密钥」**下拉选一条即可复用。
选了之后，密钥库里的用户/端口会覆盖项目里的手填值。

## 服务器上到底发生了什么

**所有操作都在你配置的 `remote_root` 里完成，不碰 `/tmp` 或任何外部目录。**

以 `remote_root = /opt/myapp`、启动命令 `start.sh start` 为例：

```
/opt/myapp/
├── temp/                     上传的包 + 解压暂存（用完自动清理）
│   └── myapp-<版本>.tar.gz
├── bak/                      历史备份，按 keep_releases 自动清理
│   └── 20261205-103006/
└── app/                      当前版本产物 ← 启动命令在这里执行
    ├── myapp.jar
    └── start.sh
```

一次发布只做：

```bash
scp 包 → /opt/myapp/temp/
mkdir -p /opt/myapp/app
mv /opt/myapp/app /opt/myapp/bak/<时间戳>   # 有旧版本才备份
解压到 /opt/myapp/temp/unpack.*  → 移入 app/
cd /opt/myapp/app && sh start.sh start      # 失败则自动还原备份
按 health_method 探一次健康                  # 不健康 → 回滚到上一版 + 重启 + 本次发布算失败
rm -rf temp/unpack.*，删掉临时包
```

备份只保留最近 `keep_releases` 个（默认 5）。

## 为什么是这个结构

| 选择 | 原因 |
| --- | --- |
| Python 标准库，零依赖 | 不用 `pip install`；把 `panel.py` 和 `diagnostics.py` 一起拷过去，`python panel.py` 就能跑 |
| 构建在面板所在的机器 | 服务器不需要源码、编译器、git |
| 服务器只做备份/解压/执行脚本 | 不需要 root、不需要初始化、不需要动系统配置 |
| 版本 = `北京时间戳-标识` | 就算没有 git，也能回答"线上是哪一份产物" |
| 日志走 SSE | 构建几分钟，能实时看到，不用刷新 |

## 三步跑起来

### 1) 启动面板

```bash
cd deploy-pipeline/panel
cp projects.example.json projects.json     # 或者留空，用页面里的「新建项目」
python panel.py
# → http://127.0.0.1:8770
```

Windows 上如果有 Git Bash，`local` 模式的脚本也能跑；`ssh` 模式需要 OpenSSH 客户端（Win10+ 默认有）。
面板会在本机候选里挑**版本更新的那份** ssh（Windows 上通常是 Git 自带的 `ssh.exe` 10.x），
因为系统自带的 8.1p1 有个坑：设了 `ConnectTimeout` 会一直等到超时才返回，每次 SSH 白等十几秒。
想固定用某个客户端就设 `PANEL_SSH=<ssh 可执行文件路径>`。

### 2) 新建项目

页面右上角「新建项目」，填这几项就能用：

| 字段 | 例子 | 说明 |
| --- | --- | --- |
| 项目 ID | `order-service` | 小写字母开头；用作部署目录名 |
| 本地代码目录 | `D:\work\order-service` | 构建命令在这里执行 |
| 构建命令 | `mvn -B -DskipTests package` | 留空 = 产物已存在，跳过构建 |
| 构建产物路径 | `dist` | 目录：整个目录进 `app/`；也可写具体文件或 `target/*.jar` |
| 启动方式 | 启动脚本 `program.sh`（推荐） | 脚本可放部署根（推荐）或随包进 `app/`；部署前 `stop`、解压后 `start`；也可在高级选项填启动命令 `exec_start` |
| 目标服务器 | `10.0.2.11` | 多个用逗号分隔 |
| 远端部署目录 | `/opt/apps/order-service` | 留空用 `remote_base/项目ID` |

> **启动脚本放哪都行，面板按这个顺序找**（`{root}` = 远端部署目录）：
>
> 1. `{root}/<脚本名>` —— 推荐，脚本常驻服务器、不随包发布；
> 2. `{root}/app/<脚本名>` —— 兼容随包发布的用法。
>
> 找到哪个目录，就在哪个目录里执行 `./<脚本> stop` / `./<脚本> start`
> （日志里会打印 `停止旧服务：…（工作目录 …）`）。所以脚本里的相对路径
> （`JAVA_HOME=../jdk`、`./logs`、`-jar xxx.jar`）以落在的那个目录为准——
> 放 `{root}` 就写成相对 `{root}` 的路径。
>
> 老写法「启动命令 `exec_start`」仍然有效，需要拼 `cd {root} && …` 的那种项目可以继续用。

### 3) 点「发布」

**没有「初始化服务器」这一步。** 只要目标机满足：

- 能 SSH 登录（有写目标目录的权限）
- 有 `bash` / `tar` / `mktemp`

就够了。第一次发布、回滚、执行脚本都可以直接用。

## 启动方式（三选一，越往后越省事）

### 1) 启动脚本（推荐，jar / Node / Go 都适用）

> ⚠️ 这一节的脚本是在 **`{root}/app`**（产物目录）里执行的，所以 `program.sh` 必须随包打进去。
> 本项目的脚本约定只放**部署根目录**，这种情况请跳过本节，用下面的「启动命令」。

只填**脚本名**，面板自动拼命令：

| 你填 | 面板自动执行 |
| --- | --- |
| 启动脚本 `program.sh` | 部署前 `./program.sh stop`，解压后 `./program.sh start` |
| 启动动作 `start` / 停止动作 `stop` | 可改，如 `up` / `down` |
| 停止动作填 `none` | 部署前不执行停止（脚本只有 start 时用） |

部署日志会逐步显示：

```
  停止旧服务：./program.sh stop
  备份：.../deploy/bak/app/20261207-141823
  解压完成：.../deploy/app
  已补执行位：program.sh
  执行：./program.sh start
```

> 面板会自动给脚本补 `chmod +x`，所以打包时执行位丢了也不影响。

### 2) 启动命令（不想用脚本时）

在「高级选项」里填 `exec_start`，比如 `sh bin/startup.sh`。
**填了「启动脚本」时本项被忽略。**

### 3) Tomcat（全自动）

选 `deploy_mode = tomcat` 后启动命令由面板管理，**不用填任何启动配置**。

## 健康检查（发布后门禁 + 页面健康状态）

发布成功不再只看"启动脚本退出码 0"——进程能起来、脚本能返回 0，并不代表服务真的可用
（端口没监听、健康接口 500、jar 起来又秒退都很常见）。现在发布/重启之后会按项目配置探一次：

| `health_method` | 判定 | 适合 |
| --- | --- | --- |
| `http` | 轮询 `health_url`，返回 2xx / 3xx 算健康 | 真有 `/health` 接口的 web 服务 |
| `cmd` | 在服务器 `app/` 里执行 `health_cmd`，退出码 0 算健康 | **非 web 项目最通用**（worker、jar、二进制） |
| `port` | TCP 连 `health_port`（留空用项目的 `port`） | 只关心端口活着的服务 |
| `process` | `pgrep -f health_process` 能匹配到进程 | 没端口、只跑后台循环的进程 |

- `health_retries` / `health_interval`：最多探几次、每次间隔几秒（默认 30 × 2s）。
- `health_enabled`（默认开）：**健康检查总开关**。项目配置 →「服务器」→ 发布与健康检查里可以关掉：
  关掉后完全不再探测（卡片显示 `检查已关闭`），发布不做健康门禁，回滚 / 重启后也不探——
  不需要探活的项目可以省掉每次的 SSH 探测。
- `health_gate`（默认开）：探不过就**自动回滚到上一个版本并重启**，这次发布以失败结束
  （日志里会写明建议人工确认）；关掉后只把结果写进日志，发布仍按启动脚本退出码算成功。
- 项目卡片上会显示 `健康 / 不健康 / 未配健康检查 / 检查已关闭`，悬停能看到最近一次的原因和时间。
  页面走 `GET /api/projects/<id>/health`（单次探测，结果在内存里缓存十几秒）。
- **什么都没填 = 不检查**，行为和以前完全一样。

非 web 项目两种写法（二选一）：

```jsonc
{ "health_method": "cmd",     "health_cmd": "pgrep -f statistic-jar-with-dependencies.jar" }
{ "health_method": "process", "health_process": "statistic-jar-with-dependencies.jar" }
```

> `cmd` 方式会把命令写进 `temp/.health.<pid>` 再执行，而不是 `sh -c "<命令>"`：
> 否则执行它的 shell 命令行里也带着关键字，`pgrep -f xxx` 会匹配到 shell 自己，永远"健康"。

## 构建环境（全局设置 + 项目覆盖）

点右上角 **🔧 构建**，只需配一次：

| 字段 | 说明 |
| --- | --- |
| **JDK 目录** | 作为 `JAVA_HOME` 传给构建命令 |
| **Maven 目录** | 它的 `bin` 会加进 `PATH`；留空用系统 PATH 里的 mvn |
| Maven 可执行名 | 一般就是 `mvn` |
| **默认构建命令** | 项目没填构建命令时用它，如 `mvn -B -DskipTests package` |

点「检测环境」会实际跑一次 `java -version` / `mvn -v`，直接告诉你配得对不对：

```
Java：✅ openjdk version "21.0.9" 2025-10-21 LTS
Maven：❌ 系统找不到指定的文件
```

**单个项目需要特殊版本**时，在项目「高级选项」里填 `JDK 目录` / `Maven 目录` 覆盖即可，留空则继承全局。

**构建命令优先级：**

```
项目 build_cmd  →  全局默认构建命令  →  都不填 = 跳过构建（直接用已有产物）
```

另外，如果命令里是 `mvn` 但本机没有 mvn、而项目里有 `./mvnw`，面板会**自动改用 `./mvnw`**。

同一个页面底部还有 **「记录保留」**：三个输入框分别设置「作业日志/历史保留天数」「构建包保留天数」
「每个项目至少保留几个构建包」，外加一个 **立即清理** 按钮。不配置就用默认 7 天 / 7 天 / 3 个 ——
详见[记录保留（自动清理日志、历史与构建包）](#记录保留自动清理日志历史与构建包)。

## 界面

前端使用 **React 19 + TypeScript + Vite + Tailwind CSS 4 + Radix UI** 构建，源码位于
[`frontend/`](frontend/)，构建结果直接输出到 [`static/`](static/)，Python 后端无需安装 Node.js 即可运行。

界面采用**侧边导航 + 独立页面**的控制台结构：

- **项目概览**：状态指标、项目搜索/筛选、卡片与列表两种视图、拖拽排序、发布/演练/回滚；
- **最近活动**：独立时间线，支持按项目/动作筛选，点击记录查看构建详情；
- **实时日志**：按项目看当前日志（SSE）与轮转历史，支持客户端筛选和服务器端全文检索；
- **构建环境**：全局 JDK、Maven 与默认构建命令配置、环境探测，以及记录保留（日志/历史保留天数 + 立即清理）；
- **SSH 密钥库**：密钥登记、生成、测试、公钥查看与完整教程；
- **项目配置弹窗**：基础 / 构建 / 服务器 / 日志 / 高级五个标签页，保留 Tomcat 联动与路径推导；
- **实时日志抽屉**：发布作业的 SSE 流式输出，支持跟随、清空、中止和高度调整；
- **命令面板**：`Ctrl / Cmd + K` 搜索项目或执行常用操作。

默认浅色主题，支持深色切换；主题、视图和项目顺序保存在本机浏览器。所有弹窗使用 Radix Dialog，
具备焦点陷阱、Esc 关闭、焦点恢复和移动端适配。

![项目列表（深色）](docs/screenshot-dark.png)

![项目列表（浅色）](docs/screenshot-main.png)

### 最近活动与历史版本

「最近活动」页面按时间倒序列出所有项目的发布 / 回滚记录，**点任意一条**就打开「构建详情」：

| 详情里有什么 | 说明 |
| --- | --- |
| 时间 / 版本号 / 提交 / sha256 | 版本号形如 `20261207-041245-4dd1d8d`（**北京时间**），可一键复制 |
| 主机 / 部署目录 | 这次部署打到了哪台机器、哪个远端目录 |
| 产物包与大小 | 从 `data/pkg/` 实际读取；包已被删掉会明确写「已清理」 |
| 回滚版本 | 回滚记录显示实际恢复到哪个版本（从备份里的 `.deploy-manifest.json` 读取），并附备份时间戳 |
| 用时 / 作业 ID | 方便对照实时日志 |

**版本号规则**：`<北京时间 YYYYMMDD-HHMMSS>-<7 位标识>`，例如 `20261208-102028-5f614a5`。

- 时间是**打包时刻的北京时间**（UTC+8 固定偏移，跟跑面板的机器时区无关）。
- 后 7 位：代码目录有 git 就取 `HEAD` 的前 7 位（完整值见 manifest 的 `git_commit`），
  没有 git 就用产物内容摘要 sha256 的前 7 位（`content_sha`）。
- 同一份代码重复打包会得到不同版本号（打包时刻不同）；判断"内容是否一样"看 `content_sha`。
- 备份目录 `bak/app/<时间戳>` 用的是**服务器本地时间**（远端 `date` 生成），和版本号不是同一个时钟。

> 早期版本的回滚只记了 `previous`，没有版本号。面板会按「发布压栈 / 回滚弹栈」回放历史，
> 推算出当时恢复的版本，并在界面上标 **推断**；新发布的包会把
> `.deploy-manifest.json` 一起放进 `app/`，之后回滚就能直接读出准确版本。

**项目卡片**上是项目维度的完整历史：卡片副标题里的 `历史版本 N` 点开就是这个项目的版本列表
（按项目过滤，不受「最近活动」只显示 20 条的限制），列表里再点一行继续看详情，
支持「刷新」和「复制版本号」。`⋯` 菜单里也有「历史版本」入口。

> 原来的「查看历史」已改名为 **「服务器备份」**：它连服务器列 `bak/` 与部署目录结构，
> 是"服务器上现在有什么"；「历史版本」读的是面板本地的发布记录，是"都发过什么"。

## 实时日志（每个服务配置自己的日志源）

侧边栏 **「实时日志」** 页面看的是**目标服务器上的应用运行日志**，不是发布作业日志：

| 页签 | 内容 |
| --- | --- |
| **实时** | 项目配置的当前日志文件（如 `statistics-server-info.log`），SSE + 远端 `tail -F` 滚动；支持跟随、暂停、清空、导出、客户端筛选/高亮 |
| **历史** | 每个日志源的历史目录（如 `logs/info/`），按修改时间倒序列出轮转文件；点开读末尾 N 行，或对整份文件做全文检索 |

### 每个服务日志文件名不一样，所以在项目里配

不同服务的命名/目录都不同。例如 `statistics-server`：

```
{root}/logs/statistics-server-info.log                       ← 当前 info
{root}/logs/statistics-server-error.log                      ← 当前 error
{root}/logs/info/statistics-server-info-2026-12-10.0.log     ← 历史 info
{root}/logs/error/statistics-server-error-2026-12-10.0.log   ← 历史 error
```

打开 **项目概览 → 编辑项目 → 日志**，按行配置：

| 字段 | 说明 |
| --- | --- |
| 名称 / 标识 | 页面展示名和 URL 里用的 id（如 `info` / `error`） |
| 当前日志文件 | 远端绝对路径，支持 `{root}`（部署根目录）和 `{id}`（项目 ID） |
| 历史目录 | 归档文件所在目录，如 `{root}/logs/info` |
| 历史文件通配 | 只匹配文件名，如 `{id}-info-*.log`；多个服务共用目录时靠它区分 |
| 编码 | 默认 `utf-8`；GBK 日志填 `gbk` |

不配置也能用：后端会按项目 ID 推导 info/error 两行
（`{root}/logs/{id}-info.log` + `{root}/logs/info/{id}-info-*.log`）。
点「按项目 ID 自动填充」可以先生成默认两行再改。

### 说明与限制

- 历史文件是**只读归档**：只能读末尾 N 行和检索，不提供实时跟随；
- 日志路径只来自项目配置，API 不接受任意路径；主机必须在项目的 `hosts` 里；
- 实时流最多同时 5 条（面板全局），单条最长 60 分钟，到点自动重连；
- 目标机需要有 `find`（GNU `-printf`）、`tail -F`、`grep`；老 BusyBox 不支持历史列举时，
  列表会为空但当前日志仍可实时看；
- 日志轮转后实时流会自动跟新文件；新归档刷新后出现在「历史」；
- 日志页不做持久化：面板重启后实时缓冲丢失，历史文件仍在服务器上。

**Tomcat 项目没有 info/error 分文件时**，直接配 Tomcat 的日志即可，例如：

| 字段 | 值 |
| --- | --- |
| 当前日志文件 | `/root/soft/apache-tomcat-9.0.86-end/logs/catalina.out` |
| 历史目录 | `/root/soft/apache-tomcat-9.0.86-end/logs` |
| 历史文件通配 | `catalina.*.log` |

### 常见问题

| 现象 | 原因 / 处理 |
| --- | --- |
| 页面提示「日志接口不存在（not found）」 | **面板后端还是旧进程**。`panel.py` 不会热加载：运行 `stop-panel.vbs` 再 `start-panel.vbs`（或 `stop-panel.ps1` + `start-panel.ps1`），然后刷新页面 |
| 页面提示「项目没有可用的日志源」 | 项目 `log_sources` 为空或路径被清空；到「项目概览 → 编辑项目 → 日志」添加，或点「按项目 ID 自动填充」 |
| 历史为空但当前日志正常 | 历史目录配错，或目标机 `find` 不支持 `-printf`；看「历史」页签对应源下面的错误提示 |
| 实时流里出现 SSH 告警 | 已过滤 OpenSSH 10 的后量子告警；若仍有其它 ssh 噪音，可加到 `SSH_NOISE` |
| 改了 `panel.py` 但行为没变 | 同上，必须重启面板进程；启动日志会打印「代码指纹」，可用来确认跑的是不是新代码 |

## 每个按钮做什么

| 按钮 | 行为 |
| --- | --- |
| **发布**（主按钮） | 构建 → 打包 → 上传（校验 sha256）→ 备份旧目录 → 解压 → 执行启动命令（失败自动还原）→ 健康检查（不过则自动回滚） |
| **演练** | 只上传解包检查，**不改动 app/、不备份、不执行脚本、不探健康** |
| **回滚** | 把 `bak/` 里最近的一份换回 `app/`；弹窗里填时间戳可回到指定备份 |
| 卡片 · `历史版本 N` | 打开该项目的发布记录列表（版本 / 提交 / 主机 / 包大小），点一行看构建详情（含「查看日志」） |
| 卡片 · 健康徽标 | `健康 / 不健康 / 未配健康检查 / 检查已关闭`，悬停看最近一次的原因与时间 |
| `⋯` → 检查健康 | 立刻探一次（不受缓存影响），结果用 toast 和徽标同时体现 |
| `⋯` → 执行脚本 | 在部署目录里再跑一次启动命令，跑完顺带探一次健康（不健康则本次操作算失败） |
| `⋯` → 历史版本 | 同卡片上的 `历史版本 N`，面板本地记录，不用连服务器 |
| `⋯` → 服务器备份 | 连服务器列出部署目录内容 + `bak/` 里所有备份时间戳 |
| `⋯` → 仅打包 | 只构建打包，不传输 |
| `⋯` → 配置 | 改项目参数；保存即刻生效 |

## 配置字段（projects.json）

```jsonc
{
  "server": { "bind": "127.0.0.1", "port": 8770, "token": "" },  // token 非空则需要校验
  "paths": { "data_dir": "./data" },   // 打包产物、历史记录
  "defaults": {                        // 所有项目共用的默认值
    "ssh_user": "root",
    "ssh_port": 22,
    "ssh_key": "~/.ssh/deploy_key",
    "remote_base": "/opt/apps",
    "keep_releases": 5
  },
  "ssh_keys": [                        // 密钥库：登记一次，多项目复用
    { "id": "prod-key", "name": "生产机", "path": "~/.ssh/deploy_key_prod",
      "user": "root", "port": 22, "note": "华东区" }
  ],
  "retention": {                       // 保留策略；不写就用 7 / 7 / 3
    "days": 7,                         // 作业日志 + 历史记录（0 = 不清理）
    "keep_pkg_days": 7,                // 构建包按天（0 = 不按天数删）
    "keep_pkg_copies": 3               // 每个项目至少保留最新几个（0 = 不保底）
  },
  "projects": [ /* 见 projects.example.json */ ]
}
```

单项目可覆盖：`transport`、`hosts`、`remote_root`、`ssh_*`、`ssh_key_ref`、`keep_releases`、`exec`、`exec_start`、`env`、`shell`、`deploy_mode`，
以及健康检查相关的 `health_enabled`（总开关）/ `health_method` / `health_url` / `health_cmd` / `health_port` / `health_process` / `health_retries` / `health_interval` / `health_gate`。

`ssh_key_ref` 指向 `ssh_keys` 里的 `id`；填了它，密钥库里的 `user` / `port` 优先于项目手填值。

### 历史记录（哪里来的、怎么查）

每次发布 / 回滚都会往 `data/history.jsonl` 追加一行 JSON：时间、项目、动作、版本号、提交、
sha256、主机，以及作业 ID、耗时、产物包名与大小、回滚目标。**发布失败不入账**，
所以列表里看到的都是真的落过盘的版本。

- 每次发布的包会在 `app/.deploy-manifest.json` 里带一份版本清单，部署后它跟着 app 一起被备份；
  回滚时从这个文件读出「实际恢复的是哪一版」，写进历史记录。
- 老记录（没有 manifest、只写了 `previous`）由 `infer_rollback_versions()` 按发布/回滚顺序回放补齐，
  返回值里带 `version_inferred=true`，前端显示「推断」。

```bash
GET /api/history                             # 最近 100 条 + counts
GET /api/history?project=video3g&limit=200   # 按项目过滤（卡片上的「历史版本 N」用它）
GET /api/logs?project=video3g&limit=50       # 最近的作业日志列表（含 state / 行数 / 大小）
GET /api/logs/<作业 id>                       # 单次作业的完整输出（>1MB 只回尾部，truncated=true）
```

返回 `{"items": [...], "total": N, "counts": {"video3g": 10}}`：`total` 是过滤后的总条数
（不受 `limit` 截断），`counts` 供卡片显示每个项目的记录数。

记录里的产物包信息在读取时回填：只要 `data/pkg/<项目>-<版本>.tar.gz` 还在，就能看到大小；
磁盘上已经没有这个包时 `pkg_exists=false`，详情里显示「已清理」。

### 数据持久化与备份（重启面板会怎样）

| 数据 | 存在哪 | 重启面板后 |
|---|---|---|
| 项目配置、全局构建设置、SSH 密钥登记、每个项目最近一次部署 | `panel/projects.json` | **还在**（保存时先写 `.tmp` 再 `os.replace`，原子替换） |
| 发布 / 回滚历史 | `panel/data/history.jsonl` | **还在**（只追加；超过保留期的记录会被自动清掉） |
| 构建产物包 | `panel/data/pkg/*.tar.gz` | **还在**（按 `retention.keep_pkg_days` 天 + 每项目保底 `keep_pkg_copies` 个自动清理；历史详情会显示「已清理」） |
| **作业输出（构建/部署全过程）** | `panel/data/logs/<作业 id>.log` + `.json` | **还在**（按 `retention.days` 保留，默认 7 天） |
| 运行中的作业、排队状态、SSE 推送 | 内存里的 `JOBS` | **丢失**；面板重启会中断正在跑的发布 |

要点：

- 重启面板只是重新执行 `load_config()`，从 `projects.json` 重新读项目；数据目录固定解析到 `panel/data/`（相对于 `projects.json`）。
- **发布失败不会写历史**：`record_history()` 只在发布成功或回滚成功后调用，所以历史里看到的都是真正落过盘的版本。
- `projects.json` 和 `data/` 都在仓库 `.gitignore` 里：**本机重启保留，换机器 / 重新 clone 不保留**。
  迁移面板时备份 `panel/projects.json`、`panel/data/` 和 `.ssh-deploy/`。
- 服务器上的 `app/`、`bak/app/<时间戳>/`、`bak/war/<时间戳>/` 是另一份状态，重启面板不影响它们；
  面板重启后正在跑的作业会中断，但**已经产生的输出仍然留在 `data/logs/` 里**，历史详情照样能翻。

### 作业日志（构建/部署全过程）

每次点发布、演练、仅打包、回滚、执行脚本，面板都会把这次作业的完整输出写一份到磁盘：

```
panel/data/logs/
├── order-service-1796697353-1.log    完整输出，每行前缀 [HH:MM:SS]（北京时间）
└── order-service-1796697353-1.json   元信息：项目 / 动作 / 状态 / 退出码 / 起止时间 / 行数 / 大小
```

- **哪里看**：「最近活动」→ 点一条记录 → 构建详情 → **查看日志**；也可以直接读文件，或走
  `GET /api/logs?project=<项目>`（列表）和 `GET /api/logs/<作业 id>`（全文，单次最多回 1 MB，超出只给尾部）。
- **保留策略**：默认只留 **最近 7 天**（`retention.days`，面板启动时清一次、之后每 6 小时清一次）；
  另外最多留 200 个作业（`LOG_KEEP`），单个日志超过 4 MB 停止追加并注明。
- **落盘失败不影响发布**：磁盘满/权限不对时面板只在日志里少一份文件，发布流程照常跑。
- 作业 id 就是历史记录里的「作业 ID」，形如 `<项目>-<epoch 秒>-<序号>`，可以对上号。

### 运行时诊断（P0 后端 + P1 前端）

对**正在运行**的 JVM 做一次按需采样（默认 15 秒），产出内存 / GC / CPU / 线程 / 系统指标、
线程栈分析和对象直方图。设计稿见
[../docs/runtime-diagnostics.md](../docs/runtime-diagnostics.md)。

**当前状态：P0 后端 + P1 前端 + AI 解读 + 历史回看已完成**（采集脚本、解析、报告、接口、保留、
「性能诊断」弹窗、五标签报告页、AI 解读，以及弹窗内的**历史诊断**列表和**与上次对比**）；
heap dump、Actuator 数据源还没接。下面的接口也可以直接用 curl 调。

```bash
# 启动一次诊断（宿主项目中需要配好 diag_pid_file / diag_match）
curl -s -X POST http://127.0.0.1:8770/api/projects/order-service/action/diag \
  -H 'Content-Type: application/json' \
  -d '{"seconds":15,"interval_ms":1000,"dumps":2,"histo":"quick"}'
# → {"job":"order-service-...-3","state":"running"}

# 运行中返回 partial=true；结束后返回完整报告
curl -s http://127.0.0.1:8770/api/diagnostics/order-service-...-3

# 历史列表：分页 + 按级别/主机过滤 + 关键字搜索（返回 total）
curl -s 'http://127.0.0.1:8770/api/projects/order-service/diagnostics?limit=20&offset=0&severity=warning'
# 与历史报告对比：base 省略时自动取同项目同主机更早的一份
curl -s 'http://127.0.0.1:8770/api/diagnostics/order-service-...-3/compare'
# 原始线程栈
curl -s 'http://127.0.0.1:8770/api/diagnostics/order-service-...-3/raw?kind=stack'
```

**看历史**：项目卡片 `⋯` → **性能诊断** → 弹窗标题栏右上角 **历史**（或参数页底部「历史诊断」）。
历史报告**只读回看**（不会重新采集），点开后可以看结论、原始指标，也能和更早的一份做「与上次对比」。
报告按保留策略存放（每项目最近 20 份 + `retention.days` 天），被清理后列表里就不再出现。

> 面板是常驻网页，重新构建前端后**已打开的标签页仍跑旧 JS**，会看不到新功能；刷新一次即可。
> 新版前端会自动检测到 bundle 变化并提示「面板已更新，请刷新」。

**AI 解读（可选）**：

1. 侧边栏 **AI 模型** 页配置 `base_url` / `model`，粘贴 API Key 后保存。
   Key 只写入 `panel/llm.key`（一行，`*.key` 已 gitignore），不会回传给页面；
   也可以直接把 Key 放进 `panel/llm.key`。
   Base URL 通常要带 `/v1`（New API / OpenAI 兼容网关），例如
   `http://your-gateway:3008/v1`；只填主机地址会返回 HTML 首页。
   推理模型（如 `deepseek-flash`）需要把「最大输出 tokens」调大（默认 8192；
面板在 4096 等较小预算下如果只拿到 `reasoning_content`，会自动再用 8192 重试一次）。
2. 保存后立即生效；面板通过 WMI/pythonw 后台启动时**不会继承你终端里的临时环境变量**，
   所以推荐用页面/文件，而不是 `$env:PANEL_LLM_API_KEY`。
3. 报告页点 **AI 解读** → 先看「将发送的证据」预览 → 确认后才调用模型。
   证据包不含 heap dump、原始日志、源码或命令行参数；密码/手机号/身份证/银行卡/邮箱/Token
   会在发送前脱敏。

报告落盘：

```text
panel/data/diag/<作业 id>/
├── meta.json      项目 / 主机 / 状态 / 摘要
├── report.json    完整报告
├── stack-0.txt    第一个线程栈（可选，限 2MB）
├── jstat.txt      jstat 原始输出（可选）
└── histo.txt      类直方图（可选）
```

项目配置新增字段：

| 字段 | 用途 | 默认 |
| --- | --- | --- |
| `diag_pid_file` | 最可靠的 PID 来源，支持 `{root}` | 空 |
| `diag_match` | `pgrep -f` 关键字 | 继承 `health_process`；没有则用 `artifact` 文件名 |
| `diag_log_path` | JRE 的 SIGQUIT / GC 日志路径 | Tomcat 自动 `logs/catalina.out` |
| `diag_http_url` / `diag_http_token` | 预留的 Actuator 数据源 | 空 |
| `stack_packages` | 业务帧高亮包前缀，逗号分隔 | 空 |

边界（第一版）：

- 目标机按 **Linux** 设计；容器内进程、Windows 目标机暂不支持。
- 目标机只有 JRE 时，只能拿进程指标 + 一次 `kill -3` 栈 + GC 日志；没有堆/GC 细节。
- `histo: "live"` 会触发一次 Full GC，默认关闭，同项目 30 分钟冷却；`heap dump` 还没做。
- 诊断与发布共用项目锁：诊断期间不能发布，发布期间不能诊断。
- 报告每项目保留最近 20 份 + 7 天（`diagnostics.report_keep` / `retention.days`）。

### 记录保留（自动清理日志、历史与构建包）

日志、发布历史和构建包只对"最近出过什么事"有用，留太久纯占地方（一次 war 构建就是 120MB），
所以面板会自动清理，三条规则各自独立、都能在页面上改：

| 清理对象 | 默认 | 配置项 | 说明 |
| --- | --- | --- | --- |
| 作业日志 `data/logs/*.log`（含 `.json`） | 7 天 | `retention.days` | `0` = 不清理 |
| 发布历史 `data/history.jsonl` | 7 天 | 同上 | 按记录里的 `time`（北京时间）判断；**解析不出时间的记录一律保留** |
| 构建包 `data/pkg/*.tar.gz` | 7 天 + 每项目至少 3 个 | `retention.keep_pkg_days` / `retention.keep_pkg_copies` | 两个都为 0 才完全不清理 |

**构建包为什么是"天数 + 保底个数"两条**：只按天数的话，一天连发 10 次就攒 10 个 120MB 的包，
7 天规则一个都删不掉；只按个数的话，很久没发布的项目连最后一个历史包都会被删。所以：
超过天数的包会被删，但**每个项目最新 N 个永远保留**。

| 项 | 说明 |
| --- | --- |
| 什么时候清 | 面板启动时清一次，之后每 **6 小时**清一次；也可以在「构建环境 → 记录保留」点**立即清理** |
| 在哪里改 | 「构建环境 → 记录保留」三个输入框（日志/历史天数、构建包天数、构建包保底个数），或直接改 `projects.json` |
| 没配置过怎么办 | 全部回落到默认 **7 天 / 7 天 / 3 个**，不需要先写配置 |
| 删了构建包会怎样 | 对应历史记录显示「产物包已清理」；**回滚不受影响**（用服务器上的 `bak/app`、`bak/war`），**重新发布也不受影响**（每次发布都重新构建） |
| 认不出项目的包 | 文件名不符合 `<项目>-<版本>.tar.gz` 的包一律不碰（可以安全地手工放东西进去） |

```jsonc
// projects.json（不写就用默认值）
"retention": {
  "days": 7,              // 作业日志 + 历史记录；0 = 不清理
  "keep_pkg_days": 7,     // 构建包按天；0 = 不按天数删
  "keep_pkg_copies": 3    // 每个项目至少保留最新几个；0 = 不保底
}
```

对应接口：`POST /api/retention {"days":7,"keep_pkg_days":7,"keep_pkg_copies":3}`（只传要改的字段即可），
`POST /api/maintenance/prune` 立即清一次并返回统计
（`{"pruned": {"days":7,"logs":3,"history":10,"history_kept":42,"pkg":8}}`）。

### 部署 war 到外部 Tomcat

把「部署模式」选成 `tomcat`，**启动命令不用自己写**——面板会自动装一个标准重启脚本
`<ROOT>/bin/tc-restart.sh`，并用 `sh {root}/bin/tc-restart.sh` 调用它。

**最简配置只要 4 项**（其余自动推导）：

```json
{
  "deploy_mode": "tomcat",
  "tomcat_home": "/opt/tomcat",
  "artifact": "target",
  "deploy_as": "ROOT.war"
}
```

| 你填 | 面板自动得出 |
| --- | --- |
| `tomcat_home` | `tomcat_webapps` = `<home>/webapps`<br>`remote_root` = `<home>`（Tomcat 根目录本身，**不再套 `deploy/`**）<br>`exec_cwd` = `<home>`<br>`exec_start` = `sh {root}/bin/tc-restart.sh` |
| `artifact: target` | 自动挑 `target/` 里**最新的 .war**（忽略 `-sources`） |
| `deploy_as` 留空 | 默认 `ROOT.war` |

产物与元数据直接落在 Tomcat 根目录下：

```
<home>/app/           当前版本产物（含 .deploy-manifest.json）
<home>/bak/app|war/   产物备份 / war 备份
<home>/bin/           tc-restart.sh
<home>/temp/          上传的包、重启日志
```

> 老配置里的 `<home>/deploy` 已经是默认值的另一层写法：打开项目保存一次就会变回 `<home>`，
> 服务器上旧的 `<home>/deploy/{app,bak,bin}` 需要手工搬到 `<home>/`（先备份）。

**产物路径三种写法：**

```jsonc
"artifact": "target"          // 目录：自动挑最新 .war   ← 推荐，升级版本不用改
"artifact": "target/*.war"    // glob：自动挑最新匹配项
"artifact": "target/app.jar"  // 具体文件：原样使用
```

这样以后 war 从 `0.15.2` 升到 `0.15.3`，**面板配置一个字都不用改**。

**标准重启脚本 `tc-restart.sh` 做什么：**

| 命令 | 行为 |
| --- | --- |
| `sh tc-restart.sh` | 重启（默认） |
| `sh tc-restart.sh status` | 查看状态，未运行返回非 0 |
| `sh tc-restart.sh stop` | 只停止 |
| `sh tc-restart.sh start` | 只启动 |

脚本内部：

1. **按 `catalina.base=<tomcat_home>` 精确匹配 PID** —— 不用 `pkill -f tomcat`，同机多个 Tomcat 不会互相误伤
2. 先 `SIGTERM` 优雅关闭，等 `TOMCAT_STOP_TIMEOUT`（默认 20 秒）超时才 `kill -9`
3. 启动前清理残留的 `temp/catalina.pid`
4. **在 `CATALINA_HOME` 下执行 `bin/startup.sh`** —— Spring 应用必须在 Tomcat 根目录启动，否则读不到配置

仓库里也放了一份独立版 [server/tomcat/tc-restart.sh](../server/tomcat/tc-restart.sh)，
可以不经过面板直接拷到服务器上用：

```bash
sh tc-restart.sh /root/soft/apache-tomcat-9.0.86-end          # 重启
sh tc-restart.sh /root/soft/apache-tomcat-9.0.86-end status   # 查看状态
```

**其它要点：**

- 钩子会先删掉同名解包目录，否则 Tomcat 可能继续跑旧代码
- `deploy_as: "ROOT.war"` 可以部署成根路径（Tomcat 独占时）
- 回滚同样把上一版 war 放回 `webapps`

## `transport: local`

面板和目标应用在同一台机器时用，完全不碰 SSH：

- Linux：`remote_root` 直接写 `/opt/apps/demo`
- Windows：**路径按 POSIX 语义给**（面板会通过 bash 操作文件），例如 `/c/Users/me/app`，
  并确保装了 Git Bash

## 安全边界

- 默认只监听 `127.0.0.1`；要对外开，先设 `server.token`，再改 `bind`。
- 私钥只被面板读取用于 SSH，不会出现在日志里；密钥库**只存路径不存内容**。
- 项目 ID 强制正则 `^[a-z][a-z0-9-]{1,30}$`，防止路径穿越。
- 每个项目一把作业锁，同一项目不会并发发布。
- 面板**不会**在服务器上创建用户、改 sudoers、装 systemd。

## 前端开发

```bash
cd deploy-pipeline/panel/frontend
pnpm install
pnpm dev          # 本地开发，默认 http://localhost:5173/static/
pnpm typecheck    # TypeScript 严格检查
pnpm build        # 构建到 ../static/，后端可直接 serve
```

`vite.config.ts` 已设置 `base: /static/`，并拆分 React、Radix 与图标 vendor 包；普通使用者不需要执行前端构建，
仓库中的 `panel/static/` 已包含可运行的生产资源。

## 测试

```bash
cd deploy-pipeline/panel
python -m unittest test_panel.py        # 220 项：打包/摘要/版本号时区/作业日志/记录保留/Tomcat/配置/HTTP/密钥库/健康检查/诊断接口/日志查看
python -m unittest test_diagnostics.py  # 15 项：jstat/heap_info/线程栈/直方图/报告/规则
python -m unittest test_llm.py          # 9 项：证据包/脱敏/模型输出解析/自动重试
python test_simple_e2e.py             # 7 项：真跑发布/备份/失败还原/演练/保留策略/回滚/不越界
```

E2E 用 `transport=local`，真实执行 `打包 → 上传 → 备份 → 解压 → 执行脚本`，不 mock 任何一步。
Linux 上直接跑；Windows 上需要 Git Bash。

## 和其它方案的关系

```
deploy-pipeline/
├── ci/               托管 CI 触发（GitHub Actions / GitLab CI）
├── local/            本机一条命令发布（deploy.sh 那套，带软链和健康检查）
├── selfhost/         自建 git + push 钩子 / webhook
└── panel/            ← 这个：Web 面板，极简三步流程
```

> 注意：面板走的是**极简流程**（备份目录 + 执行脚本 + 面板自己探健康），和 `server/deploy.sh` 那套
> （`releases/` + `current` 软链 + systemd + `healthcheck.sh`）**不是同一条路径**。
> 两者都有"健康检查不过就回滚"，但一个是面板驱动、一个是服务器脚本驱动。
> `deploy-simple.ps1` 与面板行为一致。

## 常见问题

| 现象 | 原因 / 处理 |
| --- | --- |
| `包结构不对，缺少 app/ 目录` | 产物没被打进包，检查 `artifact` 配置 |
| `sha256 不一致` | 上传中断；面板自动重试 3 次，仍失败则中止（不会改动目标目录） |
| `sh: ./program.sh: No such file or directory` | 「启动脚本」是在 `{root}/app` 里执行 `./program.sh` 的；脚本只放在部署根目录时（本项目约定）找不到。改用「启动命令」：`cd {root} && ./program.sh stop && … && ./program.sh start`，并把 `app/*.jar` 拷到根目录 |
| `脚本执行失败，还原备份` | 启动命令跑不起来；已自动还原上一版，看日志里的真实报错 |
| `没有可回滚的备份` | 首次部署还没产生备份 |
| 打包后二进制没有执行权限 | 在项目的 `exec` 里加上文件名或 glob |
| 填了健康检查却一直显示「未配健康检查」 | 方式选中的那一项没填：`http` 要 URL、`cmd` 要命令、`port` 要端口、`process` 要关键字 |
| 卡片一直显示「检查已关闭」 | 项目的健康检查总开关关掉了：编辑配置 → 服务器 → 发布与健康检查 → 打开「启用健康检查」 |
| 发布被自动回滚了 | 健康检查没通过。日志里有 `✗ 健康检查未通过：…`，按那条原因修（端口/接口/进程名）；只想先发上去就关掉「不过就自动回滚」 |
| 非 web 项目怎么判健康 | 用 `cmd` 或 `process`。例：`pgrep -f statistic-jar-with-dependencies.jar`；`cmd` 方式与 `sh -c` 不同，不会自己匹配自己 |
| 重启面板后作业日志会没吗 | **不会**：输出实时推给浏览器，同时落盘到 `data/logs/<作业 id>.log`。默认只留最近 7 天（可在「构建环境 → 记录保留」里改，0 = 不清理） |
| 构建包什么时候会被删 | 默认超过 7 天删、但每个项目最新 3 个永远保留（「构建环境 → 记录保留」可改）。删掉后历史详情显示「产物包已清理」，**回滚和重新发布都不依赖它** |
| 保存表单 / 状态刷新都要卡十几秒 | 系统自带的 OpenSSH 8.1p1 在设了 `ConnectTimeout` 时会等到超时才连上，每次探测白等 15s。面板会自动挑版本更新的 ssh（Windows 上一般用 Git 自带的 10.x），重启面板后生效；也可用 `PANEL_SSH` 指定客户端 |
| Windows 上 `ssh` 报错 | 先用「SSH 密钥库 → 测试」定位；面板默认用版本更新的 OpenSSH，需要固定某份客户端时设 `PANEL_SSH`（系统自带或 Git 自带的 `ssh.exe` 都可以） |
| Windows 上解压报 `Cannot connect to C:` | 面板已自动加 `--force-local`；若仍失败，把项目目录放到不带盘符的挂载路径下 |

