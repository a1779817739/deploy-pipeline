# 服务器端执行指令清单

> 本清单整理 **deploy-pipeline 在目标服务器上实际执行的所有指令**，按"谁发起 / 在哪台机 / 是否需要 root / 风险"归档。
> 所有条目都来自仓库里的脚本与模板，已标注来源文件，方便逐条核对。
>
> 约定：
> - `{root}` = 项目配置里的 `remote_root`；`{home}` = Tomcat 的 `CATALINA_HOME`；
> - `{app}` = 产物主目录（`server` 路径是 `current/app`，`panel` 路径是 `{root}/app`）；
> - 标 **root** 的指令需要 root 或 sudo 白名单；
> - 标 **不执行** 的是模板里存在但运行时被跳过/未实现的，单独列在最后。

---

## 0. 三条部署路径先区分清楚

| 路径 | 服务器上需要什么 | 谁在服务器上执行 | 入口 |
| --- | --- | --- | --- |
| **A. 服务器脚本（CI / 本机 / 自建 git）** | systemd 单元 + sudoers 白名单 + `releases/` `current` 软链 | `deployer` 用户的 `deploy.sh` | `server/deploy.sh` |
| **B. Tomcat / service（面板）** | 只要 `bash` `tar` `mktemp` `find`，**不装 systemd、不写 sudoers** | SSH 登录用户（当前配置是 `root`） | `panel/panel.py` 远端脚本 |
| **C. 运维诊断 / 日志** | `curl/wget`、`pgrep`、`jdk`（可选） | 同上 | 面板「实时日志」「健康检查」「性能诊断」 |

> A 与 B 是**两套互不相通的目录结构**：A 用 `releases/<时间戳>` + `current` 软链 + systemd；
> B 用 `{root}/app` + `{root}/bak/app/<时间戳>` + 启动脚本。不要在同一条目录上混用。

---

## 1. 初始化阶段（只跑一次，root）

来源：[`server/install-server.sh`](../server/install-server.sh)、[`local/bootstrap.sh`](../local/bootstrap.sh)、[`selfhost/install-selfhost.sh`](../selfhost/install-selfhost.sh)

### 1.1 部署用户与目录树

```bash
# root
useradd --create-home --shell /bin/bash deployer
usermod -aG deployer deployer

install -d -m 2775 -o root       -g deployer {root}          # 关键：deployer 组可写，才能建 current 软链
install -d -m 2775 -o deployer   -g deployer {root}/releases
install -d -m 2775 -o deployer   -g deployer {root}/releases/.incoming
install -d -m 2775 -o deployer   -g deployer {root}/shared
install -d -m 2775 -o deployer   -g deployer {root}/.state
install -d -m 755  -o root       -g root     {root}/bin
install -d -m 775  -o root       -g deployer {root}/hooks    # pre-deploy 钩子目录
```

`2775` 的 setgid 位保证子目录继承 `deployer` 组，否则后续解压会因属组不对而失败。

### 1.2 安装脚本与配置

```bash
install -m 755 -o root -g root bin/deploy.sh       {root}/bin/deploy.sh
install -m 755 -o root -g root bin/rollback.sh     {root}/bin/rollback.sh
install -m 755 -o root -g root bin/healthcheck.sh  {root}/bin/healthcheck.sh
install -m 640 -o root -g deployer pipeline.env.example {root}/pipeline.env   # 仅当不存在

# 部署日志（deployer 可写）
touch  /var/log/{app}-deploy.log
chown  deployer:deployer /var/log/{app}-deploy.log
chmod  664 /var/log/{app}-deploy.log
```

### 1.3 sudoers 白名单

```bash
sed -e "s|@DEPLOY_USER@|deployer|g" ... server/sudoers/deployer > /etc/sudoers.d/deployer
chmod 440 /etc/sudoers.d/deployer
visudo -c -f /etc/sudoers.d/deployer      # 语法错则立即删除该文件
```

实际授予的权限（[`server/sudoers/deployer`](../server/sudoers/deployer)）：

```
Defaults:deployer !requiretty
deployer ALL=(root) NOPASSWD: /bin/systemctl  restart|stop|start|status|is-active <SERVICE_NAME>
deployer ALL=(root) NOPASSWD: /usr/bin/systemctl restart|stop|start|status|is-active <SERVICE_NAME>
deployer ALL=(root) NOPASSWD: /bin/ln -sfn {root}/releases/* {root}/current
deployer ALL=(root) NOPASSWD: /usr/bin/ln -sfn {root}/releases/* {root}/current
```

