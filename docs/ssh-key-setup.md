# SSH 免密登录（决策记录与实际接线）

> 结论：**采用公钥免密登录**。这是两条部署路径共同的前提，区别只在权限边界：
> 面板路径不需要 sudo；服务器脚本路径需要受限 sudoers 来重启 systemd 服务。

## 为什么不用密码登录

一次部署要连续建多条 SSH 连接（建目录、上传、校验、执行、回读状态）。密码登录意味着被提示多次，
且任何一次输入超时都会中断。更关键的是脚本里**硬编码了 `BatchMode=yes`**（禁止交互输入），
密码登录在这些路径上直接失败：

- [../ci/remote-deploy.sh:67](../ci/remote-deploy.sh#L67)
- [../panel/panel.py:648](../panel/panel.py#L648)（`ssh_prefix()`）
- [../setup-server.ps1:245](../setup-server.ps1#L245)

所以密码登录不是「少配一步」，而是要改多个文件且仍然无法无人值守。

## 两条路径，两个「免密」层次

| 层 | 是什么 | 面板路径 | 服务器脚本路径 |
|---|---|---|---|
| **SSH 登录免密** | 公钥登录，不输密码 | **必须** | **必须** |
| **sudo 免密** | `deployer` 执行 `systemctl restart` 不输密码 | **不需要** | 需要（`deploy.sh` 用 `sudo -n`） |

服务器脚本路径里 `sudo -n` 的含义是「非交互，要密码就立刻失败」：

```bash
# ../server/deploy.sh:243
if sudo -n systemctl restart "$SERVICE_NAME" >/dev/null 2>&1; then return 0; fi
```

不想给 sudo 免密时，`deploy.sh` 的重启会失败 → 触发自动回滚 → 部署判定失败。
这时可以改用**面板极简路径**：它完全不用 systemd、不写 sudoers、不建部署用户（见 [../panel/panel.py:1443](../panel/panel.py#L1443)）。

## 密钥怎么生成

专用密钥，**不要复用日常登录的 `id_ed25519`**：

```powershell
ssh-keygen -t ed25519 -f <仓库>/.ssh-deploy/deploy_key -N "" -C "deploy-pipeline"
```

参数说明：

- `-t ed25519`：比 RSA 短、快，现代 OpenSSH 默认
- `-N ""`：空口令。面板 / CI 都需要无人值守，没有 agent 可解锁。代价是私钥本身必须严管
- `-C`：注释，方便在服务器 `authorized_keys` 里认出这把钥匙是谁

公钥导出（沙箱里 `ssh-keygen` 写不了 `.pub` 时，可以从私钥推导）：

```powershell
ssh-keygen -y -f .ssh-deploy/deploy_key
```

### 面板里直接生成（推荐）

打开面板 **🔑 密钥** → **「＋ 生成新密钥」**：

- 默认在仓库的 `.ssh-deploy/` 下生成 `deploy_key` / `deploy_key.pub`（已在 `.gitignore`）
- 也支持手工登记 `~/.ssh/` 下的已有私钥
- 生成后自动登记，列表里能看到公钥指纹

### 想要口令保护怎么办

私钥加 passphrase + `ssh-agent`，脚本零改动：

```powershell
ssh-keygen -t ed25519 -f $env:USERPROFILE\.ssh\deploy_key -C "deploy-pipeline"   # 提示时输口令
Start-Service ssh-agent
ssh-add $env:USERPROFILE\.ssh\deploy_key                                          # 只输一次口令
```

> 但 **CI 用不了**：GitHub Actions 上没有你的 agent，密钥要么无口令写进 Secret（Secret 本身已加密），
> 要么在 workflow 里额外注入 agent。所以口令保护只对「本机面板 / 本机发布」有意义。

## 装上服务器

### 面板路径（手动装公钥）

1. 面板 **🔑 密钥** 列表点该密钥的 **「公钥」**，复制公钥内容或整条命令。
2. 到服务器执行（目标用户按实际改，下面是 root）：

```bash
install -d -m 700 -o root -g root /root/.ssh
echo 'ssh-ed25519 AAAA... deploy-pipeline' >> /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys
```

3. 回面板点 **「测试」**，填一次服务器 IP（会记住），看到 `ok` / `root` 即成功。

### 服务器脚本路径（用仓库脚本）

仓库自带 [../install-deploy-key.ps1](../install-deploy-key.ps1)，幂等：

```powershell
# 第一次：给 root 装（初始化服务器要用）
.\install-deploy-key.ps1 -Server <服务器IP>

# bootstrap 建出 deployer 之后：再给 deployer 装
.\install-deploy-key.ps1 -Server <服务器IP> -User deployer
```

脚本做四件事：

1. 把私钥复制进 `~/.ssh/deploy_key` 并收紧 ACL（写不进去时退回直接用仓库内私钥，并在 `deploy.env` 里写绝对路径）
2. `ssh-keygen -y` 导出公钥
3. 密码登录一次，以 root 身份把公钥追加到目标用户 `authorized_keys`（`700` 目录 / `600` 文件 / 正确属主）
4. `BatchMode=yes` 回连验证，确认真的免密

**幂等性**：第 1 步会先用 `BatchMode` 探测，已免密就直接跳过安装，不会重复写 `authorized_keys`。

### 手工等价操作

```bash
# root 执行，为目标用户装公钥
install -d -m 700 -o deployer -g deployer /home/deployer/.ssh
echo 'ssh-ed25519 AAAA... deploy-pipeline' >> /home/deployer/.ssh/authorized_keys
chown deployer:deployer /home/deployer/.ssh/authorized_keys
chmod 600 /home/deployer/.ssh/authorized_keys
```

## 私钥放在哪

| 位置 | 是否进版本库 | 说明 |
|---|---|---|
| `.ssh-deploy/deploy_key` | **否**（已在 [../.gitignore](../.gitignore)） | 仓库内生成位置；沙箱下 `~/.ssh` 写不进去时的兜底 |
| `~/.ssh/deploy_key` | 否 | 推荐最终位置，`deploy.env` 里写 `~/.ssh/deploy_key` |
| CI Secret | 否 | 存的是私钥**全文**，不是路径 |
| 面板密钥库 | 否 | **只存路径 + 用户名/端口等元信息，不存私钥内容** |

`deploy.env` 里的对应项：

```ini
SSH_KEY=~/.ssh/deploy_key
# 若脚本提示无法写入 ~/.ssh，改成绝对路径：
# SSH_KEY=D:/workspace/.../deploy-pipeline/.ssh-deploy/deploy_key
```

## 验证清单

装完立刻逐条确认，都过了再往下做：

```powershell
# 1. 免密能登录，且身份正确
ssh -i <私钥> -o BatchMode=yes deployer@<host> 'echo ok; id -un'
# 预期：ok / deployer

# 2. 免密不依赖默认身份（证明是这把钥匙生效）
ssh -i <私钥> -o IdentitiesOnly=yes -o BatchMode=yes deployer@<host> 'echo ok'

# 3. 服务器不收密码（可选，确认确实走公钥）
#    在 /etc/ssh/sshd_config 里设 PasswordAuthentication no 后重载 sshd
```

## 排错

| 现象 | 原因 | 处理 |
|---|---|---|
| `Permission denied (publickey)` | 公钥没进 `authorized_keys` / 属主或权限不对 | 查 `/home/<user>/.ssh` 是否 `700`、`authorized_keys` 是否 `600` 且属主正确 |
| 仍提示输密码 | 客户端用了别的身份 | 加 `-o IdentitiesOnly=yes -i <私钥>` |
| `UNPROTECTED PRIVATE KEY FILE` | 私钥权限过宽 | `icacls <key> /inheritance:r /grant:r "$env:USERNAME:(F)"` |
| 面板密钥徽标「私钥缺失」 | 面板里填的路径在本机不存在 | 检查路径；面板只登记路径，不复制私钥 |
| 面板「测试」连不上 | 密钥没装到服务器 / 用户不对 | 先在 PowerShell 里用同一路径 `ssh -i` 试 |
| 免密通但服务器脚本部署失败 | sudo 白名单没配 | `sudo -l -U deployer` 确认只有那几条；见 [runbook.md](runbook.md) |
| 报 `Bad owner or permissions` | 私钥属主是别的用户 | 换回当前用户所有 |

## 安全边界（别省这一步）

### 面板路径

- 密钥库只登记路径和元信息，**不保存私钥内容**。
- 面板默认只监听 `127.0.0.1`；对外开时先设 `server.token`。
- 面板不修改服务器用户、sudoers、systemd。

### 服务器脚本路径

- `deployer` **不在** sudo 组，`/etc/sudoers.d/deployer` 只有白名单条目
- 私钥只存 CI Secret / 本机，服务器上不落盘
- 服务器配置 `pipeline.env` 权限 `640`，不进仓库
- 初始化后**必须**亲眼确认 `sudo -l -U deployer` 输出里**没有** `NOPASSWD: ALL`

模板见 [../server/sudoers/deployer](../server/sudoers/deployer)。
