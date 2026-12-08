# 运维手册（Runbook）

面向「出事时照着做」的场景。先确认你用的是哪条路径：

| 你在用什么 | 服务器目录特征 | 部署逻辑 |
|---|---|---|
| **面板极简路径** | `app/`、`bak/app/`、`bak/war/`、`temp/` | 内嵌在 `panel/panel.py` |
| **服务器脚本路径** | `releases/`、`current` 软链、`shared/`、`.state/` | `server/deploy.sh` |

> 本文第一条命令默认在服务器上执行；面板相关命令在跑面板的本机执行。

---

## 一、面板极简路径

### 1.1 目录与文件速查

**本机（面板）**

| 路径 | 含义 |
|---|---|
| `panel/projects.json` | 项目、构建设置、SSH 密钥登记、最近一次部署 |
| `panel/data/history.jsonl` | 发布 / 回滚历史（追加写） |
| `panel/data/pkg/*.tar.gz` | 构建产物包（按天数 + 每项目保底个数自动清理） |
| `panel/data/logs/<作业 id>.log` / `.json` | 每次作业的完整输出 + 元信息（默认按天数保留，见下） |
| `panel/.ssh-deploy/` | 仓库内密钥（已 gitignore） |

**服务器（`remote_root`，默认 `/opt/apps/<项目>`）**

| 路径 | 含义 |
|---|---|
| `app/` | 当前版本产物，启动脚本在这里执行 |
| `app/.deploy-manifest.json` | 版本 / commit / 内容摘要 / 构建时间 |
| `bak/app/<时间戳>/` | 上一版完整产物，回滚用 |
| `bak/war/<时间戳>/` | 旧 Tomcat war（仅 war 模式） |
| `temp/` | 上传包 + 解压暂存，正常部署后自动清理 |

### 1.2 一条命令查清「现在跑的是什么」

```bash
# 服务器上：当前目录内容 + 版本
ls -la /opt/apps/order-service/app/
cat /opt/apps/order-service/app/.deploy-manifest.json 2>/dev/null

# 服务器上：有哪些备份可回滚
ls -1dt /opt/apps/order-service/bak/app/* 2>/dev/null | head

# 本机：面板历史（需要面板在跑）
curl -s 'http://127.0.0.1:8770/api/history?project=order-service&limit=20'
```

### 1.3 发布失败怎么查

| 现象 | 原因 | 处理 |
|---|---|---|
| `本地代码目录不存在` | `workdir` 填错 / 盘符没挂载 | 检查项目配置 |
| `构建产物不存在` / `构建产物匹配不到文件` | 构建失败或 `artifact` 写错 | 先在本地手动跑构建命令；目录模式会自动挑最新文件 |
| `sha256 不一致` | 上传中断 / 磁盘满 | 面板自动重试 3 次；仍失败查服务器 `df -h` |
| `包结构不对，缺少 app/ 目录` | 打包逻辑被改坏 / 产物路径异常 | 检查 `panel.py` 打包段和 `artifact` |
| `启动脚本失败` / `脚本执行失败，还原备份` | 启动命令报错 | 看面板日志真实输出；修好后重新发布 |
| `没有可回滚的备份` | 首次部署还没产生备份 | 正常现象；至少成功发布过一次才有 |
| `SSH 连接失败` / `Permission denied` | 私钥 / 用户 / 端口 / `authorized_keys` | 本机先跑 `ssh -i <key> <user>@<host> 'echo ok'` |

实时日志：看面板卡片打开的日志窗口（SSE）。每次作业的完整输出同时落盘到
`panel/data/logs/<作业 id>.log`（历史详情 →「查看日志」可直接回看），需要留档再复制出来。

### 1.4 回滚

面板卡片 → `回滚`，留空 = 回到 `bak/app/` 里最新一份；也可以填指定时间戳。

等价的服务器操作（确认时间戳后）：

```bash
ROOT=/opt/apps/order-service
TS=$(ls -1dt "$ROOT"/bak/app/* | head -1 | xargs basename)
# 先停服务（如果配置了停止脚本），再还原目录：
cd "$ROOT/app" && ./program.sh stop 2>/dev/null || true
rm -rf "$ROOT/app" && mv "$ROOT/bak/app/$TS" "$ROOT/app"
cd "$ROOT/app" && ./program.sh start
```

