# Deploy Panel Frontend

React 19 + TypeScript + Vite + Tailwind CSS 4 + Radix UI。

## 开发

```bash
pnpm install
pnpm dev
pnpm typecheck
pnpm build
```

构建结果输出到 `../static/`，资源前缀为 `/static/`，由 `panel/panel.py` 直接提供。

## 结构

- `src/components/ui`：shadcn 风格基础组件
- `src/components/panel-provider.tsx`：配置、状态、健康、历史、密钥、作业与 SSE 状态中心
- `src/components/app-shell.tsx`：侧边导航、顶栏与响应式应用壳
- `src/components/dialogs`：项目配置（含发布与健康检查）、回滚、历史版本、构建详情与作业日志（`job-log-dialog.tsx`）
- `src/pages`：项目概览、最近活动、构建环境、SSH 密钥库
- `src/lib`：严格 API 类型、请求客户端、常量与格式化工具

健康状态：`panel-provider` 把 `GET /api/projects/<id>/health` 的结果缓存在内存里，
非强制刷新时 60s 内复用，避免每轮 30s 轮询都再开一条 SSH；发布/回滚结束后会用 `fresh=1` 立即复探。

后端 API 和部署流程保持不变；前端只替换 `panel/static/` 中的生产资源。
