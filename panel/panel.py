#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
deploy-panel — 多项目一键「本地构建 → 打包 → 上传 → 部署/重启」Web 面板。

设计原则
--------
1. 只用 Python 标准库，不需要 pip install。
2. 发布在服务器上就是「备份 → 解压 → 执行启动脚本」三步，不依赖 systemd，
   也不要求服务器上有 deploy.sh；健康检查 / 失败回滚由面板自己驱动。
3. 面板只做四件事：调度、传输、记账、展示。
4. 构建发生在"跑面板的这台机器"上，服务器不需要源码/编译器/git。

启动
----
    python3 panel.py --config projects.json

默认监听 127.0.0.1:8770，浏览器打开即可。
"""

import argparse
import codecs
import datetime
import fnmatch
import hashlib
import json
import mimetypes
import os
import queue
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

import diagnostics
import llm

PANEL_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(PANEL_DIR, "static")
ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
IS_WIN = (os.name == "nt")

# 面板的时间统一走北京时间（UTC+8）。
# 版本号里的时间戳以前是 UTC，和侧栏/历史里给人看的时间差 8 小时，
# 对账时要手工换算。中国不实行夏令时，固定偏移即可，也避免依赖
# Windows 上通常没装的 IANA 时区库（tzdata）。
BJ_TZ = datetime.timezone(datetime.timedelta(hours=8), "Asia/Shanghai")


def bj_now():
    return datetime.datetime.now(BJ_TZ)


def bj_stamp():
    """版本号用的时间戳：北京时间 YYYYMMDD-HHMMSS。"""
    return bj_now().strftime("%Y%m%d-%H%M%S")


def bj_iso():
    """带时区标记的 ISO 时间，例如 2026-12-08T17:21:33+08:00。"""
    return bj_now().replace(microsecond=0).isoformat()


def bj_str(ts):
    """epoch 秒 → 北京时间 "YYYY-MM-DD HH:MM:SS"。"""
    return datetime.datetime.fromtimestamp(ts, BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")


# 健康检查方式：
#   http    —— 轮询 URL，2xx/3xx 算健康（只适合真有 /health 的 web 服务）
#   cmd     —— 在服务器上执行一条命令，退出码 0 算健康（非 web 项目最通用）
#   port    —— TCP 连一下端口，能连上算健康（不关心应用层）
#   process —— pgrep -f 匹配进程命令行，进程还在算健康
HEALTH_METHODS = ("http", "cmd", "port", "process")
HEALTH_METHOD_LABELS = {
    "http": "HTTP 轮询 URL",
    "cmd": "执行命令（退出码 0 算健康）",
    "port": "TCP 端口可连",
    "process": "进程存活（pgrep）",
}

# --------------------------------------------------------------------------
# 配置
# --------------------------------------------------------------------------

DEFAULT_CONFIG = {
    "server": {"bind": "127.0.0.1", "port": 8770, "token": ""},
    "paths": {"server_scripts_dir": "../server", "data_dir": "./data"},
    "defaults": {
        "ssh_user": "deployer",
        "ssh_port": 22,
        "ssh_key": "",
        "remote_base": "/opt/apps",
        "deploy_user": "deployer",
        "keep_releases": 5,
        "health_retries": 30,
        "health_interval": 2,
    },
    # 全局构建设置：面板统一配置一次，所有项目默认继承。
    # 单个项目可以在项目配置里用同名字段覆盖（留空 = 继承全局）。
    "build": {
        "java_home": "",            # JDK 目录，如 C:/Program Files/Zulu/zulu-21
        "maven_home": "",           # Maven 目录，会有 bin 加进 PATH
        "mvn_cmd": "mvn",           # Maven 可执行；有 ./mvnw 时自动改用它
        "default_build_cmd": "",    # 项目没填 build_cmd 时用这个
    },
    # SSH 密钥库：登记一次，多个项目复用。
    # 只存路径和元信息，绝不存私钥内容。
    "ssh_keys": [],
    # 记录保留：作业日志（data/logs）与发布/回滚历史（data/history.jsonl）
    # 只留最近 N 天。面板启动时清一次，之后每 6 小时清一次；0 = 关掉自动清理。
    # 构建包（data/pkg）另有两个旋钮：按天删 + 每个项目至少留最近几个。
    "retention": {"days": 7, "keep_pkg_days": 7, "keep_pkg_copies": 3},
    # 实时日志：每个项目在 log_sources 里配自己的当前日志/历史目录。
    # 这里只放全局上限，避免单个面板被日志流拖垮。
    "logs": {
        "tail_lines": 200,
        "read_tail_lines": 500,
        "max_line_bytes": 8192,
        "max_buffer_lines": 5000,
        "max_streams": 5,
        "max_stream_minutes": 60,
        "ping_seconds": 15,
        "history_max_files": 50,
        "dir_list_timeout_seconds": 15,
        "search_timeout_seconds": 20,
        "search_max_matches": 500,
        "search_max_bytes": 5 * 1024 * 1024,
        "search_context_max": 10,
        "max_download_bytes": 100 * 1024 * 1024,
    },
    # 运行时诊断：按需采集，不常驻。LLM 默认关闭，开启后也要先预览再发送。
    "diagnostics": {
        "enabled": True,
        "max_seconds": 60,
        "cooldown_seconds": 10,
        "live_histo_cooldown_seconds": 1800,
        "report_keep": 20,
        "dump_days": 7,
        "llm": {
            # 有 Key 才可能发送；没有 Key 时前端只提示，不会发起请求。
            "enabled": True,
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key_env": "PANEL_LLM_API_KEY",
            # WMI/pythonw 启动的面板不继承你终端里的临时环境变量；
            # 也可以把 Key 写成一行放到 panel/llm.key（已被 *.key 忽略）。
            "api_key_file": "llm.key",
            "timeout": 120,
            "max_tokens": 8192,
            "max_evidence_kb": 16,
            "allow_hostnames": False,
        },
    },
    "projects": [],
}

CFG = {}
CFG_LOCK = threading.Lock()


def cfg_path():
    return CFG.get("_path", os.path.join(PANEL_DIR, "projects.json"))


def deep_merge(base, override):
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path, create=True):
    global CFG
    merged = {}
    if os.path.isfile(path):
        # utf-8-sig：Windows 记事本/PowerShell 存出来的文件常带 BOM
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = f.read()
        try:
            merged = json.loads(raw) if raw.strip() else {}
        except ValueError as e:
            raise SystemExit("✗ 配置文件不是合法 JSON：%s\n  %s" % (path, e))
    elif create:
        pass
    CFG = deep_merge(DEFAULT_CONFIG, merged)
    CFG["_path"] = os.path.abspath(path)
    CFG["projects"] = [normalize_project(p) for p in CFG.get("projects", [])]
    # 密钥条目也补齐默认字段（老配置没有 test_host，前端才不用到处判空）
    CFG["ssh_keys"] = [normalize_key(k) for k in (CFG.get("ssh_keys") or [])]
    # 仓库里已有 .ssh-deploy/deploy_key 时自动登记（幂等，不影响手工登记的条目）
    ensure_repo_key()
    if create and not os.path.isfile(path):
        save_config()
    return CFG


def save_config():
    data = {k: v for k, v in CFG.items() if not k.startswith("_")}
    path = cfg_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def defaults():
    return CFG.get("defaults", {})


def diagnostics_cfg():
    """运行时诊断的全局配置（缺字段回落到 DEFAULT_CONFIG）。"""
    base = dict(DEFAULT_CONFIG.get("diagnostics") or {})
    current = CFG.get("diagnostics") or {}
    for key, value in current.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merged = dict(base[key])
            merged.update(value)
            base[key] = merged
        else:
            base[key] = value
    return base


def llm_cfg():
    """LLM 解读配置；默认关闭，Key 只从环境变量读。"""
    base = dict(DEFAULT_CONFIG["diagnostics"]["llm"])
    base.update(diagnostics_cfg().get("llm") or {})
    return base


def llm_key_path(cfg):
    path = str(cfg.get("api_key_file") or "").strip()
    if not path:
        return ""
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = os.path.join(PANEL_DIR, path)
    return os.path.abspath(path)


def llm_api_key(cfg):
    """按 env → 文件的顺序取 LLM Key；返回 (key, source)。"""
    env_name = str(cfg.get("api_key_env") or "").strip()
    if env_name:
        key = (os.environ.get(env_name) or "").strip()
        if key:
            return key, "env:" + env_name
    path = llm_key_path(cfg)
    if path:
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                key = (f.readline() or "").strip()
        except OSError:
            key = ""
        if key:
            return key, path
    return "", ""


def llm_settings_view():
    cfg = llm_cfg()
    key, source = llm_api_key(cfg)
    return {
        "enabled": bool(as_flag(cfg.get("enabled"), False)),
        "base_url": str(cfg.get("base_url") or ""),
        "model": str(cfg.get("model") or ""),
        "api_key_env": str(cfg.get("api_key_env") or ""),
        "api_key_file": str(cfg.get("api_key_file") or ""),
        "timeout": int(cfg.get("timeout") or 120),
        "max_tokens": int(cfg.get("max_tokens") or 8192),
        "max_evidence_kb": int(cfg.get("max_evidence_kb") or 16),
        "allow_hostnames": bool(cfg.get("allow_hostnames")),
        "has_key": bool(key),
        "key_source": source,
        "key_file_path": llm_key_path(cfg),
    }


def save_llm_settings(body):
    """保存 LLM 配置；可选写入/清除 Key 文件。返回最新视图。"""
    body = body or {}
    current = llm_cfg()
    next_cfg = dict(current)

    if "enabled" in body:
        next_cfg["enabled"] = as_flag(body.get("enabled"), True)
    if "allow_hostnames" in body:
        next_cfg["allow_hostnames"] = as_flag(body.get("allow_hostnames"), False)
    if "base_url" in body:
        base_url = str(body.get("base_url") or "").strip().rstrip("/")
        if not re.match(r"^https?://", base_url, re.I):
            raise ValueError("base_url 必须以 http:// 或 https:// 开头")
        next_cfg["base_url"] = base_url
    if "model" in body:
        model = str(body.get("model") or "").strip()
        if not model:
            raise ValueError("model 不能为空")
        next_cfg["model"] = model
    if "api_key_env" in body:
        next_cfg["api_key_env"] = str(body.get("api_key_env") or "").strip()
    if "api_key_file" in body:
        filename = str(body.get("api_key_file") or "").strip()
        if filename and (filename in (".", "..") or os.path.basename(filename) != filename):
            raise ValueError("api_key_file 只能是 panel 目录下的文件名")
        next_cfg["api_key_file"] = filename
    if "timeout" in body:
        try:
            timeout = int(body.get("timeout"))
        except (TypeError, ValueError):
            raise ValueError("timeout 必须是整数")
        if not (5 <= timeout <= 300):
            raise ValueError("timeout 范围 5~300 秒")
        next_cfg["timeout"] = timeout
    if "max_tokens" in body:
        try:
            max_tokens = int(body.get("max_tokens"))
        except (TypeError, ValueError):
            raise ValueError("max_tokens 必须是整数")
        if not (256 <= max_tokens <= 8192):
            raise ValueError("max_tokens 范围 256~8192")
        next_cfg["max_tokens"] = max_tokens
    if "max_evidence_kb" in body:
        try:
            size = int(body.get("max_evidence_kb"))
        except (TypeError, ValueError):
            raise ValueError("max_evidence_kb 必须是整数")
        if not (4 <= size <= 64):
            raise ValueError("max_evidence_kb 范围 4~64")
        next_cfg["max_evidence_kb"] = size

    filename = str(next_cfg.get("api_key_file") or "llm.key")
    if filename and (filename in (".", "..") or os.path.basename(filename) != filename):
        raise ValueError("api_key_file 只能是 panel 目录下的文件名")
    key_path = os.path.join(PANEL_DIR, filename) if filename else ""

    if body.get("clear_key") and key_path:
        try:
            os.remove(key_path)
        except OSError:
            pass

    api_key = str(body.get("api_key") or "").strip()
    if api_key:
        if not filename:
            filename = "llm.key"
            key_path = os.path.join(PANEL_DIR, filename)
            next_cfg["api_key_file"] = filename
        tmp = key_path + ".tmp"
        try:
            os.makedirs(os.path.dirname(key_path) or ".", exist_ok=True)
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(api_key + "\n")
            os.replace(tmp, key_path)
            try:
                os.chmod(key_path, 0o600)
            except OSError:
                pass
        except OSError as exc:
            raise ValueError("API Key 写入失败：%s" % exc)

    with CFG_LOCK:
        cfg = CFG.setdefault("diagnostics", {})
        cfg["llm"] = next_cfg
        save_config()
    return llm_settings_view()


def diag_report_for(jid):
    """取最终诊断报告（磁盘优先，内存兜底）；非法 id / 不存在返回 None。"""
    try:
        report = read_diag_report(jid)
    except ValueError:
        report = None
    if report:
        return report
    with DIAG_LOCK:
        report = DIAG.get(jid)
    return report if isinstance(report, dict) else None


def diag_ai_context(report):
    """给证据包补发布上下文（版本 / commit / 时间）。"""
    project = find_project((report or {}).get("project") or "")
    if not project:
        return {}
    last = project.get("last_deploy") or {}
    return {
        "version": last.get("version") or "",
        "commit": last.get("commit") or "",
        "time": last.get("time") or "",
    }


def normalize_maven_home(value):
    """把用户填的 Maven 路径规范成「Maven 根目录」。

    允许填这几种，都能正确识别：
        D:/tool/apache-maven-3.8.8            ← 推荐（根目录）
        D:/tool/apache-maven-3.8.8/bin        ← bin 目录
        D:/tool/apache-maven-3.8.8/bin/mvn    ← 可执行文件本身
    """
    v = (value or "").strip().replace("\\", "/").rstrip("/")
    if not v:
        return ""
    low = v.lower()
    for exe in ("/mvn.cmd", "/mvn.bat", "/mvn.ps1", "/mvn"):
        if low.endswith(exe):
            v = v[: -len(exe)].rstrip("/")
            low = v.lower()
            break
    if low.endswith("/bin"):
        v = v[: -len("/bin")].rstrip("/")
    return v


def build_settings():
    """全局构建设置（面板「构建环境」里配的）。"""
    b = CFG.get("build") or {}
    return {
        "java_home": (b.get("java_home") or "").strip(),
        "maven_home": normalize_maven_home(b.get("maven_home")),
        "mvn_cmd": (b.get("mvn_cmd") or "mvn").strip() or "mvn",
        "default_build_cmd": (b.get("default_build_cmd") or "").strip(),
    }


def resolve_build_env(project):
    """构造构建时的环境变量：JAVA_HOME + Maven bin 进 PATH。

    项目级字段留空则继承全局设置，所以只配一次就能给所有项目用。
    """
    g = build_settings()
    java_home = (project.get("java_home") or "").strip() or g["java_home"]
    maven_home = normalize_maven_home(
        (project.get("maven_home") or "").strip() or g["maven_home"])

    env = {}
    if java_home:
        env["JAVA_HOME"] = expand(java_home)
    if maven_home:
        mh = expand(maven_home)
        env["MAVEN_HOME"] = mh
        env["M2_HOME"] = mh
        bindir = os.path.join(mh, "bin")
        if IS_WIN:
            env["PATH"] = bindir + ";" + os.environ.get("PATH", "")
        else:
            env["PATH"] = bindir + (":" + os.environ.get("PATH", "") if os.environ.get("PATH") else "")
        if IS_WIN and "PATH" not in env:
            env["PATH"] = os.environ.get("PATH", "")
    return env


def resolve_build_cmd(project, workdir):
    """最终要执行的构建命令。

    优先级：项目 build_cmd → 全局 default_build_cmd → 跳过构建。
    命令里是 `mvn` 但本机没有 mvn、且项目里有 ./mvnw 时，自动改用 wrapper。
    """
    cmd = (project.get("build_cmd") or "").strip()
    if cmd:
        src = "项目配置"
    else:
        cmd = build_settings()["default_build_cmd"]
        src = "全局默认"
    if not cmd:
        return "", ""

    # mvn 不可用但有 mvnw → 用 wrapper
    first = cmd.split()[0] if cmd.split() else ""
    if first in ("mvn", "maven"):
        mvnw = os.path.join(workdir, "mvnw")
        # 面板里配了 Maven 目录就算"有 mvn"（它会进 PATH），
        # 否则 shutil.which 只看面板自己的 PATH，会误判成没有。
        mh = build_settings()["maven_home"]
        has_mvn = shutil.which("mvn") is not None or (
            bool(mh) and os.path.isfile(os.path.join(expand(mh), "bin", "mvn.cmd" if IS_WIN else "mvn")))
        if not has_mvn and os.path.isfile(mvnw):
            rest = cmd[len(first):].lstrip()
            cmd = ("./mvnw " + rest).strip()
            src += "（自动改用 ./mvnw）"
    return cmd, src


def data_dir():
    d = CFG.get("paths", {}).get("data_dir", "./data")
    if not os.path.isabs(d):
        d = os.path.join(os.path.dirname(cfg_path()) or PANEL_DIR, d)
    d = os.path.abspath(d)
    os.makedirs(d, exist_ok=True)
    return d


def server_scripts_dir():
    d = CFG.get("paths", {}).get("server_scripts_dir", "../server")
    if not os.path.isabs(d):
        d = os.path.join(os.path.dirname(cfg_path()) or PANEL_DIR, d)
    return os.path.abspath(d)


# --------------------------------------------------------------------------
# SSH 密钥库：登记一次，多项目复用
# --------------------------------------------------------------------------

KEY_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def ssh_keys():
    return CFG.get("ssh_keys") or []


def _existing_deploy_key():
    """仓库里既有的 .ssh-deploy/deploy_key，存在就自动登记，省去手工填写。"""
    path = os.path.join(_default_ssh_dir(), "deploy_key")
    if not os.path.isfile(path):
        return None
    return {
        "id": "repo-deploy",
        "name": "仓库部署密钥",
        "path": path.replace("\\", "/"),
        "user": "",
        "port": 0,
        "note": "自动发现（.ssh-deploy/deploy_key）",
        "test_host": "",
    }


def ensure_repo_key():
    """启动时确保既有密钥出现在密钥库里（幂等）。"""
    k = _existing_deploy_key()
    if not k:
        return False
    cur = list(CFG.get("ssh_keys") or [])
    if any((x.get("path") or "") == k["path"] for x in cur):
        return False
    cur.append(k)
    CFG["ssh_keys"] = cur
    return True


def find_key(key_id):
    if not key_id:
        return None
    for k in ssh_keys():
        if k.get("id") == key_id:
            return k
    return None


def key_fingerprint(path):
    """读私钥对应的公钥指纹。只用 ssh-keygen -y 推导，不落盘任何东西。"""
    p = expand(path or "")
    if not p:
        return ""
    # 优先用同名 .pub（最快且不碰私钥）
    if os.path.isfile(p + ".pub"):
        try:
            with open(p + ".pub", "r", encoding="utf-8", errors="replace") as f:
                txt = f.read().strip()
            if txt:
                return _fingerprint_from_pub(txt)
        except OSError:
            pass
    # 退回：从私钥推导（需要空口令，带口令会失败，属正常）
    try:
        r = subprocess.run(["ssh-keygen", "-lf", p], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=10)
        out = r.stdout.decode("utf-8", "replace").strip()
        if r.returncode == 0 and out:
            return out.split()[1] if len(out.split()) > 1 else ""
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _fingerprint_from_pub(pub_text):
    parts = pub_text.split()
    if len(parts) < 2:
        return ""
    try:
        import hashlib
        import base64
        blob = base64.b64decode(parts[1])
        digest = hashlib.sha256(blob).digest()
        b64 = base64.b64encode(digest).decode("ascii").rstrip("=")
        return "SHA256:" + b64
    except Exception:
        return ""


def _default_ssh_dir():
    """密钥默认落在**仓库内**的 .ssh-deploy/，不是用户主目录。

    这和仓库既有约定一致（install-deploy-key.ps1、docs/ssh-key-setup.md 都用它），
    而且 .ssh-deploy/ 已在 .gitignore 里，不会被提交。
    """
    # panel/ -> 仓库根
    repo_root = os.path.dirname(PANEL_DIR)
    d = os.path.join(repo_root, ".ssh-deploy")
    return d.replace("\\", "/")


def key_pubkey(key):
    """读公钥正文：优先 .pub 文件，没有就从私钥推导（需空口令）。

    只返回公钥（可以公开），绝不返回私钥内容。
    """
    p = expand(key.get("path") or "")
    if not p:
        return ""
    pub = p + ".pub"
    if os.path.isfile(pub):
        try:
            with open(pub, "r", encoding="utf-8", errors="replace") as f:
                return f.read().strip()
        except OSError:
            return ""
    # 没有 .pub：用 ssh-keygen -y 从私钥推导（私钥有口令时会失败）
    if os.path.isfile(p):
        try:
            r = subprocess.run(["ssh-keygen", "-y", "-f", p],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               timeout=10)
            if r.returncode == 0:
                return r.stdout.decode("utf-8", "replace").strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return ""


def key_status(key):
    """密钥可用性：文件在不在、有没有 .pub、被哪些项目用。"""
    p = expand(key.get("path") or "")
    exists = bool(p) and os.path.isfile(p)
    has_pub = exists and os.path.isfile(p + ".pub")
    used_by = [x["id"] for x in CFG.get("projects", [])
               if x.get("ssh_key_ref") == key.get("id")]
    return {
        "exists": exists,
        "has_pub": has_pub,
        "used_by": used_by,
        "usage": len(used_by),
        "fingerprint": key_fingerprint(p) if exists else "",
    }


def normalize_key(k):
    k = dict(k or {})
    k.setdefault("id", "")
    k.setdefault("name", k.get("id", ""))
    k.setdefault("path", "")
    k.setdefault("user", "")
    k.setdefault("port", 0)
    k.setdefault("note", "")
    k.setdefault("test_host", "")
    return k


def validate_key(k, all_keys=None):
    kid = (k.get("id") or "").strip()
    if not KEY_ID_RE.match(kid):
        raise ValueError("密钥 ID 不合法：%r（小写字母/数字/下划线，最长 32）" % kid)
    path = (k.get("path") or "").strip()
    if not path:
        raise ValueError("密钥 %s：必须填写私钥路径" % kid)
    host = (k.get("test_host") or "").strip()
    if host and (len(host) > 255 or any(c.isspace() for c in host)):
        raise ValueError("密钥 %s：测试主机不合法：%r" % (kid, host))
    k["test_host"] = host
    others = [x for x in (all_keys if all_keys is not None else ssh_keys())
              if x.get("id") != kid]
    if any((x.get("path") or "").strip() == path for x in others):
        raise ValueError("密钥 %s：路径与已有密钥重复：%s" % (kid, path))
    port = k.get("port") or 0
    try:
        port = int(port)
    except (TypeError, ValueError):
        raise ValueError("密钥 %s：端口必须是数字" % kid)
    if port and not (1 <= port <= 65535):
        raise ValueError("密钥 %s：端口超出范围 1-65535" % kid)
    return k


def resolve_key_ref(project, d=None):
    """把项目里的 ssh_key_ref 展开成实际的 key/user/port。

    没有引用时保持原行为（用项目自己的 ssh_key，或 ssh 默认身份）。
    """
    d = defaults() if d is None else d
    ref = project.get("ssh_key_ref") or ""
    if not ref:
        return {}
    k = find_key(ref)
    if not k:
        return {}
    out = {}
    if k.get("path"):
        out["ssh_key"] = k["path"]
    if k.get("user"):
        out["ssh_user"] = k["user"]
    if k.get("port"):
        out["ssh_port"] = k["port"]
    return out


def as_flag(value, default=True):
    """配置里的开关统一按布尔处理。

    JSON 里给的是 true/false；但 projects.json 常被手改，旧脚本也可能写进
    "false" / "0" / "off" —— 这些必须算关闭，否则 bool("false") 会得到 True。
    """
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    return default


def normalize_project(p):
    d = defaults()
    p = dict(p or {})
    p.setdefault("id", "")
    p.setdefault("name", p.get("id", ""))
    p.setdefault("transport", "ssh")
    p.setdefault("workdir", "")
    p.setdefault("build_cmd", "")
    p.setdefault("shell", "auto")
    p.setdefault("artifact", "")
    p.setdefault("exec", [])
    p.setdefault("exec_start", "")
    # 启动脚本模式：只填脚本名（如 program.sh），面板自动拼 ./program.sh start|stop
    p.setdefault("service_script", "")
    p.setdefault("service_start", "start")
    p.setdefault("service_stop", "stop")
    # 构建环境：留空 = 继承面板「构建环境」里的全局设置
    p.setdefault("java_home", "")
    p.setdefault("maven_home", "")
    p.setdefault("mvn_cmd", "")
    # 启动命令的工作目录。留空 = 部署根目录。
    # Tomcat 这类容器必须填 CATALINA_HOME，否则应用初始化会失败。
    p.setdefault("exec_cwd", "")
    p.setdefault("env", {})
    p.setdefault("port", 0)
    p.setdefault("health_url", "")
    p.setdefault("health_method", "http")
    p.setdefault("health_cmd", "")
    # 非 web 项目（后台 worker / jar / 单二进制）没有 HTTP 端点时用它：
    #   health_port    TCP 端口探测目标，留空 = 用项目的 port
    #   health_process 进程匹配关键字（pgrep -f），如 statistic-jar-with-dependencies.jar
    p.setdefault("health_port", 0)
    p.setdefault("health_process", "")
    # health_enabled = 健康检查总开关：关掉后既不探测（页面不再显示健康徽标），
    # 发布也不做健康门禁 —— 卡片上「检查已关闭」，可在项目配置里随时打开。
    p.setdefault("health_enabled", True)
    # health_gate = 发布后健康检查不通过就自动回滚（关掉则只记录不拦）
    p.setdefault("health_gate", True)
    # 部署模式：service = jar/二进制 + systemd（默认）；tomcat = war 交给外部 Tomcat
    p.setdefault("deploy_mode", "service")
    p.setdefault("tomcat_webapps", "")
    # Tomcat 根目录；留空则从 tomcat_webapps 推导（其上一级）
    p.setdefault("tomcat_home", "")
    p.setdefault("war_name", "")
    p.setdefault("context_path", "")
    # 部署到 webapps 时用的文件名；ROOT.war = 根路径（独占 Tomcat 时最常用）
    p.setdefault("deploy_as", "")
    p.setdefault("hosts", [])
    p.setdefault("ssh_user", "")
    p.setdefault("ssh_port", 0)
    p.setdefault("ssh_key", "")
    # 引用密钥库里的条目（登记一次，多项目共用）；填了就以它为准
    p.setdefault("ssh_key_ref", "")
    p.setdefault("bootstrap_user", "")
    p.setdefault("remote_root", "")
    p.setdefault("deploy_user", "")
    p.setdefault("service_name", "")
    p.setdefault("keep_releases", 0)
    p.setdefault("health_retries", 0)
    p.setdefault("health_interval", 0)
    # 运行时诊断：PID 来源 / 日志路径 / Actuator 地址 / 业务包前缀
    p.setdefault("diag_pid_file", "")
    p.setdefault("diag_match", "")
    p.setdefault("diag_log_path", "")
    p.setdefault("diag_http_url", "")
    p.setdefault("diag_http_token", "")
    p.setdefault("stack_packages", "")
    p.setdefault("last_deploy", None)

    # Tomcat 模式：只填一个「Tomcat 目录」就够，其余路径自动推导。
    # 这样面板里不用分别填 webapps / 远端部署目录。
    # 部署目录默认就是 Tomcat 根目录本身（app/、bak/、bin/、temp/ 直接落在
    # <tomcat_home> 下），不再多套一层 deploy/。
    if p.get("deploy_mode") == "tomcat":
        home = (p.get("tomcat_home") or "").replace("\\", "/").rstrip("/")
        wa = (p.get("tomcat_webapps") or "").replace("\\", "/").rstrip("/")
        if home:
            p["tomcat_home"] = home
            if not wa:
                p["tomcat_webapps"] = home + "/webapps"
            if not p.get("remote_root"):
                p["remote_root"] = home
        elif wa.endswith("/webapps"):
            p["tomcat_home"] = wa[: -len("/webapps")]
            if not p.get("remote_root"):
                p["remote_root"] = p["tomcat_home"]
        # 部署文件名留空时默认 ROOT.war（Tomcat 独占、走根路径，最常见）
        if not (p.get("deploy_as") or "").strip():
            p["deploy_as"] = "ROOT.war"

    if not p["remote_root"]:
        p["remote_root"] = os.path.join(d.get("remote_base", "/opt/apps"), p["id"]).replace("\\", "/")
    if not p["deploy_user"]:
        p["deploy_user"] = d.get("deploy_user", "deployer")
    if not p["service_name"]:
        p["service_name"] = p["id"]
    if not p["health_retries"]:
        p["health_retries"] = d.get("health_retries", 30)
    if not p["health_interval"]:
        p["health_interval"] = d.get("health_interval", 2)
    if not p["keep_releases"]:
        p["keep_releases"] = d.get("keep_releases", 5)
    if p["transport"] == "local" and not p["hosts"]:
        p["hosts"] = ["localhost"]
    # 健康检查：方式不认识的按 http 处理（老配置只有 health_url）。
    # 只有 http 方式才自动猜 URL —— 非 web 项目填了端口不代表它监听 HTTP。
    p["health_method"] = str(p.get("health_method") or "http").strip().lower()
    if p["health_method"] not in HEALTH_METHODS:
        p["health_method"] = "http"
    p["health_url"] = str(p.get("health_url") or "").strip()
    p["health_cmd"] = str(p.get("health_cmd") or "").strip()
    p["health_process"] = str(p.get("health_process") or "").strip()
    try:
        p["health_port"] = int(p.get("health_port") or 0)
    except (TypeError, ValueError):
        p["health_port"] = 0
    if p["health_port"] and not (0 < p["health_port"] < 65536):
        p["health_port"] = 0
    p["health_enabled"] = as_flag(p.get("health_enabled"), True)
    p["health_gate"] = as_flag(p.get("health_gate"), True)
    if p["health_method"] == "http" and p["port"] and not p["health_url"]:
        p["health_url"] = "http://127.0.0.1:%d/health" % int(p["port"])
    if p["health_method"] == "port" and not p["health_port"]:
        try:
            p["health_port"] = int(p["port"] or 0)
        except (TypeError, ValueError):
            p["health_port"] = 0

    # 运行时诊断：没单独配 PID 匹配时沿用健康检查的进程关键字。
    p["diag_pid_file"] = str(p.get("diag_pid_file") or "").strip()
    p["diag_match"] = str(p.get("diag_match") or "").strip() or p["health_process"]
    if not p["diag_match"]:
        # 没有健康检查关键字时，用产物文件名兜底（只认具体 .jar/.war，不猜目录/glob）。
        artifact = str(p.get("artifact") or "").strip().replace("\\", "/")
        if artifact and not any(ch in artifact for ch in "*?["):
            base = artifact.rsplit("/", 1)[-1]
            if re.search(r"\.(jar|war)$", base, re.I):
                p["diag_match"] = base
    p["diag_log_path"] = str(p.get("diag_log_path") or "").strip()
    p["diag_http_url"] = str(p.get("diag_http_url") or "").strip().rstrip("/")
    p["diag_http_token"] = str(p.get("diag_http_token") or "").strip()
    packages = p.get("stack_packages")
    if isinstance(packages, (list, tuple)):
        packages = ",".join(str(item) for item in packages)
    p["stack_packages"] = str(packages or "").strip()
    if not p["diag_log_path"] and p["deploy_mode"] == "tomcat" and p["tomcat_home"]:
        p["diag_log_path"] = p["tomcat_home"].rstrip("/") + "/logs/catalina.out"

    # 不再猜启动命令：以前会拼成 {root}/app/xxx.jar，把 jar 当可执行文件跑必然失败。
    # 现在要么填「启动脚本」（如 program.sh），要么填 exec_start；都没有就只解压不启动。
    return p


def find_project(pid):
    for p in CFG.get("projects", []):
        if p.get("id") == pid:
            return p
    return None


def validate_project(p):
    pid = (p.get("id") or "").strip()
    if not ID_RE.match(pid):
        raise ValueError("项目 id 只能是小写字母开头、由小写字母/数字/- 组成，长度 2~31：%r" % pid)
    if not p.get("workdir"):
        raise ValueError("workdir（本地代码目录）不能为空")
    if not p.get("artifact"):
        raise ValueError("artifact（构建产物路径，相对 workdir）不能为空")
    if p.get("transport") not in ("ssh", "local"):
        raise ValueError("transport 只能是 ssh 或 local")
    hosts = p.get("hosts") or []
    if not isinstance(hosts, list) or not hosts:
        raise ValueError("hosts 至少填一个")
    if p.get("transport") == "ssh":
        for field in ("ssh_user",):
            if not (p.get(field) or defaults().get(field)):
                raise ValueError("transport=ssh 时 %s 不能为空" % field)

    mode = p.get("deploy_mode") or "service"
    if mode not in ("service", "tomcat"):
        raise ValueError("deploy_mode 只能是 service 或 tomcat：%r" % mode)
    if mode == "tomcat":
        deploy_as = (p.get("deploy_as") or "").strip()
        if deploy_as and not deploy_as.endswith(".war"):
            raise ValueError("deploy_as 必须以 .war 结尾（例如 ROOT.war 或 order-service.war）")
        if "/" in deploy_as or "\\" in deploy_as or ".." in deploy_as:
            raise ValueError("deploy_as 只能是文件名，不能带路径：%r" % deploy_as)
        webapps = (p.get("tomcat_webapps") or "").strip()
        if webapps and not webapps.startswith("/"):
            raise ValueError("tomcat_webapps 必须是绝对路径：%r" % webapps)

    # 远端部署目录：日志源的 {root} 靠它展开，为空或相对路径会让日志源被静默丢弃，
    # 与其悄悄跳过，不如保存时就报错。
    root = str(p.get("remote_root") or "").strip()
    if not root.startswith("/"):
        raise ValueError("remote_root（远端部署目录）必须是绝对路径：%r" % root)
    if ".." in root.split("/"):
        raise ValueError("remote_root 不能包含 ..：%r" % root)

    method = p.get("health_method") or "http"
    if method not in HEALTH_METHODS:
        raise ValueError("health_method 只能是 %s：%r"
                         % (" / ".join(HEALTH_METHODS), method))
    hp = int(p.get("health_port") or 0)
    if hp and not (0 < hp < 65536):
        raise ValueError("health_port 必须是 1~65535 的端口：%r" % hp)
    validate_log_sources(p)
    return True


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------

def now_str():
    """给人看的时间（历史记录、健康检查时间）和版本号用同一个时钟：北京时间。"""
    return bj_now().strftime("%Y-%m-%d %H:%M:%S")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 512), b""):
            h.update(chunk)
    return h.hexdigest()


def find_bash():
    """找一个真 bash（Windows 上务必避开 system32\\bash.exe 这个 WSL 占位程序）。"""
    env = os.environ.get("PANEL_BASH")
    if env and os.path.exists(env):
        return env
    if IS_WIN:
        cands = [
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\bash.exe",
            r"C:\Program Files (x86)\Git\bin\bash.exe",
        ]
        # 从 git.exe 的位置反推 Git 安装目录（很多人装在非默认盘）
        git = shutil.which("git")
        if git:
            root = os.path.dirname(os.path.dirname(os.path.abspath(git)))
            cands += [os.path.join(root, "bin", "bash.exe"),
                      os.path.join(root, "usr", "bin", "bash.exe")]
        for c in cands:
            if os.path.exists(c):
                return c
    found = shutil.which("bash")
    if found:
        if IS_WIN and "system32" in found.lower():
            return None
        return found
    return None


BASH = None


def bash():
    global BASH
    if BASH is None:
        BASH = find_bash() or "bash"
    return BASH


def expand(path):
    return os.path.expanduser(os.path.expandvars(path or ""))


SSH_BIN = None


def ssh_version(path):
    """ssh -V 的版本号（major, minor），用来在多份 ssh 里挑新的那个。

    Windows 自带的 OpenSSH 8.1p1（System32\\OpenSSH）有个坑：connect 阶段
    不认已经建好的连接，非要等到 ConnectTimeout 才返回成功 —— 面板把
    ConnectTimeout 设成 15，于是每次状态/健康探测都白等 15 秒。Git 自带的
    OpenSSH 10.x 没有这个问题（同一条命令 0.3s）。
    """
    try:
        r = subprocess.run([path, "-V"], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"OpenSSH(?:_for_Windows)?_(\d+)\.(\d+)",
                  r.stdout.decode("utf-8", "replace"))
    return (int(m.group(1)), int(m.group(2))) if m else None


def find_ssh():
    """选一个 ssh 客户端：PANEL_SSH > 版本更新的那个（Windows 上会看 Git 自带的）。

    和 find_bash 一样，找不到就退回 PATH 里的 "ssh"，不影响 Linux/macOS。
    """
    env = os.environ.get("PANEL_SSH")
    if env and os.path.exists(env):
        return env
    cands = []
    found = shutil.which("ssh")
    if found:
        cands.append(found)
    if IS_WIN:
        git = shutil.which("git")
        if git:
            root = os.path.dirname(os.path.dirname(os.path.abspath(git)))
            cands += [os.path.join(root, "usr", "bin", "ssh.exe"),
                      os.path.join(root, "bin", "ssh.exe")]
    best, best_ver, seen = None, (-1, -1), set()
    for cand in cands:
        cand = os.path.abspath(cand)
        if cand in seen or not os.path.isfile(cand):
            continue
        seen.add(cand)
        ver = ssh_version(cand) or (-1, -1)
        if best is None or ver > best_ver:
            best, best_ver = cand, ver
    return best or "ssh"


def ssh_bin():
    global SSH_BIN
    if SSH_BIN is None:
        SSH_BIN = find_ssh()
    return SSH_BIN


def shell_argv(project, cmd):
    mode = project.get("shell", "auto")
    if not mode or mode == "auto":
        mode = "cmd" if IS_WIN else "sh"
    if mode == "bash":
        return [bash(), "-lc", cmd]
    if mode == "cmd":
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c", cmd]
    if mode == "none":
        return None
    return ["/bin/sh", "-c", cmd]


def ssh_prefix(project, host):
    d = defaults()
    # 密钥库引用优先：登记一次，多项目复用
    ref = resolve_key_ref(project, d)
    user = ref.get("ssh_user") or project.get("ssh_user") or d.get("ssh_user", "deployer")
    port = int(ref.get("ssh_port") or project.get("ssh_port") or d.get("ssh_port", 22))
    key = expand(ref.get("ssh_key") or project.get("ssh_key") or d.get("ssh_key") or "")
    argv = [
        ssh_bin(), "-p", str(port),
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=4",
    ]
    if key:
        argv += ["-i", key, "-o", "IdentitiesOnly=yes"]
    argv.append("%s@%s" % (user, host))
    return argv


# --------------------------------------------------------------------------
# 作业（一次操作 = 一个 job，日志实时推给浏览器）
# --------------------------------------------------------------------------

SSH_NOISE = (
    "IO is still pending on closed socket",
    "WARNING: connection is not using a post-quantum",
    'vulnerable to "store now, decrypt later"',
    "may need to be upgraded. See https://openssh.com/pq.html",
)


def is_ssh_noise(line):
    return any(n in line for n in SSH_NOISE)


def strip_ssh_noise(text):
    """去掉 ssh 客户端自己的噪音（不影响结果，也不该出现在发布日志里）。

    * Windows OpenSSH 的 "close - IO is still pending on closed socket..."
    * OpenSSH 10.x 对老服务器的后量子告警（** WARNING ... 等三行）
    """
    if not text:
        return text
    lines = [l for l in text.splitlines() if not is_ssh_noise(l)]
    return "\n".join(lines)


class JobFailed(Exception):
    pass


class Job(object):
    def __init__(self, jid, project_id, action, title):
        self.id = jid
        self.project_id = project_id
        self.action = action
        self.title = title
        self.state = "queued"          # queued / running / success / failed / canceled
        self.started = time.time()
        self.ended = None
        self.exit_code = 0
        self.lines = []
        self.proc = None
        self.cond = threading.Condition()
        self.canceled = False
        self.rollback_target = ""
        # 运行时诊断选项（seconds / interval_ms / dumps / histo / host）
        self.diag_opts = {}
        # 落盘日志：内存的 lines 给浏览器实时看，.log 文件给"事后查"
        self.log_path = ""
        self._log_fh = None
        self._log_bytes = 0
        self._log_stopped = False
        self._log_done = False

    def emit(self, line):
        line = "" if line is None else str(line)
        with self.cond:
            self.lines.append(line)
            self._append_log(line)
            self.cond.notify_all()

    # -- 落盘 ----------------------------------------------------------
    def attach_log(self, path):
        """给作业挂一个日志文件（不传就不落盘，便于单测/临时 Job）。

        立刻建出空文件：这样即使作业在写第一行之前就挂了（构建命令都还没起），
        事后也能查到"有这么一次作业、但没有任何输出"。
        """
        self.log_path = path
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8"):
                pass
        except OSError:
            self.log_path = ""

    def _append_log(self, line):
        if not self.log_path or self._log_stopped or self._log_done:
            return
        try:
            if self._log_fh is None:
                self._log_fh = open(self.log_path, "a", encoding="utf-8", newline="\n")
            ts = bj_now().strftime("%H:%M:%S")
            text = "[%s] %s\n" % (ts, line)
            raw = text.encode("utf-8")
            if self._log_bytes + len(raw) > LOG_MAX_BYTES:
                self._log_fh.write("[%s] （日志超过 %d MB，后续输出不再写入文件）\n"
                                   % (ts, LOG_MAX_BYTES // 1048576))
                self._log_fh.flush()
                self._log_stopped = True
                return
            self._log_fh.write(text)
            self._log_fh.flush()
            self._log_bytes += len(raw)
        except OSError:
            # 盘满 / 权限问题不该让发布失败：放弃落盘，继续跑
            self._log_stopped = True

    def close_log(self):
        self._log_done = True
        fh, self._log_fh = self._log_fh, None
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass

    def finish(self, state, code=0):
        with self.cond:
            if self.state in ("success", "failed", "canceled"):
                return
            self.state = state
            self.exit_code = code
            self.ended = time.time()
            self.cond.notify_all()

    def wait_done(self, timeout=None):
        deadline = None if timeout is None else time.time() + timeout
        while self.state in ("queued", "running"):
            remain = 0.1 if deadline is None else max(0.0, deadline - time.time())
            if deadline is not None and remain <= 0:
                break
            time.sleep(remain)

    def cancel(self):
        self.canceled = True
        p = self.proc
        if p and p.poll() is None:
            try:
                p.kill()
            except Exception:
                pass

    # -- 执行外部命令 --------------------------------------------------
    def run(self, argv, cwd=None, env=None, stdin_bytes=None, stdin_file=None,
            check=True, echo=True, on_line=None):
        if echo:
            self.emit("$ " + " ".join(shlex.quote(str(a)) for a in argv))
        if self.canceled:
            raise JobFailed("已取消")

        full_env = os.environ.copy()
        if env:
            full_env.update({k: str(v) for k, v in env.items()})

        stdin = subprocess.PIPE if (stdin_bytes is not None or stdin_file) else subprocess.DEVNULL
        p = subprocess.Popen(
            [str(a) for a in argv],
            cwd=cwd or None,
            env=full_env,
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self.proc = p

        def feed():
            try:
                if stdin_file:
                    with open(stdin_file, "rb") as f:
                        for chunk in iter(lambda: f.read(1024 * 512), b""):
                            p.stdin.write(chunk)
                elif stdin_bytes is not None:
                    p.stdin.write(stdin_bytes)
            except Exception:
                pass
            finally:
                try:
                    p.stdin.close()
                except Exception:
                    pass

        if stdin != subprocess.DEVNULL:
            threading.Thread(target=feed, daemon=True).start()

        for raw in iter(p.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if is_ssh_noise(line):
                continue
            # 诊断作业要保留原始输出给解析器，但不希望几 MB 的线程栈灌进作业日志。
            if on_line is not None:
                on_line(line)
            else:
                self.emit(line)
        try:
            p.stdout.close()
        except Exception:
            pass
        rc = p.wait()
        self.proc = None
        if self.canceled:
            raise JobFailed("已取消")
        if rc != 0 and check:
            raise JobFailed("命令失败（退出码 %d）" % rc)
        return rc


# --------------------------------------------------------------------------
# 作业日志落盘（data/logs/<作业 id>.log + 同名 .json 元信息）
# --------------------------------------------------------------------------
#
# 以前作业输出只在内存（JOBS.lines）：浏览器关掉或面板重启，那次发布的
# 构建/部署输出就没了，历史记录里只剩一行版本号和 sha256。
# 现在一边推给浏览器、一边写文件：
#   <作业 id>.log   完整输出，每行带北京时间时分秒
#   <作业 id>.json  项目 / 动作 / 状态 / 退出码 / 起止时间 / 行数 / 大小
# 只保留最近 LOG_KEEP 个作业；单个日志超过 LOG_MAX_BYTES 就停止追加。

LOG_KEEP = 200
LOG_MAX_BYTES = 4 * 1024 * 1024


def logs_dir():
    d = os.path.join(data_dir(), "logs")
    os.makedirs(d, exist_ok=True)
    return d


def job_log_path(jid):
    return os.path.join(logs_dir(), "%s.log" % jid)


def job_meta_path(jid):
    return os.path.join(logs_dir(), "%s.json" % jid)


def write_job_meta(job):
    """作业结束后落一份元信息，供 /api/logs 列表和历史详情使用。"""
    if not job.log_path:
        return
    try:
        meta = {
            "id": job.id,
            "project": job.project_id,
            "action": job.action,
            "title": job.title,
            "state": job.state,
            "exit_code": job.exit_code,
            "started": bj_str(job.started),
            "ended": bj_str(job.ended) if job.ended else "",
            "duration": round(job.ended - job.started, 1) if job.ended else None,
            "lines": len(job.lines),
            "size": os.path.getsize(job.log_path) if os.path.isfile(job.log_path) else 0,
        }
        tmp = job_meta_path(job.id) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
        os.replace(tmp, job_meta_path(job.id))
    except OSError:
        pass


def prune_logs(keep=None):
    """只留最近 keep 个作业日志（按文件修改时间），元信息跟着删。"""
    keep = LOG_KEEP if keep is None else keep
    d = logs_dir()
    try:
        files = [os.path.join(d, n) for n in os.listdir(d) if n.endswith(".log")]
    except OSError:
        return
    try:
        files.sort(key=os.path.getmtime, reverse=True)
    except OSError:
        return
    for path in files[max(0, keep):]:
        for victim in (path, path[:-4] + ".json"):
            try:
                os.remove(victim)
            except OSError:
                pass


def job_project_from_id(jid):
    """作业 id 是 <项目>-<epoch>-<序号>，没有元信息时靠它反推项目。"""
    m = re.match(r"^(.+)-\d+-\d+$", str(jid or ""))
    return m.group(1) if m else ""


def list_logs(project=None, limit=100):
    """最近的作业日志（最新在前）。跑着的作业也列出来，state=running。"""
    d = logs_dir()
    try:
        names = [n for n in os.listdir(d) if n.endswith(".log")]
    except OSError:
        return []
    try:
        names.sort(key=lambda n: os.path.getmtime(os.path.join(d, n)), reverse=True)
    except OSError:
        return []

    with JOBS_LOCK:
        live_jobs = dict(JOBS)

    items = []
    seen = set()
    for name in names:
        jid = name[:-4]
        meta = {}
        try:
            with open(job_meta_path(jid), "r", encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            meta = {}
        meta.setdefault("id", jid)
        meta.setdefault("project", job_project_from_id(jid))
        meta.setdefault("state", "")
        try:
            meta.setdefault("size", os.path.getsize(os.path.join(d, name)))
        except OSError:
            meta.setdefault("size", 0)
        # 作业刚结束时 /api/jobs 可能先看到 success，而 meta 还没写完；
        # 内存里的状态是权威的，覆盖一下，避免列表短暂缺 state。
        live = live_jobs.get(jid)
        if live is not None:
            meta["state"] = live.state
            meta["exit_code"] = live.exit_code
        if project and meta.get("project") != project:
            continue
        items.append(meta)
        seen.add(jid)
        if len(items) >= limit:
            break

    # 正在跑、还没关文件的作业也列出来（元信息要等结束才写）
    running = [j for j in live_jobs.values() if j.id not in seen and j.state in ("queued", "running")]
    for j in sorted(running, key=lambda x: x.started, reverse=True):
        if project and j.project_id != project:
            continue
        items.insert(0, {
            "id": j.id, "project": j.project_id, "action": j.action, "title": j.title,
            "state": j.state, "exit_code": 0, "started": bj_str(j.started), "ended": "",
            "duration": None, "lines": len(j.lines),
            "size": os.path.getsize(j.log_path) if j.log_path and os.path.isfile(j.log_path) else 0,
        })
    return items[:limit]


def read_job_log(jid, max_bytes=1024 * 1024):
    """读一个作业的落盘日志：返回元信息 dict（含 text），没有就 None。"""
    path = job_log_path(jid)
    if not os.path.isfile(path):
        return None
    meta = {}
    try:
        with open(job_meta_path(jid), "r", encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        meta = {}
    meta.setdefault("id", jid)
    meta.setdefault("project", job_project_from_id(jid))

    size = os.path.getsize(path)
    truncated = size > max_bytes
    if truncated:
        # 大日志只回尾部：前面多半是 maven 下载依赖之类的噪音
        with open(path, "rb") as f:
            f.seek(size - max_bytes)
            text = f.read().decode("utf-8", "replace")
        if "\n" in text:
            text = text.split("\n", 1)[1]     # 丢掉被截断的半行
    else:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    meta["size"] = size
    meta["truncated"] = truncated
    meta["text"] = text
    return meta


# --------------------------------------------------------------------------
# 运行时诊断：报告落盘（data/diag/<job-id>/）与部分报告（内存）
# --------------------------------------------------------------------------
#
# 和作业日志一样，诊断报告也是"事后还能翻"的东西：
#   data/diag/<job-id>/meta.json    列表用（项目、主机、状态、摘要）
#   data/diag/<job-id>/report.json  完整报告
#   data/diag/<job-id>/stack-0.txt  第一个线程栈（可选，限 2MB）
#   data/diag/<job-id>/jstat.txt    jstat 原始输出（可选）
#   data/diag/<job-id>/histo.txt    直方图 Top N（可选）
#
# 运行中的报告放在 DIAG 内存里，前端每秒轮询拿 partial；结束后以磁盘为准。

DIAG = {}
DIAG_LOCK = threading.Lock()
DIAG_LAST = {}
DIAG_LIVE_LAST = {}
DIAG_JID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,120}$")


def diag_root():
    d = os.path.join(data_dir(), "diag")
    os.makedirs(d, exist_ok=True)
    return d


def diag_dir(jid):
    jid = str(jid or "")
    if not DIAG_JID_RE.match(jid) or jid in (".", "..") or ".." in jid:
        raise ValueError("非法作业 ID")
    return os.path.join(diag_root(), jid)


def diag_meta_path(jid):
    return os.path.join(diag_dir(jid), "meta.json")


def diag_report_path(jid):
    return os.path.join(diag_dir(jid), "report.json")


def _write_json_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _diag_summary(report):
    findings = report.get("findings") or []
    for severity in ("critical", "warning", "info"):
        for finding in findings:
            if finding.get("severity") == severity:
                return finding.get("title") or "", severity
    if report.get("error"):
        return report.get("error"), "warning"
    return "未发现明显异常", ""


def save_diag_report(job, project, host, report):
    """把最终报告和原始样本写进 data/diag/<作业 id>/。"""
    directory = diag_dir(job.id)
    os.makedirs(directory, exist_ok=True)
    summary, severity = _diag_summary(report)
    report["ended"] = bj_str(job.ended) if job.ended else report.get("ended", "")
    report["duration"] = round(job.ended - job.started, 1) if job.ended else report.get("duration")
    report["state"] = job.state
    _write_json_atomic(diag_report_path(job.id), report)
    meta = {
        "id": job.id,
        "job": job.id,
        "project": project.get("id", ""),
        "project_name": project.get("name") or project.get("id", ""),
        "host": host,
        "action": "diag",
        "state": job.state,
        "started": bj_str(job.started),
        "ended": report.get("ended", ""),
        "duration": report.get("duration"),
        "summary": summary,
        "severity": severity,
        "findings": len(report.get("findings") or []),
        "source": report.get("source") or {},
        "window": report.get("window") or {},
        "error": report.get("error") or "",
    }
    _write_json_atomic(diag_meta_path(job.id), meta)
    raw = {
        "stack-0.txt": getattr(job, "diag_raw_stack", "") or "",
        "jstat.txt": getattr(job, "diag_raw_jstat", "") or "",
        "histo.txt": getattr(job, "diag_raw_histo", "") or "",
    }
    for name, text in raw.items():
        if not text:
            continue
        limit = 2 * 1024 * 1024 if name == "stack-0.txt" else 1024 * 1024
        data = text.encode("utf-8", "replace")[:limit]
        try:
            with open(os.path.join(directory, name), "wb") as f:
                f.write(data)
        except OSError:
            pass
    return report


def update_diag_meta(job):
    """作业结束（success / failed / canceled）后补正 meta / report / 内存报告。"""
    ended = bj_str(job.ended) if job.ended else ""
    duration = round(job.ended - job.started, 1) if job.ended else None
    try:
        meta_path = diag_meta_path(job.id)
        if os.path.isfile(meta_path):
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            meta["state"] = job.state
            meta["ended"] = ended or meta.get("ended", "")
            meta["duration"] = duration if duration is not None else meta.get("duration")
            _write_json_atomic(meta_path, meta)
        report_path = diag_report_path(job.id)
        if os.path.isfile(report_path):
            with open(report_path, "r", encoding="utf-8") as f:
                report = json.load(f)
            report["state"] = job.state
            report["ended"] = ended or report.get("ended", "")
            report["duration"] = duration if duration is not None else report.get("duration")
            _write_json_atomic(report_path, report)
    except (OSError, ValueError):
        pass
    with DIAG_LOCK:
        live = DIAG.get(job.id)
        if live is not None:
            live["state"] = job.state
            live["ended"] = ended or live.get("ended", "")
            live["duration"] = duration if duration is not None else live.get("duration")


def read_diag_report(jid):
    path = diag_report_path(jid)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def read_diag_meta(jid):
    path = diag_meta_path(jid)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _diag_sort_key(meta):
    """历史排序用：先按开始时间，再按作业 id 里的 seq 数字。

    id 形如 <project>-<epoch>-<seq>。之前直接比较 id 字符串，
    "-10" 会排在 "-9" 前面，同一秒内的多次诊断顺序就反了。
    """
    started = meta.get("started") or ""
    stamp = 0.0
    if started:
        try:
            stamp = datetime.datetime.strptime(
                started, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BJ_TZ).timestamp()
        except ValueError:
            stamp = 0.0
    seq = 0
    jid = str(meta.get("id") or "")
    tail = jid.rsplit("-", 1)[-1]
    if tail.isdigit():
        seq = int(tail)
    return (stamp, seq)


def list_diag_reports_all(project=None):
    """同项目（或全部）的诊断历史，最新在前。limit 由调用方决定。"""
    root = diag_root()
    items = []
    try:
        names = os.listdir(root)
    except OSError:
        return []
    for name in names:
        if not DIAG_JID_RE.match(name):
            continue
        meta = read_diag_meta(name)
        if not meta:
            continue
        if project and meta.get("project") != project:
            continue
        items.append(meta)
    items.sort(key=_diag_sort_key, reverse=True)
    return items


def list_diag_reports(project=None, limit=20, offset=0, severity=None, host=None,
                      keyword=None):
    """诊断历史列表；支持 offset 分页和 severity / host / 关键字过滤。"""
    items = list_diag_reports_all(project)
    if severity:
        wanted = {s.strip() for s in str(severity).split(",") if s.strip()}
        items = [item for item in items if (item.get("severity") or "") in wanted]
    if host:
        items = [item for item in items if item.get("host") == host]
    if keyword:
        needle = str(keyword).strip().lower()
        if needle:
            def _matches(item):
                haystack = "%s %s %s" % (
                    item.get("summary") or "", item.get("error") or "",
                    item.get("host") or "")
                return needle in haystack.lower()
            items = [item for item in items if _matches(item)]
    total = len(items)
    start = max(0, int(offset))
    count = max(1, int(limit))
    return items[start:start + count], total


def latest_diag_report(project_id, exclude_jid=None, host=None):
    """给「与上次报告对比」用：拿同项目（同主机）最近一份完成报告。"""
    for meta in list_diag_reports_all(project_id)[:10]:
        if exclude_jid and meta.get("id") == exclude_jid:
            continue
        if host and meta.get("host") != host:
            continue
        report = read_diag_report(meta.get("id"))
        if report:
            return report
    return None


def read_diag_raw(jid, kind):
    names = {"stack": "stack-0.txt", "jstat": "jstat.txt", "histo": "histo.txt"}
    name = names.get(kind)
    if not name:
        return None
    path = os.path.join(diag_dir(jid), name)
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        data = f.read(1024 * 1024 + 1)
    return data[:1024 * 1024].decode("utf-8", "replace")


def diag_compare(job_id, base_id):
    """两份诊断报告的关键指标对比（本次 vs 基线）。

    只挑稳定的标量指标，不比较 series / 线程栈 / 直方图明细。
    delta = 本次 - 基线；pct = 相对基线的变化百分比（基线为 0 时置空）。
    """
    current = diag_report_for(job_id)
    base = diag_report_for(base_id)
    if not current:
        raise ValueError("诊断报告不存在或已清理：%s" % job_id)
    if not base:
        raise ValueError("基线报告不存在或已清理：%s" % base_id)

    def pick(report, path):
        node = report
        for key in path:
            if not isinstance(node, dict):
                return None
            node = node.get(key)
        if node is None or isinstance(node, (dict, list)):
            return None
        try:
            return float(node)
        except (TypeError, ValueError):
            return None

    metrics = [
        ("heap_pct", "堆使用率", ("jvm", "heap", "pct"), "%"),
        ("heap_used_mb", "堆已用", ("jvm", "heap", "used_mb"), "MB"),
        ("old_mb", "Old 区", ("jvm", "regions", "old_mb"), "MB"),
        ("metaspace_mb", "Metaspace", ("jvm", "nonheap", "metaspace_mb"), "MB"),
        ("cpu_pct", "进程 CPU", ("process", "cpu_pct"), "%"),
        ("rss_mb", "进程 RSS", ("process", "rss_mb"), "MB"),
        ("threads", "线程数", ("process", "threads"), ""),
        ("fds", "打开 FD", ("process", "fds"), ""),
        ("fgc", "Full GC 累计", ("jvm", "gc", "fgc"), ""),
        ("gc_time_pct", "GC 时间占比", ("jvm", "gc", "gc_time_pct"), "%"),
        ("load1", "系统 load1", ("system", "load1"), ""),
        ("threads_live", "JVM 活线程", ("jvm", "threads", "live"), ""),
    ]
    rows = []
    for key, label, path, unit in metrics:
        before = pick(base, path)
        after = pick(current, path)
        row = {
            "key": key, "label": label, "unit": unit,
            "base": before, "current": after,
            "delta": None, "pct": None,
        }
        if before is not None and after is not None:
            row["delta"] = round(after - before, 2)
            if before:
                row["pct"] = round((after - before) / abs(before) * 100, 1)
        rows.append(row)

    def rules(report):
        return {f.get("rule"): f for f in (report.get("findings") or []) if f.get("rule")}

    base_rules = rules(base)
    curr_rules = rules(current)
    return {
        "job": job_id,
        "base": base_id,
        "current_meta": {
            "started": current.get("started"), "host": current.get("host"),
            "duration": current.get("duration"),
        },
        "base_meta": {
            "started": base.get("started"), "host": base.get("host"),
            "duration": base.get("duration"),
        },
        "rows": rows,
        "findings": {
            "new": [curr_rules[r] for r in curr_rules if r not in base_rules],
            "resolved": [base_rules[r] for r in base_rules if r not in curr_rules],
            "persisted": [curr_rules[r] for r in curr_rules if r in base_rules],
        },
    }


def diag_baseline_for(job_id):
    """给「与上一次对比」挑基线：同项目同主机、比本次更早的最近一份报告。"""
    try:
        meta = read_diag_meta(job_id) or {}
    except ValueError:
        return None
    report = diag_report_for(job_id) or {}
    project = meta.get("project") or report.get("project")
    host = meta.get("host") or report.get("host")
    if not project:
        return None
    current_key = _diag_sort_key({"started": meta.get("started") or report.get("started"),
                                  "id": job_id})
    for item in list_diag_reports_all(project):
        if item.get("id") == job_id:
            continue
        if host and item.get("host") != host:
            continue
        if _diag_sort_key(item) >= current_key:
            continue
        return item.get("id")
    return None


def diag_cooldown_remaining(project_id, opts):
    cfg = diagnostics_cfg()
    now = time.time()
    with DIAG_LOCK:
        wait = int(max(0, float(cfg.get("cooldown_seconds") or 10) -
                       (now - DIAG_LAST.get(project_id, 0))))
        if (opts or {}).get("histo") == "live":
            wait = max(wait, int(max(0, float(cfg.get("live_histo_cooldown_seconds") or 1800) -
                               (now - DIAG_LIVE_LAST.get(project_id, 0)))))
    return wait


def mark_diag_started(project_id, opts):
    now = time.time()
    with DIAG_LOCK:
        DIAG_LAST[project_id] = now
        if (opts or {}).get("histo") == "live":
            DIAG_LIVE_LAST[project_id] = now


JOBS = {}
JOBS_LOCK = threading.Lock()
JOB_SEQ = [0]
BUSY = set()


def start_job(project, action, title, runner):
    pid = project["id"]
    with JOBS_LOCK:
        if pid in BUSY:
            raise RuntimeError("项目 %s 有正在进行的任务，请等它结束" % pid)
        BUSY.add(pid)
        JOB_SEQ[0] += 1
        jid = "%s-%d-%d" % (pid, int(time.time()), JOB_SEQ[0])
        job = Job(jid, pid, action, title)
        job.attach_log(job_log_path(jid))
        JOBS[jid] = job
        # 只保留最近 60 个作业（内存）；磁盘日志按 LOG_KEEP 单独留
        if len(JOBS) > 60:
            for old in sorted(JOBS.values(), key=lambda j: j.started)[:-60]:
                JOBS.pop(old.id, None)
                with DIAG_LOCK:
                    DIAG.pop(old.id, None)

    def _run():
        job.state = "running"
        try:
            runner(job)
            job.finish("canceled" if job.canceled else "success", 0)
        except JobFailed as e:
            job.emit("✗ " + str(e))
            job.finish("canceled" if job.canceled else "failed", 1)
        except Exception as e:
            job.emit("✗ " + str(e))
            job.emit(traceback.format_exc())
            job.finish("failed", 1)
        finally:
            # 先收尾日志、写元信息，再放锁：这样 /api/logs 立刻能查到这次的记录
            job.close_log()
            write_job_meta(job)
            update_diag_meta(job)
            prune_logs()
            with JOBS_LOCK:
                BUSY.discard(pid)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return job


# --------------------------------------------------------------------------
# 打包（纯 Python，跨平台，且字节可复现）
# --------------------------------------------------------------------------

def content_digest(root):
    """产物内容摘要：与 tar 无关，同样内容 → 同样摘要。可代替 git commit 做版本标识。"""
    h = hashlib.sha256()
    entries = []
    for base, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(files):
            full = os.path.join(base, name)
            rel = os.path.relpath(full, root).replace("\\", "/")
            entries.append((rel, full))
    for rel, full in sorted(entries):
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(sha256_file(full).encode("ascii"))
        h.update(b"\n")
    return h.hexdigest()


def git_commit(workdir):
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=workdir,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10,
        )
        if out.returncode == 0:
            return out.stdout.decode().strip()
    except Exception:
        pass
    return ""


def collect_stage_entries(stage):
    items = []
    for base, dirs, files in os.walk(stage):
        dirs.sort()
        for d in sorted(dirs):
            full = os.path.join(base, d)
            items.append((os.path.relpath(full, stage).replace("\\", "/"), full, True))
        for f in sorted(files):
            full = os.path.join(base, f)
            items.append((os.path.relpath(full, stage).replace("\\", "/"), full, False))
    items.sort(key=lambda x: x[0])
    return items


def is_exec(project, rel_in_app):
    for pat in project.get("exec") or []:
        if fnmatch.fnmatch(rel_in_app, pat):
            return True
    return False


def resolve_artifact(project, workdir):
    """把「构建产物路径」解析成实际要打包的路径。

    支持三种写法，从简到细：
        target            目录 —— 自动挑最新的 .war（tomcat）/ 唯一的产物
        target/*.war      glob —— 挑最新的匹配项
        target/app.jar    具体文件 —— 原样使用

    返回 (绝对路径, "file"|"dir")。
    """
    raw = (project.get("artifact") or "").strip()
    if not raw:
        raise JobFailed("未配置「构建产物路径」（项目配置 → 构建产物路径）")

    art = os.path.join(workdir, raw) if not os.path.isabs(raw) else raw
    picked = None
    kind = None

    # 1) glob（含 * ? [）
    if any(ch in raw for ch in "*?["):
        import glob as _glob
        hits = [p for p in _glob.glob(art) if os.path.exists(p)]
        if not hits:
            raise JobFailed("构建产物匹配不到文件：%s" % art)
        picked = max(hits, key=lambda p: os.path.getmtime(p))
        kind = "file"

    # 2) 目录
    elif os.path.isdir(art):
        if is_tomcat_war(project):
            # Tomcat 必须是一个 war：自动挑最新的（升级版本不用改配置）
            candidates = []
            for name in sorted(os.listdir(art)):
                p = os.path.join(art, name)
                if not os.path.isfile(p):
                    continue
                low = name.lower()
                if not low.endswith(".war"):
                    continue
                if "-sources" in low or "-javadoc" in low:
                    continue
                candidates.append(p)
            if not candidates:
                raise JobFailed(
                    "目录里没有 .war 文件：%s（tomcat 模式需要一个 war）" % art)
            picked = max(candidates, key=lambda p: os.path.getmtime(p))
            kind = "file"
        else:
            # service 模式：整目录打包（jar + 启动脚本放一起是常见用法）
            picked = art
            kind = "dir"

    # 3) 具体文件
    else:
        picked = art
        kind = "file"

    if not os.path.exists(picked):
        raise JobFailed("构建产物不存在：%s（先确认构建成功、或检查配置）" % picked)
    return picked, kind


def build_package(job, project):
    """把 artifact 收进 app/，写 manifest，打成 tar.gz。返回 (包路径, 元信息)。"""
    workdir = expand(project["workdir"])
    if not os.path.isdir(workdir):
        raise JobFailed("本地代码目录不存在：%s" % workdir)

    art, kind = resolve_artifact(project, workdir)
    rel = os.path.relpath(art, workdir).replace("\\", "/")
    if rel != (project.get("artifact") or "").strip():
        job.emit("    产物：%s（由配置「%s」自动选出）"
                 % (os.path.basename(art), project.get("artifact")))

    stage = tempfile.mkdtemp(prefix="deploy-panel-")
    try:
        appdir = os.path.join(stage, "app")
        os.makedirs(appdir)
        if kind == "dir":
            for name in os.listdir(art):
                src = os.path.join(art, name)
                dst = os.path.join(appdir, name)
                if os.path.isdir(src):
                    shutil.copytree(src, dst)
                else:
                    shutil.copy2(src, dst)
        else:
            base = os.path.basename(art)
            shutil.copy2(art, os.path.join(appdir, base))
            # 极简流程不做稳定软链：部署目录就是产物目录，启动脚本直接写实际文件名。
            # 软链还会在 Windows/Git Bash 解压时失败，弊大于利。

        csha = content_digest(appdir)
        stamp = bj_stamp()
        gcommit = git_commit(workdir)
        ident = gcommit or csha
        version = "%s-%s" % (stamp, ident[:7])

        manifest = {
            "app": project["id"],
            "version": version,
            "commit": ident,          # 有 git 用 commit，没有就用内容摘要
            "git_commit": gcommit,
            "content_sha": csha,
            "built_at": bj_iso(),
            "source": "panel",
            "host": os.uname().nodename if hasattr(os, "uname") else os.environ.get("COMPUTERNAME", ""),
        }
        with open(os.path.join(stage, ".deploy-manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        # 同时在 app/ 里放一份：部署后它会跟着 app 一起被备份，
        # 回滚时就能从备份里读出"实际恢复的是哪一版"，历史记录才有版本号。
        with open(os.path.join(appdir, ".deploy-manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)

        outdir = os.path.join(data_dir(), "pkg")
        os.makedirs(outdir, exist_ok=True)
        pkg = os.path.join(outdir, "%s-%s.tar.gz" % (project["id"], version))

        # 确定性打包：属主归零、mtime 固定、条目排序 —— 同输入同字节
        mtime = int(time.time())
        with tarfile.open(pkg, "w:gz", format=tarfile.GNU_FORMAT) as tar:
            for rel, full, isdir in collect_stage_entries(stage):
                ti = tar.gettarinfo(full, arcname="./" + rel)
                ti.uid = ti.gid = 0
                ti.uname = ti.gname = ""
                ti.mtime = mtime
                if isdir:
                    ti.mode = 0o755
                elif rel.startswith("app/") and is_exec(project, rel[4:]):
                    ti.mode = 0o755
                else:
                    ti.mode = 0o644
                if ti.isfile():
                    with open(full, "rb") as fh:
                        tar.addfile(ti, fh)
                else:
                    tar.addfile(ti)

        pkg_sha = sha256_file(pkg)
        job.emit("    版本：%s" % version)
        job.emit("    内容摘要：%s" % csha[:16])
        job.emit("    包大小：%.1f KB" % (os.path.getsize(pkg) / 1024.0))
        job.emit("    包路径：%s" % pkg)
        job.emit("    sha256：%s" % pkg_sha)
        return pkg, {
            "version": version,
            "content_sha": csha,
            "commit": ident,
            "git_commit": gcommit,
            "sha256": pkg_sha,
        }
    finally:
        shutil.rmtree(stage, ignore_errors=True)


# --------------------------------------------------------------------------
# 远端操作（ssh 或本机）
# --------------------------------------------------------------------------

def is_local(project):
    return project.get("transport") == "local"


def local_env(project):
    """local 模式：Windows 上强制 MSYS 使用真软链，否则 ln -s 会退化成复制。"""
    env = dict(project.get("env") or {})
    if IS_WIN:
        env.setdefault("MSYS", "winsymlinks:native")
    return env


def remote_exec(job, project, host, script, args=(), check=True):
    """在目标机执行一段 bash 脚本（脚本走 stdin，参数走 argv，不拼命令串）。

    local 模式下路径按 POSIX 语义解释（Linux 天然如此；Windows 需给 MSYS 路径，
    例如 /c/Users/me/app），所有文件操作都交给 bash，避免 Windows/POSIX 两套路径打架。
    """
    args = [str(a) for a in args]
    if is_local(project):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False, encoding="utf-8")
        try:
            tmp.write(script)
            tmp.close()
            return job.run([bash(), tmp.name] + args, env=local_env(project), check=check)
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass

    cmd = "bash -s -- " + " ".join(shlex.quote(a) for a in args)
    return job.run(ssh_prefix(project, host) + [cmd], stdin_bytes=script.encode("utf-8"), check=check)


def remote_mkdir(job, project, host, path):
    if is_local(project):
        return job.run([bash(), "-c", 'mkdir -p "$1"', "_", path])
    return job.run(ssh_prefix(project, host) + ["mkdir -p " + shlex.quote(path)])


def remote_upload(job, project, host, local_path, remote_path):
    if is_local(project):
        job.emit("    复制到 %s" % remote_path)
        return job.run([bash(), "-c", 'mkdir -p "$(dirname "$1")" && cp -f "$2" "$1"', "_",
                        remote_path, local_path])
    return job.run(
        ssh_prefix(project, host) + ["cat > " + shlex.quote(remote_path)],
        stdin_file=local_path,
    )


def remote_sha256(job, project, host, path):
    if is_local(project):
        p = subprocess.run([bash(), "-c", 'sha256sum "$1"', "_", path],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120)
        out = p.stdout.decode("utf-8", "replace").strip()
        if p.returncode != 0 or not out:
            raise JobFailed("无法读取文件摘要：%s" % path)
        return out.split()[0].strip()
    p = subprocess.run(ssh_prefix(project, host) + ["sha256sum " + shlex.quote(path)],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120)
    out = p.stdout.decode("utf-8", "replace").strip()
    if p.returncode != 0 or not out:
        raise JobFailed("无法读取远端文件摘要：%s" % path)
    return out.split()[0].strip()


def run_remote_capture(job, project, host, script, args=(), timeout=120,
                      encoding="utf-8"):
    """执行并捕获输出（用于 status / history / health 这类要解析结果的查询）。

    encoding 默认 utf-8；实时日志读取/检索会按源配置传 gbk 等。
    """
    args = [str(a) for a in args]
    if is_local(project):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False, encoding="utf-8")
        try:
            tmp.write(script)
            tmp.close()
            env = os.environ.copy()
            env.update({k: str(v) for k, v in local_env(project).items()})
            p = subprocess.run([bash(), tmp.name] + args, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=timeout, env=env)
            return p.returncode, strip_ssh_noise(p.stdout.decode(encoding, "replace"))
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
    cmd = "bash -s -- " + " ".join(shlex.quote(a) for a in args)
    p = subprocess.run(ssh_prefix(project, host) + [cmd], input=script.encode("utf-8"),
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    return p.returncode, strip_ssh_noise(p.stdout.decode(encoding, "replace"))


# --------------------------------------------------------------------------
# 实时日志
# --------------------------------------------------------------------------
#
# 每个服务的日志文件名/目录都不一样（例如 statistics-server 是
#   {root}/logs/statistics-server-info.log
#   {root}/logs/info/statistics-server-info-2026-12-10.0.log
# ），所以日志源按项目配置（projects.json → log_sources）：
#   path          当前日志文件（可实时 tail）
#   history_dir   历史文件目录（只读）
#   history_glob  历史文件名通配（只匹配 basename）
# 没配置时按项目 id 推导 info/error 两行（见 _default_log_sources）。
#
# 安全边界：API 只收 source id；路径只来自项目配置，不接受前端传 path。

LOG_SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

LOG_STREAM_LOCK = threading.Lock()
LOG_STREAMS = {}            # "pid|host|source" -> 连接数

CATALOG_LOCK = threading.Lock()
CATALOG_CACHE = {}          # (project_id, host) -> (fetched_at, catalog)
CATALOG_TTL = 30            # 秒


def _cfg_int(section, key, default, low=0, high=None):
    raw = (CFG.get(section) or {}).get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    value = max(low, value)
    return min(value, high) if high is not None else value


def log_cfg():
    """读取并钳制实时日志参数（改配置无需重启逻辑）。"""
    return {
        "tail_lines": _cfg_int("logs", "tail_lines", 200, 1, 5000),
        "read_tail_lines": _cfg_int("logs", "read_tail_lines", 500, 1, 5000),
        "max_line_bytes": _cfg_int("logs", "max_line_bytes", 8192, 256, 65536),
        "max_buffer_lines": _cfg_int("logs", "max_buffer_lines", 5000, 100, 20000),
        "max_streams": _cfg_int("logs", "max_streams", 5, 1, 20),
        "max_stream_minutes": _cfg_int("logs", "max_stream_minutes", 60, 1, 240),
        "ping_seconds": _cfg_int("logs", "ping_seconds", 15, 5, 55),
        "history_max_files": _cfg_int("logs", "history_max_files", 50, 1, 500),
        "dir_list_timeout_seconds": _cfg_int("logs", "dir_list_timeout_seconds", 15, 3, 60),
        "search_timeout_seconds": _cfg_int("logs", "search_timeout_seconds", 20, 3, 120),
        "search_max_matches": _cfg_int("logs", "search_max_matches", 500, 1, 2000),
        "search_max_bytes": _cfg_int("logs", "search_max_bytes", 5 * 1024 * 1024, 65536, 50 * 1024 * 1024),
        "search_context_max": _cfg_int("logs", "search_context_max", 10, 0, 50),
        "max_download_bytes": _cfg_int("logs", "max_download_bytes", 100 * 1024 * 1024, 1048576, 1024 * 1024 * 1024),
    }


def _expand_log_path(project, value):
    """展开 {root} / {id} 占位，统一反斜杠。"""
    root = str(project.get("remote_root") or "").replace("\\", "/").rstrip("/")
    text = str(value or "").strip().replace("\\", "/")
    return text.replace("{root}", root).replace("{id}", str(project.get("id") or ""))


def _default_log_sources(project):
    """没配置 log_sources 时，按项目 id 推导 info/error 两行。

    statistics-server 会推导出：
      {root}/logs/statistics-server-info.log
      {root}/logs/statistics-server-error.log
    历史目录分别是 {root}/logs/info 和 {root}/logs/error。
    """
    pid = str(project.get("id") or "")
    if not pid:
        return []
    return [
        {"id": "info", "name": "info 日志",
         "path": "{root}/logs/{id}-info.log",
         "history_dir": "{root}/logs/info",
         "history_glob": "{id}-info-*.log"},
        {"id": "error", "name": "error 日志",
         "path": "{root}/logs/{id}-error.log",
         "history_dir": "{root}/logs/error",
         "history_glob": "{id}-error-*.log"},
    ]


def log_source_configs(project):
    """项目实际生效的日志源配置（显式 log_sources 优先，否则按 id 推导）。

    字段缺失 / null = 没配置，按 id 推导；
    显式空数组 [] = 明确不要日志源，页面显示「去配置」。
    """
    raw = project.get("log_sources")
    if raw is None:
        raw = _default_log_sources(project)
    out, seen = [], set()
    for index, item in enumerate(raw or []):
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            continue
        path = _expand_log_path(project, item.get("path"))
        if not path.startswith("/"):
            continue  # 路径不合法就跳过，页面显示「没有可用日志源」
        sid = str(item.get("id") or ("info" if index == 0 else "log%d" % (index + 1))).strip().lower()
        if not LOG_SOURCE_ID_RE.match(sid):
            sid = "log%d" % (index + 1)
        base, n = sid, 2
        while sid in seen:
            sid = "%s-%d" % (base, n)
            n += 1
        seen.add(sid)
        glob = str(item.get("history_glob") or "").strip()
        glob = glob.replace("{id}", str(project.get("id") or ""))
        if not glob or "/" in glob:
            glob = "%s-%s-*.log" % (project.get("id") or "", sid)
        try:
            max_history = int(item.get("max_history_files") or log_cfg()["history_max_files"])
        except (TypeError, ValueError):
            max_history = log_cfg()["history_max_files"]
        history_dir = _expand_log_path(project, item.get("history_dir"))
        if history_dir and not history_dir.startswith("/"):
            history_dir = ""   # 历史目录必须是绝对路径，否则不做历史列举
        out.append({
            "id": sid,
            "name": str(item.get("name") or os.path.basename(path) or sid),
            "path": path,
            "history_dir": history_dir,
            "history_glob": glob,
            "encoding": str(item.get("encoding") or "utf-8"),
            "max_history_files": max_history,
        })
    return out


def validate_log_sources(project):
    """保存前严格校验；非法直接 ValueError（POST /api/projects 返回 400）。"""
    raw = project.get("log_sources")
    if raw is None:
        return True          # 没配置 = 用默认推导，合法
    if not isinstance(raw, list):
        raise ValueError("log_sources 必须是数组")
    seen = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError("log_sources[%d] 必须是对象" % index)
        path = _expand_log_path(project, item.get("path"))
        if not path.startswith("/"):
            raise ValueError("log_sources[%d].path 必须是绝对路径：%r" % (index, path))
        history_dir = _expand_log_path(project, item.get("history_dir"))
        if history_dir and not history_dir.startswith("/"):
            raise ValueError("log_sources[%d].history_dir 必须是绝对路径：%r"
                             % (index, history_dir))
        glob = str(item.get("history_glob") or "").strip()
        if glob and "/" in glob:
            raise ValueError("log_sources[%d].history_glob 只能是文件名通配：%r"
                             % (index, glob))
        sid = str(item.get("id") or "").strip().lower()
        if sid:
            if not LOG_SOURCE_ID_RE.match(sid):
                raise ValueError("log_sources[%d].id 不合法：%r" % (index, sid))
            if sid in seen:
                raise ValueError("log_sources id 重复：%r" % sid)
            seen.add(sid)
        encoding = str(item.get("encoding") or "utf-8").strip() or "utf-8"
        try:
            codecs.lookup(encoding)
        except LookupError:
            raise ValueError("log_sources[%d].encoding 不认识：%r" % (index, encoding))
    return True


def _history_id(name):
    sid = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")
    if len(sid) > 60:
        # 文件名太长时保留可读前缀 + 短摘要，避免截断后两个文件撞 id
        sid = sid[:48] + "-" + hashlib.sha1(name.encode("utf-8", "replace")).hexdigest()[:8]
    return "hist-" + (sid or "log")


def _parse_listings(out):
    """把 @@DIR 分段输出拆成 {sid: 行文本} 和 {sid: 错误文案}。"""
    listings, errors, current = {}, {}, ""
    for line in out.splitlines():
        if line.startswith("@@DIR "):
            current = line.split(" ", 1)[1].strip()
            listings.setdefault(current, [])
        elif line.startswith("@@ERR "):
            errors[current] = line.split("@@ERR ", 1)[1].strip()
        elif current and (line.startswith("find:") or "Permission denied" in line):
            # find 自己的报错（权限/不支持 -printf）不该当成文件名
            errors[current] = line.strip()
        elif current:
            listings[current].append(line)
    return {k: "\n".join(v) for k, v in listings.items()}, errors


def log_catalog_of(project, listings=None, errors=None):
    """current + history 两类源。

    listings: {source_id: 远端 find 输出}，每行 "文件名<TAB>mtime<TAB>size"；
    errors:   {source_id: 错误文案}（目录不存在/无权限）。
    两者都为空时只返回 current（保存配置后预览用）。
    """
    listings = listings or {}
    errors = errors or {}
    current, history, failures = [], [], []
    for conf in log_source_configs(project):
        current.append({
            "id": conf["id"], "name": conf["name"], "kind": "current",
            "source": conf["id"], "path": conf["path"],
            "encoding": conf["encoding"],
        })
        if conf["id"] in errors:
            failures.append({"source": conf["id"], "message": errors[conf["id"]]})
            continue
        if not conf["history_dir"]:
            continue
        found = []
        for line in listings.get(conf["id"], "").splitlines():
            parts = line.split("\t")
            name = parts[0].strip()
            if not name or "/" in name or name in (".", "..") or name == os.path.basename(conf["path"]):
                continue
            if not fnmatch.fnmatch(name, conf["history_glob"]):
                continue
            try:
                mtime = float(parts[1])
            except (IndexError, ValueError):
                mtime = 0.0
            try:
                size = int(parts[2])
            except (IndexError, ValueError):
                size = 0
            found.append({
                "id": "%s@%s" % (conf["id"], _history_id(name)),
                "name": name, "kind": "history", "source": conf["id"],
                "path": conf["history_dir"].rstrip("/") + "/" + name,
                "encoding": conf["encoding"], "mtime": mtime, "size": size,
            })
        found.sort(key=lambda item: item["mtime"], reverse=True)
        history.extend(found[: conf["max_history_files"]])
    history.sort(key=lambda item: item["mtime"], reverse=True)
    return {"current": current, "history": history, "errors": failures}


def find_log_source(project, source_id, catalog=None):
    """按 id 找当前或历史源；只认 catalog 里的条目。"""
    catalog = catalog or log_catalog_of(project)
    for item in catalog["current"] + catalog["history"]:
        if item["id"] == source_id:
            return item
    raise ValueError("日志源不存在：%s（请先刷新日志列表）" % source_id)


def find_current_source(project, source_id=""):
    """实时流专用：不列历史目录，直接从配置解析 current 源（少一次 SSH）。"""
    configs = log_source_configs(project)
    if not configs:
        raise ValueError("项目没有配置日志源（项目配置 → 实时日志）")
    chosen = configs[0]
    if source_id:
        chosen = next((c for c in configs if c["id"] == source_id), None)
        if chosen is None:
            raise ValueError("日志源不存在：%s" % source_id)
    return {"id": chosen["id"], "name": chosen["name"], "kind": "current",
            "source": chosen["id"], "path": chosen["path"],
            "encoding": chosen["encoding"]}


# 远端目录列举：argv 是成对的 "源id 目录"，每段以 @@DIR 开头。
REMOTE_LS = r"""
set -u
[ "$#" -ge 2 ] || { echo "@@ERR 没有配置历史目录"; exit 3; }
while [ "$#" -ge 2 ]; do
  SID="$1"; DIR="$2"; shift 2
  echo "@@DIR $SID"
  if [ ! -d "$DIR" ]; then
    echo "@@ERR 日志目录不存在：$DIR"
    continue
  fi
  find "$DIR" -maxdepth 1 -type f -printf '%f\t%T@\t%s\n' 2>&1
done
"""

REMOTE_TAIL = r"""
set -u
FILE="$1"; LINES="${2:-200}"
if [ ! -e "$FILE" ]; then
  echo "@@NOTICE file_missing 日志文件暂时不存在，等待创建：$FILE" >&2
fi
exec tail -n "$LINES" -F -- "$FILE" 2>&1
"""

REMOTE_READ = r"""
set -u
FILE="$1"; LINES="${2:-500}"
if [ ! -f "$FILE" ]; then echo "@@ERR 文件不存在：$FILE"; exit 3; fi
SIZE=$(wc -c < "$FILE" 2>/dev/null || echo 0)
echo "@@SIZE $SIZE"
tail -n "$LINES" -- "$FILE" 2>&1
"""

REMOTE_GREP = r"""
set -u
FILE="$1"; PAT="$2"; MODE="$3"; IGN="$4"; BEFORE="$5"; AFTER="$6"; LIMIT="$7"; MAXB="$8"; LOCALE="${9:-}"
if [ ! -f "$FILE" ]; then echo "@@ERR 日志文件不存在：$FILE"; exit 3; fi
# Git Bash 的 GNU grep 3.0 在 C locale 下带 -i 会 abort；调用方只在
# 「本机 Windows + local 模式」时传 C.UTF-8，远端 Linux 保持服务器自己的 locale。
[ -n "$LOCALE" ] && export LC_ALL="$LOCALE"
SIZE=$(wc -c < "$FILE" 2>/dev/null || echo 0)
echo "@@SIZE $SIZE"
set -- -n
if [ "$MODE" = "regex" ]; then set -- "$@" -E; else set -- "$@" -F; fi
[ "$IGN" = "1" ] && set -- "$@" -i
[ "$BEFORE" -gt 0 ] && set -- "$@" -B "$BEFORE"
[ "$AFTER" -gt 0 ] && set -- "$@" -A "$AFTER"
# 不用 timeout：Git Bash 里 Windows 的 timeout.exe 会抢先命中且参数不兼容。
# 超时由面板侧的 subprocess timeout 兜底；grep -m 本身也会提前停止。
grep "$@" -m "$LIMIT" -e "$PAT" -- "$FILE" 2>&1 | head -c "$MAXB"
"""


def clear_catalog_cache(project_id):
    with CATALOG_LOCK:
        for key in [k for k in CATALOG_CACHE if k[0] == project_id]:
            CATALOG_CACHE.pop(key, None)


def list_log_catalog(project, host, force=False):
    """一次 SSH 列全部历史目录；失败只影响对应的源。"""
    key = (project["id"], host)
    now = time.time()
    with CATALOG_LOCK:
        for old in [k for k, v in CATALOG_CACHE.items() if now - v[0] >= CATALOG_TTL]:
            CATALOG_CACHE.pop(old, None)
        hit = CATALOG_CACHE.get(key)
        if hit and not force and now - hit[0] < CATALOG_TTL:
            return hit[1]
    pairs = []
    for conf in log_source_configs(project):
        if conf["history_dir"]:
            pairs += [conf["id"], conf["history_dir"]]
    listings, errors = {}, {}
    if pairs:
        rc, out = run_remote_capture(None, project, host, REMOTE_LS, pairs,
                                     timeout=log_cfg()["dir_list_timeout_seconds"])
        listings, errors = _parse_listings(out)
    catalog = log_catalog_of(project, listings, errors)
    with CATALOG_LOCK:
        CATALOG_CACHE[key] = (now, catalog)
    return catalog


def spawn_log_tail(project, host, path, lines, encoding="utf-8"):
    args = [path, str(lines)]
    if is_local(project):
        return subprocess.Popen(
            [bash(), "-c", REMOTE_TAIL, "_"] + args,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding=encoding, errors="replace", bufsize=1,
        )
    cmd = "bash -s -- " + " ".join(shlex.quote(a) for a in args)
    proc = subprocess.Popen(
        ssh_prefix(project, host) + [cmd],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding=encoding, errors="replace", bufsize=1,
    )
    # Windows 文本模式默认把 \n 写成 \r\n，远端 bash 会报 $'\r'。
    # Popen 没有 newline 参数，改 TextIOWrapper 自己的换行策略。
    try:
        proc.stdin.reconfigure(newline="\n")
    except (AttributeError, ValueError):
        pass
    proc.stdin.write(REMOTE_TAIL)
    proc.stdin.close()
    return proc


def stop_process(proc):
    if not proc or proc.poll() is not None:
        return
    try:
        if IS_WIN:
            # Windows 上 terminate 只杀父进程，Git Bash 里的 tail 子进程会留下
            done = subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=5)
            if done.returncode == 0:
                proc.wait(timeout=3)
                return
        proc.terminate()
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass
    except OSError:
        pass


def read_log_tail(project, host, source, lines):
    lines = max(1, min(int(lines), 5000))
    rc, out = run_remote_capture(None, project, host, REMOTE_READ,
                                 [source["path"], str(lines)],
                                 timeout=log_cfg()["dir_list_timeout_seconds"] + 10,
                                 encoding=source.get("encoding") or "utf-8")
    raw = out.splitlines()
    if raw and raw[0].startswith("@@ERR "):
        raise ValueError(raw[0][len("@@ERR "):].strip())
    size, body = 0, []
    for line in raw:
        if line.startswith("@@SIZE "):
            try:
                size = int(line.split(" ", 1)[1])
            except (IndexError, ValueError):
                size = 0
        else:
            body.append(line)
    enc = source.get("encoding") or "utf-8"
    for line in body:
        if line.startswith("tail:"):
            raise ValueError(line.strip())
    truncated = size > sum(len(line.encode(enc, "replace")) + 1 for line in body) + 1
    return {"source": source["id"], "host": host, "path": source["path"],
            "lines": body, "size": size, "truncated": truncated}


def search_project_log(project, host, source, query, mode="fixed", ignore_case=True,
                       before=2, after=2, limit=500):
    cfg = log_cfg()
    limit = max(1, min(int(limit), cfg["search_max_matches"]))
    before = max(0, min(int(before), cfg["search_context_max"]))
    after = max(0, min(int(after), cfg["search_context_max"]))
    args = [source["path"], query, mode, "1" if ignore_case else "0",
            str(before), str(after), str(limit), str(cfg["search_max_bytes"]),
            "C.UTF-8" if (IS_WIN and is_local(project)) else ""]
    started = time.time()
    rc, out = run_remote_capture(None, project, host, REMOTE_GREP, args,
                                 timeout=cfg["search_timeout_seconds"] + 5,
                                 encoding=source.get("encoding") or "utf-8")
    raw = out.splitlines()
    if raw and raw[0].startswith("@@ERR "):
        raise ValueError(raw[0][len("@@ERR "):].strip())
    size = 0
    body = []
    for line in raw:
        if line.startswith("@@SIZE "):
            try:
                size = int(line.split(" ", 1)[1])
            except (IndexError, ValueError):
                size = 0
        else:
            body.append(line)
    items, pending, current = [], [], None
    for line in body:
        if line == "--":
            pending, current = [], None
            continue
        m = re.match(r"^([0-9]+)([:-])(.*)$", line)
        if not m:
            continue
        lineno, sep, text = int(m.group(1)), m.group(2), m.group(3)
        if sep == ":":
            item = {"line": lineno, "text": text,
                    "before": [t for _, t in pending[-before:]] if before > 0 else [],
                    "after": []}
            items.append(item)
            current, pending = item, []
        else:
            if current is not None and lineno > current["line"] and len(current["after"]) < after:
                current["after"].append(text)
            else:
                pending.append((lineno, text))
                if before > 0 and len(pending) > before:
                    pending = pending[-before:]
    if not items:
        for line in body:
            if line.startswith("grep:"):
                # grep 自己的报错（如正则非法）不能当成「0 条命中」
                raise ValueError(line.strip())
    truncated = len(items) >= limit or len(out.encode("utf-8", "replace")) >= cfg["search_max_bytes"]
    return {
        "project": project.get("id", ""), "source": source["id"], "host": host,
        "path": source["path"], "query": query, "mode": mode,
        "ignore_case": bool(ignore_case), "matched": len(items),
        "truncated": truncated, "scanned_bytes": size,
        "duration_ms": int((time.time() - started) * 1000), "items": items,
    }


def _acquire_log_stream(key, limit):
    with LOG_STREAM_LOCK:
        if sum(LOG_STREAMS.values()) >= limit:
            return False
        LOG_STREAMS[key] = LOG_STREAMS.get(key, 0) + 1
        return True


def _release_log_stream(key):
    with LOG_STREAM_LOCK:
        left = LOG_STREAMS.get(key, 0) - 1
        if left > 0:
            LOG_STREAMS[key] = left
        else:
            LOG_STREAMS.pop(key, None)


def _log_host(project, qs):
    host = (qs.get("host") or [""])[0] or (hosts_of(project) or ["localhost"])[0]
    if project.get("hosts") and host not in project["hosts"]:
        # 防止拿部署密钥去连任意主机（host 必须来自项目配置）
        raise ValueError("主机不在项目配置里：%s" % host)
    return host


def _log_source(project, qs, kind="any", live=False):
    """解析 host + source；live=True 时不列历史目录（实时流用）。"""
    host = _log_host(project, qs)
    source_id = (qs.get("source") or [""])[0]
    if live:
        return host, find_current_source(project, source_id)
    fresh = (qs.get("fresh") or [""])[0].lower() in ("1", "true", "yes")
    catalog = list_log_catalog(project, host, force=fresh)
    if not source_id:
        if not catalog["current"]:
            raise ValueError("项目没有配置日志源（项目配置 → 实时日志）")
        # 省略 source 时用第一个 current 源（不写死 "info"，项目可能自定义）
        source_id = catalog["current"][0]["id"]
    src = find_log_source(project, source_id, catalog)
    if kind == "current" and src["kind"] != "current":
        raise ValueError("历史文件不支持实时流，请在「历史」页签查看")
    return host, src


# --------------------------------------------------------------------------
# 远端脚本模板
# --------------------------------------------------------------------------

# 极简部署：上传包 → 备份旧目录 → 解压 → 执行启动脚本。
# 不依赖 systemd、不依赖 $ROOT/bin/deploy.sh、不写任何环境变量文件。
REMOTE_DEPLOY = r"""
set -euo pipefail
ROOT="$1"; PKG="$2"; DRY="${3:-}"; START_CMD="${4:-}"; KEEP="${5:-5}"
STOP_CMD="${6:-}"; SVC_SCRIPT="${7:-}"

# 所有操作都在 ROOT 下完成，不碰 /tmp 或任何外部目录：
#   ROOT/temp/           上传的包、解压暂存
#   ROOT/bak/<时间戳>/    历史备份
#   ROOT/app/            当前版本产物（启动命令在此执行）
APP="$ROOT/app"
TEMPDIR="$ROOT/temp"
BAKDIR="$ROOT/bak"

mkdir -p "$TEMPDIR" "$BAKDIR"

[ -f "$PKG" ] || { echo "包不存在：$PKG" >&2; exit 1; }

# Windows(Git Bash) 下 tar 会把 C:/xxx 的冒号当远程主机（Cannot connect to C:）。
# --force-local 强制按本地文件处理；GNU tar 支持，bsdtar 不支持则退回普通调用。
TAR_LOCAL=""
if tar --force-local --version >/dev/null 2>&1; then TAR_LOCAL="--force-local"; fi

# 解压到 ROOT/temp 下的临时子目录（不离开项目目录）
WORK="$TEMPDIR/unpack.$(date +%Y%m%d-%H%M%S).$$"
rm -rf "$WORK"
mkdir -p "$WORK"
trap 'rm -rf "$WORK"; rm -f "$PKG"' EXIT

tar $TAR_LOCAL -xzf "$PKG" -C "$WORK"

SRC="$WORK/app"
[ -d "$SRC" ] || { echo "包结构不对，缺少 app/ 目录：$PKG" >&2; exit 1; }

if [ -n "$DRY" ]; then
  n="$(find "$SRC" -type f | wc -l | tr -d ' ')"
  echo "  演练完成：解出 $n 个文件（未备份、未切换、未执行脚本）"
  find "$SRC" -maxdepth 2 | head -n 20 | sed 's|^|    |'
  exit 0
fi

# 启动脚本的位置：先看部署根 {root}/<脚本>（脚本常驻服务器，不随包发布），
# 没有再看 app/<脚本>（脚本随包发布的老用法）。找到的目录同时作为启动/停止命令的工作目录——
# 常驻 {root} 的脚本里通常写相对路径（JAVA_HOME=../jdk、./logs、-jar xxx.jar），必须以 {root} 为 CWD。
SVC_DIR=""
resolve_svc_dir() {
  SVC_DIR=""
  [ -n "$SVC_SCRIPT" ] || return 0
  if [ -f "$ROOT/$SVC_SCRIPT" ]; then
    SVC_DIR="$ROOT"
  elif [ -f "$APP/$SVC_SCRIPT" ]; then
    SVC_DIR="$APP"
  fi
  return 0
}
resolve_svc_dir
if [ -n "$SVC_SCRIPT" ] && [ -z "$SVC_DIR" ]; then
  echo "  ! 启动脚本不存在：$ROOT/$SVC_SCRIPT（app/ 下也没有），启动大概率失败" >&2
fi

# 停旧服务：必须在备份（mv app）之前执行，否则脚本跟着目录被移走就找不到了。
if [ -n "$STOP_CMD" ] && { [ -d "$APP" ] || [ -n "$SVC_DIR" ]; }; then
  if [ -n "$SVC_DIR" ]; then
    echo "  停止旧服务：$STOP_CMD（工作目录 $SVC_DIR）"
  else
    echo "  停止旧服务：$STOP_CMD"
  fi
  ( cd "${SVC_DIR:-$APP}" && sh -c "$STOP_CMD" ) || echo "  ! 停止命令返回非 0，继续部署" >&2
fi

# 备份：把当前版本整目录移进 ROOT/bak/app/<时间戳>/
# 与 Tomcat 的 war 备份（bak/war/）分开存放：
#   bak/app/<ts>/  面板产物（解压后的 app 目录）
#   bak/war/<ts>/  webapps 里的 war（回滚要用这个）
# 两套互不干扰，各自的保留策略独立计算。
APP_BAKDIR="$BAKDIR/app"
mkdir -p "$APP_BAKDIR"
TS="$(date +%Y%m%d-%H%M%S)"
BAK="$APP_BAKDIR/$TS"

if [ -d "$APP" ]; then
  mv "$APP" "$BAK"
  echo "  备份：$BAK"
else
  BAK=''
fi

# 落盘：优先直接 mv（同分区，快）；失败再退回逐文件复制
rm -rf "$APP"
if ! mv "$SRC" "$APP" 2>/dev/null; then
  mkdir -p "$APP"
  if ! cp -a "$SRC"/. "$APP"/ 2>/dev/null; then
    ( cd "$SRC" && tar -cf - . ) | ( cd "$APP" && tar -xf - )
  fi
fi
echo "  解压完成：$APP"

# 启动脚本补执行位：重新解析一次（新 app 可能带脚本，也可能脚本在 {root}），
# 保证 ./xxx start 能直接跑。
resolve_svc_dir
if [ -n "$SVC_DIR" ]; then
  chmod +x "$SVC_DIR/$SVC_SCRIPT" 2>/dev/null || true
  echo "  启动脚本：$SVC_DIR/$SVC_SCRIPT（已补执行位）"
fi

# 执行启动脚本（工作目录 = 脚本所在目录，脚本里的相对路径才有意义）
if [ -n "$START_CMD" ]; then
  echo "  执行：$START_CMD（工作目录 ${SVC_DIR:-$APP}）"
  if ! ( cd "${SVC_DIR:-$APP}" && sh -c "$START_CMD" ); then
    echo "  脚本执行失败，还原备份" >&2
    rm -rf "$APP"
    if [ -n "$BAK" ]; then mv "$BAK" "$APP"; echo "  已还原：$APP" >&2; fi
    exit 1
  fi
fi

# 只保留最近 KEEP 个产物备份（bak/app/ 下，不影响 bak/war/）
if [ "${KEEP}" -ge 0 ] 2>/dev/null; then
  ls -1dt "$APP_BAKDIR"/* 2>/dev/null | tail -n +$((KEEP + 1)) | while read -r d; do
    [ -n "$d" ] && rm -rf "$d"
  done || true
fi

# temp 里的重启日志只留最近 10 个，否则每次发布都堆一个
ls -1dt "$TEMPDIR"/restart.*.log 2>/dev/null | tail -n +11 | while read -r f; do
  [ -n "$f" ] && rm -f "$f"
done || true

echo "  完成"
"""

# 状态：只看部署目录是否存在、备份数量、最近部署时间（全部在 ROOT 内）
REMOTE_STATUS = r"""
set -uo pipefail
ROOT="$1"
APP="$ROOT/app"
APP_BAKDIR="$ROOT/bak/app"
WAR_BAKDIR="$ROOT/bak/war"

if [ -d "$APP" ]; then
  printf 'CURRENT=%s\n' "已部署"
  printf 'STATE=%s\n' "deployed"
else
  printf 'CURRENT=%s\n' "未部署"
  printf 'STATE=%s\n' "missing"
fi
printf 'ROOT=%s\n' "$ROOT"
# 当前线上版本：新包会在 app/.deploy-manifest.json 里带版本号
VER=""
if [ -f "$APP/.deploy-manifest.json" ]; then
  VER="$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$APP/.deploy-manifest.json" | head -n 1)"
fi
printf 'VERSION=%s\n' "$VER"
# 两套备份的时间戳合并去重后返回，前端只关心"有哪些版本可回滚"
# 只列产物备份：回滚是按这个时间戳去配对 war 的，列表要和它一致
printf 'VERSIONS=%s\n' "$(ls -1dt "$APP_BAKDIR"/* 2>/dev/null | head -n 8 | sed 's|.*/||' | tr '\n' ',')"
printf 'MTIME=%s\n' "$([ -d "$APP" ] && date -r "$APP" '+%Y-%m-%d %H:%M' 2>/dev/null || echo '')"
"""

# 服务控制：执行启动脚本
#
# 三个要点：
#  1) 工作目录必须是 project.exec_cwd（Tomcat = CATALINA_HOME）。
#     钉死在 app/ 会让 Spring 初始化失败（NPE / 读不到配置）。
#  2) 前台执行、等它跑完，这样退出码和输出才是真的。
#     不要用 setsid ... & 甩到后台——那样 SSH 立刻返回，
#     命令有没有成功面板根本不知道，还会掩盖真实报错。
#  3) 重启脚本自己负责"停旧进程 → 起新进程"，不要把 kill 写进面板逻辑，
#     否则很容易像 pkill -f 那样误伤同机其它服务。
REMOTE_SERVICE = r"""
set -uo pipefail
ROOT="$1"
START_CMD="$2"
WORKDIR="${3:-}"
LOG="$ROOT/temp/restart.$(date +%Y%m%d-%H%M%S).log"