> 面板的「回滚」会自己按配置执行停止 / 启动脚本；上面的手工命令只是应急等价操作。

### 1.5 面板本身的问题

| 现象 | 原因 / 处理 |
|---|---|
| 启动报「端口 8770 已被占用」 | 旧面板进程还在。`netstat -ano \| findstr :8770`，`taskkill /PID <pid> /F` 后再启动 |
| 重启面板后作业不见了 | 正常：`JOBS`（排队/实时流）只在内存；输出已落盘在 `panel/data/logs/`，项目和历史在 `projects.json`、`data/history.jsonl` |
| 日志 / 历史记录莫名少了很多 | 自动清理按 `retention.days`（默认 7 天）删过期项；启动输出与 `[retention]` 日志能看到清了什么。要留更久就调大天数，或设 0 关闭 |
| 构建包不见了 | 默认超过 7 天且不在「每项目最新 3 个」里的会被删；历史详情会标「产物包已清理」。要留更久调 `retention.keep_pkg_days` / `keep_pkg_copies` |
| 重启面板后项目没了 | 检查启动时的 `--config` 是否指向了别的 `projects.json` |
| 想迁移面板 | 复制 `panel/projects.json`、`panel/data/`、`.ssh-deploy/` 到新机器同一路径 |
| 页面改了代码没生效 | `panel.py` 是单进程，改完必须重启面板 |
| 状态一直「查询失败」 | 面板到服务器 SSH 不通；先本机 `ssh` 验证 |

### 1.6 数据边界

- 发布只替换 `app/`：**不要把数据库、上传文件、日志写进 `app/`**，否则下一次发布会把它们移进 `bak/app/<时间戳>/`，新版本看不到。
- 回滚只还原代码目录：数据库 / 外部存储要自己备份与恢复。
- 面板发布后会按项目配置探健康（`http` / `cmd` / `port` / `process`），不通过自动回滚；
  什么都没配就只看启动脚本退出码。卡片上的健康徽标随时点 `⋯` → 检查健康 复探一次。

---

## 二、服务器脚本路径（CI / local / selfhost）

### 2.1 目录与文件速查

| 路径 | 含义 |
|---|---|
| `/opt/app/current` | 软链，指向当前生效的发布目录 |
| `/opt/app/current/app` | 应用主目录（systemd 的 WorkingDirectory） |
| `/opt/app/releases/<id>` | 每次发布的完整目录，`<id>` = `时间戳-sha7` |
| `/opt/app/releases/.incoming` | CI 上传的包暂存区 |
| `/opt/app/shared` | 跨版本持久数据（config/logs/uploads/data） |
| `/opt/app/.state/previous` | 上一个版本路径（回滚目标） |
| `/opt/app/.state/history.tsv` | 部署历史（时间、版本、commit、包 sha256） |
| `/opt/app/.state/last_good` | 最后一次通过健康检查的版本 |
| `/opt/app/pipeline.env` | 服务器端配置，权限 640 |
| `/opt/app/bin/deploy.sh` | 部署入口 |
| `/opt/app/bin/rollback.sh` | 回滚 |
| `/opt/app/bin/healthcheck.sh` | 健康检查 |
| `/var/log/app-deploy.log` | 部署日志 |

### 2.2 查当前版本

```bash
readlink -f /opt/app/current
cat /opt/app/current/.deploy-manifest.json
systemctl is-active app && systemctl status app --no-pager -l | head -20
tail -5 /opt/app/.state/history.tsv
```

### 2.3 回滚

```bash
# 回到上一版
sudo -u deployer /opt/app/bin/rollback.sh

# 看有哪些版本可选
sudo -u deployer /opt/app/bin/rollback.sh --list

# 回到指定版本
sudo -u deployer /opt/app/bin/rollback.sh 20261022-120000-abc1234
```

回滚后 `previous` 会交换，所以「回滚错了再滚回来」也成立。