> 注意：`deploy.sh` / `rollback.sh` 实际用的是 `mv -Tf`（原子 rename）而不是 `ln -sfn` 切换软链，
> 所以白名单里那两条 `ln` 规则在当前代码路径上**用不到**；真正起作用的是 systemctl 那 10 条。
> 初始化后必须亲眼确认 `sudo -l -U deployer` 里**没有** `NOPASSWD: ALL`。

### 1.4 systemd 单元

```bash
sed -e "s|@APP_NAME@|{app}|g" ... server/systemd/app.service > /etc/systemd/system/{SERVICE_NAME}.service
systemctl daemon-reload
systemctl enable --now {SERVICE_NAME}      # 手工步骤，初始化脚本只做 daemon-reload
```

单元关键项（[`server/systemd/app.service`](../server/systemd/app.service)）：

```ini
WorkingDirectory={root}/current/app
ExecStart={root}/current/app/{app}          # jar: /usr/bin/java -jar ...；node: /usr/bin/node ...
Restart=on-failure
NoNewPrivileges=true
PrivateTmp=true
SyslogIdentifier={app}
```

### 1.5 Webhook 接收器（方案 B，可选）

```bash
install -m 755 selfhost/webhook-server.py {root}/bin/webhook-server.py
sed ... selfhost/systemd/webhook.service > /etc/systemd/system/{app}-webhook.service
systemctl daemon-reload && systemctl enable --now {app}-webhook
```

### 1.6 自建 git（方案 A'，可选）

```bash
git init --bare --shared=group /srv/git/{app}.git
chown -R deployer:deployer /srv/git/{app}.git
install -m 755 -o deployer -g deployer <生成后的 hook> /srv/git/{app}.git/hooks/post-receive
bash -n /srv/git/{app}.git/hooks/post-receive          # 钩子写错会导致 push 静默失败

# 日志 + 轮转
touch /var/log/git-deploy.log && chown deployer:deployer /var/log/git-deploy.log && chmod 664 /var/log/git-deploy.log
install -m 644 <logrotate 配置> /etc/logrotate.d/git-deploy
```

### 1.7 依赖安装（bootstrap 会做）

```bash
apt-get update -qq && apt-get install -y -qq tar gzip coreutils util-linux
# 或 yum install -y -q tar gzip coreutils util-linux
# HTTP 健康检查需要 curl 或 wget 之一
```

### 1.8 Nginx 反代（可选）

```bash
# 拷贝后 systemctl reload nginx（模板不自动安装）
cp server/nginx/app.conf /etc/nginx/conf.d/{app}.conf
nginx -t && systemctl reload nginx
```

---

## 2. 一次部署：A 路径（`server/deploy.sh`）

来源：[`ci/remote-deploy.sh`](../ci/remote-deploy.sh)、[`local/deploy-here.sh`](../local/deploy-here.sh)、[`server/deploy.sh`](../server/deploy.sh)、[`server/healthcheck.sh`](../server/healthcheck.sh)

### 2.1 CI / 本机侧（连接服务器）

```bash
ssh -i <key> -p 22 -o BatchMode=yes -o StrictHostKeyChecking=accept-new deployer@<host> 'echo ok'
ssh ... deployer@<host> "mkdir -p {root}/releases/.incoming"
scp -P 22 -i <key> <pkg>.tar.gz deployer@<host>:{root}/releases/.incoming/
ssh ... deployer@<host> "sha256sum {root}/releases/.incoming/<pkg>.tar.gz"     # 与本地比对
```

### 2.2 远端部署入口

```bash
# 部署用户身份；不经过 CI 时的等价写法
sudo -u deployer APP_NAME={app} APP_ROOT={root} SERVICE_NAME={SERVICE_NAME} \
     {root}/bin/deploy.sh {root}/releases/.incoming/<pkg>.tar.gz

# 演练（只解压校验，不切换不重启）
{root}/bin/deploy.sh --dry-run <pkg>

# 不指定包 = 取 .incoming 里最新的 tar.gz
{root}/bin/deploy.sh
```

### 2.3 `deploy.sh` 内部依次执行

