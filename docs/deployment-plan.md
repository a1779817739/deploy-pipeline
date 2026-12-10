# 一个具体项目的面板部署方案

以 **订单服务（order-service，Spring Boot + Maven）** 为例，从零到上线，再到日常发布、回滚、演练。
每一步都给**可直接复制执行的命令**和**预期结果**，照着做即可。

> 这份文档讲的是 **Web 面板极简路径**（`panel/panel.py`）。
> 如果你要用 CI / systemd / 健康检查，看 [design.md](design.md) 的「服务器脚本路径」和仓库根目录 README。
> 换成 Node / Go 项目？只改「构建命令 / 产物路径 / 启动方式」三处，其余流程一样。

---

## 零、先明确这套方案要解决什么

| 现在的问题 | 面板怎么解 |
|---|---|
| 手工 scp 覆盖 jar，传到一半断网就废了 | 先传完整包 + 双端 sha256 比对，不合格不切换 |
| 覆盖后起不来，旧版本已经没了 | 发布前把旧 `app/` 移进 `bak/app/<时间戳>/`，启动失败自动还原 |
| 不知道线上是哪个版本 | 包内 `.deploy-manifest.json` + 面板 `data/history.jsonl` |
| 回滚要重新打包传输 | 把 `bak/app/<时间戳>/` 换回 `app/` 再执行启动脚本 |

**它不负责的事情**：数据库迁移、文件存储、健康检查、systemd 托管。这些要项目自己保证。

---

## 一、本项目的基本信息（先填这张表）

| 项 | 值 |
|---|---|
| 项目 ID | `order-service`（小写字母开头，可含数字/短横线） |
| 本地代码目录 | `D:/work/order-service` |
| 构建命令 | `mvn -B -DskipTests package && mkdir -p dist && cp target/*.jar dist/ && cp program.sh dist/` |
| 构建产物路径 | `dist`（目录：jar + 启动脚本一起进包） |
| 启动方式 | 启动脚本 `program.sh`（推荐），或启动命令 `java -jar ...` |
| 目标服务器 | `10.0.2.11` |
| 远端部署目录 | `/opt/apps/order-service`（留空则用 `/opt/apps/<项目ID>`） |
| 保留备份数 | `5` |

**开工前把这张表填对**，后面所有配置都是从这里抄过去的。

---

## 二、阶段 0：前置检查（5 分钟）

### 2.1 本机（构建机）

```bash
python3 --version          # 面板需要 3.7+
java -version              # 本地要能构建
mvn -version               # 同上
cd D:/work/order-service && git status   # 代码目录存在
```

先在本地确认能构建成功，**不要拿服务器当试验场**：

```bash
cd D:/work/order-service
mvn -B -DskipTests package
ls -lh target/*.jar
# 预期：target/order-service-1.0.0.jar 存在
```

### 2.2 服务器

面板路径**不需要初始化服务器**，只要确认：

```bash
# 用部署用的 SSH 账号登录（root 或普通用户均可，只要有写目标目录的权限）
ssh root@10.0.2.11

# 有 bash / tar / mktemp
for c in bash tar mktemp; do command -v "$c" >/dev/null && echo "ok $c" || echo "MISS $c"; done

# 目标目录可写（首次不存在也没关系，面板会创建）
mkdir -p /opt/apps/order-service && touch /opt/apps/order-service/.write-test && rm /opt/apps/order-service/.write-test
echo "server ok"
```

不需要：`systemd`、`sudo`、`deployer` 用户、`pipeline.env`、服务器上的 JDK/Node/git。

---

## 三、阶段 1：启动面板、配置构建环境

### 3.1 启动面板

```bash
cd deploy-pipeline/panel
cp projects.example.json projects.json     # 或留空，用页面里的「新建项目」
python3 panel.py
# → http://127.0.0.1:8770
```

### 3.2 配置构建环境（全局，一次）

点右上角 **🔧 构建**：

| 字段 | 示例 | 说明 |
|---|---|---|
| JDK 目录 | `C:/Program Files/Zulu/zulu-21` | 作为 `JAVA_HOME` 传给构建命令 |
| Maven 目录 | `D:/tool/apache-maven-3.8.8` | 它的 `bin` 会加进 `PATH`；留空用系统 `mvn` |
| Maven 可执行名 | `mvn` | 一般不用改 |
| 默认构建命令 | `mvn -B -DskipTests package` | 项目没填构建命令时用它 |

点「检测环境」会实际跑 `java -version` / `mvn -v`，确认配得对不对。

### 3.3 登记 SSH 密钥（一次，或多个项目复用）

点右上角 **🔑 密钥**：