[ -n "$START_CMD" ] || { echo "未配置启动命令" >&2; exit 2; }

[ -n "$WORKDIR" ] || WORKDIR="$ROOT"

# 启动命令形如 ./xxx ... 时，脚本可能常驻部署根而不是 WORKDIR：
# {root}/xxx 存在、WORKDIR/xxx 不存在 → 用部署根当工作目录（脚本里的相对路径以它为准）。
SVC_REL="${START_CMD%% *}"
case "$SVC_REL" in
  ./*)
    SVC_NAME="${SVC_REL#./}"
    if [ ! -f "$WORKDIR/$SVC_NAME" ] && [ -f "$ROOT/$SVC_NAME" ]; then
      echo "启动脚本在部署根：$ROOT/$SVC_NAME"
      WORKDIR="$ROOT"
    fi
    ;;
esac

[ -d "$WORKDIR" ] || { echo "启动工作目录不存在：$WORKDIR" >&2; exit 1; }

mkdir -p "$ROOT/temp"
echo "工作目录：$WORKDIR"
echo "执行：$START_CMD"

cd "$WORKDIR" || exit 1
# 前台执行，输出同时写日志；超时保护避免卡死整个部署
if command -v timeout >/dev/null 2>&1; then
  timeout 180 sh -c "$START_CMD" 2>&1 | tee "$LOG"
  RC=${PIPESTATUS[0]}
else
  sh -c "$START_CMD" 2>&1 | tee "$LOG"
  RC=${PIPESTATUS[0]}
fi

echo "日志：$LOG"
if [ "$RC" -ne 0 ]; then
  echo "启动脚本退出码 $RC（服务可能没起来，请看上面的输出或 $LOG）" >&2
  exit 1
fi
echo "启动脚本执行完成"
"""

# 健康探测：在目标机上跑一次（或按重试次数轮询），把结论用 HEALTH_* 行回给面板。
# 参数：ROOT METHOD URL CMD TARGET PROC ATTEMPTS INTERVAL
# 退出码：0 健康 / 1 不健康。具体原因用普通行打出来，进发布会话日志。
#
# 四种方式为什么都要有：面板以前只有 HTTP，非 web 项目（后台 worker、jar、
# 单二进制）根本没有 /health 可打，于是"健康检查"形同虚设。
REMOTE_HEALTH = r"""
set -uo pipefail
ROOT="$1"; METHOD="$2"; URL="$3"; TARGET="$4"
ATTEMPTS="${5:-1}"; INTERVAL="${6:-2}"
# 命令 / 进程关键字由 health_script() 用变量注入，**不进 argv**：
# bash 的命令行里一旦带上这些字符串，里面跑的 `pgrep -f xxx` 就会匹配到
# 执行探测脚本的 bash 自己，进程检查永远返回"健康"。
CMD="${HEALTH_CMD:-}"
PROC="${HEALTH_PROC:-}"

# 在产物目录里探测：启动脚本、相对路径都按 app/ 解析。
# 注意不能写成 `( cd ... )`：那是在子 shell 里 cd，父 shell 的工作目录根本没变。
APP="$ROOT/app"
cd "$APP" 2>/dev/null || cd "$ROOT" 2>/dev/null || true

say() { echo "    $*"; }

probe_http() {
  [ -n "$URL" ] || { echo "    没配置健康检查 URL（health_url）"; return 1; }
  local code=""
  if command -v curl >/dev/null 2>&1; then
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$URL" 2>/dev/null || echo 000)"
  elif command -v wget >/dev/null 2>&1; then
    if wget -q -T 5 -O /dev/null "$URL" 2>/dev/null; then code=200; else code=000; fi
  else
    echo "    服务器没有 curl / wget，HTTP 健康检查不可用"; return 1
  fi
  case "$code" in
    2??|3??) say "HTTP $code · $URL"; return 0 ;;
  esac
  say "HTTP $code · $URL"
  return 1
}

probe_cmd() {
  [ -n "$CMD" ] || { echo "    没配置健康检查命令（health_cmd）"; return 1; }
  local rc=0 out="" script=""
  # 命令写进临时文件再执行，不用 `sh -c "<命令>"`：
  # 那样 sh 自己的命令行里也带着命令里的关键字，`pgrep -f xxx` 会匹配到
  # 自己这个 shell → 恒为"健康"。写文件后 sh 的 argv 只有文件路径。
  if mkdir -p "$ROOT/temp" 2>/dev/null; then
    script="$ROOT/temp/.health.$$"
    printf '%s\n' "$CMD" > "$script" 2>/dev/null || script=""
  fi
  if [ -n "$script" ]; then
    out="$(sh "$script" 2>&1)"; rc=$?
    rm -f "$script"
  else
    out="$(sh -c "$CMD" 2>&1)"; rc=$?
  fi
  out="$(printf '%s' "$out" | head -n 3 | tr '\n' ' ' | cut -c1-200)"
  if [ "$rc" -eq 0 ]; then
    say "命令退出码 0${out:+ · $out}"
    return 0
  fi
  say "命令退出码 $rc${out:+ · $out}"
  return 1
}

probe_port() {
  local spec="$TARGET" host="127.0.0.1" port=""
  case "$spec" in
    *:*) host="${spec%:*}"; port="${spec##*:}" ;;
    *) port="$spec" ;;
  esac
  [ -n "$port" ] || { echo "    没配置端口（health_port，留空会用项目的 port）"; return 1; }
  if (exec 3<>"/dev/tcp/$host/$port") 2>/dev/null; then
    say "TCP $host:$port 可连"
    return 0
  fi
  if command -v nc >/dev/null 2>&1 && nc -z -w 2 "$host" "$port" >/dev/null 2>&1; then
    say "TCP $host:$port 可连（nc）"
    return 0
  fi
  say "TCP $host:$port 连不上"
  return 1
}

probe_process() {
  [ -n "$PROC" ] || { echo "    没配置进程关键字（health_process）"; return 1; }
  if ! command -v pgrep >/dev/null 2>&1; then
    echo "    服务器没有 pgrep（procps），进程检查不可用"; return 1
  fi
  local pid cmd found=""
  for pid in $(pgrep -f -- "$PROC" 2>/dev/null); do
    [ "$pid" = "$$" ] && continue
    cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
    # 探测脚本自己的命令行里也带着这个关键字（bash -s -- ... "$PROC"），必须跳过，
    # 否则永远匹配到自己，进程检查就恒为"健康"。
    case "$cmd" in
      *"bash -s --"*) continue ;;
    esac
    found="$found $pid"
  done
  found="$(printf '%s' "$found" | sed 's/^ *//')"
  if [ -n "$found" ]; then
    say "进程存活（PID ${found}）· $PROC"
    return 0
  fi
  say "没有匹配的进程：$PROC"
  return 1
}