| 步骤 | 指令 | 说明 |
| --- | --- | --- |
| 1 | `. {root}/pipeline.env` | 无 systemd 时唯一配置来源 |
| 2 | `mkdir -p {root}/{releases,releases/.incoming,.state,shared}` | 幂等 |
| 3 | `flock -n 9` on `{root}/.state/deploy.lock` | 并发保护，抢不到锁直接失败 |
| 4 | `tar -tzf <pkg>` | 合法性校验 |
| 5 | `tar -tzf <pkg> \| grep -nE '^/\|(^\|/)\.\.(/\|$)'` | 拒绝绝对路径 / `..` 穿越 |
| 6 | `tar -tvzf <pkg> \| awk '$1~/^l/'` | 拒绝指向包外的软链 |
| 7 | `sha256sum <pkg>`、`du -h <pkg>` | 记录指纹与大小 |
| 8 | `tar -xzf <pkg> -C {MANIFEST_TMP} <entry>` | 抽取 `.deploy-manifest.json` |
| 9 | `mkdir -p {root}/releases/<YYYYmmdd-HHMMSS>-<sha7>` | 版本目录 |
| 10 | `tar -xzf <pkg> -C <release> --no-same-owner --no-same-permissions` | **不给包内 uid 造成提权** |
| 11 | `chmod -R u+rwX,go+rX <release>` | 统一权限 |
| 12 | `ln -sfn {root}/shared/{config,logs,uploads,data} {app}/<同名>` | 持久化目录不入包 |
| 13 | `{root}/hooks/pre-deploy.sh <release>` | 存在且可执行才跑；**回滚时也会跑** |
| 14 | `ln -s <release> {root}/current.new.<pid>` + `mv -Tf` 到 `current` | 原子切换 |
| 15 | `sync` | `DEPLOY_SYNC=0` 可关 |
| 16 | `sudo -n systemctl restart {SERVICE_NAME}` | 见 2.4 |
| 17 | `{root}/bin/healthcheck.sh` | 见 2.5 |
| 18 | 写 `.state/last_good`、`.state/previous`、`.state/history.tsv` | |
| 19 | `rm -f` 已消费的包（仅当包在 `.incoming/` 下） | |
| 20 | `find {root}/releases -mindepth 1 -maxdepth 1 -type d ! -name '.*'` + `rm -rf` | 只保留 `KEEP_RELEASES` 个，跳过 current/previous/last_good |

### 2.4 重启的三种走法（按优先级）

```bash
# 1) pipeline.env 里配了 RESTART_CMD（无 systemd / supervisor / pm2 / 自研脚本）
sh -c "$RESTART_CMD"
sudo -n sh -c "$RESTART_CMD"

# 2) 白名单 sudo（部署用户无 root 时唯一可行路径）
sudo -n systemctl restart {SERVICE_NAME}

# 3) 直接调用（部署用户本身就是 root 或 Deployer 有 systemd 权限）
systemctl restart {SERVICE_NAME}
```

### 2.5 健康检查 `healthcheck.sh`

```bash
# HEALTH_METHOD=http（默认）：轮询 URL，期望 2xx/3xx
curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$HEALTH_URL"
# 无 curl 时退回
wget -q -T 5 -O /dev/null "$HEALTH_URL"

# HEALTH_METHOD=cmd：退出码 0 视为健康
bash -c "$HEALTH_CMD"

# 重试：HEALTH_RETRIES × HEALTH_INTERVAL（默认 30 × 2s）
```

### 2.6 失败自动回滚（deploy.sh 内置）

```bash
ln -sfn {PREVIOUS_TARGET} {CURRENT_LINK}            # 最差情况退回删了重建
{root}/hooks/pre-deploy.sh {PREVIOUS_TARGET}        # 钩子失败只告警，不阻断
sudo -n systemctl restart {SERVICE_NAME}
{root}/bin/healthcheck.sh
# 仍失败 → 非 0 退出，需人工介入
```

---

## 3. 回滚与运维：A 路径

```bash
# 回滚到上一版（读 .state/previous）
sudo -u deployer {root}/bin/rollback.sh

# 回滚到指定版本
sudo -u deployer {root}/bin/rollback.sh <release-id>

# 列出可回滚版本（* 为当前）
sudo -u deployer {root}/bin/rollback.sh --list

# 单独验一次健康
{root}/bin/healthcheck.sh
```

