# 示例：Node.js / 前端静态产物

> 本示例针对 **CI + `server/deploy.sh`** 路径（`releases/` + `current` + systemd）。
> 用 Web 面板部署同一个项目，请看 [../docs/deployment-plan.md](../docs/deployment-plan.md)，不需要写 workflow。

## A. Node 服务端（产物是 dist 目录）

`BUILD_CMD` 里做完安装和构建，`ARTIFACT_PATH` 指向需要部署的目录。

```yaml
env:
  APP_NAME: demo-web
  ARTIFACT_PATH: dist
  BUILD_CMD: "npm ci && npm run build"
```

systemd 单元：

```ini
[Service]
User=deployer
Group=deployer
WorkingDirectory=/opt/demo-web/current/app
ExecStart=/usr/bin/node /opt/demo-web/current/app/server.js
EnvironmentFile=-/opt/demo-web/pipeline.env
Restart=on-failure
```

> 注意：`dist/` 打进去的是构建产物，`node_modules` 通常用 `npm ci --omit=dev` 单独装到 `shared/`，
> 再用软链接进来，避免每次传输几百 MB。

```bash
# 在 BUILD_CMD 尾部追加（拉取生产依赖到 shared，不进包）
BUILD_CMD: "npm ci && npm run build && rsync -a --delete node_modules/ /opt/demo-web/shared/node_modules/"
```

## B. 纯静态站点（Nginx 直接托管）

产物不需要重启进程，把"健康检查"换成"文件存在性校验"，`SERVICE_NAME` 留空即可。

```yaml
env:
  APP_NAME: demo-site
  ARTIFACT_PATH: dist
  BUILD_CMD: "npm ci && npm run build"
  SERVICE_NAME: ""          # 没有 systemd 单元
```

`pipeline.env`：

```bash
HEALTH_METHOD=cmd
HEALTH_CMD='test -f /opt/demo-site/current/app/index.html'
SERVICE_NAME=""
```

Nginx 指向软链（切换版本时无需 reload）：

```nginx
server {
    listen 80;
    server_name demo.example.com;
    root /opt/demo-site/current/app;
    index index.html;

    location / {
        try_files $uri $uri/ /index.html;
    }
}
```

> `root` 指向 `current/app`，`ln -sfn` 切换后新请求立刻生效（Nginx 会重新解析路径）。
> 若用了 `open_file_cache`，需要 `nginx -s reload` 或把缓存时间设短。

## C. 需要构建产物的 Node Server + 前端同包

`ARTIFACT_PATH` 支持目录，`package.sh` 会把目录内容原样放进 `app/`：

```yaml
env:
  APP_NAME: demo-full
  ARTIFACT_PATH: release-bundle     # 里面同时有 server/ 和 public/
  BUILD_CMD: "npm ci && npm run build && node scripts/assemble.js"
```