probe_once() {
  case "$METHOD" in
    http)    probe_http ;;
    cmd)     probe_cmd ;;
    port)    probe_port ;;
    process) probe_process ;;
    *) echo "    未知健康检查方式：$METHOD"; return 1 ;;
  esac
}

echo "健康检查方式：$METHOD（最多 ${ATTEMPTS} 次 / 间隔 ${INTERVAL}s）"
i=1
while :; do
  if probe_once; then
    echo "HEALTH_STATE=healthy"
    echo "HEALTH_METHOD=$METHOD"
    echo "HEALTH_ATTEMPT=$i"
    exit 0
  fi
  if [ "$i" -ge "$ATTEMPTS" ]; then break; fi
  sleep "$INTERVAL"
  i=$((i + 1))
done
echo "HEALTH_STATE=unhealthy"
echo "HEALTH_METHOD=$METHOD"
echo "HEALTH_ATTEMPT=$i"
exit 1
"""

REMOTE_HISTORY = r"""
set -uo pipefail
ROOT="$1"
APP="$ROOT/app"
APP_BAKDIR="$ROOT/bak/app"
WAR_BAKDIR="$ROOT/bak/war"
echo "--- 部署目录"
echo "$ROOT"
echo "--- 当前版本（$APP）"
if [ -d "$APP" ]; then
  find "$APP" -maxdepth 1 -mindepth 1 -printf '  %f\n' 2>/dev/null || ls -1 "$APP" | sed 's|^|  |'