`rollback.sh` 内部：`rm -f current` → `ln -s <target> current` → `sync` → `pre-deploy.sh <target>` → 重启 → 健康检查 → 交换 `.state/previous` → 追加 `history.tsv`。

### 查看线上状态（只读）

```bash
readlink -f {root}/current
cat {root}/current/.deploy-manifest.json
cat {root}/.state/last_good {root}/.state/previous {root}/.state/last_deploy_id
cat {root}/.state/history.tsv                  # 时间 版本 commit sha256 大小
tail -f /var/log/{app}-deploy.log
systemctl status {SERVICE_NAME}
journalctl -u {SERVICE_NAME} -n 200 --no-pager
ls -1dt {root}/releases/*/ | head
sudo -l -U deployer                            # 复核白名单
```

---

## 4. 一次部署：B 路径（面板 / Tomcat / service）

来源：[`panel/panel.py`](../panel/panel.py) 的 `REMOTE_*` 模板；总入口是 `ssh <host> "bash -s -- <args>"`，**脚本走 stdin、参数走 argv**，不拼命令串。

### 4.1 前置（每条命令都会做）

```bash
mkdir -p {root}/temp                 # 包与解压暂存都在项目目录里，不落 /tmp
cat > {root}/temp/<pkg>.tar.gz       # 上传（等价 scp）
sha256sum {root}/temp/<pkg>.tar.gz   # 最多重试 3 次比对
```

### 4.2 Tomcat 模式：安装重启脚本

```bash
mkdir -p {root}/bin
cat > {root}/bin/tc-restart.sh       # 每次部署刷新
chmod 755 {root}/bin/tc-restart.sh
```

> Tomcat 模式下 `{root}` 就是 `tomcat_home` 本身：`app/ bak/ bin/ temp/` 都直接落在 Tomcat
> 根目录下，和 `conf/ logs/ webapps/ work/` 并列，**不再用 `<home>/deploy` 这一层**。
> `{home}` 是 Tomcat 根目录，`remote_root` 未手工填写时 `{root} = {home}`。

### 4.3 核心部署脚本 `REMOTE_DEPLOY`

```bash
tar --force-local -xzf <pkg> -C {root}/temp/unpack.<ts>.<pid>   # --force-local 仅 GNU tar
[ -d {root}/temp/unpack.*/app ] || exit 1                       # 包结构必须是 app/

# 1) 停旧服务（service 模式且配了停止脚本；必须在 mv app 之前，否则脚本跟着目录被移走）
( cd {root} 或 {root}/app ; sh -c "./<script> stop" )           # 非 0 只告警，继续部署

# 2) 备份当前产物
mv {root}/app {root}/bak/app/<YYYYmmdd-HHMMSS>

# 3) 落盘新产物
mv {root}/temp/unpack.*/app {root}/app
#   跨分区失败时退回：
cp -a {root}/temp/unpack.*/app/. {root}/app/
( cd {root}/temp/unpack.*/app && tar -cf - . ) | ( cd {root}/app && tar -xf - )

# 4) 补执行位（启动脚本在 {root} 或 {root}/app 任一位置）
chmod +x {root}/<script>  或  {root}/app/<script>

# 5) 执行启动命令（工作目录 = 脚本所在目录；失败则还原备份）
( cd <svc_dir> ; sh -c "<START_CMD>" )
#   失败分支：
rm -rf {root}/app && mv {root}/bak/app/<ts> {root}/app

# 6) 保留策略
ls -1dt {root}/bak/app/* | tail -n +$((KEEP+1)) | while read d; do rm -rf "$d"; done
ls -1dt {root}/temp/restart.*.log | tail -n +11 | while read f; do rm -f "$f"; done

# 7) 清理
rm -rf {root}/temp/unpack.* ; rm -f <pkg>
```

演练模式（`--dry-run`）只做 `tar -xzf` + `find` + 文件计数，然后 `exit 0`，**不备份、不切换、不执行脚本**。

### 4.4 Tomcat 钩子（写 war + 备份）

