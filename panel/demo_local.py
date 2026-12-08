#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地演示环境：不用真服务器，也能把「构建 → 打包 → 上传 → 切换 → 健康检查 → 回滚」
完整跑一遍。

    python3 demo_local.py                # 默认端口 8770
    python3 demo_local.py --port 8780

它会在临时目录里搭出 3 个演示项目：

    <demo>/projects.json          面板配置（全部 transport=local，不碰 SSH）
    <demo>/opt/<项目>/            模拟服务器上的 /opt/apps/<项目>
        ├── bin/{deploy,rollback,healthcheck}.sh   真正的服务器端脚本
        ├── pipeline.env
        ├── releases/         版本目录（发布后出现）
        └── current           软链（发布后被指来指去）
    <demo>/src/<项目>/            演示项目的"源码"

同时起两个 HTTP 服务：
    18080  假装是被部署的业务应用，提供 /health（健康检查打它）
    8770   面板本体

建议按顺序试：
  1. 点「发布」→ 看日志跑完
  2. 改 src/demo/build.py 再发布 → 版本号变了
  3. 点「回滚」→ current 回到上一版
  4. 配置里把健康检查 URL 改成 http://127.0.0.1:9999/health → 发布 → 自动回滚

只能在本机跑。真实部署时把 transport 改成 ssh 即可，流程完全一样。
"""

import argparse
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import panel  # noqa: E402

SERVER_DIR = os.path.abspath(os.path.join(HERE, "..", "server"))
HEALTH_PORT = 18080

BUILD_PY = '''# -*- coding: utf-8 -*-
"""演示用的"编译器"：每次跑都会产出一个新的包。