### 2.4 部署失败排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `SSH 连接失败` | key / host / user / authorized_keys | 手动 `ssh -i key deployer@host` 验证 |
| `sha256 不一致` | 传输中断或磁盘满 | 查 `df -h`，重跑流水线 |
| `包内含有不安全路径` | 打包带了 `../` 或绝对路径 | 修打包脚本，用本仓库 `ci/package.sh` |
| `pre-deploy hook 失败` | hook 自己的问题 | 脚本在切换前退出，服务未受影响 |
| `健康检查未通过` | 应用起不来 / 端口不对 / 启动太慢 | 见 2.5 |
| `健康检查需要 curl 或 wget` | 服务器没装 | `apt install -y curl` |
| `已有部署在进行中` | 上一次部署卡住 | 确认无进程后删 `/opt/app/.state/deploy.lock` |

实时跟日志：

```bash
tail -f /var/log/app-deploy.log
journalctl -u app -n 100 --no-pager
```

### 2.5 健康检查失败的定位顺序

```bash
# 1) 进程起来了吗
systemctl status app --no-pager -l

# 2) 启动日志说什么
journalctl -u app -n 200 --no-pager

# 3) 端口监听了吗
ss -lntp | grep 8080

# 4) 本机直连健康端点
curl -v http://127.0.0.1:8080/health

# 5) 手动跑一遍健康检查脚本
APP_ROOT=/opt/app /opt/app/bin/healthcheck.sh
```

常见原因：

- 端口被旧进程占着（`Restart=on-failure` 但旧进程没退）→ `systemctl stop app && ss -lntp | grep 8080`
- 启动时间超过 `HEALTH_RETRIES × HEALTH_INTERVAL` → 调大这两个值
- 需要数据库/外部依赖，而依赖没就绪 → 把健康检查改成只校验「进程存活 + 端口可连」

### 2.6 首次接入

```bash
# ① 服务器上装
sudo bash install-server.sh

# ② 改配置
sudo vi /opt/app/pipeline.env

# ③ 把 CI 公钥放进 authorized_keys
sudo -u deployer mkdir -p ~deployer/.ssh
sudo -u deployer tee -a ~deployer/.ssh/authorized_keys <<'EOF'
ssh-ed25519 AAAA... ci@deploy
EOF

# ④ 手动放第一个版本验证链路
scp app-*.tar.gz deployer@host:/opt/app/releases/.incoming/
ssh deployer@host 'APP_ROOT=/opt/app /opt/app/bin/deploy.sh'

# ⑤ 启用服务
sudo systemctl enable --now app

# ⑥ 本地验证
/opt/app/bin/healthcheck.sh
```

### 2.7 生成 CI 用的密钥对

```bash
ssh-keygen -t ed25519 -C "ci-deploy@$(hostname)" -f ./ci_deploy -N ''
cat ci_deploy.pub     # → 服务器 authorized_keys
cat ci_deploy         # → CI Secret（SSH_PRIVATE_KEY）
```

固定 host key（可选但推荐）：

```bash
ssh-keyscan -p 22 your-server.com 2>/dev/null | tee ci_known_hosts
# 内容放进 CI Secret: SSH_KNOWN_HOSTS
```

---

## 三、磁盘与备份清理（两条路径通用原则）

- 面板：`bak/app/` 受 `keep_releases` 限制（默认 5）；
  `data/logs/` 与 `data/history.jsonl` **自动只留最近 7 天**（`retention.days`，0 = 关闭）；
  `data/pkg/` **自动按 7 天 + 每项目保底 3 个**清理（`keep_pkg_days` / `keep_pkg_copies`）。
  面板启动时清一次、之后每 6 小时一次；想立刻清就点「构建环境 → 记录保留 → 立即清理」
  （等价于 `POST /api/maintenance/prune`）。
  清理日志里会打印 `[retention] 清理了 N 个作业日志、M 条历史记录、P 个构建包`，
  启动输出里也有一行「记录保留：…」。
- 服务器脚本：`releases/` 默认保留 `KEEP_RELEASES` 个，`current` 和 `previous` 不会被清理。
- 检查残留：

```bash
# 面板
du -sh /opt/apps/*/bak /opt/apps/*/temp 2>/dev/null

# 服务器脚本
du -sh /opt/app/releases/* | sort -h | tail
ls -lh /opt/app/releases/.incoming/
```

## 四、紧急停服

```bash
# 面板路径：执行项目配置里的停止命令（通常是 program.sh stop）
cd /opt/apps/<项目>/app && ./program.sh stop

# 服务器脚本路径
sudo systemctl stop app
# 恢复
sudo systemctl start app
```
