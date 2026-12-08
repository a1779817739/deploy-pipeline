# 方案 D：本机构建发布（零平台依赖）

> 本方案走 **`server/deploy.sh`** 路径（`releases/` + `current` + systemd）。
> 如果只想在网页上点多项目发布、不想初始化服务器，用 [../panel/README.md](../panel/README.md) 的面板路径。

**不用 GitHub、不用 GitLab、不用 CI、不用 webhook、不用服务器上的 git。**

你的电脑就是构建机。跑一条命令：本地构建 → 打包 → `scp` 上传 → 远端切换重启 → 健康检查 → 失败自动回滚。

```
你的电脑                                   服务器
────────────────────────────────────       ────────────────────────────────
git 仓库 / 任意目录
  │  deploy-here.sh
  ├─ 1. 执行 BUILD_CMD  ─────────────┐
  ├─ 2. ci/package.sh 打 tar.gz      │
  ├─ 3. scp 上传 + sha256 校验 ──────┼──►  releases/.incoming/
  └─ 4. ssh 调用 deploy.sh ──────────┘         │
                                              ├─ 解压 releases/<时间戳>-<sha7>
                                              ├─ 切 current 软链（原子）
                                              ├─ systemctl restart
                                              ├─ 健康检查
                                              └─ 失败 → 切回上一版 + 非 0 退出
```

服务器上**不需要装源码、不需要装 git、不需要装 JDK/Node**。它只负责接收产物、切换、重启。

---

## 三步接入

### 1) 服务器：一次初始化

```bash
# 把 deploy-pipeline/ 整个传到服务器，然后：
sudo APP_NAME=myapp \
     SERVICE_EXEC='/usr/bin/java -jar /opt/myapp/current/app/myapp.jar' \
     bash deploy-pipeline/local/bootstrap.sh
```

`bootstrap.sh` 会装好：目录树、`deploy.sh`/`rollback.sh`/`healthcheck.sh`、
`pipeline.env`、sudoers 白名单、systemd 单元。**不装 git、不装任何 runner。**

如果没有 systemd 或暂时不想装单元，省略 `SERVICE_EXEC` 即可，部署仍会切换软链（只是不重启进程）。

### 2) 本机：配 SSH 免密

```bash
ssh-keygen -t ed25519 -f ~/.ssh/deploy_key -N ''
cat ~/.ssh/deploy_key.pub
```

把公钥放到服务器（一次性）：

```bash
# 在服务器上
sudo -u deployer bash -c 'mkdir -p ~/.ssh && chmod 700 ~/.ssh'
echo 'ssh-ed25519 AAAA... ' | sudo -u deployer tee -a /home/deployer/.ssh/authorized_keys
sudo -u deployer chmod 600 /home/deployer/.ssh/authorized_keys
```

### 3) 本机：写配置并发布

在代码目录建 `deploy.env`（参考 [deploy.env.example](deploy.env.example)）：

```bash
APP_NAME=myapp
APP_ROOT=/opt/myapp
SSH_HOST=1.2.3.4
SSH_USER=deployer
SSH_KEY=~/.ssh/deploy_key
BUILD_CMD='mvn -B -ntp -DskipTests package'
ARTIFACT_PATH=target/myapp.jar
```

然后：

```bash
bash deploy-pipeline/local/deploy-here.sh
```

---

## 命令

```bash
bash deploy-here.sh                 # 构建 + 上传 + 部署
bash deploy-here.sh build           # 只构建打包，不上传（本地验证产物）
bash deploy-here.sh --dry-run       # 上传 + 远端解压校验，不切换不重启
bash deploy-here.sh --env prod.env  # 用指定配置文件（多环境）
```

配置文件查找顺序：`--env 文件` → `项目目录/deploy.env` → `~/.deploy/<目录名>.env` → 环境变量。

## 为什么这个方案最适合"不想用 GitHub"

| | 托管 CI | 本机构建发布 |
| --- | --- | --- |
| 依赖第三方 | 是 | 否 |
| 服务器装 git/编译器 | 否 | 否 |
| 需要公网可达 | 需要（CI 要连服务器） | 不需要（你本机连服务器即可） |
| 内网/离线环境 | 难 | 可以 |
| 构建环境一致性 | 每次镜像统一 | 取决于你的机器 |
| 多人协作 | 谁 push 谁触发 | 谁有权限谁发布 |

代价是**构建环境由你自己保证**（JDK/Node 版本）。如果多人发布、要求构建一致，才需要引入 CI。

## 它复用了什么

- `ci/package.sh`：包结构与元数据（`app/` + `.deploy-manifest.json`）
- `server/deploy.sh`：切换、重启、健康检查、**失败自动回滚**
- `server/rollback.sh`：手动回滚

所以它和 GitHub Actions 方案产出**完全相同的包结构**，可以随时混用：日常本机发布，偶尔让 CI 发也行。

## 排错

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `APP_NAME 未设置` | `deploy.env` 没被读到 | 确认在项目目录，或用 `--env` 指定 |
| `上传失败（scp 返回非 0）` | SSH/权限/磁盘 | 手动 `ssh -i key deployer@host` 验证 |
| `sha256 不一致` | 传输中断 | 重跑；检查磁盘空间 |
| `配置漂移` | 服务器 `pipeline.env` 的 `APP_ROOT` 与上传路径不同 | 改成一个值 |
| 部署成功但服务没起来 | 健康检查失败 → 已自动回滚 | 看 `/var/log/<app>-deploy.log` |

详细排错见 [../docs/runbook.md](../docs/runbook.md)。