1. 点 **「＋ 生成新密钥」**（推荐）：面板在仓库的 `.ssh-deploy/` 下生成一对空口令密钥，并自动登记。
2. 或者点「新增密钥」，填已有私钥的**绝对路径**（支持 `~`）。
3. 点该密钥的 **「公钥」**，复制公钥；到服务器上装：

```bash
# 服务器上，root 执行（目标用户按实际改）
install -d -m 700 -o root -g root /root/.ssh
echo 'ssh-ed25519 AAAA... deploy-pipeline' >> /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys
```

4. 回面板点 **「测试」**，填一次服务器 IP（会记住），看到 `ok` / `root` 即成功。

> 密钥**必须没有口令**：面板用 `BatchMode=yes`，带口令的私钥无法自动解锁。

### 3.4 新建项目

点右上角 **「＋ 新建项目」**，按下表填：

| 字段 | 填 |
|---|---|
| 项目 ID | `order-service` |
| 显示名称 | `订单服务` |
| 本地代码目录 | `D:/work/order-service` |
| 构建产物路径 | `dist`（目录：里面同时放 jar 和 `program.sh`；也可写具体文件或 `target/*.jar`） |
| 构建命令 | `mvn -B -DskipTests package && mkdir -p dist && cp target/*.jar dist/ && cp program.sh dist/`（留空继承全局默认） |
| 启动脚本（推荐） | `program.sh` |
| 启动动作 / 停止动作 | `start` / `stop`（默认即可） |
| 部署模式 | `service` |
| 传输方式 | `ssh` |
| 目标服务器 | `10.0.2.11` |
| 远端部署目录 | `/opt/apps/order-service` |
| 保留版本数 | `5` |
| SSH 密钥 | 「使用密钥库中的密钥」选刚登记的那条 |

保存后，项目卡片会出现在主页。

#### 启动脚本怎么写

两种放法，面板都会用（**推荐第 1 种**）：

1. **放部署根**：把 `program.sh` 放到服务器 `{root}`（例如 `/opt/apps/order-service/program.sh`），
   面板会以 `{root}` 为工作目录执行 `./program.sh start|stop`，脚本不随包发布、改脚本不用重新打包；
2. **随包发布**：让构建产物目录（示例是 `dist/`）里同时包含 jar 和脚本，
   面板解压后以 `{root}/app` 为工作目录执行。

查找顺序是 `{root}/<脚本>` 优先，找不到再回退 `{root}/app/<脚本>`，日志里会打印实际工作目录。
脚本里的相对路径（`JAVA_HOME=../jdk`、`./logs`、`-jar xxx.jar`）以它所在的目录为准。

```bash
# 随包发布的构建命令示例：构建后把 jar 和脚本放进 dist/
mvn -B -DskipTests package && mkdir -p dist && cp target/*.jar dist/ && cp program.sh dist/
```

```bash
#!/bin/bash
APP_HOME="$(cd "$(dirname "$0")" && pwd)"
PID_FILE="$APP_HOME/app.pid"
JAR="$(ls "$APP_HOME"/*.jar 2>/dev/null | head -n 1)"

start() {
  if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    echo "already running"; exit 0
  fi
  [ -n "$JAR" ] || { echo "no jar found in $APP_HOME" >&2; exit 1; }
  nohup java -Xms512m -Xmx1g -jar "$JAR" \
    > "$APP_HOME/app.log" 2>&1 &
  echo $! > "$PID_FILE"
  echo "started pid $(cat "$PID_FILE")"
}

stop() {
  if [ -f "$PID_FILE" ]; then
    kill "$(cat "$PID_FILE")" 2>/dev/null || true
    rm -f "$PID_FILE"
  fi
  echo "stopped"
}

case "$1" in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  *) echo "usage: $0 {start|stop|restart}"; exit 1 ;;
esac
```

> 如果你不想用脚本，也可以在「高级选项」里填「启动命令」`exec_start`，比如
> `sh bin/startup.sh`。**填了启动脚本时，启动命令会被忽略。**
>
> 二进制文件（Go / Rust）记得在项目「可执行文件」里填文件名或 glob，例如 `app,bin/*`，
> 否则跨平台打包可能丢失执行位。

#### 关于健康检查字段

项目表单里的「发布与健康检查」现在**真的会执行**：发布/重启之后按 `health_method` 探一次。

| 方式 | 填什么 | 判定 |
| --- | --- | --- |
| `http` | 健康检查 URL | 2xx / 3xx 算健康 |
| `cmd` | 健康检查命令（在服务器 `app/` 里执行） | 退出码 0 算健康 |
| `port` | 端口（留空 = 项目「服务端口」） | TCP 能连算健康 |
| `process` | 进程关键字 | `pgrep -f` 能匹配算健康 |

