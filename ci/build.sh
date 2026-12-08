#!/usr/bin/env bash
#
# build.sh — CI 侧构建脚本。由 Actions/GitLab 调用，也可本地跑。
#
# 环境变量：
#   BUILD_CMD     项目构建命令（必填），例如 "mvn -B -DskipTests package"
#   STAGE_CMD     可选，构建后把产物收拢到 staging 目录的命令
#   ARTIFACT_PATH 构建产物的路径（必填）：文件或目录，例如 target/app.jar
#   OUT_DIR       tar.gz 输出目录，默认 ./dist-pkg
#   APP_NAME      应用名，默认 app
#   VERSION       版本号，默认 <日期>-<sha7>
#
# 产物结构由 package.sh 统一成 app/ + 清单，deploy.sh 依赖这个约定。
#
set -euo pipefail

APP_NAME="${APP_NAME:-app}"
ARTIFACT_PATH="${ARTIFACT_PATH:?ARTIFACT_PATH 未设置（构建产物路径）}"
OUT_DIR="${OUT_DIR:-dist-pkg}"
BUILD_CMD="${BUILD_CMD:-}"
STAGE_CMD="${STAGE_CMD:-}"

echo "==> 构建：${BUILD_CMD:-<未设置，跳过>}"
if [[ -n "$BUILD_CMD" ]]; then
  bash -c "$BUILD_CMD"
fi

if [[ -n "$STAGE_CMD" ]]; then
  echo "==> 收拢产物：$STAGE_CMD"
  bash -c "$STAGE_CMD"
fi

if [[ ! -e "$ARTIFACT_PATH" ]]; then
  echo "✗ 构建产物不存在：$ARTIFACT_PATH" >&2
  exit 1
fi

echo "==> 产物就绪：$ARTIFACT_PATH"
if [[ -d "$ARTIFACT_PATH" ]]; then
  echo "    目录内容前 20 项："
  find "$ARTIFACT_PATH" -maxdepth 2 | head -n 20 | sed 's/^/      /'
else
  echo "    大小：$(du -h "$ARTIFACT_PATH" | cut -f1)"
  echo "    类型：$(file -b "$ARTIFACT_PATH" 2>/dev/null || echo unknown)"
fi

exec "$(dirname "${BASH_SOURCE[0]}")/package.sh"