```bash
[ -d {home}/webapps ] || exit 1

# 1) 备份现有 war 到 bak/war/<ts>（内容相同则只写 .dup_of 指针，不重复存 100MB+）
sha256sum {home}/webapps/ROOT.war
cp -p {home}/webapps/ROOT.war {root}/bak/war/<ts>/ROOT.war

# 2) 删解包目录（否则 Tomcat 继续跑旧代码）
rm -rf {home}/webapps/ROOT {home}/webapps/<WAR_NAME 去扩展名>

# 3) 原子替换
cp {root}/app/<WAR_NAME> {home}/webapps/.ROOT.war.tmp
mv -f {home}/webapps/.ROOT.war.tmp {home}/webapps/ROOT.war

# 4) 清理旧 war 备份（被 .dup_of 引用的保留）
ls -1dt {root}/bak/war/* | tail -n +$((KEEP+1)) | while read d; do rm -rf "$d"; done
```

### 4.5 服务控制 `REMOTE_SERVICE`

```bash
mkdir -p {root}/temp
cd <WORKDIR>                                   # Tomcat = {home}；service = {root}/app 或 exec_cwd
timeout 180 sh -c "<START_CMD>" 2>&1 | tee {root}/temp/restart.<ts>.log
# 无 timeout 时直接 sh -c；退出码非 0 判失败
```

### 4.6 当前项目实际执行的启动命令（来自 [`panel/projects.json`](../panel/projects.json)）

| 项目 | 服务器 | 部署目录 | 实际执行的命令 |
| --- | --- | --- | --- |
| `video3g`（视控WEB，Tomcat） | 10.0.2.11 | `/root/soft/apache-tomcat-9.0.86-end`（Tomcat 根目录本身，不再套 `deploy/`） | `sh /root/soft/apache-tomcat-9.0.86-end/bin/tc-restart.sh` |
| `statistics-server` | 10.0.2.12 | `/root/soft/statistic-server` | `cd /root/soft/statistic-server && ./program.sh stop && sleep 8 && cp -f app/*.jar . && ./program.sh start` |
| `statistical-analysis-executor`（xxl-job） | 10.0.2.13 | `/root/soft/xxljob` | 同上（`/root/soft/xxljob/program.sh`） |
| `bysk-server`（博云视控-新版） | 10.0.2.12 | `/root/soft/bysk/aggregation-service` | `cd /root/soft/bysk/aggregation-service/app && ./execute.sh start`（停止：`./execute.sh stop`） |

`tc-restart.sh` 内部（**不误伤同机其它 Tomcat**）：

```bash
# 精确按 catalina.base 找 PID
ps -ef | grep "[c]atalina.base={home}" | awk '{print $2}' | head -n1
kill <pid>                                     # SIGTERM 优雅关闭
# 等 TOMCAT_STOP_TIMEOUT（默认 20s）仍存活：
kill -9 <pid>
# 启动
rm -f {home}/temp/catalina.pid {home}/logs/catalina.pid
cd {home} && sh bin/startup.sh
```

`program.sh` / `execute.sh` 是**服务器上常驻的脚本**（不随包发布），内容由各项目维护，不在本仓库里。

---

## 5. 回滚 / 状态 / 历史：B 路径

```bash
# 回滚（不给时间戳 = 取 bak/app 最新一份）
cp -a {root}/app/. {root}/bak/app/<NOW>/                 # 先把现状另存
( cd {root}/app ; sh -c "./<script> stop" )              # 先停旧服务
rm -rf {root}/app && mv {root}/bak/app/<ts> {root}/app   # 还原产物
for f in {bak/war/<ts>}/*.war; do                        # 还原 war（Tomcat）
  rm -rf {home}/webapps/${name%.war}
  cp -p "$f" "{home}/webapps/.$name.tmp" && mv -f "{home}/webapps/.$name.tmp" "{home}/webapps/$name"
done
# 再执行一遍启动命令（REMOTE_SERVICE）
```

```bash
# 状态：REMOTE_STATUS
[ -d {root}/app ]                                      # 是否已部署
sed -n 's/.*"version".*:.*"\([^"]*\)".*/\1/p' {root}/app/.deploy-manifest.json
ls -1dt {root}/bak/app/* | head -n 8
date -r {root}/app '+%Y-%m-%d %H:%M'

# 历史：REMOTE_HISTORY
find {root}/app -maxdepth 1 -mindepth 1 -printf '  %f\n'
ls -1dt {root}/bak/app/* ; ls -1dt {root}/bak/war/*
```

---

## 6. 健康检查与日志（只读）

### 6.1 健康探测 `REMOTE_HEALTH`