- 四者都留空 = 不检查，行为和以前一样（只看启动脚本退出码）。
- 填了但探不过：默认**自动回滚到上一版**，本次发布算失败；不想要这个行为就关掉「健康检查不通过就自动回滚」。
- 非 web 项目（后台 worker、jar、单二进制）用 `cmd` 或 `process`，不需要 `/health` 接口。
- 重试次数与间隔用项目里的「健康检查重试」（间隔取全局默认 2s）。

---

## 四、阶段 2：首次发布

### 4.1 先「演练」（不备份、不切换、不执行脚本）

点项目卡片上的 **演练**，日志应类似：

```
==> 项目 order-service（演练，不切换）
==> 构建  (D:/work/order-service)
    $ mvn -B -DskipTests package
...
==> 打包
    版本：20261207-081202-a1b2c3d
    内容摘要：3d3488de7b2a9e38
    包大小：48.3 KB
    sha256：4bc3fc05...dc784d
==> 主机 10.0.2.11
    上传（第 1 次）
    sha256 一致 ✓
==> 远端：备份 → 解压
    演练完成：解出 N 个文件（未备份、未切换、未执行脚本）
✓ 完成
```

**验收**：服务器上 `ROOT/temp/` 会被清理；`ROOT/app/` 不会出现（或保持原样）。

### 4.2 再「发布」

点 **发布**。日志末尾应出现：

```
==> 远端：备份 → 解压
    停止旧服务：./program.sh stop
    备份：/opt/apps/order-service/bak/app/20261207-161202
    解压完成：/opt/apps/order-service/app
    已补执行位：program.sh
    执行：./program.sh start
    完成
✓ 完成
```

### 4.3 上线验收（照单打勾）

```bash
# 在服务器上执行
ROOT=/opt/apps/order-service

# 1) 产物在位
ls -la "$ROOT/app/"

# 2) 版本信息
cat "$ROOT/app/.deploy-manifest.json"
# 预期含 version / commit / content_sha / built_at / source

# 3) 启动脚本确实在跑（按你的 program.sh 实际进程名改）
ps -ef | grep '[o]rder-service' || true

# 4) 应用端口
ss -lntp | grep ':8081 ' || echo '端口未监听'

# 5) 有备份说明不是第一次发布
ls -1dt "$ROOT"/bak/app/* 2>/dev/null | head
```

面板卡片上的「当前版本」应显示刚发布的版本号；`历史版本 N` 里能看到这条记录。

---

## 五、阶段 3：上线前必须做的「失败演练」（30 分钟）

**没演练过的回滚，等于没有回滚。** 趁还没出事，先走一遍。

### 5.1 演练一：构建失败 → 服务器完全没动

把项目「构建命令」临时改成 `mvn -B -DskipTests package -Dmaven.compiler.source=999`，点 **发布**：

```
$ mvn ...
[ERROR] ...
✗ 命令失败（退出码 1）
```

**验收**：服务器上 `ROOT/app/` 内容和版本没变；`ROOT/bak/app/` 没有新增备份。

### 5.2 演练二：启动脚本失败 → 自动还原上一版

1. 先成功发布一版 v1。
2. 把 `program.sh` 的 `start` 改成 `exit 1`，再点 **发布** v2。
3. 日志应出现：

```
    脚本执行失败，还原备份
    已还原：/opt/apps/order-service/app
✗ 命令失败（退出码 1）
```

4. 到服务器确认 `ROOT/app/` 里仍是 v1 的文件（看 `manifest` 或文件时间）。
5. 注意：**旧进程可能已经被停止**，面板不会自动拉起旧版本；需要重新发布或点 `⋯` → **执行脚本** 手动启动。

### 5.3 演练三：手动回滚

点 **回滚**（弹窗留空 = 回到 `bak/app/` 最新一份）：

```
==> 回滚 order-service 到上一版
--- 主机 10.0.2.11
  当前产物已备份：bak/app/20261207-xxxx
  已还原产物：bak/app/20261207-yyyy -> app
--- 重启（应用回滚后的版本，10.0.2.11）
...
✓ 完成
```

回滚后，面板「历史版本」里会多一条 `rollback` 记录，详情里能看到实际恢复的版本号。

---

## 六、阶段 4：日常发布流程（每次 3 分钟）

```
① 本地改代码 → 自测 → 提交
② 打开面板 http://127.0.0.1:8770
③ 找到 order-service 卡片，点【发布】
④ 盯日志到「完成」，或看卡片状态
⑤ 打开「历史版本」确认版本号
```

**只做这一件事，不要 SSH 上去手工改 `app/` 里的文件。** 手工改动会在下次发布时被新目录覆盖。
需要改配置（如 `application.yml`）就写进构建产物，或让应用读取外部绝对路径。

---

## 七、阶段 5：出问题怎么办

### 7.1 决策树