else
  echo '  (未部署)'
fi
echo "--- 产物备份（bak/app，最新在前）"
if [ -d "$APP_BAKDIR" ] && [ -n "$(ls -A "$APP_BAKDIR" 2>/dev/null)" ]; then
  for d in $(ls -1dt "$APP_BAKDIR"/* 2>/dev/null); do
    echo "  $(basename "$d")"
  done
else
  echo '  (无)'
fi
echo "--- war 备份（bak/war，最新在前）"
if [ -d "$WAR_BAKDIR" ] && [ -n "$(ls -A "$WAR_BAKDIR" 2>/dev/null)" ]; then
  for d in $(ls -1dt "$WAR_BAKDIR"/* 2>/dev/null); do
    echo "  $(basename "$d")"
  done
else
  echo '  (无)'
fi
"""

# 回滚：把备份还原成 ROOT/app，war 模式还要把 war 放回 webapps。
# 两套备份分开：
#   bak/app/<ts>/  面板产物
#   bak/war/<ts>/  webapps 的 war
# 时间戳由同一次部署生成，因此可以按同一个 ts 配对还原。
REMOTE_ROLLBACK = r"""
set -euo pipefail
ROOT="$1"; TARGET="${2:-}"; WEBAPPS="${3:-}"; STOP_CMD="${4:-}"
APP="$ROOT/app"
APP_BAKDIR="$ROOT/bak/app"
WAR_BAKDIR="$ROOT/bak/war"

# 选目标时间戳：优先用参数，否则取最新的 app 备份
if [ -n "$TARGET" ]; then
  TS="$TARGET"
else
  # 一次都没有备份时 ls 会以 2 退出；脚本是 set -e + pipefail，
  # 不兜住就会在打印"没有可回滚的备份"之前直接挂掉（健康门禁首次发布就踩这个）。
  TS="$(ls -1dt "$APP_BAKDIR"/* 2>/dev/null | head -n 1 | sed 's|.*/||')" || TS=""
  if [ -z "$TS" ]; then
    TS="$(ls -1dt "$WAR_BAKDIR"/* 2>/dev/null | head -n 1 | sed 's|.*/||')" || TS=""
  fi
fi
[ -n "$TS" ] || { echo "没有可回滚的备份（bak/app 与 bak/war 均为空）" >&2; exit 1; }

APP_BAK="$APP_BAKDIR/$TS"
WAR_BAK="$WAR_BAKDIR/$TS"
if [ ! -d "$APP_BAK" ] && [ ! -d "$WAR_BAK" ]; then
  echo "备份不存在：$TS（用「历史」查看可用时间戳）" >&2
  exit 1
fi

# 把当前状态另存一份，防止回滚本身又踩坏东西
NOW="$(date +%Y%m%d-%H%M%S)"
if [ -d "$APP" ]; then
  mkdir -p "$APP_BAKDIR/$NOW"
  cp -a "$APP"/. "$APP_BAKDIR/$NOW"/ 2>/dev/null || true
  echo "  当前产物已备份：bak/app/$NOW"
fi
if [ -n "$WEBAPPS" ] && [ -d "$WEBAPPS" ]; then
  mkdir -p "$WAR_BAKDIR/$NOW"
  for f in "$WEBAPPS"/*.war; do
    [ -f "$f" ] || continue
    cp -p "$f" "$WAR_BAKDIR/$NOW/" 2>/dev/null || true
  done
fi

# 先停旧服务，再换目录（脚本在 app 里，换了就找不到了）
if [ -n "$STOP_CMD" ] && [ -d "$APP" ]; then
  echo "  停止当前服务：$STOP_CMD"
  ( cd "$APP" && sh -c "$STOP_CMD" ) || echo "  ! 停止命令返回非 0，继续回滚" >&2
fi

# 1) 还原产物目录
if [ -d "$APP_BAK" ]; then
  rm -rf "$APP"
  mv "$APP_BAK" "$APP"
  echo "  已还原产物：bak/app/$TS -> app"
else
  echo "  ! bak/app/$TS 不存在，产物目录未改动"
fi

# 2) 还原 war 到 webapps
# 备份目录里可能只有 .dup_of 引用（内容相同时不重复存 120M），要跟着指针找真身。
# 指针可能是绝对路径（老面板写的），也可能只有文件名（相对同名备份目录）；
# 绝对路径在部署目录搬家后会失效，所以最后再退回「按 sha256 在 bak/war 里找」。
if [ -n "$WEBAPPS" ] && [ -d "$WEBAPPS" ] && [ -d "$WAR_BAK" ]; then
  SRC_WAR_DIR="$WAR_BAK"
  if [ -f "$WAR_BAK/.dup_of" ]; then
    REAL="$(cat "$WAR_BAK/.dup_of" 2>/dev/null)"
    case "$REAL" in
      /*) CAND="$REAL" ;;
      "") CAND="" ;;
      *)  CAND="$ROOT/bak/war/$TS/$REAL" ;;
    esac
    if [ -n "$CAND" ] && [ -f "$CAND" ]; then
      SRC_WAR_DIR="$(dirname "$CAND")"
      echo "  war 备份是引用，真身：$SRC_WAR_DIR"
    else
      WANT="$(basename "$REAL" 2>/dev/null)"
      FOUND=""
      if [ -n "$WANT" ]; then
        for f in "$ROOT"/bak/war/*/"$WANT"; do
          [ -f "$f" ] && { FOUND="$f"; break; }
        done
      fi
      if [ -n "$FOUND" ]; then
        SRC_WAR_DIR="$(dirname "$FOUND")"
        echo "  ! .dup_of 指向的目标已不存在，回退到同名备份：$FOUND"
      else
        echo "  ! .dup_of 指向的目标已不存在，且在 bak/war 里找不到同名 war"
      fi
    fi
  fi
  restored=0
  for f in "$SRC_WAR_DIR"/*.war; do
    [ -f "$f" ] || continue
    name="$(basename "$f")"
    rm -rf "$WEBAPPS/${name%.war}"
    cp -p "$f" "$WEBAPPS/.$name.tmp"
    mv -f "$WEBAPPS/.$name.tmp" "$WEBAPPS/$name"
    echo "  已还原 war：$WEBAPPS/$name"
    restored=1
  done
  if [ "$restored" -eq 0 ]; then
    echo "  ! 找不到可还原的 war，webapps 未改动"
  fi
else
  echo "  ! 未提供 webapps 或该备份无 war，跳过 war 还原"
fi

# 把「实际恢复的备份时间戳 / 版本号」报给面板：回滚历史里要写清楚回到了哪一版
VER=""
if [ -f "$APP/.deploy-manifest.json" ]; then
  VER="$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$APP/.deploy-manifest.json" | head -n 1)"
fi
echo "ROLLED_TS=$TS"
echo "ROLLED_VERSION=$VER"
"""

# 本面板不安装任何服务器环境（无 systemd / 无 sudoers / 无 pipeline.env），
# 因此不再提供「初始化服务器」动作。


# --------------------------------------------------------------------------
# Tomcat：war 不能靠软链生效，需要把 war 放进 webapps
# --------------------------------------------------------------------------

def is_tomcat_war(project):
    # 只认 deploy_mode：用户显式选了 tomcat 就是 tomcat 模式。
    # 不再额外要求 artifact 以 .war 结尾——那样会让 war_name 自动探测之类的场景失效。
    return project.get("deploy_mode") == "tomcat"


def tomcat_home(project):
    """Tomcat 根目录（CATALINA_HOME）。

    优先用显式配置；否则从 webapps 目录推出来（webapps 的上一级）。
    """
    h = (project.get("tomcat_home") or "").strip()
    if h:
        return h.replace("\\", "/").rstrip("/")
    w = (project.get("tomcat_webapps") or "").strip().rstrip("/")
    if w.endswith("/webapps"):
        return w[: -len("/webapps")]
    return ""


def render_tomcat_restart_script(project):
    """生成 Tomcat 专用重启脚本，由面板自动装到 <ROOT>/bin/tc-restart.sh。

    把以前那一长串内联命令固化成脚本，好处：
      * 配置里只写 `sh {root}/bin/tc-restart.sh`，可读、可复用
      * 逻辑只有一份，部署 / 回滚 / 手动「执行脚本」都用它
      * 按 catalina.base 精确匹配 PID，不会误伤同机其它 Tomcat 实例
    """
    home = tomcat_home(project) or "/opt/tomcat"
    return """#!/usr/bin/env bash
# 由 deploy-panel 生成：Tomcat 标准重启脚本
#
#   sh tc-restart.sh          重启（默认）
#   sh tc-restart.sh status   查看状态
#   sh tc-restart.sh stop     只停止
#   sh tc-restart.sh start    只启动
#
# 这个脚本只操作 CATALINA_BASE=%s 对应的那一个实例，
# 不会影响同机其它 Tomcat。
set -uo pipefail

CATALINA_HOME="%s"
export CATALINA_HOME
TIMEOUT="${TOMCAT_STOP_TIMEOUT:-20}"

# 精确取该实例的 PID：用 catalina.base= 全路径匹配，避免误伤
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
  is_running && { echo "  停止失败，仍有进程残留" >&2; return 1; }
  echo "  已停止"
  return 0
}

do_start() {
  if is_running; then
    echo "  已在运行，跳过启动"
    return 0
  fi
  # 清理可能残留的 pid 文件，否则 catalina.sh 可能误判
  rm -f "$CATALINA_HOME"/temp/catalina.pid "$CATALINA_HOME"/logs/catalina.pid 2>/dev/null || true
  cd "$CATALINA_HOME" || { echo "  目录不存在：$CATALINA_HOME" >&2; return 1; }
  echo "  启动 Tomcat（$CATALINA_HOME）"
  sh bin/startup.sh || return 1
  return 0
}

case "${1:-restart}" in
  start)  do_start ;;
  stop)   do_stop ;;
  status)
    pid="$(find_pid)"
    if [ -n "$pid" ]; then echo "  运行中，PID $pid"; else echo "  未运行"; exit 1; fi
    ;;
  restart|"")
    do_stop || exit 1
    do_start || exit 1
    ;;
  *)
    echo "用法：$0 [start|stop|restart|status]" >&2
    exit 2
    ;;
esac

echo "完成：$CATALINA_HOME"
""" % (home, home)


def effective_exec_start(project):
    """实际要执行的启动命令。

    * Tomcat 模式：固定用装到服务器上的标准脚本
    * service 模式 + 填了「启动脚本」：只填脚本名，命令自动拼成 ./<脚本> start
    * 其余：用项目自己的 exec_start
    """
    if is_tomcat_war(project):
        return "sh {root}/bin/tc-restart.sh"
    script = (project.get("service_script") or "").strip()
    if script:
        arg = (project.get("service_start") or "start").strip() or "start"
        return "./%s %s" % (script, arg)
    return project.get("exec_start") or ""


def effective_stop_cmd(project):
    """部署前停止旧服务的命令（service 模式 + 启动脚本才需要）。

    停止动作填 none / - / off 表示不执行停止（有些脚本只提供 start）。
    """
    if is_tomcat_war(project):
        return ""          # Tomcat 由 tc-restart.sh 自己 stop
    script = (project.get("service_script") or "").strip()
    if not script:
        return ""
    arg = (project.get("service_stop") or "stop").strip()
    if arg.lower() in ("none", "-", "off"):
        return ""
    return "./%s %s" % (script, arg)


def service_script_path(project):
    """启动脚本相对部署目录的路径（用于部署后补执行位）。"""
    if is_tomcat_war(project):
        return ""
    return (project.get("service_script") or "").strip()


def effective_exec_cwd(project):
    """启动命令的工作目录。

    * Tomcat：必须是 CATALINA_HOME
    * service：默认 {root}/app（产物就在那里），也可用 exec_cwd 覆盖
    """
    if is_tomcat_war(project):
        return tomcat_home(project)
    return (project.get("exec_cwd") or "").strip() or "{root}/app"


def render_tomcat_hook(project):
    """生成一个把 war 放进 webapps 的脚本。

    顺序很关键：
      1. 把 webapps 里现有的 war 备份到 ROOT/bak/<时间戳>/（可回滚）
      2. 删掉同名解包目录（否则 Tomcat 会继续跑旧代码）
      3. 原子替换 war
    """
    webapps = project.get("tomcat_webapps") or "/opt/tomcat/webapps"
    war_name = project.get("war_name") or ""
    deploy_as = project.get("deploy_as") or ""

    if war_name:
        war_expr = 'WAR_NAME="%s"\nif [ ! -f "$ROOT/app/$WAR_NAME" ]; then echo "war 不存在：$ROOT/app/$WAR_NAME" >&2; exit 1; fi' % war_name
    else:
        war_expr = ('WAR_NAME=""\n'
                    'for f in "$ROOT/app"/*.war; do\n'
                    '  [ -f "$f" ] || continue\n'
                    '  WAR_NAME="$(basename "$f")"\n'
                    '  break\n'
                    'done\n'
                    'if [ -z "$WAR_NAME" ]; then echo "没找到 war：$ROOT/app" >&2; exit 1; fi')

    if deploy_as:
        target_line = 'DEPLOY_AS="%s"' % deploy_as
    else:
        target_line = 'DEPLOY_AS="$WAR_NAME"'

    return """#!/usr/bin/env bash
# 由 deploy-panel 生成：备份 → 清解包目录 → 原子替换 war。
set -euo pipefail
ROOT="$1"
WEBAPPS="%s"

[ -d "$WEBAPPS" ] || { echo "webapps 目录不存在：$WEBAPPS" >&2; exit 1; }
%s

%s

# ---- 1. 备份 webapps 里现有的 war（回滚要靠它）----
# 放在 bak/war/ 下，与面板产物备份 bak/app/ 分开，避免混在一起。
# 去重按内容哈希匹配，不拼路径：同一个文件可能因为部署目录搬过家（例如
# <home>/deploy/bak/war -> <home>/bak/war）而对不上原来的绝对路径。
BAKDIR="$ROOT/bak/war"
TS="$(date +%%Y%%m%%d-%%H%%M%%S)"
WAR_BAK="$BAKDIR/$TS"
mkdir -p "$BAKDIR"
if [ -f "$WEBAPPS/$DEPLOY_AS" ]; then
  NEW_SUM="$(sha256sum "$WEBAPPS/$DEPLOY_AS" | cut -d' ' -f1)"
  DUP=""
  for f in "$BAKDIR"/*/*.war; do
    [ -f "$f" ] || continue
    if [ "$(sha256sum "$f" | cut -d' ' -f1)" = "$NEW_SUM" ]; then
      DUP="$f"
      break
    fi
  done
  if [ -n "$DUP" ]; then
    # 内容相同：不重复存 120M，但**必须**在新时间戳下留一个指针，
    # 否则回滚时按时间戳配对会找不到 war（bak/app 有、bak/war 没有）。
    # 指针只写文件名（同一 ts 目录下它自己那份），不写绝对路径：
    # 绝对路径在部署目录搬家（<home>/deploy/bak/war -> <home>/bak/war）后会失效。
    mkdir -p "$WAR_BAK"
    printf '%%s\\n' "$(basename "$DUP")" > "$WAR_BAK/.dup_of"
    echo "    现有 war 与历史备份内容相同，跳过重复备份（$DUP）"
    echo "    已在 bak/war/$TS 建立指向该备份的引用"
  else
    mkdir -p "$WAR_BAK"
    cp -p "$WEBAPPS/$DEPLOY_AS" "$WAR_BAK/$DEPLOY_AS"
    echo "    已备份现有 war：$WAR_BAK/$DEPLOY_AS"
  fi
elif [ -d "$WEBAPPS/${DEPLOY_AS%%.war}" ]; then
  mkdir -p "$WAR_BAK"
  echo "$WEBAPPS/${DEPLOY_AS%%.war}" > "$WAR_BAK/.exploded_only"
  echo "    ! webapps 里没有 $DEPLOY_AS，只有解包目录"
else
  echo "    首次部署，无旧 war 可备份"
fi

# ---- 2. 先删解包目录，否则 Tomcat 可能继续跑旧代码 ----
for cand in "${DEPLOY_AS%%.war}" "${WAR_NAME%%.war}"; do
  [ -n "$cand" ] && rm -rf "$WEBAPPS/$cand"
done

# ---- 3. 原子替换：先写临时名再 mv ----
cp "$ROOT/app/$WAR_NAME" "$WEBAPPS/.$DEPLOY_AS.tmp"
mv -f "$WEBAPPS/.$DEPLOY_AS.tmp" "$WEBAPPS/$DEPLOY_AS"

echo "    war 已更新：$WEBAPPS/$DEPLOY_AS"

# ---- 4. 只保留最近 N 个 war 备份（只看 bak/war/）----
KEEP="%s"
if [ "$KEEP" -ge 0 ] 2>/dev/null; then
  # 统计还有多少引用指向每个备份；被引用的那份不能删，否则指针会断。
  # .dup_of 现在只存文件名，所以按「目标目录里有没有同名 war」判断。
  ls -1dt "$BAKDIR"/* 2>/dev/null | tail -n +$((KEEP + 1)) | while read -r d; do
    [ -n "$d" ] || continue
    REFD=0
    for ref in "$BAKDIR"/*/.dup_of; do
      [ -f "$ref" ] || continue
      PTR="$(basename "$(cat "$ref" 2>/dev/null)")"
      [ -n "$PTR" ] || continue
      case "$ref" in "$d"/*) continue ;; esac
      if [ -f "$d/$PTR" ]; then REFD=1; break; fi
    done
    if [ "$REFD" -eq 1 ]; then
      echo "    保留被引用的备份：$(basename "$d")"
    else
      rm -rf "$d"
    fi
  done || true
fi
""" % (webapps, war_expr, target_line,
       int(project.get("keep_releases") or 5))


def hosts_of(project):
    return project.get("hosts") or ["localhost"]


def install_tomcat_restart(job, project, host, root):
    """把标准重启脚本装到 <ROOT>/bin/tc-restart.sh（幂等，每次部署刷新）。"""
    content = render_tomcat_restart_script(project)
    tmp = tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False,
                                      encoding="utf-8", newline="\n")
    try:
        tmp.write(content)
        tmp.close()
        bindir = root + "/bin"
        remote_mkdir(job, project, host, bindir)
        remote_upload(job, project, host, tmp.name, bindir + "/tc-restart.sh")
        remote_exec(job, project, host,
                    'chmod 755 "$1" && echo "    已安装重启脚本：$1"',
                    args=[bindir + "/tc-restart.sh"])
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def do_build(job, project):
    workdir = expand(project["workdir"])
    if not os.path.isdir(workdir):
        raise JobFailed("本地代码目录不存在：%s" % workdir)

    cmd, src = resolve_build_cmd(project, workdir)
    if not cmd:
        job.emit("    未配置构建命令（项目与全局都为空），跳过构建 —— 直接用已有产物")
        return

    # Java / Maven 环境：项目级优先，留空继承面板全局设置
    env = resolve_build_env(project)
    env.update(project.get("env") or {})
    if env.get("JAVA_HOME"):
        job.emit("    JAVA_HOME：%s" % env["JAVA_HOME"])
    if env.get("MAVEN_HOME"):
        job.emit("    MAVEN_HOME：%s" % env["MAVEN_HOME"])

    argv = shell_argv(project, cmd)
    job.emit("==> 构建  (%s)" % workdir)
    job.emit("    $ %s%s" % (cmd, ("    ← %s" % src) if src else ""))
    job.run(argv, cwd=workdir, env=env)


def runner_build(job, project, deploy=True, dry=False):
    job.emit("==> 项目 %s%s" % (project["id"], "（演练，不切换）" if dry else ""))
    do_build(job, project)
    job.emit("==> 打包")
    pkg, meta = build_package(job, project)
    if deploy:
        do_upload_and_deploy(job, project, pkg, meta, dry)
    else:
        job.emit("✓ 仅打包完成：%s" % pkg)
    return meta


def do_upload_and_deploy(job, project, pkg, meta, dry):
    local_sha = meta["sha256"]
    root = project["remote_root"]
    # 包也放在项目目录下（ROOT/temp/），不占用 /tmp
    remote_pkg = root + "/temp/" + os.path.basename(pkg)

    # 启动命令统一走 effective_exec_start()：
    # Tomcat 模式固定为 `sh {root}/bin/tc-restart.sh`，其余用项目自己的 exec_start。
    start_cmd = effective_exec_start(project)
    keep = int(project.get("keep_releases") or 5)

    # war 模式：把 war 放进 webapps 由生成的钩子完成，作为额外的收尾脚本
    hook_script = ""
    if is_tomcat_war(project):
        hook_script = render_tomcat_hook(project)
        job.emit("    检测到 war 部署，将调用 Tomcat 钩子写入 webapps")

    for host in hosts_of(project):
        job.emit("")
        job.emit("==> 主机 %s" % host)

        # 先建好 ROOT/temp，包就传到这里（不落到 /tmp）
        remote_mkdir(job, project, host, root + "/temp")

        # war 模式：先把标准重启脚本装到 <ROOT>/bin/tc-restart.sh
        if is_tomcat_war(project) and not dry:
            job.emit("==> 安装 Tomcat 重启脚本")
            install_tomcat_restart(job, project, host, root)

        upload_succeeded = False
        for attempt in range(1, 4):
            try:
                job.emit("    上传（第 %d 次）" % attempt)
                remote_upload(job, project, host, pkg, remote_pkg)
                got = remote_sha256(job, project, host, remote_pkg)
                if got == local_sha:
                    job.emit("    sha256 一致 ✓")
                    upload_succeeded = True
                    break
                job.emit("    ! sha256 不一致：本地 %s / 远端 %s" % (local_sha[:16], got[:16]))
            except JobFailed as e:
                job.emit("    ! 上传失败：%s" % e)
        if not upload_succeeded:
            raise JobFailed("上传校验失败，已中止（未做任何改动）")

        job.emit("==> 远端：备份 → 解压")
        # {root} 是配置里的占位符，必须在发给远端之前替换成真实目录，
        # 否则 shell 会把 {root} 当字面量执行（形如 "root/current/app/app.jar"）。
        start_cmd_host = (start_cmd or "").replace("{root}", root)
        exec_cwd_host = (effective_exec_cwd(project) or "").replace("{root}", root)
        # 停止命令在"替换目录之前"执行（脚本还在旧 app 里）
        stop_cmd_host = "" if is_tomcat_war(project) else effective_stop_cmd(project)
        svc_script = "" if is_tomcat_war(project) else service_script_path(project)

        # war 模式：不在解压阶段执行启动命令（那时 war 还没进 webapps），
        # 等钩子写完 webapps 再统一执行，见下面。
        empty_root = "" if is_tomcat_war(project) else start_cmd_host
        remote_exec(job, project, host, REMOTE_DEPLOY,
                    args=[root, remote_pkg, "1" if dry else "", empty_root, keep,
                          stop_cmd_host, svc_script])

        # war 模式：必须"先把 war 放进 webapps，再重启 Tomcat"，
        # 否则重启时加载的还是旧 war，新版本要等下一次重启才生效。
        if hook_script and not dry:
            job.emit("==> Tomcat：写入 webapps")
            remote_exec(job, project, host, hook_script, args=[root])
            # war 就位后再执行启动命令（重启 Tomcat 加载新 war）
            if start_cmd_host:
                job.emit("==> 重启（应用新 war）")
                remote_exec(job, project, host, REMOTE_SERVICE,
                            args=[root, start_cmd_host, exec_cwd_host])

        # 清理服务器上的临时包
        remote_exec(job, project, host, 'rm -f "$1"', args=[remote_pkg], check=False)

        # 健康门禁：启动脚本退出码 0 只说明"命令跑完了"，服务是否真的可用
        # 要按项目配置再探一次；探不过就回滚，并让这次发布以失败收场。
        if not dry:
            check_health_gate(job, project, host)

    if not dry:
        meta["hosts"] = hosts_of(project)
        meta["pkg"] = os.path.basename(pkg)
        record_history(project, meta, "deploy", job=job)


def runner_deploy(job, project):
    runner_build(job, project, deploy=True, dry=False)


def runner_dryrun(job, project):
    runner_build(job, project, deploy=True, dry=True)


def runner_package(job, project):
    runner_build(job, project, deploy=False)


def restored_backup_ts(job):
    """从远端回滚输出里解析「已还原产物：bak/app/<ts> -> app」，把回滚记录写实。"""
    for line in reversed(getattr(job, "lines", None) or []):
        m = re.search(r"bak/app/([^\s]+)\s*->\s*app", line)
        if m:
            return m.group(1)
    return ""


def job_kv(job, key):
    """从作业输出里取最后一条 KEY=VALUE（远端脚本回给面板的机器可读结果）。"""
    prefix = str(key) + "="
    for line in reversed(getattr(job, "lines", None) or []):
        s = (line or "").strip()
        if s.startswith(prefix):
            return s[len(prefix):].strip()
    return ""


def runner_rollback(job, project, target=""):
    job.emit("==> 回滚 %s%s" % (project["id"], (" 到 " + target) if target else " 到上一版"))
    rr = project["remote_root"]
    stop_cmd = effective_stop_cmd(project)
    webapps = (project.get("tomcat_webapps") or "") if is_tomcat_war(project) else ""
    for host in hosts_of(project):
        job.emit("--- 主机 %s" % host)
        remote_exec(job, project, host, REMOTE_ROLLBACK,
                    args=[rr, target, webapps, stop_cmd])

    # 回滚后重启，否则进程还跑着旧代码
    start_cmd_host = effective_exec_start(project).replace("{root}", rr)
    exec_cwd_host = (effective_exec_cwd(project) or "").replace("{root}", rr)
    if start_cmd_host:
        for host in hosts_of(project):
            job.emit("--- 重启（应用回滚后的版本，%s）" % host)
            remote_exec(job, project, host, REMOTE_SERVICE,
                        args=[rr, start_cmd_host, exec_cwd_host])
    # 回滚记录写清楚三件事：实际恢复的版本号、备份时间戳、目标参数
    rolled_ver = job_kv(job, "ROLLED_VERSION")
    rolled_ts = job_kv(job, "ROLLED_TS") or restored_backup_ts(job)
    record_history(project, {
        "version": rolled_ver or target or "previous",
        "sha256": "-", "commit": "-",
        "target": rolled_ts or target,
    }, "rollback", job=job)

    # 回滚完也探一次：要回滚到的那个版本自己也可能有问题，不探就不知道。
    # 先记账再探——回滚本身确实发生了，不能因为探失败就当没回滚过。
    spec = health_spec(project)
    if not spec["enabled"]:
        job.emit("==> 健康检查已关闭，跳过")
        return
    if not spec["configured"]:
        return
    for host in hosts_of(project):
        job.emit("==> 回滚后健康检查：%s" % spec["label"])
        res = probe_health(project, host, attempts=min(spec["retries"], 10), fresh=True)
        for line in (res.get("raw") or "").splitlines():
            if line.strip():
                job.emit("  " + line.strip())
        if res["ok"]:
            job.emit("✓ 回滚后健康检查通过")
        else:
            job.emit("✗ 回滚后健康检查未通过：%s" % (res.get("detail") or "未知原因"))
            raise JobFailed("回滚后健康检查未通过：%s（需人工介入）"
                            % (res.get("detail") or "未知原因"))


def runner_service(job, project, act):
    # 没有 systemd：start/stop/restart 统一为「执行启动脚本」
    start_cmd = effective_exec_start(project)
    if not start_cmd:
        raise JobFailed("未配置启动命令（项目配置 → 启动命令），无法执行 %s" % act)
    job.emit("==> %s（执行启动脚本）" % act)
    rr = project["remote_root"]
    start_cmd = start_cmd.replace("{root}", rr)
    exec_cwd = (effective_exec_cwd(project) or "").replace("{root}", rr)
    for host in hosts_of(project):
        job.emit("--- 主机 %s" % host)
        remote_exec(job, project, host, REMOTE_SERVICE,
                    args=[rr, start_cmd, exec_cwd])
        # 人工 restart 只探健康、不自动换版本：悄悄回滚会让人以为"重启成功了"。
        spec = health_spec(project)
        if not spec["enabled"]:
            job.emit("==> 健康检查已关闭，跳过")
            continue
        if not spec["configured"]:
            job.emit("==> 健康检查：未配置，跳过")
            continue
        job.emit("==> 健康检查：%s" % spec["label"])
        res = probe_health(project, host, attempts=min(spec["retries"], 10), fresh=True)
        for line in (res.get("raw") or "").splitlines():
            if line.strip():
                job.emit("  " + line.strip())
        if res["ok"]:
            job.emit("✓ 健康检查通过")
        else:
            job.emit("✗ 健康检查未通过：%s" % (res.get("detail") or "未知原因"))
            raise JobFailed("%s 后健康检查未通过：%s"
                            % (act, res.get("detail") or "未知原因"))


# --------------------------------------------------------------------------
# 运行时诊断：采集脚本 + 作业
# --------------------------------------------------------------------------
#
# 目标机只负责「跑命令 + 打标记」，解析和结论全部在面板侧完成。
# 这样服务器不需要 Python / jq，也不会把版本差异带进远端脚本。

REMOTE_DIAG = r"""
set -uo pipefail
PIDFILE="$1"; MATCH="$2"; TOMCAT="$3"; ROOT="$4"
SECONDS_N="$5"; INTERVAL_MS="$6"; DUMPS="$7"; HISTO="$8"; LOG_PATH="$9"

TMPD="$(mktemp -d "${TMPDIR:-/tmp}/panel-diag.XXXXXX" 2>/dev/null || true)"
JSTAT_PID=""
cleanup() {
  [ -n "$JSTAT_PID" ] && kill "$JSTAT_PID" 2>/dev/null || true
  [ -n "$TMPD" ] && rm -rf "$TMPD" 2>/dev/null || true
}
trap 'cleanup; exit 0' TERM INT

TO=""
if command -v timeout >/dev/null 2>&1; then TO="timeout 10"; fi

# ---- 找 PID（优先级：pid 文件 → Tomcat catalina.base → pgrep） ----
PIDS=""
PID_SOURCE=""
if [ -n "$PIDFILE" ] && [ -f "$PIDFILE" ]; then
  PIDS="$(cat "$PIDFILE" 2>/dev/null | tr -cd '0-9\n')"
  PID_SOURCE="pid_file"
fi
if [ -z "$PIDS" ] && [ -n "$TOMCAT" ]; then
  # Tomcat 的 java 命令行很长，-Dcatalina.base= 通常排在长 classpath 之后。
  # ps 默认按终端宽度截断参数（无 tty 时按 80 列），会把末尾的 -Dcatalina.base= 截掉，
  # 于是 grep 不到、误报"找不到 Java 进程"。-ww 关闭截断；下方只保留 exe 指向 java
  # 的候选，顺带滤掉 grep 自己的进程。
  PIDS="$(ps -ww -eo pid=,args= 2>/dev/null | grep -F -- "-Dcatalina.base=$TOMCAT" \
          | awk '{print $1}')"
  if [ -z "$PIDS" ]; then
    # 个别启动脚本只带 -Dcatalina.home=（CATALINA_BASE 默认等于 home）
    PIDS="$(ps -ww -eo pid=,args= 2>/dev/null | grep -F -- "-Dcatalina.home=$TOMCAT" \
            | awk '{print $1}')"
  fi
  PID_SOURCE="tomcat"
fi
if [ -z "$PIDS" ] && [ -n "$MATCH" ]; then
  PIDS="$(pgrep -f -- "$MATCH" 2>/dev/null | grep -vx "$$\|$PPID")"
  PID_SOURCE="match"
fi

# pgrep -f 会把「命令行里带着匹配串的 bash/ssh 自己」也匹配进来；
# 只保留 /proc/<pid>/exe 指向 java 的候选，再判断唯一性。
VALID_PIDS=""
for candidate in $PIDS; do
  candidate_exe="$(readlink -f "/proc/$candidate/exe" 2>/dev/null || true)"
  case "$candidate_exe" in
    *java*) VALID_PIDS="$VALID_PIDS $candidate" ;;
  esac
done
PIDS="$VALID_PIDS"
if [ -z "$PIDS" ]; then
  if [ -n "$TOMCAT" ]; then
    echo "@@ERROR pid_not_found 找不到匹配的 Java 进程：Tomcat 实例 $TOMCAT 可能没在运行，或在用自定义 CATALINA_BASE；可配置 diag_pid_file 指向该实例的 pid 文件"
  else
    echo "@@ERROR pid_not_found 找不到匹配的 Java 进程（检查 diag_pid_file / diag_match）"
  fi
  echo "@@END"
  exit 0
fi
PID_COUNT=0
PID=""
for candidate in $PIDS; do
  PID_COUNT=$((PID_COUNT + 1))
  [ -z "$PID" ] && PID="$candidate"
done
if [ "$PID_COUNT" -gt 1 ]; then
  echo "@@ERROR pid_multiple 匹配到多个 Java 进程（$PID_COUNT 个）：$PIDS"
  echo "@@END"
  exit 0
fi
PID="$(printf '%s' "$PID" | tr -cd '0-9')"
if [ -z "$PID" ] || [ ! -d "/proc/$PID" ]; then
  echo "@@ERROR pid_not_found 找不到可用的 Java 进程（检查 diag_pid_file / diag_match）"
  echo "@@END"
  exit 0
fi
if grep -qE 'docker|kubepods' "/proc/$PID/cgroup" 2>/dev/null; then
  echo "@@ERROR container_detected 进程在容器内，需要 docker exec；当前面板不支持"
  echo "@@END"
  exit 0
fi
EXE="$(readlink -f "/proc/$PID/exe" 2>/dev/null || true)"
case "$EXE" in
  *java*) ;;
  *) echo "@@ERROR pid_not_java 该 PID 不是 java 进程：$PID"; echo "@@END"; exit 0 ;;
esac

echo "@@PID $PID $PID_SOURCE"

# ---- 找这个进程自己的 JDK（机器上可能同时装了 8 和 21） ----
JDK_HOME="$(dirname "$(dirname "$EXE")")"
for _ in 1 2 3; do
  [ -x "$JDK_HOME/bin/jcmd" ] && break
  JDK_HOME="$(dirname "$JDK_HOME")"
done
JCMD=""
[ -x "$JDK_HOME/bin/jcmd" ] && JCMD="$JDK_HOME/bin/jcmd"
[ -z "$JCMD" ] && JCMD="$(command -v jcmd 2>/dev/null || true)"
JSTAT=""
[ -x "$JDK_HOME/bin/jstat" ] && JSTAT="$JDK_HOME/bin/jstat"
[ -z "$JSTAT" ] && JSTAT="$(command -v jstat 2>/dev/null || true)"
JMAP=""
[ -x "$JDK_HOME/bin/jmap" ] && JMAP="$JDK_HOME/bin/jmap"
[ -z "$JMAP" ] && JMAP="$(command -v jmap 2>/dev/null || true)"

JAVA_MAJOR="$(sed -n 's/^JAVA_VERSION="\([0-9][0-9.]*\).*/\1/p' "$JDK_HOME/release" 2>/dev/null | head -n1)"
case "$JAVA_MAJOR" in
  1.8*) JAVA_MAJOR=8 ;;
  1.*)  JAVA_MAJOR="${JAVA_MAJOR#1.}"; JAVA_MAJOR="${JAVA_MAJOR%%.*}" ;;
  *)    JAVA_MAJOR="${JAVA_MAJOR%%.*}" ;;