产物是一个**可执行脚本**而不是真的 jar/二进制，这样演示里的
「启动命令」能真的跑起来，从而验证完整链路（含执行失败 → 还原备份）。
"""
import os, stat, time

os.makedirs("build", exist_ok=True)
stamp = time.strftime("%Y-%m-%d %H:%M:%S")
path = "build/{artifact}"
with open(path, "w", encoding="utf-8", newline="\\n") as f:
    f.write("#!/bin/sh\\n")
    f.write("echo \\"[demo] 应用已启动，构建于 %s\\"\\n" % stamp)
    f.write("echo \\"[demo] 改 build.py 里的文字，下一次发布会得到新的版本号\\"\\n")
    f.write("exit 0\\n")
os.chmod(path, 0o755)
print("built", path, "at", stamp)
'''

APP_PY = '''# -*- coding: utf-8 -*-
"""演示用的"被部署的业务进程"，只提供一个 /health。"""
import http.server

class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass

if __name__ == "__main__":
    print("demo app listening on {port}")
    http.server.ThreadingHTTPServer(("127.0.0.1", {port}), H).serve_forever()
'''

# 三个项目：分别代表「已部署过」「还没发布」「单二进制」三种常见形态。
# 产物是可执行脚本，所以这里的启动命令能真的跑起来，链路完整可验证。
PROJECTS = [
    {"id": "demo", "name": "演示服务", "artifact": "app.jar",
     "exec_start": "sh {root}/app/app.jar", "port": 8081},
    {"id": "web-portal", "name": "前端门户", "artifact": "dist.tar",
     "exec_start": "", "port": 3000},
    {"id": "go-agent", "name": "采集 Agent", "artifact": "agent",
     "exec_start": "sh {root}/app/agent", "port": 9090, "exec": ["agent"]},
]


def port_free(port):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex(("127.0.0.1", port)) != 0
    finally:
        s.close()


def to_posix(native_path):
    if not panel.IS_WIN:
        return native_path.replace("\\", "/")
    bash = panel.find_bash()
    if not bash:
        return native_path.replace("\\", "/")
    p = subprocess.run([bash, "-c", 'cygpath -u "$1"', "_", native_path],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    out = p.stdout.decode("utf-8", "replace").strip()
    return out or native_path.replace("\\", "/")


def ensure_bash():
    b = panel.find_bash()
    if not b or not os.path.exists(b):
        print("✗ 没找到 bash。这个演示需要 bash 来执行服务器端 deploy.sh：")
        print("  - Windows：装 Git for Windows（自带 Git Bash），或设置 PANEL_BASH=<bash 路径>")
        return None
    panel.BASH = b
    return b


def make_project(demo_dir, spec, health_url):
    pid = spec["id"]
    src = os.path.join(demo_dir, "src", pid)
    root = os.path.join(demo_dir, "opt", pid)
    os.makedirs(os.path.join(src, "build"), exist_ok=True)
    os.makedirs(os.path.join(root, "bin"), exist_ok=True)

    with open(os.path.join(src, "build.py"), "w", encoding="utf-8") as f:
        f.write(BUILD_PY.replace("{artifact}", spec["artifact"]))

    for name in ("deploy.sh", "rollback.sh", "healthcheck.sh"):
        dst = os.path.join(root, "bin", name)
        shutil.copy2(os.path.join(SERVER_DIR, name), dst)
        os.chmod(dst, 0o755)

    root_posix = to_posix(root)
    env_text = "\n".join([
        "# 演示环境自动生成",
        "APP_NAME=%s" % pid,
        "APP_ROOT=%s" % root_posix,
        "SERVICE_NAME=%s" % pid,
        "DEPLOY_USER=deployer",
        "",
        "HEALTH_METHOD=http",
        "HEALTH_URL=%s" % health_url,
        "HEALTH_RETRIES=5",
        "HEALTH_INTERVAL=1",
        "",
        "KEEP_RELEASES=5",
        "LOG_FILE=%s/deploy.log" % root_posix,
        "",
        "# Windows 的 msys 里 sync 极慢（几十秒），演示时关掉；Linux 上默认开启",
        "DEPLOY_SYNC=0",
        "",
    ])
    with open(os.path.join(root, "pipeline.env"), "w", encoding="utf-8", newline="\n") as f:
        f.write(env_text)

    return {
        "id": pid,
        "name": spec["name"],
        "transport": "local",
        "workdir": src,
        "build_cmd": "python build.py",
        "artifact": "build/" + spec["artifact"],
        "exec": spec.get("exec", []),
        "exec_start": spec["exec_start"],
        "port": spec["port"],
        "health_method": "http",
        "health_url": health_url,
        "hosts": ["localhost"],
        "remote_root": root_posix,
        "service_name": pid,
        "keep_releases": 5,
        "health_retries": 5,
        "health_interval": 1,
    }


def write_config(demo_dir, projects, panel_port):
    cfg = {
        "server": {"bind": "127.0.0.1", "port": panel_port, "token": ""},
        "paths": {"server_scripts_dir": SERVER_DIR, "data_dir": "./data"},
        "defaults": {"remote_base": "/opt/apps", "keep_releases": 5},
        "projects": projects,
    }
    path = os.path.join(demo_dir, "projects.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return path


def main():
    ap = argparse.ArgumentParser(description="deploy-panel 本地演示环境")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--dir", default=os.path.join(tempfile.gettempdir(), "deploy-panel-demo"))
    args = ap.parse_args()

    if not ensure_bash():
        return 1
    if not port_free(HEALTH_PORT):
        print("✗ 端口 %d 已被占用（演示用的假应用要用它）。" % HEALTH_PORT)
        print("  可能是上一次的演示还在跑，先结束它。")
        return 1
    if not port_free(args.port):
        print("✗ 端口 %d 已被占用。换个端口：python demo_local.py --port 8780" % args.port)
        return 1

    demo_dir = os.path.abspath(args.dir)
    os.makedirs(demo_dir, exist_ok=True)
    health_url = "http://127.0.0.1:%d/health" % HEALTH_PORT

    projects = [make_project(demo_dir, spec, health_url) for spec in PROJECTS]
    cfg_path = write_config(demo_dir, projects, args.port)

    with open(os.path.join(demo_dir, "app.py"), "w", encoding="utf-8") as f:
        f.write(APP_PY.replace("{port}", str(HEALTH_PORT)))

    sys.path.insert(0, demo_dir)
    import app as demo_app  # noqa
    health = http.server.ThreadingHTTPServer(("127.0.0.1", HEALTH_PORT), demo_app.H)
    threading.Thread(target=health.serve_forever, daemon=True).start()

    panel.load_config(cfg_path)
    from http.server import ThreadingHTTPServer
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), panel.Handler)
    httpd.daemon_threads = True

    print("")
    print("  演示环境已就绪")
    print("  " + "-" * 56)
    print("  面板地址   http://127.0.0.1:%d/" % args.port)
    print("  演示项目   %s" % ", ".join(p["id"] for p in projects))
    print("  模拟服务器 %s" % os.path.join(demo_dir, "opt"))
    print("  演示源码   %s" % os.path.join(demo_dir, "src"))
    print("  " + "-" * 56)
    print("  建议按顺序试：")
    print("   1. 点【发布】→ 看实时日志跑完，卡片上出现版本号")
    print("   2. 改 src/demo/build.py 里的文字 → 再发布 → 版本号变了")
    print("   3. 点【回滚】→ current 回到上一版")
    print("   4. 打开【配置】把健康检查 URL 改成 http://127.0.0.1:9999/health")
    print("      → 发布 → 看健康检查失败并自动回滚")
    print("  Ctrl+C 退出")
    print("")

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n退出")
    finally:
        httpd.server_close()
        health.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