```bash
# http（默认）
curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$URL"     # 2xx/3xx 算健康
wget -q -T 5 -O /dev/null "$URL"                               # 无 curl 时

# cmd：写文件再执行，避免 pgrep -f 匹配到探测脚本自己
printf '%s\n' "$HEALTH_CMD" > {root}/temp/.health.<pid> && sh {root}/temp/.health.<pid> && rm -f ...

# port（bash 内建 /dev/tcp，无需额外工具）
( exec 3<>/dev/tcp/127.0.0.1/<port> )
nc -z -w 2 127.0.0.1 <port>                                    # 无 bash 内建时

# process
pgrep -f -- "<health_process>"                                 # 逐个排除 $$ 与 PPID
tr '\0' ' ' < /proc/<pid>/cmdline
```

### 6.2 实时日志 / 历史日志

```bash
find <history_dir> -maxdepth 1 -type f -printf '%f\t%T@\t%s\n'  # 列历史（需 GNU find）
tail -n 200 -F -- <log_file>                                    # 实时跟随（SSE 流）
tail -n 500 -- <log_file>                                       # 读末尾 N 行
wc -c < <log_file>
grep -n -E -m 500 -B/-A <ctx> -e '<pattern>' -- <log_file> | head -c 5242880
```

---

## 7. 运行时诊断（性能诊断弹窗，只读但会暂停 JVM）

来源：[`panel/panel.py`](../panel/panel.py) `REMOTE_DIAG`、[`docs/runtime-diagnostics.md`](runtime-diagnostics.md)

```bash
# 找 PID：pid 文件 → Tomcat catalina.base → pgrep -f
cat "<diag_pid_file>"
ps -eo pid=,args= | grep -F -- "-Dcatalina.base=<tomcat_home>" | awk '{print $1}'
pgrep -f -- "<diag_match>" | grep -vx "$$\|$PPID"
readlink -f /proc/<pid>/exe                    # 只保留 exe 指向 java 的候选
grep -qE 'docker|kubepods' /proc/<pid>/cgroup  # 容器内进程直接放弃

# 找该进程自己的 JDK（机器上可能同时有 8 和 21）
<JDK_HOME>/bin/jcmd <pid> VM.version
<JDK_HOME>/bin/jcmd <pid> VM.flags
<JDK_HOME>/bin/jcmd <pid> GC.heap_info
<JDK_HOME>/bin/jcmd <pid> VM.command_line
<JDK_HOME>/bin/jcmd <pid> Thread.print -l      # 1~3 次
<JDK_HOME>/bin/jstat -gc -t <pid> <interval_ms> <n>
<JDK_HOME>/bin/jmap -histo <pid> | head -n 60            # quick：不 GC
<JDK_HOME>/bin/jcmd <pid> GC.class_histogram | head -n 60 # live：触发 Full GC，默认关

# 每 tick 的进程指标
ps -o rss=,vsz=,nlwp= -p <pid>
awk '/^(VmRSS|VmSize|Threads|...)/' /proc/<pid>/status
ls /proc/<pid>/fd | wc -l ; awk '/Max open files/{print $4}' /proc/<pid>/limits
ps -L -o tid=,pcpu= -p <pid> | sort -k2 -nr | head -n 10
read -r L1 L5 L15 _ < /proc/loadavg
awk '/^(MemTotal|MemAvailable):/' /proc/meminfo
free -m | awk '/^Swap:/ {print $3}'
df -Pk {root} | tail -n1
nproc || getconf _NPROCESSORS_ONLN

# JRE 兜底（没有 jcmd）
kill -3 <pid>                                   # SIGQUIT 打线程栈到 catalina.out
tail -c 3000000 <log> | awk '/Full thread dump/{show=1} show{print}'
```

> ⚠️ `histo=live` 会触发一次 Full GC（业务停顿），同项目 30 分钟冷却；`jcmd` attach 被拒时报告给出
> 「用 root / 与应用同用户 / 配 Actuator」。目标机按 Linux 设计，容器内进程与 Windows 目标机不支持。

---

## 8. 自建 git 路径（post-receive + 服务器内构建）

来源：[`selfhost/post-receive.template`](../selfhost/post-receive.template)、[`selfhost/build-and-deploy.sh`](../selfhost/build-and-deploy.sh)、[`selfhost/webhook-server.py`](../selfhost/webhook-server.py)