esac
[ -z "$JAVA_MAJOR" ] && JAVA_MAJOR=0

# 有些 JDK 8 的 rpm 包没有 release 文件；用 jcmd VM.version / java -version 补。
if [ -n "$JCMD" ]; then
  JCMD_VERSION="$($TO "$JCMD" "$PID" VM.version 2>&1 || true)"
  if printf '%s' "$JCMD_VERSION" | grep -qiE 'unable to open|no such|attach|exception|error'; then
    echo "@@ERROR attach_denied jcmd 无法 attach；请用 root 或与应用同用户，或配置 Actuator"
    JCMD_VERSION=""
  fi
  JVER="$(printf '%s\n' "$JCMD_VERSION" | sed -n 's/^[[:space:]]*JDK \([0-9][0-9.]*\).*/\1/p' | head -n1)"
  if [ -n "$JVER" ]; then
    case "$JVER" in
      1.8*) JAVA_MAJOR=8 ;;
      1.*)  JAVA_MAJOR="${JVER#1.}"; JAVA_MAJOR="${JAVA_MAJOR%%.*}" ;;
      *)    JAVA_MAJOR="${JVER%%.*}" ;;
    esac
  fi
fi
if [ "$JAVA_MAJOR" = "0" ] || [ -z "$JAVA_MAJOR" ]; then
  JV="$("$JDK_HOME/bin/java" -version 2>&1 | head -n1)"
  case "$JV" in
    *'1.8.'*) JAVA_MAJOR=8 ;;
    *'version "1.'*) JAVA_MAJOR=8 ;;
    *'version "21.'*) JAVA_MAJOR=21 ;;
    *'version "17.'*) JAVA_MAJOR=17 ;;
    *'version "11.'*) JAVA_MAJOR=11 ;;
  esac
