# 不依赖 GitHub：三种自己部署的方案

> 本文三种方案都走 **`server/deploy.sh`** 路径（`releases/` + `current` + systemd）。
> 如果只想在网页上点多项目发布、不想初始化服务器，用 [../panel/README.md](../panel/README.md) 的面板路径。

上一版的 GitHub Actions 只是**触发方式**之一。真正干活的部分（打包、切换、重启、
健康检查、失败回滚）全在服务器上的 `deploy.sh` 里，换触发方式不影响它。

下面三种都不依赖 GitHub、不依赖任何 CI 平台。

| 方案 | 触发方式 | 构建在哪 | 适合 |
| --- | --- | --- | --- |
| **A. 自建 git + push** | `git push` 到本机裸仓库 | 服务器 | 想最简单、完全自持；内网/离线也能用 |
| **B. webhook 接收器** | 平台发 HTTP 请求 | 服务器 | 代码放 GitHub/Gitee，但不想用 Actions |
| **C. 纯手动** | 跑一条命令 | 服务器或本地 | 偶尔发版、或作为应急通道 |

三者共用：`server/deploy.sh`（切换+重启+健康检查+回滚）、`server/rollback.sh`、`ci/package.sh`。

---

## 方案 A：自建 git + push 即部署

最轻。服务器上建裸仓库，开发机 `git push` 过去，钩子在服务器本地构建并发布。

### 安装（服务器，root）

```bash
# 先跑过基础初始化（创建 deployer 用户、目录树）
sudo bash server/install-server.sh

# 再装自建 git 方案
APP_NAME=myapp APP_ROOT=/opt/myapp sudo -E bash selfhost/install-selfhost.sh
```

### 配置

```bash
sudo -u deployer vi /opt/myapp/deploy.conf
```

```bash
APP_NAME=myapp
APP_ROOT=/opt/myapp
SERVICE_NAME=myapp
DEPLOY_BRANCH=main
BUILD_ROOT=/opt/myapp/build

# 构建命令（在检出目录里执行）
BUILD_CMD='mvn -B -ntp -DskipTests package'

# 产物路径：文件或目录
ARTIFACT_PATH=target/myapp.jar
```

### 开发机

```bash
git remote add deploy deployer@<服务器>:/srv/git/myapp.git
git push deploy main
```

`git push` 会立刻返回，构建在服务器后台进行。

### 观察

```bash
tail -f /var/log/git-deploy.log
readlink -f /opt/myapp/current
cat /opt/myapp/current/.deploy-manifest.json
```

### 原理与注意点

- 钩子是 `post-receive`，从 stdin 拿 `旧提交 新提交 引用名`。
- 用 `git archive` 检出（裸仓库没有工作区，不能 `git checkout`）。
- **只部署 `DEPLOY_BRANCH`**，其他分支推上来只记录不构建。
- 构建失败时线上版本**完全不动**（构建在独立目录，切换在构建成功之后）。
- 想立刻看到结果，可以配 `receive.denyCurrentBranch` 无关，靠日志观察。

---

## 方案 B：webhook 接收器（代码仍放 GitHub/Gitee）

平台只负责"发一个 HTTP 请求"，拉代码、构建、发布都在你服务器上。

### 安装

```bash
# 把 webhook-server.py 放到 <APP_ROOT>/bin/
install -m 755 selfhost/webhook-server.py /opt/myapp/bin/webhook-server.py

# 装 systemd 单元
sed -e 's|@APP_NAME@|myapp|g' -e 's|@APP_ROOT@|/opt/myapp|g' \
    -e 's|@DEPLOY_USER@|deployer|g' \
    selfhost/systemd/webhook.service > /etc/systemd/system/myapp-webhook.service
systemctl daemon-reload
systemctl enable --now myapp-webhook
```

### 配置 `/opt/myapp/deploy.conf`

```bash
APP_NAME=myapp
APP_ROOT=/opt/myapp
MODE=webhook
LISTEN_ADDR=127.0.0.1
LISTEN_PORT=9000
DEPLOY_BRANCH=main

# 必填：用于校验签名，否则任何人都能触发部署
WEBHOOK_SECRET=<随机长字符串>

# 上游仓库（镜像用）
REMOTE_URL=https://github.com/you/myapp.git
```

### 首次初始化镜像仓库

webhook 只触发，不管拉代码。先手动建一次镜像：

