#!/usr/bin/env bash
# Tomcat 标准重启脚本（独立版，可手工拷到服务器用）
#
# 用法：
#   sh tc-restart.sh /root/soft/apache-tomcat-9.0.86-end          重启
#   sh tc-restart.sh /root/soft/apache-tomcat-9.0.86-end status   查看状态
#   sh tc-restart.sh /root/soft/apache-tomcat-9.0.86-end stop     只停止
#   sh tc-restart.sh /root/soft/apache-tomcat-9.0.86-end start    只启动
#
# 或设好 CATALINA_HOME 后直接跑：
#   CATALINA_HOME=/path/to/tomcat sh tc-restart.sh
#
# 关键点：
#   * 只操作 catalina.base=<CATALINA_HOME> 的那一个实例，
#     不会像 pkill -f tomcat 那样误伤同机其它 Tomcat
#   * 优雅关闭（SIGTERM）→ 等待 → 超时才强杀
#   * 启动前清掉残留的 catalina.pid，并在 CATALINA_HOME 下执行 startup.sh
#     （Spring 应用必须在 CATALINA_HOME 下启动，否则读不到配置）
set -uo pipefail

CATALINA_HOME="${1:-${CATALINA_HOME:-}}"
ACTION="${2:-restart}"

if [ -z "$CATALINA_HOME" ]; then
  echo "用法：$0 <CATALINA_HOME> [start|stop|restart|status]" >&2
  echo "  或先 export CATALINA_HOME=/path/to/tomcat" >&2
  exit 2
fi

CATALINA_HOME="${CATALINA_HOME%/}"
[ -d "$CATALINA_HOME" ] || { echo "目录不存在：$CATALINA_HOME" >&2; exit 1; }
[ -x "$CATALINA_HOME/bin/startup.sh" ] || { echo "不是 Tomcat 目录（缺 bin/startup.sh）：$CATALINA_HOME" >&2; exit 1; }

export CATALINA_HOME
TIMEOUT="${TOMCAT_STOP_TIMEOUT:-20}"

find_pid() {
  ps -ef | grep "[c]atalina.base=$CATALINA_HOME" | awk '{print $2}' | head -n 1
}

is_running() { [ -n "$(find_pid)" ]; }

do_stop() {
  local pid; pid="$(find_pid)"
  if [ -z "$pid" ]; then
    echo "  Tomcat 未运行（$CATALINA_HOME）"
    return 0
  fi
  echo "  停止 PID $pid"
  kill "$pid" 2>/dev/null || true
  local i
  for i in $(seq 1 "$TIMEOUT"); do
    is_running || { echo "  已停止"; return 0; }
    sleep 1
  done
  pid="$(find_pid)"
  if [ -n "$pid" ]; then
    echo "  优雅关闭超时（${TIMEOUT}s），强制结束 PID $pid"
    kill -9 "$pid" 2>/dev/null || true
    sleep 2
  fi
  if is_running; then
    echo "  停止失败，仍有进程残留" >&2
    return 1
  fi
  echo "  已停止"
  return 0
}

do_start() {
  if is_running; then
    echo "  已在运行，跳过启动"
    return 0
  fi
  rm -f "$CATALINA_HOME"/temp/catalina.pid "$CATALINA_HOME"/logs/catalina.pid 2>/dev/null || true
  cd "$CATALINA_HOME" || { echo "  无法进入 $CATALINA_HOME" >&2; return 1; }
  echo "  启动 Tomcat（$CATALINA_HOME）"
  sh bin/startup.sh || return 1
  return 0
}

case "$ACTION" in
  start)   do_start ;;
  stop)    do_stop ;;
  status)
    pid="$(find_pid)"
    if [ -n "$pid" ]; then echo "  运行中，PID $pid"; else echo "  未运行"; exit 1; fi
    ;;
  restart) do_stop || exit 1; do_start || exit 1 ;;
  *) echo "未知操作：$ACTION（可用 start|stop|restart|status）" >&2; exit 2 ;;
esac

echo "完成：$CATALINA_HOME"