fi
[ -z "$JAVA_MAJOR" ] && JAVA_MAJOR=0
echo "@@JAVA $JAVA_MAJOR $JDK_HOME"

# ---- JRE：没有 jcmd，只能 kill -3 + 应用日志 ----
if [ -z "$JCMD" ]; then
  echo "@@ERROR jre_mode 目标机没有 jcmd（JRE），使用 SIGQUIT 兜底"
  if [ -n "$LOG_PATH" ] && [ -f "$LOG_PATH" ] && [ -r "$LOG_PATH" ]; then
    kill -3 "$PID" 2>/dev/null || true
    sleep 2
    echo "@@SAMPLE 1"
    tail -c 3000000 "$LOG_PATH" 2>/dev/null | awk '/Full thread dump/{show=1} show{print}'
    echo "@@SAMPLE_END"
  else
    echo "@@ERROR jre_no_log 未配置可读的 diag_log_path，拿不到线程栈"
  fi
  echo "@@END"
  exit 0
fi

N=$(( SECONDS_N * 1000 / INTERVAL_MS ))
[ "$N" -lt 1 ] && N=1
if [ -n "$JSTAT" ]; then
  STDBUF=""
  command -v stdbuf >/dev/null 2>&1 && STDBUF="stdbuf -oL"
  $STDBUF "$JSTAT" -gc -t "$PID" "$INTERVAL_MS" "$N" 2>&1 | sed 's/^/@@JSTAT /' &
  JSTAT_PID=$!
else
  echo "@@ERROR jstat_missing 没有 jstat，堆/GC 指标不可用"
fi

i=0
while [ "$i" -lt "$SECONDS_N" ]; do
  i=$((i+1))
  NOW="$(date +%s%3N 2>/dev/null || echo "$(date +%s)000")"
  echo "@@TICK $i $NOW"
  ps -o rss=,vsz=,nlwp= -p "$PID" 2>/dev/null | awk 'NF>=3 {print "@@PS "$1" "$2" "$3}'
  if [ -r "/proc/$PID/status" ]; then
    awk '/^(VmRSS|VmSize|Threads|voluntary_ctxt_switches|nonvoluntary_ctxt_switches):/ {gsub(/ kB/,""); print "@@STAT "$1"="$2}' "/proc/$PID/status" 2>/dev/null
    UT_ST="$(sed 's/^[^)]*) //' "/proc/$PID/stat" 2>/dev/null | awk '{print $12" "$13}')"
    if [ -n "$UT_ST" ]; then
      set -- $UT_ST
      CLK="$(getconf CLK_TCK 2>/dev/null || echo 100)"
      echo "@@STAT utime=$1 stime=$2 clk=$CLK"
    fi
  fi
  FD_USED="$(ls "/proc/$PID/fd" 2>/dev/null | wc -l | tr -d ' ')"
  FD_LIMIT="$(awk '/Max open files/ {print $4}' "/proc/$PID/limits" 2>/dev/null)"
  echo "@@FD ${FD_USED:-0} ${FD_LIMIT:-0}"

  take=0
  if [ "$DUMPS" -le 1 ] && [ "$i" -eq 1 ]; then take=1; fi
  if [ "$DUMPS" -ge 2 ] && { [ "$i" -eq 1 ] || [ "$i" -eq "$SECONDS_N" ]; }; then take=1; fi
  if [ "$DUMPS" -ge 3 ] && [ "$i" -eq $((SECONDS_N / 2)) ]; then take=1; fi
  if [ "$take" -eq 1 ]; then
    echo "@@SAMPLE $i"
    $TO "$JCMD" "$PID" Thread.print -l 2>&1 || true
    echo "@@SAMPLE_END"
  fi
  sleep "$(awk -v ms="$INTERVAL_MS" 'BEGIN { printf "%.3f", ms / 1000 }')"
done
if [ -n "$JSTAT_PID" ]; then wait "$JSTAT_PID" 2>/dev/null || true; fi
JSTAT_PID=""

echo "@@HEAP"
$TO "$JCMD" "$PID" GC.heap_info 2>&1 || true
echo "@@FLAGS"
$TO "$JCMD" "$PID" VM.flags 2>&1 || true
echo "@@CMDLINE"
$TO "$JCMD" "$PID" VM.command_line 2>&1 || true

if [ "$HISTO" = "live" ]; then
  echo "@@HISTO"
  $TO "$JCMD" "$PID" GC.class_histogram 2>&1 | head -n 60
elif [ "$HISTO" = "quick" ]; then
  if [ -n "$JMAP" ]; then
    echo "@@HISTO"
    $TO "$JMAP" -histo "$PID" 2>&1 | head -n 60
  else
    echo "@@ERROR histo_missing 没有 jmap，类直方图不可用"
  fi
fi

echo "@@TOP"
ps -L -o tid=,pcpu= -p "$PID" 2>/dev/null | sort -k2 -nr \
  | head -n 10 | awk 'NF>=2 {print "@@TOPLINE "$1" "$2}'