```bash
# post-receive（git 以 deployer 身份调用，stdin 给 "旧提交 新提交 引用名"）
nohup bash {root}/bin/build-and-deploy.sh <repo_dir> <newrev> <branch> >> /var/log/git-deploy.log 2>&1 &

# build-and-deploy.sh
git --git-dir=<repo> rev-parse --verify --quiet "<rev>^{commit}"
flock -n 8   on {root}/build/.build.lock
git --git-dir=<repo> archive --format=tar <rev> | tar -xf - -C {root}/build/<rev12>-<ts>
bash -c "$BUILD_CMD"                            # 例：mvn -B -ntp -DskipTests package
bash ci/package.sh                              # 复用仓库内打包脚本
cp -f <pkg> {root}/releases/.incoming/
{root}/bin/deploy.sh {root}/releases/.incoming/<pkg>     # 同第 2 节
find {root}/build -mindepth 1 -maxdepth 1 -type d ! -name '.*' ! -name pkg | ... rm -rf   # 保留 KEEP_BUILD_DIRS 个

# webhook 轮询模式（MODE=poll）
git clone --bare "$REMOTE_URL" {root}/.state/mirror.git
git --git-dir={root}/.state/mirror.git fetch -q origin +refs/heads/<branch>:refs/heads/<branch>
git --git-dir={root}/.state/mirror.git rev-parse refs/heads/<branch>
```

---

## 9. 同机部署（`transport: local`，面板在本机执行）

```bash
mkdir -p <path>
cp -f <local_pkg> <path>
sha256sum <path>
bash <临时脚本> <args>          # 脚本写到临时文件再执行，不经过 ssh
```

Windows 上需要 Git Bash，`remote_root` 用 POSIX 写法（如 `/c/Users/me/app`），并设 `MSYS=winsymlinks:native`。

---

## 10. 模板里有、但运行时**不执行**的指令

| 位置 | 指令 | 现状 |
| --- | --- | --- |
| `server/sudoers/deployer` | `ln -sfn {root}/releases/* {root}/current` | 白名单里有，但 `deploy.sh`/`rollback.sh` 改用 `ln` + `mv -Tf` / `rm -f` + `ln`，**普通用户权限即可**，这两条白名单规则闲置 |
| `docs/runtime-diagnostics.md` | `jcmd GC.heap_dump`、`JFR.start`、`Thread.dump_to_file` | 设计稿有，**代码未实现**（heap dump 未接） |
| `panel/panel.py` | Tomcat 模式下的 `exec_start` | 被 `sh {root}/bin/tc-restart.sh` 取代，配置里的 `exec_start` 被忽略 |
| `panel/panel.py` | `./<script> stop` | 只有 `deploy_mode=service` 且配了 `service_script` 才执行；Tomcat 模式由 `tc-restart.sh` 自己 stop |

---

## 11. 速查总表

| 类别 | 指令 | 触发者 | 权限 |
| --- | --- | --- | --- |
| 初始化 | `useradd` / `usermod` / `install -d` / `visudo -c` / `systemctl daemon-reload` | 运维手工 | root |
| 上传 | `ssh` / `scp` / `sha256sum` | CI 或面板 | deployer / SSH 用户 |
| 校验 | `tar -tzf` / `tar -tvzf` / `grep` / `awk` | deploy.sh | deployer |
| 解压 | `tar -xzf --no-same-owner --no-same-permissions` | deploy.sh | deployer |
| 切换 | `ln -s` + `mv -Tf` / `readlink -f` | deploy.sh / rollback.sh | deployer |
| 重启 | `sudo -n systemctl restart` / `sh -c "$RESTART_CMD"` / `sh bin/startup.sh` / `./program.sh start` | deploy.sh / 面板 | 白名单 sudo 或 SSH 用户 |
| 健康 | `curl` / `wget` / `bash -c` / `/dev/tcp` / `pgrep -f` | healthcheck.sh / 面板 | 只读 |
| 日志 | `tail -F` / `find -printf` / `grep` | 面板 | 只读 |
| 诊断 | `jcmd` / `jstat` / `jmap` / `kill -3` / `/proc` | 面板 | 只读（histo=live 会 Full GC） |
| 清理 | `rm -rf`（releases / bak / temp / unpack） | 所有路径 | deployer |
| 回滚 | `rm -f` + `ln -s` / `mv` + 重启 + 健康检查 | rollback.sh / 面板 | deployer |
