# 示例：Go / Rust 单二进制

> 本示例针对 **CI + `server/deploy.sh`** 路径（`releases/` + `current` + systemd）。
> 用 Web 面板部署同一个项目，请看 [../docs/deployment-plan.md](../docs/deployment-plan.md)，不需要写 workflow。

单文件产物最简单：一个可执行文件就是整份发布。

```yaml
env:
  APP_NAME: demo-agent
  ARTIFACT_PATH: bin/demo-agent
  BUILD_CMD: "CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -ldflags '-s -w' -o bin/demo-agent ./cmd/agent"
  APP_ROOT: /opt/demo-agent
  SERVICE_NAME: demo-agent
```

关键点：

1. **交叉编译**：CI 在 Linux 上构建，服务器也是 Linux，直接 `GOOS=linux` 即可。
2. **可执行位**：`package.sh` 用 `cp -a` 保留权限位；tar 也会保留。若你用的是自建打包脚本，
   记得 `chmod +x`，否则部署后 `ExecStart` 会报 permission denied。
3. **健康检查**：单二进制常没有 HTTP 端点，用 `HEALTH_METHOD=cmd`。

```bash
# pipeline.env
HEALTH_METHOD=cmd
HEALTH_CMD='/opt/demo-agent/current/app/demo-agent --health-check'
```

若服务有 `/healthz`：

```bash
HEALTH_METHOD=http
HEALTH_URL=http://127.0.0.1:9100/healthz
```

systemd：

```ini
[Service]
Type=simple
User=deployer
WorkingDirectory=/opt/demo-agent/current/app
ExecStart=/opt/demo-agent/current/app/demo-agent --config /opt/demo-agent/shared/config/agent.yaml
Restart=on-failure
RestartSec=2
```

## Rust

```yaml
env:
  ARTIFACT_PATH: target/release/demo-agent
  BUILD_CMD: "cargo build --release --locked"
```

CI 里需要缓存 `~/.cargo` 和 `target/`，否则每次全量编译很慢：

```yaml
- uses: actions/cache@v4
  with:
    path: |
      ~/.cargo/registry
      ~/.cargo/git
      target
    key: ${{ runner.os }}-cargo-${{ hashFiles('**/Cargo.lock') }}
```