```
线上不对
  │
  ├─ 是新版本引入的吗？（回滚后好了 → 是）
  │     └─ 点【回滚】，把上一版目录换回来。然后本地复现、修、重新发。
  │
  ├─ 回滚了还是不对？
  │     └─ 不是代码问题：查数据库 / 外部依赖 / 配置 / 流量。
  │        回滚只回代码，不回数据！
  │
  └─ 服务整个挂了
        └─ ssh 上去看 app.log / 启动脚本日志
           需要止血：直接在服务器上执行 ./program.sh stop
```

### 7.2 排障命令速查

```bash
# 当前版本
cat /opt/apps/order-service/app/.deploy-manifest.json

# 启动日志（按你的 program.sh 写法）
tail -f /opt/apps/order-service/app/app.log

# 有哪些备份可回
ls -1dt /opt/apps/order-service/bak/app/* | head

# 临时目录残留
ls -lah /opt/apps/order-service/temp/
```

### 7.3 常见报错对照

| 报错 | 原因 | 处理 |
|---|---|---|
| `本地代码目录不存在` | `workdir` 填错 | 检查项目配置 |
| `构建产物不存在` / `构建产物匹配不到文件` | 构建失败或 `artifact` 写错 | 手动跑构建命令；目录模式会自动挑最新文件 |
| `包结构不对，缺少 app/ 目录` | 打包逻辑异常 | 检查 `panel.py` 打包段和 `artifact` |
| `sha256 不一致` | 传输中断 / 磁盘满 | 面板自动重试 3 次；仍失败查 `df -h` |
| `脚本执行失败，还原备份` | 启动脚本报错 | 看面板日志真实输出；修好后重新发布 |
| `没有可回滚的备份` | 首次部署还没产生备份 | 正常现象；至少成功发布过一次才有 |
| 卡片「查询失败」 | SSH 连不上 / 权限不足 | 本机 `ssh -i key user@host 'echo ok'` 验证 |
| 打包后二进制没有执行权限 | `exec` 没配置 | 项目「可执行文件」填 `app,bin/*` |
| Windows 上解压报 `Cannot connect to C:` | Git Bash 的 tar 把盘符当主机 | 面板已自动加 `--force-local`；仍失败把项目放到不带盘符的挂载路径 |

---

## 八、阶段 6（可选）：接 CI

面板跑在你电脑上，关机就发不了版。想「push 即部署」：

1. 把 `ci/` 和 `server/` 提交进代码仓库；
2. 按 [README.md](../README.md) 的「服务器脚本路径」配置服务器、密钥和 GitHub Secrets；
3. **注意**：CI 用的是 `server/deploy.sh` 那一套（`releases/` + `current` + systemd），
   和面板的 `app/` + `bak/` **不是同一条路径**，不要混用同一个 `remote_root`。

---

## 九、附：完整配置

### 9.1 `projects.json` 项目片段

```json
{
  "id": "order-service",
  "name": "订单服务",
  "transport": "ssh",
  "deploy_mode": "service",
  "workdir": "D:/work/order-service",
  "build_cmd": "mvn -B -DskipTests package && mkdir -p dist && cp target/*.jar dist/ && cp program.sh dist/",
  "artifact": "dist",
  "service_script": "program.sh",
  "service_start": "start",
  "service_stop": "stop",
  "exec": ["program.sh"],
  "remote_root": "/opt/apps/order-service",
  "hosts": ["10.0.2.11"],
  "ssh_key_ref": "prod-key",
  "keep_releases": 5
}
```

### 9.2 服务器目录

```
/opt/apps/order-service/
├── temp/                             上传包 + 解压暂存（自动清理）
├── bak/
│   └── app/20261207-161202/          上一版完整产物
└── app/                              当前版本产物
    ├── order-service-1.0.0.jar
    ├── program.sh
    └── .deploy-manifest.json
```

### 9.3 面板自身数据

```
panel/
├── projects.json                     项目 / 构建 / 密钥登记 / 最近部署
└── data/
    ├── history.jsonl                 发布 / 回滚历史
    └── pkg/                          构建产物包
```

> 这些都在 `.gitignore` 里：本机重启保留，换机器/重新 clone 不保留，记得手动备份。

---

## 十、时间表

| 阶段 | 内容 | 耗时 | 谁做 |
|---|---|---|---|
| 0 | 前置检查 | 5 分钟 | 你 |
| 1 | 启动面板、构建环境、密钥、建项目 | 10 分钟 | 你 |
| 2 | 首次发布（演练→发布） | 10 分钟 | 你 |
| 3 | 上线验收 | 5 分钟 | 你 |
| 4 | 失败演练（构建失败 / 启动失败 / 回滚） | 30 分钟 | **你，必做** |
| 5 | 日常发布 | 3 分钟/次 | 你 |

**首次接入约 1 小时，之后每次发版 3 分钟。**
