# 示例：Java / Spring Boot（Maven）

> 本示例针对 **CI + `server/deploy.sh`** 路径（`releases/` + `current` + systemd）。
> 用 Web 面板部署同一个项目，请看 [../docs/deployment-plan.md](../docs/deployment-plan.md)，不需要写 workflow。

复制到项目根目录，按需修改。

## 仓库根目录 `.github/workflows/deploy.yml`

```yaml
name: Deploy

on:
  push:
    branches: [main]
  workflow_dispatch:

concurrency:
  group: deploy-${{ github.ref }}
  cancel-in-progress: false

env:
  APP_NAME: demo-api
  ARTIFACT_PATH: target/demo-api.jar
  BUILD_CMD: "mvn -B -ntp -DskipTests package"
  APP_ROOT: /opt/demo-api
  SERVICE_NAME: demo-api
  OUT_DIR: dist-pkg

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - uses: actions/setup-java@v4
        with: { distribution: temurin, java-version: "21", cache: maven }
      - run: bash ci/build.sh

      # 补一个健康检查端点（Spring Boot 3 需要 actuator 依赖）
      #   management.endpoints.web.exposure.include=health
      - uses: actions/upload-artifact@v4
        with:
          name: app-package
          path: dist-pkg/*.tar.gz

  deploy:
    needs: build
    runs-on: ubuntu-latest
    environment:
      name: production
      url: https://demo.example.com
    steps:
      - uses: actions/checkout@v4
      - uses: actions/download-artifact@v4
        with: { name: app-package, path: dist-pkg }
      - env:
          SSH_PRIVATE_KEY: ${{ secrets.SSH_PRIVATE_KEY }}
        run: |
          mkdir -p ~/.ssh
          printf '%s\n' "$SSH_PRIVATE_KEY" > ~/.ssh/id_deploy
          chmod 600 ~/.ssh/id_deploy
          if [[ -n "${{ secrets.SSH_KNOWN_HOSTS }}" ]]; then
            printf '%s\n' "${{ secrets.SSH_KNOWN_HOSTS }}" >> ~/.ssh/known_hosts
            echo "STRICT_HOST_KEY=yes" >> "$GITHUB_ENV"
            echo "SSH_KNOWN_HOSTS=$HOME/.ssh/known_hosts" >> "$GITHUB_ENV"
          fi
      - env:
          SSH_HOST: ${{ secrets.SSH_HOST }}
          SSH_PORT: ${{ secrets.SSH_PORT || '22' }}
          SSH_USER: ${{ secrets.SSH_USER || 'deployer' }}
          SSH_PRIVATE_KEY: ${{ secrets.SSH_PRIVATE_KEY }}
        run: bash ci/remote-deploy.sh
```

## 服务器 `/opt/demo-api/pipeline.env`

```bash
APP_NAME=demo-api
APP_ROOT=/opt/demo-api
SERVICE_NAME=demo-api
DEPLOY_USER=deployer
HEALTH_METHOD=http
HEALTH_URL=http://127.0.0.1:8080/actuator/health
HEALTH_RETRIES=40
HEALTH_INTERVAL=3
KEEP_RELEASES=5
LOG_FILE=/var/log/demo-api-deploy.log
```

## 服务器 `/etc/systemd/system/demo-api.service`

```ini
[Unit]
Description=demo-api
After=network-online.target

[Service]
Type=simple
User=deployer
Group=deployer
WorkingDirectory=/opt/demo-api/current/app
# 包内固定有一个 demo-api.jar 软链指向版本化 jar（package.sh 生成）
ExecStart=/usr/bin/java -Xmx1g -jar /opt/demo-api/current/app/demo-api.jar
EnvironmentFile=-/opt/demo-api/pipeline.env
Restart=on-failure
RestartSec=3
SuccessExitStatus=143
StandardOutput=journal
StandardError=journal
SyslogIdentifier=demo-api

[Install]
WantedBy=multi-user.target
```

## 注意事项

- `target/*.jar` 若被 Spring Boot 打成一个 fat jar，`package.sh` 会自动加 `demo-api.jar` 软链，systemd 单元因此不用随版本号变化。
- 启动慢的应用把 `HEALTH_RETRIES × HEALTH_INTERVAL` 加大，并把 `TimeoutStartSec` 放宽。
- 应用要读的外部配置放 `/opt/demo-api/shared/config/`，deploy.sh 会把它软链进 `current/app/config`。