CORES="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 0)"
read -r L1 L5 L15 _ < /proc/loadavg 2>/dev/null || { L1=0; L5=0; L15=0; }
MEM_TOTAL="$(awk '/^MemTotal:/ {print int($2/1024)}' /proc/meminfo 2>/dev/null)"
MEM_AVAIL="$(awk '/^MemAvailable:/ {print int($2/1024)}' /proc/meminfo 2>/dev/null)"
SWAP_USED="$(free -m 2>/dev/null | awk '/^Swap:/ {print $3}')"
DF_LINE="$(df -Pk "$ROOT" 2>/dev/null | tail -n1)"
D_TOTAL="$(echo "$DF_LINE" | awk '{print $2}')"
D_USED="$(echo "$DF_LINE" | awk '{print $3}')"
echo "@@SYS cores=${CORES:-0} load1=${L1:-0} load5=${L5:-0} load15=${L15:-0} mem_total_mb=${MEM_TOTAL:-0} mem_available_mb=${MEM_AVAIL:-0} swap_used_mb=${SWAP_USED:-0} disk_total_kb=${D_TOTAL:-0} disk_used_kb=${D_USED:-0}"
echo "@@END"
"""


def validate_diag_opts(project, body):
    """校验前端传来的诊断参数，返回规范化后的 opts。"""
    cfg = diagnostics_cfg()
    if not as_flag(cfg.get("enabled"), True):
        raise ValueError("运行时诊断已关闭（projects.json → diagnostics.enabled）")
    body = body or {}

    def int_opt(key, default, low, high, label):
        try:
            value = int(body.get(key, default))
        except (TypeError, ValueError):
            raise ValueError("%s 必须是整数" % label)
        return max(low, min(high, value))

    max_seconds = int(cfg.get("max_seconds") or 60)
    seconds = int_opt("seconds", 15, 5, max(5, max_seconds), "采样时长")
    interval = int_opt("interval_ms", 1000, 500, 5000, "采样间隔")
    dumps = int_opt("dumps", 2, 1, 3, "线程栈次数")
    histo = str(body.get("histo") or "quick").strip().lower()
    if histo not in ("off", "quick", "live"):
        raise ValueError("直方图模式只能是 off / quick / live")
    host = str(body.get("host") or "").strip()
    hosts = hosts_of(project)
    if host and host not in hosts:
        raise ValueError("主机不在项目配置里：%s" % host)
    if not host:
        host = hosts[0] if hosts else ""
    if not host:
        raise ValueError("项目没有配置目标主机")
    return {
        "seconds": seconds,
        "interval_ms": interval,
        "dumps": dumps,
        "histo": histo,
        "host": host,
    }


def run_remote_stream(job, project, host, script, args, on_line):
    """和 remote_exec 类似，但把输出交给回调，不直接写进作业日志。"""
    args = [str(a) for a in args]
    if is_local(project):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False, encoding="utf-8")
        try:
            tmp.write(script)
            tmp.close()
            return job.run([bash(), tmp.name] + args, env=local_env(project),
                           on_line=on_line, echo=False)
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
    cmd = "bash -s -- " + " ".join(shlex.quote(a) for a in args)
    return job.run(ssh_prefix(project, host) + [cmd],
                   stdin_bytes=script.encode("utf-8"),
                   on_line=on_line, echo=False)


def runner_diagnose(job, project):
    opts = getattr(job, "diag_opts", {}) or {}
    seconds = int(opts.get("seconds") or 15)
    interval = int(opts.get("interval_ms") or 1000)
    dumps = int(opts.get("dumps") or 2)
    histo = str(opts.get("histo") or "quick")
    hosts = hosts_of(project)
    host = opts.get("host") or (hosts[0] if hosts else "")
    if not host:
        raise JobFailed("项目没有配置目标主机")

    root = project.get("remote_root") or ""
    pid_file = (project.get("diag_pid_file") or "").replace("{root}", root)
    match = project.get("diag_match") or project.get("health_process") or ""
    tomcat = project.get("tomcat_home") if project.get("deploy_mode") == "tomcat" else ""
    log_path = (project.get("diag_log_path") or "").replace("{root}", root)
    packages = project.get("stack_packages") or ""
    if isinstance(packages, str):
        packages = [item.strip() for item in packages.split(",") if item.strip()]

    meta = {
        "job": job.id,
        "project": project.get("id", ""),
        "host": host,
        "started": bj_str(job.started),
        "ended": "",
        "duration": None,
        "seconds": seconds,
        "interval_ms": interval,
        "histo": histo,
        "remote_root": root,
        "stack_packages": packages,
    }
    previous = latest_diag_report(project.get("id", ""), exclude_jid=job.id, host=host)
    builder = diagnostics.ReportBuilder(meta, previous=previous)

    job.emit("==> 性能诊断：%s @ %s" % (project.get("name") or project.get("id"), host))
    job.emit("    窗口 %ss，间隔 %sms，线程栈 %s 次，直方图 %s" % (seconds, interval, dumps, histo))

    def on_line(line):
        builder.feed(line)
        if line.startswith("@@TICK "):
            parts = line.split()
            try:
                index = int(parts[1])
            except (IndexError, ValueError):
                index = 0
            if index == 1 or index % 5 == 0 or index == seconds:
                job.emit("    采样 %d/%d" % (index, seconds))
            with DIAG_LOCK:
                DIAG[job.id] = builder.snapshot()
        elif line.startswith("@@SAMPLE "):
            job.emit("    线程栈 %s" % line.split(" ", 1)[-1])
        elif line.startswith("@@ERROR "):
            job.emit("    ! " + line.split(" ", 1)[-1])

    run_error = ""
    try:
        run_remote_stream(
            job, project, host, REMOTE_DIAG,
            [pid_file, match, tomcat, root, seconds, interval, dumps, histo, log_path],
            on_line,
        )
    except Exception as exc:
        run_error = str(exc)
        builder.error = run_error
        job.emit("✗ 采集失败：%s" % run_error)

    ended = time.time()
    report = builder.finish()
    report["ended"] = bj_str(ended)
    report["duration"] = round(max(0.0, ended - job.started), 1)
    job.diag_raw_stack = builder.raw_stack
    job.diag_raw_jstat = builder.raw_jstat
    job.diag_raw_histo = builder.raw_histo
    save_diag_report(job, project, host, report)
    with DIAG_LOCK:
        DIAG[job.id] = report

    fatal_codes = ("pid_not_found", "pid_multiple", "container_detected", "pid_not_java")
    fatal = any(item.get("code") in fatal_codes for item in report.get("errors") or [])
    if run_error:
        raise JobFailed(run_error)
    if fatal:
        raise JobFailed(report.get("error") or "诊断失败")
    summary, severity = _diag_summary(report)
    job.emit("✓ 诊断完成：%s" % summary)
    if severity in ("critical", "warning"):
        job.emit("    级别：%s，详见报告" % severity)


# --------------------------------------------------------------------------
# 健康检查
# --------------------------------------------------------------------------
#
# 面板要回答两个问题：
#   1) 发布之后服务到底活没活？（不活就自动回滚，不让"退出码 0"骗人）
#   2) 平时页面上这个项目健康吗？（非 web 项目没有 /health，得能自己定义）
#
# 所以检查方式做成可选的四种，配置存在项目里（health_method）：
#   http / cmd / port / process —— 非 web 项目用后三种里的任意一种。
# 另外有 health_enabled 总开关：关掉的项目一律不探测、不做发布门禁。

HEALTH = {}          # "项目id@主机" -> 最近一次探测结果（只在内存里，不写进 projects.json）
HEALTH_LOCK = threading.Lock()
HEALTH_CACHE_SECONDS = 15


def health_spec(project):
    """把项目里的健康检查配置整理成一份可直接下发的规格。"""
    method = str(project.get("health_method") or "http").strip().lower()
    if method not in HEALTH_METHODS:
        method = "http"
    url = str(project.get("health_url") or "").strip()
    cmd = str(project.get("health_cmd") or "").strip()
    proc = str(project.get("health_process") or "").strip()
    try:
        port = int(project.get("health_port") or 0)
    except (TypeError, ValueError):
        port = 0
    if not port and method == "port":
        try:
            port = int(project.get("port") or 0)
        except (TypeError, ValueError):
            port = 0
    try:
        retries = int(project.get("health_retries") or 30)
    except (TypeError, ValueError):
        retries = 30
    try:
        interval = int(project.get("health_interval") or 2)
    except (TypeError, ValueError):
        interval = 2
    retries = max(1, min(retries, 120))
    interval = max(0, min(interval, 60))
    configured = {
        "http": bool(url),
        "cmd": bool(cmd),
        "port": bool(port),
        "process": bool(proc),
    }[method]
    return {
        "method": method,
        "label": HEALTH_METHOD_LABELS[method],
        "enabled": as_flag(project.get("health_enabled"), True),
        "url": url,
        "cmd": cmd,
        "port": port,
        "process": proc,
        "target": str(port) if port else "",
        "retries": retries,
        "interval": interval,
        "gate": as_flag(project.get("health_gate"), True),
        "configured": configured,
    }


def health_script(spec):
    """健康探测脚本 = 变量前缀 + 模板。

    命令和进程关键字放在脚本正文里（而不是命令行参数）：否则执行探测的
    bash 自己就会命中 `pgrep -f <关键字>`，进程检查永远"健康"。
    """
    prelude = "HEALTH_CMD=%s\nHEALTH_PROC=%s\n" % (
        shlex.quote(spec.get("cmd") or ""),
        shlex.quote(spec.get("process") or ""),
    )
    return prelude + REMOTE_HEALTH


def probe_health(project, host=None, attempts=1, fresh=True):
    """在目标机上探一次健康状态。

    attempts=1 供页面/接口用（要快）；发布门禁用项目配置的重试次数（等它起稳）。
    """
    spec = health_spec(project)
    host = host or (hosts_of(project)[0] if hosts_of(project) else "")
    if not spec["enabled"]:
        # 开关关掉就完全不碰目标机：不缓存、不写 HEALTH，避免旧结果被当成现状。
        return {
            "ok": False,
            "state": "disabled",
            "method": spec["method"],
            "method_label": spec["label"],
            "host": host,
            "detail": "健康检查已关闭（项目配置 → 发布与健康检查）",
        }
    key = "%s@%s" % (project.get("id"), host)
    now = time.time()
    if not fresh:
        with HEALTH_LOCK:
            cached = HEALTH.get(key)
        if cached and (now - cached.get("_ts", 0)) < HEALTH_CACHE_SECONDS:
            return {k: v for k, v in cached.items() if k != "_ts"}

    started = time.time()
    if not spec["configured"]:
        result = {
            "ok": False,
            "state": "unconfigured",
            "method": spec["method"],
            "method_label": spec["label"],
            "host": host,
            "detail": "未配置健康检查（项目配置 → 发布与健康检查）",
        }
    else:
        tries = max(1, min(int(attempts or 1), spec["retries"]))
        args = [project.get("remote_root") or "", spec["method"], spec["url"],
                spec["target"], tries, spec["interval"]]
        timeout = tries * (spec["interval"] + 8) + 30
        try:
            rc, out = run_remote_capture(None, project, host, health_script(spec),
                                         args=args, timeout=timeout)
        except Exception as e:                      # ssh 断了、超时等等
            rc, out = 1, "远端执行失败：%s" % e

        kv, reasons = {}, []
        for line in (out or "").splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("HEALTH_") and "=" in s:
                k, v = s.split("=", 1)
                kv[k.strip()] = v.strip()
            else:
                reasons.append(s)
        state = "healthy" if kv.get("HEALTH_STATE") == "healthy" else (
            "unhealthy" if kv.get("HEALTH_STATE") == "unhealthy" else "error")
        detail = reasons[-1] if reasons else ""
        if not detail:
            detail = (out or "").strip().splitlines()[-1] if (out or "").strip() else "健康检查没有输出"
        result = {
            "ok": state == "healthy",
            "state": state,
            "method": kv.get("HEALTH_METHOD") or spec["method"],
            "method_label": spec["label"],
            "host": host,
            "attempt": int(kv.get("HEALTH_ATTEMPT") or 0) or None,
            "attempts": tries,
            "detail": detail[:300],
            "latency_ms": int((time.time() - started) * 1000),
            "checked_at": now_str(),
            "raw": out,
        }

    with HEALTH_LOCK:
        record = dict(result)
        record["_ts"] = time.time()
        HEALTH[key] = record
    return result


def last_health(project_id, hosts=None):
    """这个项目最近一次探测结果（任一台主机），给页面首屏用。"""
    with HEALTH_LOCK:
        items = [(k, v) for k, v in HEALTH.items()
                 if k.startswith(str(project_id) + "@")]
    if not items:
        return None
    order = list(hosts or [])
    def rank(kv):
        host = kv[0].split("@", 1)[1]
        return (order.index(host) if host in order else len(order), -kv[1].get("_ts", 0))
    items.sort(key=rank)
    return {k: v for k, v in items[0][1].items() if k != "_ts"}


def rollback_host(job, project, host):
    """把一台主机退回上一个版本并重启（健康检查失败时用）。"""
    root = project["remote_root"]
    webapps = (project.get("tomcat_webapps") or "") if is_tomcat_war(project) else ""
    stop_cmd = effective_stop_cmd(project)
    remote_exec(job, project, host, REMOTE_ROLLBACK, args=[root, "", webapps, stop_cmd])
    start_cmd = effective_exec_start(project).replace("{root}", root)
    exec_cwd = (effective_exec_cwd(project) or "").replace("{root}", root)
    if start_cmd:
        remote_exec(job, project, host, REMOTE_SERVICE, args=[root, start_cmd, exec_cwd])


def check_health_gate(job, project, host):
    """发布后的健康门禁：不健康就回滚，并让整个发布以失败结束。

    这是"发布成功 = 启动脚本退出码 0"之外的第二道判断 —— 进程能起来、
    脚本能返回 0，不代表服务真的可用（端口没监听、健康接口 500 都很常见）。
    """
    spec = health_spec(project)
    if not spec["enabled"]:
        job.emit("==> 健康检查已关闭，跳过（项目配置 → 发布与健康检查）")
        return None
    if not spec["configured"]:
        job.emit("==> 健康检查：未配置，跳过（项目配置 → 发布与健康检查）")
        return None
    job.emit("==> 健康检查：%s（最多 %d 次 / 间隔 %ds）"
             % (spec["label"], spec["retries"], spec["interval"]))
    res = probe_health(project, host, attempts=spec["retries"], fresh=True)
    for line in (res.get("raw") or "").splitlines():
        if line.strip():
            job.emit("  " + line.strip())
    if res["ok"]:
        job.emit("✓ 健康检查通过（第 %s 次，%d ms）"
                 % (res.get("attempt") or 1, res.get("latency_ms") or 0))
        return res

    job.emit("✗ 健康检查未通过：%s" % (res.get("detail") or "未知原因"))
    if not spec["gate"]:
        job.emit("  ! 健康门禁已关闭（health_gate=false），继续发布，请自行确认服务状态")
        return res

    job.emit("==> 健康检查失败，回滚到上一个版本")
    try:
        rollback_host(job, project, host)
    except JobFailed as e:
        raise JobFailed("健康检查未通过（%s），且回滚失败：%s（需人工介入）"
                        % (res.get("detail") or "", e))

    after = probe_health(project, host, attempts=min(spec["retries"], 10), fresh=True)
    for line in (after.get("raw") or "").splitlines():
        if line.strip():
            job.emit("  " + line.strip())
    if after["ok"]:
        job.emit("  回滚后健康检查通过，已恢复到上一个可用版本")
        raise JobFailed("健康检查未通过（%s），已自动回滚到上一个版本"
                        % (res.get("detail") or "未知原因"))
    job.emit("  回滚后依然不健康：服务可能整体不可用")
    raise JobFailed("健康检查未通过（%s），回滚后仍不健康，需人工介入"
                    % (res.get("detail") or "未知原因"))


def runner_history(job, project):
    for host in hosts_of(project):
        job.emit("===== 主机 %s" % host)
        rc, out = run_remote_capture(job, project, host, REMOTE_HISTORY,
                                     args=[project["remote_root"]])
        for line in out.splitlines():
            job.emit("  " + line)


# --------------------------------------------------------------------------
# 状态查询（同步，供页面轮询）
# --------------------------------------------------------------------------

def project_status(project, host=None):
    host = host or hosts_of(project)[0]
    try:
        rc, out = run_remote_capture(None, project, host, REMOTE_STATUS,
                                     args=[project["remote_root"]])
    except Exception as e:
        return {"ok": False, "error": str(e), "host": host}
    data = {"ok": rc == 0, "host": host, "raw": out}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            data[k.strip().lower()] = v.strip()
    data["versions"] = [v for v in (data.get("versions") or "").split(",") if v]
    if rc != 0:
        data["error"] = out.strip().splitlines()[-1] if out.strip() else "状态查询失败"
    return data


# --------------------------------------------------------------------------
# 历史记录
# --------------------------------------------------------------------------

HIST_LOCK = threading.Lock()


def history_path():
    return os.path.join(data_dir(), "history.jsonl")


def pkg_info(project_id, version, recorded=""):
    """产物包还在不在 data/pkg 里 —— 构建详情要回答"这个版本还能不能找到包"。"""
    name = recorded or ("%s-%s.tar.gz" % (project_id or "", version or ""))
    if not recorded and (not version or version == "previous"):
        return {"pkg": "", "pkg_size": 0, "pkg_exists": False}
    path = os.path.join(data_dir(), "pkg", name)
    try:
        return {"pkg": name, "pkg_size": os.path.getsize(path), "pkg_exists": True}
    except OSError:
        return {"pkg": name, "pkg_size": 0, "pkg_exists": False}


def record_history(project, meta, action, job=None):
    rec = {
        "time": now_str(),
        "project": project["id"],
        "action": action,
        "version": meta.get("version"),
        "commit": meta.get("commit"),
        "sha256": meta.get("sha256"),
        "content_sha": meta.get("content_sha"),
        "target": meta.get("target") or "",       # 回滚目标备份时间戳
        "hosts": meta.get("hosts") or hosts_of(project),
        "job": (job.id if job is not None else ""),
        "duration": None,
    }
    if job is not None and job.started and job.ended:
        rec["duration"] = round(job.ended - job.started, 1)
    rec.update(pkg_info(project["id"], rec.get("version"), meta.get("pkg") or ""))
    with HIST_LOCK:
        with open(history_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    project["last_deploy"] = rec
    with CFG_LOCK:
        try:
            save_config()
        except Exception:
            pass
    return rec


def recent_history(limit=50):
    path = history_path()
    if not os.path.isfile(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        lines = f.readlines()[-limit:]
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return list(reversed(out))


def enrich_history(rec):
    """补齐字段：老记录没有 job / duration / pkg，前端按同一套字段渲染。"""
    q = dict(rec)
    q.setdefault("job", "")
    q.setdefault("duration", None)
    q.setdefault("target", "")
    q.setdefault("action", "deploy")
    q.setdefault("hosts", [])
    q.setdefault("version_inferred", False)
    info = pkg_info(q.get("project"), q.get("version"), q.get("pkg") or "")
    q.update(info)
    # 这次作业的完整输出还在不在 data/logs/ 里（详情页据此决定「查看日志」能不能点）
    jid = q.get("job") or ""
    q["log_exists"] = bool(jid) and os.path.isfile(job_log_path(jid))
    return q


def infer_rollback_versions(items):
    """给老的回滚记录补版本号。

    早期版本只写了 version=previous，没有记录回滚到哪一版。面板自己的发布流水是完整的：
    每次发布前都会把当时的 app 备份一份，所以从旧到新回放——
      deploy    → 先把当前 live 压进备份栈，再更新 live
      rollback  → 弹栈（默认回到上一份备份）
    就能还原出当时实际恢复的版本。标 version_inferred=True，前端会注明「推断」。
    """
    state = {}
    for rec in reversed(items):          # items 最新在前 → 从旧到新回放
        pid = rec.get("project") or ""
        st = state.setdefault(pid, {"live": "", "backups": []})
        act = rec.get("action") or "deploy"
        ver = rec.get("version") or ""
        if act == "deploy":
            if st["live"]:
                st["backups"].append(st["live"])
            st["live"] = ver
        elif act == "rollback":
            if (not ver or ver == "previous") and st["backups"]:
                rec["version"] = st["backups"][-1]
                rec["version_inferred"] = True
                ver = rec["version"]
            if ver and ver != "previous":
                st["live"] = ver
    return items


def history_report(project_id=None, limit=100):
    """历史记录查询：按项目过滤 + 截断，同时给出每个项目的总条数。

    返回 (items, total, counts)：
      items   最新在前、已补齐字段的记录
      total   当前筛选条件下的总条数（不受 limit 截断）
      counts  每个项目的历史条数，供卡片显示「历史版本 N 条」
    """
    all_items = recent_history(10000)
    # 先在全量流水上回放，老回滚记录才能补出「回滚到哪一版」
    infer_rollback_versions(all_items)
    counts = {}
    for h in all_items:
        pid = h.get("project") or ""
        if pid:
            counts[pid] = counts.get(pid, 0) + 1
    if project_id:
        all_items = [h for h in all_items if h.get("project") == project_id]
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 100
    limit = max(1, min(limit, 2000))
    items = [enrich_history(h) for h in all_items[:limit]]
    return items, len(all_items), counts


# --------------------------------------------------------------------------
# 记录保留（定时清理）
# --------------------------------------------------------------------------
#
# 面板会一直往磁盘写两样东西：data/logs/ 下的作业日志、data/history.jsonl 里的
# 发布/回滚记录。它们只对"最近出过什么事"有用，留太久纯占地方。
# 默认只留最近 7 天：
#   * 面板启动时清一次；
#   * 之后每 6 小时清一次（数据量小，不需要 cron）；
#   * 手动「立即清理」走 POST /api/maintenance/prune。
# 天数写在 projects.json 的 retention.days，0 = 关掉自动清理。

RETENTION_DAYS = 7
RETENTION_INTERVAL = 6 * 3600


def retention_days():
    """保留天数：0 = 不清理；非法值退回默认 7 天。"""
    raw = (CFG.get("retention") or {}).get("days", RETENTION_DAYS)
    try:
        days = int(raw)
    except (TypeError, ValueError):
        days = RETENTION_DAYS
    if days < 0:
        days = RETENTION_DAYS
    return min(days, 3650)


def _retention_int(key, default, upper):
    raw = (CFG.get("retention") or {}).get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    if value < 0:
        return default
    return min(value, upper)


def retention_pkg_days():
    """构建包按天保留（0 = 不按天数删）。"""
    return _retention_int("keep_pkg_days", RETENTION_DAYS, 3650)


def retention_pkg_copies():
    """每个项目至少保留最近几个构建包（0 = 不保底）。"""
    return _retention_int("keep_pkg_copies", 3, 100)


def prune_old_logs(days=None, now=None):
    """删掉超过保留期的作业日志（.log 与配套 .json）。返回删掉的作业条数。"""
    days = retention_days() if days is None else days
    if days <= 0:
        return 0
    cutoff = (now or time.time()) - days * 86400
    d = logs_dir()
    try:
        names = os.listdir(d)
    except OSError:
        return 0

    removed = 0
    for name in names:
        if not name.endswith(".log"):
            continue
        path = os.path.join(d, name)
        try:
            if os.path.getmtime(path) >= cutoff:
                continue
        except OSError:
            continue
        for victim in (path, path[:-4] + ".json"):
            try:
                os.remove(victim)
            except OSError:
                pass
        removed += 1
    return removed


def parse_history_time(value):
    """历史记录里的 time 是北京时间 'YYYY-MM-DD HH:MM:SS'。"""
    try:
        return datetime.datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


# 构建包文件名：<项目>-<版本>.tar.gz，版本是 YYYYMMDD-HHMMSS-<7~40 位标识>
PKG_RE = re.compile(r"^(?P<pid>[a-z][a-z0-9-]*)-(?P<ver>\d{8}-\d{6}-[0-9A-Za-z]{7,40})\.tar\.gz$")


def pkg_project_of(name):
    """从「<项目>-<版本>.tar.gz」里取项目 id；认不出来返回空（这种包一律不碰）。"""
    m = PKG_RE.match(name or "")
    return m.group("pid") if m else ""


def prune_pkg(days=None, keep_copies=None, now=None):
    """清旧构建包：超过 keep_pkg_days 天的删掉，但每个项目至少留最近 keep_copies 个。

    为什么是"天数 + 保底个数"两条：
      * 只按天数：一天连发 10 次，这 10 个 120MB 的包一个都删不掉；
      * 只按个数：很久没发的项目，最后一个历史包也会被删掉。
    两个旋钮都为 0 = 不动构建包。返回删掉的包数。
    """
    days = retention_pkg_days() if days is None else days
    keep = retention_pkg_copies() if keep_copies is None else keep_copies
    if days <= 0 and keep <= 0:
        return 0

    d = os.path.join(data_dir(), "pkg")
    try:
        names = [n for n in os.listdir(d) if n.endswith(".tar.gz")]
    except OSError:
        return 0

    cutoff = (now or time.time()) - days * 86400
    groups = {}
    for name in names:
        pid = pkg_project_of(name)
        if not pid:
            continue                      # 手工放进来的包不碰
        path = os.path.join(d, name)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        groups.setdefault(pid, []).append((mtime, path))

    removed = 0
    for _pid, items in groups.items():
        items.sort(key=lambda x: x[0], reverse=True)   # 新的在前
        for mtime, path in items[max(0, keep):]:       # 前 keep 个永远保留
            if days > 0 and mtime >= cutoff:
                continue
            try:
                os.remove(path)
                removed += 1
            except OSError:
                pass
    return removed

def prune_history(days=None, now=None):
    """history.jsonl 只保留最近 N 天。返回 (保留条数, 删掉条数)。

    解析不出时间的记录（手改过 / 格式不对）一律保留：宁可多留一条，
    也不要把"查不到时间"的记录静默删掉。
    """
    days = retention_days() if days is None else days
    path = history_path()
    if days <= 0 or not os.path.isfile(path):
        return (0, 0)

    cutoff = datetime.datetime.fromtimestamp(
        (now or time.time()) - days * 86400, BJ_TZ).replace(tzinfo=None)
    removed = 0
    with HIST_LOCK:                      # 和 record_history 的追加互斥，别丢新记录
        try:
            with open(path, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return (0, 0)

        kept = []
        for line in lines:
            s = line.rstrip("\n")
            if not s.strip():
                continue
            try:
                rec = json.loads(s)
            except ValueError:
                kept.append(s + "\n")    # 坏行原样留着，交给人判断
                continue
            stamp = parse_history_time(rec.get("time")) if isinstance(rec, dict) else None
            if stamp is not None and stamp < cutoff:
                removed += 1
                continue
            kept.append(s + "\n")

        if removed:
            tmp = path + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    f.writelines(kept)
                os.replace(tmp, path)
            except OSError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                return (len(lines), 0)
    return (len(kept), removed)


def prune_diag(days=None):
    """清理诊断报告：按天 + 每项目保底 report_keep 份。返回删除数量。"""
    days = retention_days() if days is None else days
    if days <= 0:
        return 0
    keep = max(1, int(diagnostics_cfg().get("report_keep") or 20))
    root = diag_root()
    cutoff = time.time() - days * 86400
    groups = {}
    try:
        names = os.listdir(root)
    except OSError:
        return 0
    for name in names:
        if not DIAG_JID_RE.match(name):
            continue
        path = os.path.join(root, name)
        if not os.path.isdir(path):
            continue
        meta = read_diag_meta(name)
        if not meta:
            continue
        stamp = 0.0
        started = meta.get("started") or ""
        if started:
            try:
                stamp = datetime.datetime.strptime(
                    started, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BJ_TZ).timestamp()
            except ValueError:
                stamp = 0.0
        if not stamp:
            try:
                stamp = os.path.getmtime(path)
            except OSError:
                stamp = 0.0
        groups.setdefault(meta.get("project") or "", []).append((stamp, path))
    removed = 0
    for entries in groups.values():
        entries.sort(key=lambda item: item[0], reverse=True)
        for index, (stamp, path) in enumerate(entries):
            if index < keep and stamp >= cutoff:
                continue
            shutil.rmtree(path, ignore_errors=True)
            removed += 1
    return removed


def prune_expired(days=None):
    """清一次过期记录，返回 {"days","logs","history","history_kept","pkg"}。"""
    days = retention_days() if days is None else days
    result = {"days": days, "logs": 0, "history": 0, "history_kept": 0, "pkg": 0}
    if days > 0:
        result["logs"] = prune_old_logs(days)
        kept, removed = prune_history(days)
        result["history"] = removed
        result["history_kept"] = kept
        try:
            prune_diag(days)
        except Exception:
            traceback.print_exc()
    # 构建包的保留规则独立（按天 + 每项目保底个数），即使日志/历史关掉也照常生效
    result["pkg"] = prune_pkg()
    return result


def start_retention_worker(interval=RETENTION_INTERVAL):
    """先同步清一次（这样启动日志顺序正常），再起后台线程每 interval 秒清一次。"""
    try:
        got = prune_expired()
        if got["days"] <= 0 and retention_pkg_days() <= 0 and retention_pkg_copies() <= 0:
            print("  记录保留：已关闭（retention 全为 0）", flush=True)
        else:
            print("  记录保留：日志/历史 %d 天（清日志 %d、历史 %d）、构建包 %d 天且每项目至少 %d 个（清包 %d）"
                  % (got["days"], got["logs"], got["history"],
                     retention_pkg_days(), retention_pkg_copies(), got["pkg"]), flush=True)
    except Exception:
        traceback.print_exc()

    def loop():
        while True:
            time.sleep(max(60, int(interval)))
            try:
                got = prune_expired()
                if got["logs"] or got["history"] or got["pkg"]:
                    print("[retention] 清理了 %d 个作业日志、%d 条历史记录、%d 个构建包"
                          % (got["logs"], got["history"], got["pkg"]), flush=True)
            except Exception:
                traceback.print_exc()

    thread = threading.Thread(target=loop, name="panel-retention", daemon=True)
    thread.start()
    return thread


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

ACTIONS = {
    "deploy":    ("发布", lambda j, p: runner_deploy(j, p)),
    "dryrun":    ("演练", lambda j, p: runner_dryrun(j, p)),
    "package":   ("仅打包", lambda j, p: runner_package(j, p)),
    "rollback":  ("回滚", lambda j, p: runner_rollback(j, p, getattr(j, "rollback_target", ""))),
    "restart":   ("执行脚本", lambda j, p: runner_service(j, p, "restart")),
    "history":   ("历史", lambda j, p: runner_history(j, p)),
    "diag":      ("性能诊断", lambda j, p: runner_diagnose(j, p)),
}


class Handler(BaseHTTPRequestHandler):
    server_version = "deploy-panel/1.0"
    protocol_version = "HTTP/1.1"

    # ---- 基础 -------------------------------------------------------
    def log_message(self, fmt, *args):
        if os.environ.get("PANEL_DEBUG"):
            sys.stderr.write("[%s] %s\n" % (now_str(), fmt % args))

    def handle(self):
        """浏览器/终端中途断开是常态（关标签页、curl 超时），不该打一整段 traceback。"""
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass

    def _send(self, code, body=b"", ctype="text/plain; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def _auth_ok(self, qs):
        token = (CFG.get("server") or {}).get("token") or ""
        if not token:
            return True
        got = self.headers.get("X-Panel-Token") or (qs.get("token") or [""])[0]
        return got == token

    def handle_one_request(self):
        # 一个连接上会连续处理多个请求：每个请求都要重置 body 缓存，
        # 否则第二个请求会读到第一个的 body，自己真正的请求体留在 socket 里
        # → 下一个请求行被污染（Unsupported method / 501）。
        self._body_raw = None
        return super().handle_one_request()

    def _read_body(self):
        """把请求体读干净并缓存。

        HTTP/1.1 是长连接：只要请求体没被读走，它就会留在 socket 里，
        被当成"下一个请求的请求行"——表现为 `Unsupported method ('{}GET')`、
        或者下一个请求莫名 404/乱掉。所以**每个** POST 都要先读完体，
        哪怕这次路由根本用不到它。
        """
        if getattr(self, "_body_raw", None) is None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                length = 0
            self._body_raw = self.rfile.read(length) if length > 0 else b""
        return self._body_raw

    def _body_json(self):
        raw = self._read_body()
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("请求体不是合法 JSON")

    # ---- 路由 -------------------------------------------------------
    def do_GET(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        qs = parse_qs(u.query)

        if path.startswith("/api/"):
            if not self._auth_ok(qs):
                return self._json({"error": "unauthorized"}, 401)
            return self.route_get(path, qs)

        if path == "/" or path == "":
            return self.serve_static("index.html")
        if path.startswith("/static/"):
            return self.serve_static(path[len("/static/"):])
        return self._send(404, "not found")

    def do_HEAD(self):
        return self.do_GET()

    def do_POST(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        qs = parse_qs(u.query)
        self._read_body()          # 先读干净，否则长连接会被残留的 body 污染
        if not self._auth_ok(qs):
            return self._json({"error": "unauthorized"}, 401)
        try:
            return self.route_post(path, qs)
        except ValueError as e:
            return self._json({"error": str(e)}, 400)
        except RuntimeError as e:
            return self._json({"error": str(e)}, 409)

    def do_DELETE(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        qs = parse_qs(u.query)
        if not self._auth_ok(qs):
            return self._json({"error": "unauthorized"}, 401)
        # 删密钥：被项目引用时拒绝，避免项目静默失去凭据
        m = re.match(r"^/api/keys/([^/]+)$", path)
        if m:
            kid = m.group(1)
            k = find_key(kid)
            if not k:
                return self._json({"error": "密钥不存在"}, 404)
            used = key_status(k)["used_by"]
            if used:
                return self._json({
                    "error": "密钥 %s 正被以下项目使用：%s。请先改掉这些项目的密钥引用。"
                             % (kid, ", ".join(used))
                }, 409)
            with CFG_LOCK:
                CFG["ssh_keys"] = [x for x in ssh_keys() if x.get("id") != kid]
                save_config()
            return self._json({"ok": True})
        m = re.match(r"^/api/projects/([^/]+)$", path)
        if not m:
            return self._json({"error": "not found"}, 404)
        pid = m.group(1)
        with CFG_LOCK:
            CFG["projects"] = [p for p in CFG["projects"] if p["id"] != pid]
            save_config()
        return self._json({"ok": True})

    # ---- 静态文件 ---------------------------------------------------
    def serve_static(self, rel):
        target = os.path.abspath(os.path.join(STATIC_DIR, rel))
        if not target.startswith(os.path.abspath(STATIC_DIR) + os.sep) and target != STATIC_DIR:
            return self._send(404, "not found")
        if not os.path.isfile(target):
            return self._send(404, "not found")
        ctype = mimetypes.guess_type(target)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(target, "rb") as f:
            body = f.read()
        return self._send(200, body, ctype)

    # ---- GET 路由 ---------------------------------------------------
    def route_get(self, path, qs):
        if self.route_project_log(path, qs):
            return
        if path == "/api/config":
            return self._json({
                "defaults": defaults(),
                "build": build_settings(),
                "retention": {
                    "days": retention_days(),
                    "keep_pkg_days": retention_pkg_days(),
                    "keep_pkg_copies": retention_pkg_copies(),
                },
                "projects": [self.public_project(p) for p in CFG["projects"]],
                "actions": {k: v[0] for k, v in ACTIONS.items()},
            })
        if path == "/api/build":
            return self._json(self.build_probe())
        if path == "/api/history":
            # 支持按项目过滤：?project=video3g&limit=200
            project = ((qs.get("project") or [""])[0] or "").strip()
            try:
                limit = int((qs.get("limit") or ["100"])[0])
            except ValueError:
                limit = 100
            items, total, counts = history_report(project or None, limit)
            return self._json({"items": items, "total": total, "counts": counts})
        if path == "/api/keys":
            items = []
            for k in ssh_keys():
                q = dict(k)
                q.update(key_status(k))
                # 公钥可公开，附带在列表里方便直接复制去服务器
                q["pubkey"] = key_pubkey(k)
                items.append(q)
            return self._json({"items": items, "ssh_dir": _default_ssh_dir()})
        if path == "/api/jobs":
            with JOBS_LOCK:
                items = sorted(JOBS.values(), key=lambda j: j.started, reverse=True)[:40]
            return self._json({"items": [self.job_brief(j) for j in items]})

        # 落盘的作业日志：列表 + 单条全文（历史详情页的「查看日志」用它）
        if path == "/api/logs":
            project = ((qs.get("project") or [""])[0] or "").strip()
            try:
                limit = int((qs.get("limit") or ["100"])[0])
            except ValueError:
                limit = 100
            limit = max(1, min(limit, 500))
            return self._json({"items": list_logs(project or None, limit)})

        m = re.match(r"^/api/logs/([^/]+)$", path)
        if m:
            jid = m.group(1)
            data = read_job_log(jid)
            live = JOBS.get(jid)
            if data is None and live is None:
                return self._json({"error": "日志不存在或已被清理"}, 404)
            if live is not None and (data is None or live.state in ("queued", "running")):
                # 还在跑（文件还没写完）就直接给内存里的，保证能实时看到尾
                data = dict(data or {})
                data.update({
                    "id": jid, "project": live.project_id, "action": live.action,
                    "title": live.title, "state": live.state,
                    "exit_code": live.exit_code, "started": bj_str(live.started),
                    "ended": bj_str(live.ended) if live.ended else "",
                    "truncated": False, "live": True,
                    "text": "\n".join(live.lines),
                })
            return self._json(data)

        if path == "/api/diagnostics/settings":
            return self._json(llm_settings_view())

        # 运行时诊断：AI 证据预览（只读，不调模型）
        m = re.match(r"^/api/diagnostics/([^/]+)/ai/preview$", path)
        if m:
            jid = m.group(1)
            report = diag_report_for(jid)
            if not report:
                return self._json({"error": "诊断报告不存在或已清理"}, 404)
            if report.get("partial"):
                return self._json({"error": "诊断还在运行，完成后才能做 AI 解读"}, 409)
            cfg = llm_cfg()
            evidence = llm.build_evidence(
                report,
                deploy=diag_ai_context(report),
                allow_hostnames=bool(cfg.get("allow_hostnames")),
                max_kb=int(cfg.get("max_evidence_kb") or 16),
            )
            key_env = str(cfg.get("api_key_env") or "").strip()
            key, _key_source = llm_api_key(cfg)
            key_ok = bool(key) or not key_env
            reason = ""
            if not as_flag(cfg.get("enabled"), False):
                reason = "LLM 未启用：projects.json → diagnostics.llm.enabled"
            elif not key_ok:
                reason = "未设置环境变量 %s，也没有 %s" % (
                    key_env or "API Key", cfg.get("api_key_file") or "api_key_file")
            return self._json({
                "enabled": bool(as_flag(cfg.get("enabled"), False)) and key_ok,
                "model": cfg.get("model") or "",
                "bytes": len(json.dumps(evidence, ensure_ascii=False).encode("utf-8")),
                "evidence": evidence,
                "reason": reason,
                "cached": report.get("ai") or None,
            })

        # 运行时诊断：与历史报告对比（base 省略时自动取上一次）
        m = re.match(r"^/api/diagnostics/([^/]+)/compare$", path)
        if m:
            jid = m.group(1)
            base_id = ((qs.get("base") or [""])[0] or "").strip()
            try:
                if not base_id:
                    base_id = diag_baseline_for(jid) or ""
                    if not base_id:
                        return self._json({"error": "没有可对比的历史报告"}, 404)
                return self._json(diag_compare(jid, base_id))
            except ValueError as compare_error:
                return self._json({"error": str(compare_error)}, 404)

        # 运行时诊断：partial 在内存里，完成后以 data/diag/<jid>/report.json 为准
        m = re.match(r"^/api/diagnostics/([^/]+)/raw$", path)
        if m:
            jid = m.group(1)
            kind = ((qs.get("kind") or ["stack"])[0] or "stack").strip().lower()
            try:
                text = read_diag_raw(jid, kind)
            except ValueError:
                text = None
            if text is None:
                return self._json({"error": "原始数据不存在"}, 404)
            return self._send(200, text, "text/plain; charset=utf-8")

        m = re.match(r"^/api/diagnostics/([^/]+)$", path)
        if m:
            jid = m.group(1)
            with DIAG_LOCK:
                live = DIAG.get(jid)
            if live is not None:
                return self._json(live)
            try:
                report = read_diag_report(jid)
            except ValueError:
                report = None
            if report is None:
                job = JOBS.get(jid)
                if job and job.state in ("queued", "running"):
                    return self._json({
                        "job": jid, "partial": True, "state": job.state,
                        "series": [], "findings": [],
                    })
                return self._json({"error": "诊断报告不存在或已清理"}, 404)
            return self._json(report)

        m = re.match(r"^/api/projects/([^/]+)/diagnostics$", path)
        if m:
            p = find_project(m.group(1))
            if not p:
                return self._json({"error": "项目不存在"}, 404)
            try:
                limit = int((qs.get("limit") or ["20"])[0])
            except ValueError:
                limit = 20
            try:
                offset = int((qs.get("offset") or ["0"])[0])
            except ValueError:
                offset = 0
            limit = max(1, min(limit, 100))
            offset = max(0, offset)
            severity = ((qs.get("severity") or [""])[0] or "").strip().lower() or None
            host = ((qs.get("host") or [""])[0] or "").strip() or None
            keyword = ((qs.get("q") or [""])[0] or "").strip() or None
            items, total = list_diag_reports(
                p["id"], limit=limit, offset=offset,
                severity=severity, host=host, keyword=keyword)
            return self._json({
                "items": items, "total": total,
                "limit": limit, "offset": offset,
            })

        m = re.match(r"^/api/projects/([^/]+)/status$", path)
        if m:
            p = find_project(m.group(1))
            if not p:
                return self._json({"error": "项目不存在"}, 404)
            host = (qs.get("host") or [None])[0]
            return self._json(project_status(p, host))

        # 健康探测：页面轮询用单次探测（attempts=1，要快）；
        # 发布门禁走发布流程内部，用项目配置的重试次数。
        m = re.match(r"^/api/projects/([^/]+)/health$", path)
        if m:
            p = find_project(m.group(1))
            if not p:
                return self._json({"error": "项目不存在"}, 404)
            host = (qs.get("host") or [None])[0]
            fresh = ((qs.get("fresh") or [""])[0] or "").lower() not in ("", "0", "false", "no")
            try:
                attempts = int((qs.get("attempts") or ["1"])[0])
            except ValueError:
                attempts = 1
            res = probe_health(p, host, attempts=attempts, fresh=fresh)
            res.pop("raw", None)
            return self._json(res)

        m = re.match(r"^/api/jobs/([^/]+)/sse$", path)
        if m:
            return self.stream_sse(m.group(1))

        m = re.match(r"^/api/jobs/([^/]+)$", path)
        if m:
            j = JOBS.get(m.group(1))
            if not j:
                return self._json({"error": "作业不存在"}, 404)
            after = int((qs.get("after") or ["0"])[0])
            return self._json({
                "id": j.id, "state": j.state, "action": j.action,
                "project": j.project_id, "exit_code": j.exit_code,
                "lines": j.lines[after:], "next": len(j.lines),
            })
        return self._json({"error": "not found"}, 404)

    # ---- POST 路由 --------------------------------------------------
    def route_post(self, path, qs):
        if path == "/api/diagnostics/settings":
            body = self._body_json()
            try:
                view = save_llm_settings(body)
            except OSError as exc:
                return self._json({"error": "保存失败：%s" % exc}, 500)
            return self._json(view)

        # 运行时诊断：AI 解读（必须显式 confirm）
        m = re.match(r"^/api/diagnostics/([^/]+)/ai$", path)
        if m:
            jid = m.group(1)
            body = self._body_json()
            if not body.get("confirm"):
                return self._json({"error": "需要确认后才发送证据给模型"}, 400)
            report = diag_report_for(jid)
            if not report:
                return self._json({"error": "诊断报告不存在或已清理"}, 404)
            if report.get("partial"):
                return self._json({"error": "诊断还在运行，完成后才能做 AI 解读"}, 409)
            cfg = llm_cfg()
            if not as_flag(cfg.get("enabled"), False):
                return self._json({"error": "LLM 未启用：projects.json → diagnostics.llm.enabled"}, 400)
            key_env = str(cfg.get("api_key_env") or "").strip()
            api_key, _key_source = llm_api_key(cfg)
            if key_env and not api_key:
                return self._json({
                    "error": "未设置环境变量 %s，也没有 %s" % (
                        key_env, cfg.get("api_key_file") or "api_key_file"),
                }, 400)
            cached = report.get("ai") or {}
            if cached.get("summary") and not body.get("force"):
                return self._json({"ai": cached, "cached": True})
            evidence = llm.build_evidence(
                report,
                deploy=diag_ai_context(report),
                allow_hostnames=bool(cfg.get("allow_hostnames")),
                max_kb=int(cfg.get("max_evidence_kb") or 16),
            )
            try:
                result = llm.chat_completion(cfg, api_key, evidence)
            except llm.LlmError as exc:
                return self._json({"error": str(exc)}, 502)
            result["enabled"] = True
            result["generated_at"] = bj_str(time.time())
            result["prompt_version"] = llm.PROMPT_VERSION
            report["ai"] = result
            try:
                _write_json_atomic(diag_report_path(jid), report)
            except OSError as exc:
                return self._json({"error": "AI 结果写入失败：%s" % exc}, 500)
            with DIAG_LOCK:
                DIAG[jid] = report
            return self._json({"ai": result, "cached": False})

        # --- 全局构建设置 ---
        m = re.match(r"^/api/build$", path)
        if m:
            body = self._body_json()
            cur = dict(CFG.get("build") or {})
            for k in ("java_home", "maven_home", "mvn_cmd", "default_build_cmd"):
                if k in body:
                    cur[k] = (body.get(k) or "").strip()
            with CFG_LOCK:
                CFG["build"] = cur
                save_config()
            return self._json({"ok": True, "build": build_settings()})
        # --- 记录保留（日志/历史留几天、构建包留几天+每项目保底几个）---
        m = re.match(r"^/api/retention$", path)
        if m:
            body = self._body_json()
            limits = {
                "days": ("日志/历史保留天数", 3650),
                "keep_pkg_days": ("构建包保留天数", 3650),
                "keep_pkg_copies": ("每个项目至少保留的构建包个数", 100),
            }
            changes = {}
            for key, (label, upper) in limits.items():
                if key not in body:
                    continue
                try:
                    value = int(body.get(key))
                except (TypeError, ValueError):
                    raise ValueError("%s 必须是整数（0 = 不启用）：%r" % (label, body.get(key)))
                if value < 0 or value > upper:
                    raise ValueError("%s 只能是 0~%d：%r" % (label, upper, value))
                changes[key] = value
            if not changes:
                raise ValueError("没有要保存的字段（days / keep_pkg_days / keep_pkg_copies）")
            with CFG_LOCK:
                cur = dict(CFG.get("retention") or {})
                cur.update(changes)
                CFG["retention"] = cur
                save_config()
            return self._json({"ok": True, "retention": {
                "days": retention_days(),
                "keep_pkg_days": retention_pkg_days(),
                "keep_pkg_copies": retention_pkg_copies(),
            }})

        # --- 立即清理一次过期记录 ---
        m = re.match(r"^/api/maintenance/prune$", path)
        if m:
            return self._json({"ok": True, "pruned": prune_expired()})

        # --- 生成新密钥对（本机执行 ssh-keygen，空口令）---
        m = re.match(r"^/api/keys/generate$", path)
        if m:
            body = self._body_json()
            kid = (body.get("id") or "").strip()
            if not KEY_ID_RE.match(kid):
                raise ValueError("密钥 ID 不合法：%r" % kid)
            if find_key(kid):
                raise ValueError("密钥 ID 已存在：%s" % kid)
            name = (body.get("filename") or "").strip()
            if not name:
                # 默认沿用仓库约定名；已被占用时按 id 区分，避免互相覆盖
                name = "deploy_key" if not os.path.exists(
                    os.path.join(_default_ssh_dir(), "deploy_key")) else ("deploy_key_" + kid)
            if "/" in name or "\\" in name or name.startswith("."):
                raise ValueError("文件名不合法：%r" % name)
            ssh_dir = _default_ssh_dir()
            os.makedirs(ssh_dir, mode=0o700, exist_ok=True)
            path = os.path.join(ssh_dir, name).replace("\\", "/")
            if os.path.exists(path):
                raise ValueError("文件已存在，换个名字或直接登记它：%s" % path)
            # 空口令（BatchMode 才能用；面板不存口令）
            r = subprocess.run(
                ["ssh-keygen", "-t", "ed25519", "-f", path, "-N", "",
                 "-C", "deploy-pipeline-" + kid],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
            if r.returncode != 0:
                raise ValueError("ssh-keygen 失败：%s"
                                 % r.stderr.decode("utf-8", "replace").strip()[:200])
            k = normalize_key({
                "id": kid,
                "name": body.get("name") or kid,
                "path": path,
                "user": body.get("user") or "",
                "port": int(body.get("port") or 0),
                "note": body.get("note") or "",
            })
            validate_key(k)
            with CFG_LOCK:
                CFG["ssh_keys"] = list(ssh_keys()) + [k]
                save_config()
            q = dict(k)
            q.update(key_status(k))
            q["pubkey"] = key_pubkey(k)
            return self._json({"ok": True, "key": q})

        m = re.match(r"^/api/keys$", path)
        if m:
            body = self._body_json()
            k = normalize_key(body)
            validate_key(k)
            with CFG_LOCK:
                cur = list(ssh_keys())
                idx = next((i for i, x in enumerate(cur) if x.get("id") == k["id"]), None)
                if idx is None:
                    cur.append(k)
                else:
                    cur[idx] = k
                CFG["ssh_keys"] = cur
                save_config()
            q = dict(k)
            q.update(key_status(k))
            return self._json({"ok": True, "key": q})

        m = re.match(r"^/api/keys/([^/]+)/test$", path)
        if m:
            kid = m.group(1)
            k = find_key(kid)
            if not k:
                return self._json({"error": "密钥不存在"}, 404)
            body = self._body_json()
            # 没传 host 时用密钥上保存的“测试主机”，这样列表里的「测试」不用每次重输
            host = (body.get("host") or k.get("test_host") or "").strip()
            if not host:
                return self._json({"error": "需要提供 host（可以先在密钥表单里填“测试主机”并保存）"}, 400)
            # 记住这次测试用的主机，下次直接复用
            if host != (k.get("test_host") or ""):
                with CFG_LOCK:
                    k["test_host"] = host
                    save_config()
            # 用这条密钥试连一次（BatchMode，不会挂住）
            st = key_status(k)
            if not st["exists"]:
                return self._json({"ok": False, "error": "私钥文件不存在：%s" % k.get("path")})
            argv = [
                ssh_bin(), "-p", str(k.get("port") or 22),
                "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new",
                "-o", "ConnectTimeout=8",
                "-i", expand(k["path"]), "-o", "IdentitiesOnly=yes",
                "%s@%s" % (k.get("user") or defaults().get("ssh_user", "root"), host),
                "echo ok && id -un",
            ]
            try:
                r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   timeout=20)
            except (OSError, subprocess.SubprocessError) as e:
                return self._json({"ok": False, "error": str(e)})
            out = strip_ssh_noise(r.stdout.decode("utf-8", "replace")).strip()
            err = strip_ssh_noise(r.stderr.decode("utf-8", "replace")).strip()
            return self._json({"ok": r.returncode == 0, "code": r.returncode,
                               "output": out, "error": err})

        m = re.match(r"^/api/projects$", path)
        if m:
            body = self._body_json()
            # 老前端/脚本编辑项目时可能不带 log_sources：沿用原配置，别把日志源冲掉
            existing = find_project(str(body.get("id") or ""))
            if existing and "log_sources" not in body:
                body["log_sources"] = existing.get("log_sources")
            p = normalize_project(body)
            validate_project(p)
            with CFG_LOCK:
                if existing:
                    p["last_deploy"] = existing.get("last_deploy")
                    CFG["projects"] = [p if x["id"] == p["id"] else x for x in CFG["projects"]]
                else:
                    CFG["projects"].append(p)
                save_config()
            clear_catalog_cache(p["id"])
            return self._json({"ok": True, "project": self.public_project(p)})

        m = re.match(r"^/api/projects/([^/]+)/action/([a-z]+)$", path)
        if m:
            pid, act = m.group(1), m.group(2)
            p = find_project(pid)
            if not p:
                return self._json({"error": "项目不存在"}, 404)
            if act not in ACTIONS:
                return self._json({"error": "未知操作：%s" % act}, 400)
            body = self._body_json()
            if act == "diag":
                opts = validate_diag_opts(p, body)
                wait = diag_cooldown_remaining(p["id"], opts)
                if wait > 0:
                    return self._json({
                        "error": "诊断太频繁，请 %d 秒后再试" % wait,
                        "retry_after": wait,
                    }, 429)
                label, runner = ACTIONS[act]
                job = start_job(p, act, "%s · %s" % (p["name"] or p["id"], label),
                                self._make_runner(runner, opts, p))
                mark_diag_started(p["id"], opts)
                return self._json({"job": job.id, "state": job.state})
            label, runner = ACTIONS[act]
            job = start_job(p, act, "%s · %s" % (p["name"] or p["id"], label),
                            self._make_runner(runner, body, p))
            return self._json({"job": job.id, "state": job.state})

        m = re.match(r"^/api/jobs/([^/]+)/cancel$", path)
        if m:
            j = JOBS.get(m.group(1))
            if not j:
                return self._json({"error": "作业不存在"}, 404)
            j.cancel()
            return self._json({"ok": True})
        return self._json({"error": "not found"}, 404)

    def _make_runner(self, runner, body, project):
        target = (body or {}).get("target") or ""
        options = {key: value for key, value in (body or {}).items() if key != "target"}

        def wrapped(job):
            job.rollback_target = target
            job.diag_opts = options
            return runner(job, project)
        return wrapped

    # ---- 实时日志 ---------------------------------------------------
    def route_project_log(self, path, qs):
        """处理 /api/projects/<pid>/log/*；返回 True 表示已处理。"""
        m = re.match(r"^/api/projects/([^/]+)/log/sources$", path)
        if m:
            p = find_project(m.group(1))
            if not p:
                self._json({"error": "项目不存在"}, 404)
                return True
            try:
                fresh = (qs.get("fresh") or [""])[0].lower() in ("1", "true", "yes")
                self._json(list_log_catalog(p, _log_host(p, qs), force=fresh))
            except ValueError as exc:
                self._json({"error": str(exc)}, 400)
            except Exception as exc:
                self._json({"error": "读取日志目录失败：%s" % exc}, 502)
            return True

        m = re.match(r"^/api/projects/([^/]+)/log/stream$", path)
        if m:
            p = find_project(m.group(1))
            if not p:
                self._json({"error": "项目不存在"}, 404)
                return True
            try:
                host, src = _log_source(p, qs, live=True)
                tail = max(1, min(int((qs.get("tail") or ["200"])[0]), 5000))
            except ValueError as exc:
                self._json({"error": str(exc)}, 400)
                return True
            self.stream_project_log(p, src, host, tail)
            return True

        m = re.match(r"^/api/projects/([^/]+)/log/read$", path)
        if m:
            p = find_project(m.group(1))
            if not p:
                self._json({"error": "项目不存在"}, 404)
                return True
            try:
                host, src = _log_source(p, qs)
                default_tail = str(log_cfg()["read_tail_lines"])
                lines = max(1, min(int((qs.get("tail") or [default_tail])[0]), 5000))
                self._json(read_log_tail(p, host, src, lines))
            except ValueError as exc:
                self._json({"error": str(exc)}, 400)
            except Exception as exc:
                self._json({"error": "读取日志失败：%s" % exc}, 502)
            return True

        m = re.match(r"^/api/projects/([^/]+)/log/search$", path)
        if m:
            p = find_project(m.group(1))
            if not p:
                self._json({"error": "项目不存在"}, 404)
                return True
            try:
                host, src = _log_source(p, qs)
                query = (qs.get("q") or [""])[0]
                if not query or len(query) > 200:
                    raise ValueError("关键字长度必须在 1–200 之间")
                mode = (qs.get("mode") or ["fixed"])[0].lower()
                if mode not in ("fixed", "regex"):
                    raise ValueError("mode 只支持 fixed / regex")
                ignore_case = ((qs.get("ignore_case") or ["1"])[0].lower()
                               not in ("0", "false", "no"))
                before = max(0, min(int((qs.get("before") or ["2"])[0]), 10))
                after = max(0, min(int((qs.get("after") or ["2"])[0]), 10))
                limit = max(1, min(int((qs.get("limit") or ["500"])[0]), 2000))
                self._json(search_project_log(p, host, src, query, mode=mode,
                                               ignore_case=ignore_case,
                                               before=before, after=after, limit=limit))
            except ValueError as exc:
                self._json({"error": str(exc)}, 400)
            except Exception as exc:
                self._json({"error": "检索日志失败：%s" % exc}, 502)
            return True

        return False

    def _sse_write(self, event, payload):
        """写一帧 SSE；event=None 表示普通 data 帧（前端 onmessage）。"""
        head = ("event: %s\n" % event) if event else ""
        body = json.dumps(payload, ensure_ascii=False)
        self.wfile.write((head + "data: " + body + "\n\n").encode("utf-8"))
        self.wfile.flush()

    def stream_project_log(self, project, source, host, tail_lines):
        cfg = log_cfg()
        key = "%s|%s|%s" % (project["id"], host, source["id"])
        if not _acquire_log_stream(key, cfg["max_streams"]):
            return self._json({"error": "同时打开的日志流太多，请先关闭其他标签页"}, 429)

        proc = None
        try:
            proc = spawn_log_tail(project, host, source["path"], tail_lines,
                                  encoding=source.get("encoding") or "utf-8")
        except Exception as exc:
            _release_log_stream(key)
            return self._json({"error": "无法启动日志流：%s" % exc}, 502)

        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.close_connection = True

            log_queue = queue.Queue(maxsize=cfg["max_buffer_lines"])

            def pump():
                try:
                    for line in proc.stdout:
                        text = line.rstrip("\r\n")
                        if is_ssh_noise(text):
                            continue        # OpenSSH 10 的后量子告警等，不属于应用日志
                        log_queue.put(text)
                finally:
                    log_queue.put(None)

            threading.Thread(target=pump, daemon=True).start()
            hello = {"stream_id": uuid.uuid4().hex[:12], "project": project["id"],
                     "source": source["id"], "name": source.get("name") or source["id"],
                     "host": host, "path": source["path"],
                     "started": bj_str(time.time())}
            self._sse_write("hello", hello)
            deadline = time.time() + cfg["max_stream_minutes"] * 60
            seq = 0
            while time.time() < deadline:
                try:
                    item = log_queue.get(timeout=cfg["ping_seconds"])
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                if item is None:
                    if proc.poll() not in (0, None):
                        self._sse_write("stream_error", {
                            "code": "tail_exit",
                            "message": "tail 异常退出（code=%s）" % proc.poll(),
                        })
                    break
                if item.startswith("@@NOTICE "):
                    parts = item.split(" ", 2)
                    if len(parts) == 3:
                        self._sse_write("notice", {"code": parts[1], "text": parts[2]})
                    continue
                seq += 1
                self._sse_write(None, {"seq": seq, "line": item[:cfg["max_line_bytes"]]})
            self._sse_write("end", {"reason": "timeout" if time.time() >= deadline else "eof"})
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            stop_process(proc)
            _release_log_stream(key)

    # ---- SSE --------------------------------------------------------
    def stream_sse(self, jid):
        j = JOBS.get(jid)
        if not j:
            return self._json({"error": "作业不存在"}, 404)

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.close_connection = True
        self.end_headers()

        cursor = 0
        try:
            while True:
                with j.cond:
                    while cursor >= len(j.lines) and j.state in ("queued", "running"):
                        j.cond.wait(timeout=10)
                        if cursor >= len(j.lines) and j.state in ("queued", "running"):
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                    pending = j.lines[cursor:]
                    state = j.state
                for line in pending:
                    payload = json.dumps({"line": line}, ensure_ascii=False)
                    self.wfile.write(("data: %s\n\n" % payload).encode("utf-8"))
                    cursor += 1
                self.wfile.flush()
                if state not in ("queued", "running") and cursor >= len(j.lines):
                    done = json.dumps({"state": state, "exit_code": j.exit_code})
                    self.wfile.write(("event: done\ndata: %s\n\n" % done).encode("utf-8"))
                    self.wfile.flush()
                    break
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        return

    # ---- 辅助 -------------------------------------------------------
    def public_project(self, p):
        q = dict(p)
        q["hosts"] = p.get("hosts") or []
        # 日志源原样回给前端（保留 {root}/{id} 占位，编辑弹窗直接改）
        q["log_sources"] = p.get("log_sources")
        # 最近一次健康探测结果（内存里，不写 projects.json），首屏直接可用。
        # 开关关掉时不拿历史结果充数，直接告诉页面「已关闭」。
        if not as_flag(p.get("health_enabled"), True):
            q["last_health"] = {
                "ok": False,
                "state": "disabled",
                "method": p.get("health_method") or "http",
                "host": (q["hosts"] or [""])[0],
                "detail": "健康检查已关闭（项目配置 → 发布与健康检查）",
            }
        else:
            q["last_health"] = last_health(p.get("id"), q["hosts"])
        return q

    def build_probe(self):
        """探测本机 Java / Maven 是否可用，帮用户在面板里确认配置对不对。"""
        g = build_settings()
        env = resolve_build_env({})
        full = os.environ.copy()
        full.update(env)
        out = {"settings": g, "java": None, "mvn": None, "platform": "win" if IS_WIN else "posix"}

        def probe(argv):
            try:
                r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   env=full, timeout=20)
                txt = r.stdout.decode("utf-8", "replace").strip().splitlines()
                return {"ok": r.returncode == 0, "out": (txt[0] if txt else "")[:160]}
            except (OSError, subprocess.SubprocessError) as e:
                return {"ok": False, "out": str(e)[:160]}

        # java_home 指定了就直接问那个 java
        if g["java_home"]:
            jb = os.path.join(expand(g["java_home"]), "bin", "java.exe" if IS_WIN else "java")
            out["java"] = probe([jb, "-version"])
        if not out["java"] or not out["java"]["ok"]:
            out["java"] = probe(["java", "-version"])

        # Maven：Windows 上 mvn 是 .cmd，必须显式找 mvn.cmd 或经 cmd /c 调用，
        # 否则 CreateProcess 找不到（报 [WinError 2] 系统找不到指定的文件）。
        mvn = g["mvn_cmd"] or "mvn"
        cands = []
        if g["maven_home"]:
            mh = expand(g["maven_home"])
            cands.append([os.path.join(mh, "bin", "mvn.cmd" if IS_WIN else "mvn"), "-v"])
        if IS_WIN:
            for name in ("mvn.cmd", "mvn.bat"):
                cands.append([name, "-v"])
            cands.append([os.environ.get("COMSPEC", "cmd.exe"), "/c", mvn, "-v"])
        else:
            cands.append([mvn, "-v"])
        out["mvn"] = {"ok": False, "out": "未找到 mvn"}
        for argv in cands:
            got = probe(argv)
            if got["ok"]:
                out["mvn"] = got
                out["mvn"]["via"] = " ".join(argv[:-1])
                break
            out["mvn"] = got
        return out

    def job_brief(self, j):
        return {
            "id": j.id, "project": j.project_id, "action": j.action,
            "title": j.title, "state": j.state,
            "started": time.strftime("%H:%M:%S", time.localtime(j.started)),
            "ended": time.strftime("%H:%M:%S", time.localtime(j.ended)) if j.ended else None,
            "exit_code": j.exit_code,
        }


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def _port_in_use(bind, port):
    """端口是否已被监听（用于拦住"忘了重启旧进程"这种最常见的坑）。"""
    import socket
    host = "127.0.0.1" if bind in ("0.0.0.0", "") else bind
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.6)
    try:
        return s.connect_ex((host, port)) == 0
    except OSError:
        return False
    finally:
        s.close()


def _code_fingerprint():
    """本文件内容的短摘要：用来一眼确认"跑的是不是改完的那份代码"。"""
    try:
        import hashlib
        with open(os.path.abspath(__file__), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:12]
    except OSError:
        return "unknown"


def main():
    ap = argparse.ArgumentParser(description="多项目一键部署面板")
    ap.add_argument("--config", default=os.path.join(PANEL_DIR, "projects.json"))
    ap.add_argument("--bind", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    args = ap.parse_args()

    load_config(os.path.abspath(args.config))
    srv_cfg = CFG.get("server") or {}
    bind = args.bind or srv_cfg.get("bind") or "127.0.0.1"
    port = args.port or srv_cfg.get("port") or 8770

    if not os.path.isdir(STATIC_DIR):
        print("✗ 找不到 static/ 目录：%s" % STATIC_DIR, file=sys.stderr)
        return 1

    # 检测端口是否已被占用：最常见的问题是"改了代码但没重启"，
    # 旧进程还在跑旧逻辑，前端却报 not found / 404。
    in_use = _port_in_use(bind, port)
    if in_use:
        print("✗ 端口 %d 已被占用，可能有一个旧面板进程还在运行。" % port,
              file=sys.stderr)
        print("  继续启动会失败；请先停掉旧进程再启动，否则你会看到旧代码的行为。",
              file=sys.stderr)
        print("  Windows: netstat -ano | findstr :%d   然后 taskkill /PID <pid> /F"
              % port, file=sys.stderr)
        print("  Linux:   ss -lntp | grep :%d" % port, file=sys.stderr)
        return 1

    httpd = ThreadingHTTPServer((bind, port), Handler)
    httpd.daemon_threads = True
    url = "http://%s:%d/" % ("127.0.0.1" if bind in ("0.0.0.0", "") else bind, port)
    print("deploy-panel 已启动：%s" % url)
    print("  代码指纹：%s（改完代码必须重启进程才会生效）" % _code_fingerprint())
    print("  配置：%s" % cfg_path())
    print("  数据：%s" % data_dir())
    print("  ssh 客户端：%s" % ssh_bin())
    print("  server 脚本：%s" % server_scripts_dir())
    start_retention_worker()
    print("  按 Ctrl+C 退出")
    if args.open:
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n退出")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