```bash
sudo -u deployer git clone --bare <REMOTE_URL> /opt/myapp/.state/mirror.git
```

之后每次收到 webhook，`build-and-deploy.sh` 会从镜像检出该提交。

> 注意：webhook 模式下，收到推送后需要先让镜像有那个提交。
> 简单做法是让 webhook 触发前先 `git fetch`，或在 `build-and-deploy.sh` 里加一步 fetch。
> 更省事的替代：直接用 `MODE=poll`（见下），服务器自己定时拉，平台完全不用配。

### 平台配置 webhook

**GitHub**：Settings → Webhooks → Add webhook
- Payload URL：`https://your-domain/deploy`
- Content type：`application/json`
- Secret：与 `WEBHOOK_SECRET` 相同
- Events：Just the push event

**Gitee / GitLab**：设置 → Webhooks
- URL：同上
- 密钥/Token：与 `WEBHOOK_SECRET` 相同
- 触发：Push

### 反向代理（必须，用来上 HTTPS）

webhook 默认只听 `127.0.0.1`，外面用 Nginx 转发：

```nginx
server {
    listen 443 ssl;
    server_name deploy.example.com;

    ssl_certificate     /etc/letsencrypt/live/deploy.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/deploy.example.com/privkey.pem;

    location /deploy {
        proxy_pass http://127.0.0.1:9000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        client_max_body_size 2m;
    }

    location /health {
        proxy_pass http://127.0.0.1:9000;
        access_log off;
    }
}
```

### 验证

```bash
# 服务活着吗
curl -s http://127.0.0.1:9000/health

# 手工模拟一次推送（本地测试）
BODY='{"ref":"refs/heads/main","after":"'$(git rev-parse HEAD)'"}'
SIG="sha256=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$WEBHOOK_SECRET" -hex | awk '{print $NF}')"
curl -s -X POST http://127.0.0.1:9000/deploy \
     -H "Content-Type: application/json" \
     -H "X-Hub-Signature-256: $SIG" -d "$BODY"
```

返回 `accepted` 即触发成功；实际构建看 `/opt/myapp/.state/webhook.log`。

### `MODE=poll`：连 webhook 都不用配

```bash
MODE=poll
REMOTE_URL=https://github.com/you/myapp.git
POLL_INTERVAL=60
```

服务器每 60 秒 `git fetch` 一次，发现新提交就构建部署。平台侧零配置，
代价是最多延迟一个轮询周期。

---

## 方案 C：手动一条命令

```bash
# 在服务器上，从已有代码目录构建并发布
cd /opt/myapp/src
git pull
APP_NAME=myapp ARTIFACT_PATH=target/myapp.jar \
  BUILD_CMD='mvn -B -DskipTests package' \
  bash ci/build.sh

# 部署刚打出来的包
sudo -u deployer /opt/myapp/bin/deploy.sh /opt/myapp/releases/.incoming/<包名>
```

或者直接用 A 方案的构建脚本（不经过钩子）：

```bash
sudo -u deployer bash /opt/myapp/bin/build-and-deploy.sh /srv/git/myapp.git main main
```

---

## 三种方案共同的运维动作

无论哪种触发方式，跑起来之后的操作完全一样：

```bash
# 看当前版本
readlink -f /opt/app/current
cat /opt/app/current/.deploy-manifest.json

# 回滚
sudo -u deployer /opt/app/bin/rollback.sh
sudo -u deployer /opt/app/bin/rollback.sh --list

# 演练（只解压校验，不切换）
sudo -u deployer /opt/app/bin/deploy.sh --dry-run <包路径>
```

详见 [../docs/runbook.md](../docs/runbook.md)。

## 安全性对比

| 项 | 方案 A | 方案 B |
| --- | --- | --- |
| 暴露面 | 只有 SSH（22） | 额外一个 HTTP 端点 |
| 鉴权 | SSH key | HMAC 签名 / Token |
| 建议 | 限制 push 权限、专用部署用户 | 必须设 `WEBHOOK_SECRET`，走 HTTPS，放 `127.0.0.1` |
| 构建权限 | 部署用户 | 部署用户（与 A 相同） |

方案 B 的 webhook 进程以 `deployer` 身份运行，**拿不到 root**；
重启服务仍走 sudoers 白名单里的那几条。所以即使 webhook 被攻破，
攻击面也限制在"能部署这个应用"，不直接等于 root。
