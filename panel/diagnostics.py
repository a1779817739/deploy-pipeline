#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""运行时诊断的解析 / 聚合层（只依赖标准库）。

这个模块不碰 SSH、不碰 HTTP，只做两件事：

1. 把 ``REMOTE_DIAG`` 输出的标记流（``@@TICK`` / ``@@JSTAT`` / ``@@SAMPLE`` ...）
   解析成结构化数据；
2. 把结构化数据拼成报告，并按规则给出结论。

设计约束：

* 不 import panel，避免循环依赖；
* 不执行任何命令，所有输入都是文本；
* 单个报告只保留摘要（Top 栈、Top 类、Top 锁），原始文本由 panel.py 决定是否落盘。
"""

import re
import time

VERSION = 1

# 框架包前缀：用于判断「业务帧」。没有 stack_packages 时用排除法。
FRAMEWORK_PREFIXES = (
    "java.", "javax.", "jdk.", "sun.", "com.sun.", "sun.reflect.",
    "org.springframework.", "org.apache.", "org.mybatis.", "org.hibernate.",
    "com.fasterxml.", "com.zaxxer.", "ch.qos.", "org.slf4j.", "log4j.",
    "io.netty.", "reactor.", "org.eclipse.", "kotlin.", "scala.",
    "com.alibaba.fastjson", "com.alibaba.druid", "org.jboss.",
)

JSTAT_COLUMNS = {
    "Timestamp": "t",
    "S0C": "s0c", "S1C": "s1c", "S0U": "s0u", "S1U": "s1u",
    "EC": "ec", "EU": "eu", "OC": "oc", "OU": "ou",
    "MC": "mc", "MU": "mu", "CCSC": "ccsc", "CCSU": "ccsu",
    "PC": "pc", "PU": "pu",
    "YGC": "ygc", "YGCT": "ygct", "FGC": "fgc", "FGCT": "fgct",
    "CGC": "cgc", "CGCT": "cgct", "GCT": "gct",
}

STATUS_KEYS = (
    "VmRSS", "VmSize", "Threads",
    "voluntary_ctxt_switches", "nonvoluntary_ctxt_switches",
)


def _num(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in ("-", "N/A"):
        return None
    try:
        if "." in text or "e" in text.lower():
            return float(text)
        return int(text)
    except ValueError:
        return None


def _kb_to_mb(value):
    if value is None:
        return None
    return round(float(value) / 1024.0, 1)


def _mb(value):
    if value is None:
        return None
    return round(float(value), 1)


def _pct(part, whole, digits=1):
    if not whole:
        return None
    try:
        return round(float(part) * 100.0 / float(whole), digits)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _strip_module(name):
    """JDK 9+ 栈帧 / 类名里的 ``java.base@17.0.1/`` 前缀。"""
    if not name:
        return name
    return re.sub(r"^[A-Za-z0-9_.]+@[0-9][^/]*/", "", name)


# --------------------------------------------------------------------------
# jstat
# --------------------------------------------------------------------------

def parse_jstat(lines):
    """解析 ``jstat -gc -t`` 输出，返回按行排列的 dict 列表。

    表头驱动，所以 JDK 8（PC/PU）和 JDK 9+（MC/MU/CCSC/CCSU/CGC/CGCT）
    可以共用一套代码；不认识的列原样保留成小写 key。
    """
    rows = []
    header = None
    for raw in lines:
        line = str(raw or "").strip()
        if not line:
            continue
        parts = line.split()
        if header is None:
            if "Timestamp" in parts or "S0C" in parts:
                header = parts
            continue
        if len(parts) < 2 or len(parts) != len(header):
            continue
        row = {}
        any_number = False
        for key, value in zip(header, parts):
            key = JSTAT_COLUMNS.get(key, key.strip().lower())
            number = _num(value)
            row[key] = number
            if number is not None:
                any_number = True
        if any_number:
            rows.append(row)
    return rows


def _jstat_heap(row):
    """jstat 的一行 → 堆/元空间（MB）。"""
    if not row:
        return {}
    used_kb = sum(row.get(k) or 0 for k in ("s0u", "s1u", "eu", "ou"))
    cap_kb = sum(row.get(k) or 0 for k in ("s0c", "s1c", "ec", "oc"))
    meta_used = row.get("mu")
    if meta_used is None:
        meta_used = row.get("pu")
    meta_cap = row.get("mc")
    if meta_cap is None:
        meta_cap = row.get("pc")
    return {
        "heap_used_mb": _kb_to_mb(used_kb),
        "heap_capacity_mb": _kb_to_mb(cap_kb),
        "eden_mb": _kb_to_mb(row.get("eu")),
        "eden_capacity_mb": _kb_to_mb(row.get("ec")),
        "old_mb": _kb_to_mb(row.get("ou")),
        "old_capacity_mb": _kb_to_mb(row.get("oc")),
        "survivor_mb": _kb_to_mb((row.get("s0u") or 0) + (row.get("s1u") or 0)),
        "survivor_capacity_mb": _kb_to_mb((row.get("s0c") or 0) + (row.get("s1c") or 0)),
        "metaspace_mb": _kb_to_mb(meta_used),
        "metaspace_capacity_mb": _kb_to_mb(meta_cap),
        "ccs_mb": _kb_to_mb(row.get("ccsu")),
        "ccs_capacity_mb": _kb_to_mb(row.get("ccsc")),
    }


# --------------------------------------------------------------------------
# jcmd GC.heap_info / VM.flags
# --------------------------------------------------------------------------

def _find_after(lines, marker):
    for index, line in enumerate(lines):
        if marker in line:
            return index
    return -1


def _assignment_mb(lines, start, key):
    """在 start 后 12 行内找 ``key = 123 (45.6MB)`` 或 ``key = 123456``。"""
    if start < 0:
        return None
    for line in lines[start:start + 12]:
        match = re.search(r"\b%s\s*=\s*([0-9.]+)" % re.escape(key), line)
        if not match:
            continue
        mb_match = re.search(r"\(([0-9.]+)\s*MB\)", line)
        if mb_match:
            return float(mb_match.group(1))
        return round(float(match.group(1)) / 1048576.0, 1)
    return None


def parse_heap_info(lines):
    """解析 ``jcmd GC.heap_info``，G1 / Parallel 两套格式。

    jstat 已经给了堆和 GC 的主数据，这里主要补：Eden/Old 分区、
    Metaspace 的 capacity/committed。解析不出来就返回空 dict，不猜。
    """
    lines = [str(line or "") for line in lines]
    text = "\n".join(lines)
    out = {}
    if "G1 Heap:" in text:
        out["gc_type"] = "G1"
        heap_at = _find_after(lines, "G1 Heap:")
        out["heap_used_mb"] = _assignment_mb(lines, heap_at, "used")
        out["heap_capacity_mb"] = _assignment_mb(lines, heap_at, "capacity")
        eden_at = _find_after(lines, "Eden Space:")
        out["eden_mb"] = _assignment_mb(lines, eden_at, "used")
        out["eden_capacity_mb"] = _assignment_mb(lines, eden_at, "capacity")
        old_at = _find_after(lines, "G1 Old Generation:")
        out["old_mb"] = _assignment_mb(lines, old_at, "used")
        out["old_capacity_mb"] = _assignment_mb(lines, old_at, "capacity")
        survivor_at = _find_after(lines, "Survivor Space:")
        out["survivor_mb"] = _assignment_mb(lines, survivor_at, "used")
        meta_at = _find_after(lines, "Metaspace:")
        out["metaspace_mb"] = _assignment_mb(lines, meta_at, "used")
        out["metaspace_capacity_mb"] = _assignment_mb(lines, meta_at, "capacity")
        out["metaspace_committed_mb"] = _assignment_mb(lines, meta_at, "committed")
        return {k: v for k, v in out.items() if v is not None}

    if "Parallel GC heap:" in text or "PSYoungGen" in text or "ParOldGen" in text:
        out["gc_type"] = "Parallel"
        young = re.search(r"PSYoungGen\s+total\s+(\d+)K,\s+used\s+(\d+)K", text)
        if young:
            out["young_capacity_mb"] = _kb_to_mb(young.group(1))
            out["young_mb"] = _kb_to_mb(young.group(2))
        eden = re.search(r"eden space\s+(\d+)K,\s+([0-9.]+)%\s+used", text)
        if eden:
            total = float(eden.group(1))
            pct = float(eden.group(2))
            out["eden_capacity_mb"] = _kb_to_mb(total)
            out["eden_mb"] = _kb_to_mb(total * pct / 100.0)
        old = re.search(r"ParOldGen\s+total\s+(\d+)K,\s+used\s+(\d+)K", text)
        if old:
            out["old_capacity_mb"] = _kb_to_mb(old.group(1))
            out["old_mb"] = _kb_to_mb(old.group(2))
        meta = re.search(
            r"Metaspace\s+used\s+(\d+)K,\s+capacity\s+(\d+)K,\s+committed\s+(\d+)K",
            text)
        if meta:
            out["metaspace_mb"] = _kb_to_mb(meta.group(1))
            out["metaspace_capacity_mb"] = _kb_to_mb(meta.group(2))
            out["metaspace_committed_mb"] = _kb_to_mb(meta.group(3))
        return {k: v for k, v in out.items() if v is not None}

    return {}


def parse_flags(lines):
    """解析 ``jcmd VM.flags`` 里安全、有用的字段。"""
    text = " ".join(str(line or "") for line in lines)
    out = {}

    def size_mb(key, flag):
        match = re.search(r"-XX:%s\s*=\s*(\d+)" % re.escape(flag), text)
        if not match:
            return
        value = int(match.group(1))
        if value <= 0 or value > 1 << 50:      # 64 位「不限制」标记
            return
        out[key] = round(value / 1048576.0, 1)

    size_mb("max_heap_mb", "MaxHeapSize")
    size_mb("initial_heap_mb", "InitialHeapSize")
    size_mb("max_metaspace_mb", "MaxMetaspaceSize")

    collectors = (
        ("UseG1GC", "G1"),
        ("UseParallelGC", "Parallel"),
        ("UseSerialGC", "Serial"),
        ("UseConcMarkSweepGC", "CMS"),
        ("UseZGC", "ZGC"),
        ("UseShenandoahGC", "Shenandoah"),
    )
    for flag, name in collectors:
        if "-XX:+%s" % flag in text:
            out["gc"] = name
            break

    if "NativeMemoryTracking=summary" in text or "NativeMemoryTracking=detail" in text:
        out["nmt"] = True
    return out


# --------------------------------------------------------------------------
# 直方图 / top / 系统
# --------------------------------------------------------------------------

_PRIMITIVES = {
    "[B": "byte[]", "[C": "char[]", "[D": "double[]", "[F": "float[]",
    "[I": "int[]", "[J": "long[]", "[S": "short[]", "[Z": "boolean[]",
}


def class_display(name):
    if name in _PRIMITIVES:
        return _PRIMITIVES[name]
    match = re.match(r"^\[L(.+);$", name)
    if match:
        return match.group(1) + "[]"
    return name


def parse_histo(lines):
    """解析 ``jmap -histo`` / ``jcmd GC.class_histogram``。"""
    items = []
    for raw in lines:
        line = str(raw or "").rstrip()
        match = re.match(r"^\s*\d+:\s+(\d+)\s+(\d+)\s+(.+?)\s*$", line)
        if not match:
            continue
        cls = match.group(3).strip()
        # JDK 9+ 可能带模块后缀：(java.base@17.0.1)
        cls = re.sub(r"\s+\([^()]*\)\s*$", "", cls)
        items.append({
            "class": cls,
            "display": class_display(cls),
            "instances": int(match.group(1)),
            "bytes": int(match.group(2)),
        })
    return items


def parse_top(lines):
    """``@@TOPLINE <tid> <cpu>`` → {十进制 tid: cpu%}。"""
    out = {}
    for raw in lines:
        line = str(raw or "").strip()
        if line.startswith("@@"):
            parts = line.split()
            if len(parts) >= 3 and parts[0] == "@@TOPLINE":
                tid, cpu = parts[1], parts[2]
            else:
                continue
        else:
            parts = line.split()
            if len(parts) < 2:
                continue
            tid, cpu = parts[0], parts[1]
        try:
            out[int(tid)] = float(cpu)
        except (TypeError, ValueError):
            continue
    return out


def parse_sys(lines):
    """``@@SYS k=v ...`` → dict。"""
    text = " ".join(str(line or "") for line in lines).strip()
    out = {}
    for token in text.split():
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        number = _num(value)
        out[key] = number if number is not None else value
    return out


# --------------------------------------------------------------------------
# 线程栈
# --------------------------------------------------------------------------

THREAD_RE = re.compile(
    r'^"(?P<name>.*?)"\s+'
    r'(?:#(?P<num>\d+)\s+)?'
    r'(?P<daemon>daemon\s+)?'
    r'(?:prio=(?P<prio>-?\d+)\s+)?'
    r'os_prio=(?P<os_prio>-?\d+)'
    r'(?:\s+cpu=(?P<cpu>[0-9.]+)ms)?'
    r'(?:\s+elapsed=(?P<elapsed>[0-9.]+)s)?'
    r'\s+tid=(?P<tid>0x[0-9a-fA-F]+)\s+'
    r'nid=(?P<nid>0x[0-9a-fA-F]+)\s+'
    r'(?P<header_state>[^\[]+?)'
    r'(?:\s+\[(?P<addr>0x[0-9a-fA-F]+)\])?\s*$'
)

STATE_RE = re.compile(r"^\s*java\.lang\.Thread\.State:\s*(\w+)")
FRAME_RE = re.compile(r"^\s+at\s+(.+?)\((.*)\)\s*$")
LOCK_BLOCKED_RE = re.compile(
    r"^\s+- waiting to lock\s+"
    r"<(?P<lock>0x[0-9a-fA-F]+)>\s+\((?P<cls>.*)\)\s*$")
LOCK_WAITING_RE = re.compile(
    r"^\s+- (?:waiting on|parking to wait for)\s+"
    r"<(?P<lock>0x[0-9a-fA-F]+)>\s+\((?P<cls>.*)\)\s*$")
LOCK_HELD_RE = re.compile(
    r"^\s+- locked\s+<(?P<lock>0x[0-9a-fA-F]+)>\s+\((?P<cls>.*)\)\s*$")


def _header_state(text):
    state = (text or "").strip().lower()
    if "runnable" in state:
        return "RUNNABLE"
    if "monitor entry" in state:
        return "BLOCKED"
    if "object monitor" in state:
        return "WAITING"
    if "sleeping" in state:
        return "TIMED_WAITING"
    if "condition" in state or "parking" in state:
        return "WAITING"
    if "waiting" in state:
        return "WAITING"
    return state.upper().replace(" ", "_") if state else "UNKNOWN"


def parse_thread_dump(lines):
    """解析一次线程栈，返回 threads / deadlock 信息。"""
    threads = []
    current = None
    deadlock_mode = False
    deadlock_reported = False
    deadlock_threads = []

    for raw in lines:
        line = str(raw or "").rstrip("\r\n")

        if "Found one Java-level deadlock" in line:
            deadlock_reported = True
            deadlock_mode = True
            continue
        if deadlock_mode:
            stripped = line.strip()
            if stripped.startswith("Found ") and "deadlock" in stripped:
                deadlock_mode = False
            else:
                match = re.match(r'^\s*"(.*)":\s*$', line)
                if match:
                    deadlock_threads.append(match.group(1))

        match = THREAD_RE.match(line)
        if match:
            state = (match.group("header_state") or "").strip()
            current = {
                "name": match.group("name"),
                "nid": match.group("nid"),
                "tid": match.group("tid"),
                "state": _header_state(state),
                "header_state": state,
                "daemon": bool(match.group("daemon")),
                "cpu_ms": _num(match.group("cpu")),
                "frames": [],
                "waiting": [],
                "blocked_on": [],
                "locked": [],
            }
            threads.append(current)
            continue

        if current is None:
            continue

        state_match = STATE_RE.match(line)
        if state_match:
            current["state"] = state_match.group(1)
            continue

        frame_match = FRAME_RE.match(line)
        if frame_match:
            current["frames"].append(frame_match.group(1) + "(" + frame_match.group(2) + ")")
            continue

        blocked_match = LOCK_BLOCKED_RE.match(line)
        if blocked_match:
            current["blocked_on"].append((blocked_match.group("lock"), blocked_match.group("cls")))
            continue

        wait_match = LOCK_WAITING_RE.match(line)
        if wait_match:
            current["waiting"].append((wait_match.group("lock"), wait_match.group("cls")))
            continue

        held_match = LOCK_HELD_RE.match(line)
        if held_match:
            current["locked"].append((held_match.group("lock"), held_match.group("cls")))
            continue

    return {
        "threads": threads,
        "deadlock_reported": deadlock_reported,
        "deadlock_threads": deadlock_threads,
    }


def _thread_pool(name):
    match = re.match(r"^(.*?)-\d+$", name or "")
    return match.group(1) if match else (name or "")


def _frame_class(frame):
    head = _strip_module((frame or "").split("(")[0].strip())
    if not head:
        return ""
    if "." not in head:
        return head
    return head.rsplit(".", 1)[0]


def _is_app_frame(frame, packages):
    cls = _frame_class(frame)
    if not cls:
        return False
    if packages:
        return any(cls == p or cls.startswith(p + ".") for p in packages)
    return not cls.startswith(FRAMEWORK_PREFIXES)


def _find_cycles(edges):
    """wait-for 图找环；返回去重后的线程名列表。"""
    cycles = []
    seen = set()

    def walk(start, node, path, on_path):
        for nxt in edges.get(node, ()):
            if nxt == start:
                key = frozenset(path)
                if key not in seen:
                    seen.add(key)
                    cycles.append(list(path))
            elif nxt not in on_path and len(path) < 20:
                walk(start, nxt, path + [nxt], on_path | {nxt})

    for node in list(edges):
        walk(node, node, [node], {node})
    return cycles[:5]


def aggregate_threads(dumps, top_cpu=None, stack_packages=()):
    """把多次线程栈合并成报告里的 threads 段。"""
    dumps = [d for d in (dumps or []) if isinstance(d, dict)]
    if not dumps:
        return {
            "pools": [], "top_cpu": [], "hot_methods": [], "hot_stacks": [],
            "locks": [], "deadlocks": [], "sample_count": 0,
            "states": {}, "threads": [],
        }

    last = dumps[-1].get("threads") or []
    states = {}
    pools = {}
    for thread in last:
        state = thread.get("state") or "UNKNOWN"
        states[state] = states.get(state, 0) + 1
        pool = pools.setdefault(_thread_pool(thread.get("name")), {
            "prefix": _thread_pool(thread.get("name")),
            "count": 0, "blocked": 0, "waiting": 0,
        })
        pool["count"] += 1
        if state == "BLOCKED":
            pool["blocked"] += 1
        if state in ("WAITING", "TIMED_WAITING"):
            pool["waiting"] += 1

    hot = {}
    stacks = {}
    total_samples = len(dumps)
    for index, dump in enumerate(dumps):
        seen_frames = set()
        for thread in dump.get("threads") or []:
            frames = thread.get("frames") or []
            if not frames:
                continue
            top = frames[0]
            if top not in seen_frames:
                seen_frames.add(top)
                rec = hot.setdefault(top, {"frame": top, "samples": set(), "states": {}})
                rec["samples"].add(index)
                rec["states"][thread.get("state")] = rec["states"].get(thread.get("state"), 0) + 1
            signature = ";".join(frames[:12])
            if len(signature) > 2000:
                signature = signature[:2000]
            rec = stacks.setdefault(signature, {"frames": frames[:12], "count": 0})
            rec["count"] += 1

    hot_methods = []
    for frame, rec in hot.items():
        hot_methods.append({
            "frame": frame,
            "samples": len(rec["samples"]),
            "pct": _pct(len(rec["samples"]), total_samples),
            "state": next(iter(rec["states"])) if rec["states"] else "",
            "app": _is_app_frame(frame, stack_packages),
        })
    hot_methods.sort(key=lambda item: (-item["samples"], not item["app"], item["frame"]))
    hot_methods = hot_methods[:20]

    hot_stacks = []
    for signature, rec in stacks.items():
        hot_stacks.append({
            "count": rec["count"],
            "pct": _pct(rec["count"], max(1, total_samples * max(1, len(last)))),
            "frames": rec["frames"],
        })
    hot_stacks.sort(key=lambda item: (-item["count"], item["frames"][0] if item["frames"] else ""))
    hot_stacks = hot_stacks[:10]

    locks = {}

    def lock_rec(lock, cls):
        rec = locks.setdefault(lock, {
            "lock": lock, "class": cls or "",
            "blocked": set(), "parked": set(), "owners": set(),
        })
        rec["class"] = rec["class"] or cls or ""
        return rec

    for thread in last:
        # waiting to lock 才是「锁竞争」；parking/waiting 是正常的条件等待，
        # 不能把 http 线程池和 logback 的排队误报成锁竞争。
        for lock, cls in thread.get("blocked_on") or []:
            lock_rec(lock, cls)["blocked"].add(thread.get("name"))
        for lock, cls in thread.get("waiting") or []:
            lock_rec(lock, cls)["parked"].add(thread.get("name"))
        for lock, cls in thread.get("locked") or []:
            lock_rec(lock, cls)["owners"].add(thread.get("name"))

    lock_list = []
    for rec in locks.values():
        blocked = len(rec["blocked"])
        parked = len(rec["parked"])
        if not blocked and not parked:
            continue
        owners = sorted(name for name in rec["owners"] if name)
        threads = sorted(rec["blocked"] | rec["parked"])
        lock_list.append({
            "lock": rec["lock"],
            "class": rec["class"],
            "waiters": len(threads),
            "blocked": blocked,
            "parked": parked,
            "owner": owners[0] if owners else "",
            "owners": owners,
            "threads": threads,
        })
    lock_list.sort(key=lambda item: (-item["blocked"], -item["waiters"], item["lock"]))
    lock_list = lock_list[:10]

    # wait-for 环：A 阻塞在 B 持有的锁上 → A → B
    owners = {}
    for thread in last:
        for lock, _cls in thread.get("locked") or []:
            owners.setdefault(lock, set()).add(thread.get("name"))
    edges = {}
    waiting_locks = {}
    for thread in last:
        for lock, _cls in thread.get("blocked_on") or []:
            waiting_locks.setdefault(thread.get("name"), []).append(lock)
            for owner in owners.get(lock, ()):
                if owner and owner != thread.get("name"):
                    edges.setdefault(thread.get("name"), set()).add(owner)

    cycles = _find_cycles(edges)
    deadlocks = []
    for cycle in cycles:
        deadlocks.append({
            "threads": cycle,
            "locks": sorted({lock for name in cycle for lock in waiting_locks.get(name, [])}),
            "reported": bool(dumps[-1].get("deadlock_reported")),
        })
    if not deadlocks and dumps[-1].get("deadlock_reported"):
        deadlocks.append({
            "threads": dumps[-1].get("deadlock_threads") or [],
            "locks": [],
            "reported": True,
        })

    cpu_by_nid = {}
    for tid, cpu in (top_cpu or {}).items():
        try:
            cpu_by_nid["0x%x" % int(tid)] = float(cpu)
        except (TypeError, ValueError):
            continue
    threads_out = []
    for thread in last:
        frames = thread.get("frames") or []
        nid = (thread.get("nid") or "").lower()
        threads_out.append({
            "name": thread.get("name"),
            "nid": thread.get("nid"),
            "state": thread.get("state"),
            "daemon": thread.get("daemon"),
            "cpu_pct": cpu_by_nid.get(nid),
            "top_frame": frames[0] if frames else "",
            "blocked_on": [lock for lock, _cls in thread.get("blocked_on") or []],
            "waiting": [lock for lock, _cls in thread.get("waiting") or []],
        })
    threads_out.sort(key=lambda item: (-(item.get("cpu_pct") or 0), item.get("name") or ""))

    top_threads = [t for t in threads_out if t.get("cpu_pct") is not None]
    top_threads.sort(key=lambda item: -(item.get("cpu_pct") or 0))
    top_threads = top_threads[:5]

    return {
        "pools": sorted(pools.values(), key=lambda item: (-item["count"], item["prefix"]))[:10],
        "top_cpu": top_threads,
        "hot_methods": hot_methods,
        "hot_stacks": hot_stacks,
        "locks": lock_list,
        "deadlocks": deadlocks,
        "sample_count": total_samples,
        "states": states,
        "threads": threads_out[:200],
        "threads_total": len(last),
    }


# --------------------------------------------------------------------------
# 规则
# --------------------------------------------------------------------------

def build_findings(report):
    """根据报告里的事实生成结论。只输出「事实 + 建议」，不执行任何动作。"""
    findings = []
    jvm = report.get("jvm") or {}
    heap = jvm.get("heap") or {}
    regions = jvm.get("regions") or {}
    gc = jvm.get("gc") or {}
    gc_delta = jvm.get("gc_delta") or {}
    process = report.get("process") or {}
    system = report.get("system") or {}
    threads = report.get("threads") or {}
    memory = report.get("memory") or {}

    def add(rule, severity, title, detail, evidence, suggestion):
        findings.append({
            "rule": rule, "severity": severity, "title": title,
            "detail": detail, "evidence": evidence, "suggestion": suggestion,
        })

    heap_pct = heap.get("pct")
    if heap_pct is not None:
        if heap_pct >= 95:
            add("heap-critical", "critical", "堆内存接近上限",
                "堆使用率 %.1f%%（%s / %s MB）" % (heap_pct, heap.get("used_mb"), heap.get("max_mb")),
                ["jvm.heap.pct=%.1f" % heap_pct],
                "先确认是否有大对象/缓存未淘汰；必要时做 live histogram 或 heap dump")
        elif heap_pct >= 85:
            add("heap-high", "warning", "堆内存使用率偏高",
                "堆使用率 %.1f%%（%s / %s MB）" % (heap_pct, heap.get("used_mb"), heap.get("max_mb")),
                ["jvm.heap.pct=%.1f" % heap_pct],
                "观察 Old 区是否持续上涨；结合上一次报告判断是否泄漏")

    old_mb = regions.get("old_mb")
    old_cap = regions.get("old_capacity_mb")
    old_pct = _pct(old_mb, old_cap)
    if old_pct is not None and old_pct >= 70 and (gc_delta.get("fgc") or 0) > 0:
        add("old-high", "warning", "Full GC 后 Old 区仍然偏高",
            "Old 使用率 %.1f%%（%s / %s MB），窗口内 Full GC %s 次" % (
                old_pct, old_mb, old_cap, gc_delta.get("fgc")),
            ["jvm.regions.old_mb=%s" % old_mb, "jvm.gc_delta.fgc=%s" % gc_delta.get("fgc")],
            "重点看 Old 里是哪些类；用 live histogram / heap dump 确认是否泄漏")

    if (gc_delta.get("fgc") or 0) > 0:
        add("full-gc", "warning", "窗口内发生了 Full GC",
            "Full GC %s 次，累计 %s ms" % (gc_delta.get("fgc"), gc_delta.get("fgct_ms")),
            ["jvm.gc_delta.fgc=%s" % gc_delta.get("fgc")],
            "确认 Full GC 是自然触发还是堆压力；频繁发生要查内存增长")

    gc_time_pct = gc.get("gc_time_pct")
    if gc_time_pct is not None and gc_time_pct >= 10:
        add("gc-time-high", "warning", "GC 停顿占比偏高",
            "窗口内 GC 时间占比 %.1f%%" % gc_time_pct,
            ["jvm.gc.gc_time_pct=%.1f" % gc_time_pct],
            "看 GC 类型和堆分区；必要时调整堆/收集器或排查分配速率")

    metaspace_pct = gc.get("metaspace_pct")
    if metaspace_pct is not None and metaspace_pct >= 85:
        add("metaspace-high", "warning", "Metaspace 接近上限",
            "Metaspace 使用率 %.1f%%" % metaspace_pct,
            ["jvm.nonheap.metaspace_mb=%s" % (jvm.get("nonheap") or {}).get("metaspace_mb")],
            "确认是否频繁热部署/动态生成类；调大 MaxMetaspaceSize 只是缓解")

    thread_count = (jvm.get("threads") or {}).get("live") or process.get("threads")
    if thread_count and thread_count > 500:
        add("thread-high", "warning", "线程数偏多",
            "当前线程数 %s" % thread_count,
            ["jvm.threads.live=%s" % thread_count],
            "按线程名前缀看哪个池在涨；结合栈确认是否泄漏")

    deadlocks = threads.get("deadlocks") or []
    if deadlocks:
        names = ", ".join("/".join(d.get("threads") or []) for d in deadlocks[:3])
        add("deadlock", "critical", "检测到线程死锁",
            "涉及线程：%s" % (names or "（jstack 报告死锁）"),
            ["threads.deadlocks=%d" % len(deadlocks)],
            "先保留现场；确认锁顺序，必要时重启并修复加锁顺序")

    for lock in (threads.get("locks") or [])[:3]:
        blocked = lock.get("blocked") or 0
        if blocked >= 5:
            add("lock-contention", "warning", "检测到锁竞争",
                "%s 个线程阻塞在同一把锁 %s，持有者 %s" % (
                    blocked, lock.get("lock"), lock.get("owner") or "未知"),
                ["threads.locks[%s].blocked=%s" % (lock.get("lock"), blocked)],
                "看持有者卡在哪；确认是否有长事务/慢 IO 占着锁")

    cpu_pct = process.get("cpu_pct")
    series = report.get("series") or []
    hot_ticks = [row for row in series[-3:] if (row.get("cpu_pct") or 0) >= 80]
    if cpu_pct is not None and len(hot_ticks) >= 3:
        add("cpu-high", "warning", "CPU 持续偏高",
            "最近 3 个采样点 CPU 均超过 80%%（当前 %.1f%%）" % cpu_pct,
            ["process.cpu_pct=%.1f" % cpu_pct],
            "看 Top CPU 线程和它们的栈；区分业务计算、GC、锁自旋")

    fds = process.get("fds")
    fd_limit = process.get("fd_limit")
    fd_pct = _pct(fds, fd_limit)
    if fd_pct is not None and fd_pct >= 80:
        add("fd-high", "warning", "文件句柄接近上限",
            "FD 使用率 %.1f%%（%s / %s）" % (fd_pct, fds, fd_limit),
            ["process.fds=%s" % fds, "process.fd_limit=%s" % fd_limit],
            "查是否有连接/文件未关闭；必要时调大 ulimit 只是缓解")

    disk_pct = (system.get("disk") or {}).get("used_pct")
    if disk_pct is not None and disk_pct >= 85:
        add("disk-high", "warning", "部署磁盘空间不足",
            "磁盘使用率 %.1f%%" % disk_pct,
            ["system.disk.used_pct=%.1f" % disk_pct],
            "清理日志/备份/构建包，确认不是本次诊断的 dump 占满")

    swap_used = system.get("swap_used_mb")
    if swap_used and swap_used > 0:
        add("swap-used", "info", "系统在使用 swap",
            "swap 已用 %s MB；如果持续换入换出，延迟会明显上升" % swap_used,
            ["system.swap_used_mb=%s" % swap_used],
            "结合系统内存和 RSS 判断是否内存压力")

    growing = memory.get("growing") or []
    if growing:
        top = growing[0]
        heap_used = heap.get("used_mb") or 0
        if (top.get("bytes_delta") or 0) > 50 * 1024 * 1024 or (
                heap_used and (top.get("bytes_delta") or 0) > heap_used * 1024 * 1024 * 0.1):
            approximate = (memory.get("histo_mode") or "") != "live"
            detail = "%s 较上次增加 %.1f MB" % (
                top.get("class"), (top.get("bytes_delta") or 0) / 1048576.0)
            if approximate:
                detail += "；近似直方图包含不可达对象，建议用 live 复核"
            add("class-growth", "info" if approximate else "warning",
                "某个类的内存占用增长明显" if not approximate else "某个类增长明显（近似，需复核）",
                detail,
                ["memory.growing[0].bytes_delta=%s" % top.get("bytes_delta")],
                "确认这个类是否缓存/集合未淘汰；必要时做 heap dump 看引用链")

    order = {"critical": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda item: (order.get(item["severity"], 9), item["rule"]))
    return findings


# --------------------------------------------------------------------------
# 报告构建
# --------------------------------------------------------------------------

class ReportBuilder(object):
    """消费 ``REMOTE_DIAG`` 的标记流，产出报告 dict。

    用法::

        builder = ReportBuilder(meta, previous=last_report)
        for line in lines:
            builder.feed(line)
        report = builder.finish()
    """

    def __init__(self, meta=None, previous=None):
        self.meta = dict(meta or {})
        self.previous = previous or None
        self.pid = None
        self.pid_source = ""
        self.java_major = None
        self.jdk_home = ""
        self.error = None
        self.errors = []
        self.done = False

        self._section = None
        self._section_lines = []
        self._in_sample = False
        self._sample_lines = []
        self._samples = []
        self._jstat_lines = []
        self._top_lines = []
        self._sys_lines = []
        self._heap_lines = []
        self._flags_lines = []
        self._histo_lines = []
        self._tick = None
        self._ticks = []
        self._prev_tick = None
        self._first_tick_ts = None

        self._raw_stack = ""

    # ---- 流式消费 ----------------------------------------------------
    def feed(self, line):
        text = "" if line is None else str(line).rstrip("\r\n")
        if text.startswith("@@"):
            self._marker(text)
            return
        if self._in_sample:
            self._sample_lines.append(text)
        elif self._section:
            self._section_lines.append(text)

    def _marker(self, line):
        body = line[2:]
        if " " in body:
            name, arg = body.split(" ", 1)
        else:
            name, arg = body, ""
        name = name.strip().upper()
        arg = arg.strip()

        if name == "PID":
            parts = arg.split()
            if parts:
                self.pid = parts[0]
                self.pid_source = parts[1] if len(parts) > 1 else ""
            return
        if name == "JAVA":
            parts = arg.split()
            if parts:
                self.java_major = _num(parts[0])
            if len(parts) > 1:
                self.jdk_home = parts[1]
            return
        if name == "TICK":
            self._finish_tick()
            parts = arg.split()
            self._tick = {
                "n": _num(parts[0]) if parts else None,
                "ts": _num(parts[1]) if len(parts) > 1 else None,
                "rss_kb": None, "vsz_kb": None, "threads": None,
                "fds": None, "fd_limit": None, "stat": {},
            }
            if self._tick.get("ts") and self._first_tick_ts is None:
                self._first_tick_ts = self._tick["ts"]
            return
        if name == "PS":
            if self._tick is None:
                self._tick = {"n": None, "ts": None, "stat": {}}
            parts = arg.split()
            values = [_num(part) for part in parts]
            while len(values) < 3:
                values.append(None)
            self._tick["rss_kb"], self._tick["vsz_kb"], self._tick["threads"] = values[:3]
            return
        if name == "STAT":
            if self._tick is None:
                return
            for token in arg.split():
                if "=" not in token:
                    continue
                key, value = token.split("=", 1)
                self._tick["stat"][key] = _num(value)
            return
        if name == "FD":
            if self._tick is None:
                self._tick = {"n": None, "ts": None, "stat": {}}
            parts = arg.split()
            if parts:
                self._tick["fds"] = _num(parts[0])
            if len(parts) > 1:
                self._tick["fd_limit"] = _num(parts[1])
            return
        if name == "JSTAT":
            self._jstat_lines.append(arg)
            return
        if name == "SAMPLE":
            self._finish_section()
            self._finish_sample()
            self._in_sample = True
            self._sample_lines = []
            return
        if name == "SAMPLE_END":
            self._finish_sample()
            return
        if name == "TOPLINE":
            self._top_lines.append(arg)
            return
        if name == "SYS":
            self._sys_lines.append(arg)
            return
        if name in ("HEAP", "FLAGS", "CMDLINE", "HISTO", "TOP"):
            self._finish_section()
            self._section = name.lower()
            self._section_lines = []
            return
        if name == "ERROR":
            parts = arg.split(" ", 1)
            code = parts[0] if parts else "error"
            message = parts[1] if len(parts) > 1 else ""
            self.errors.append({"code": code, "message": message})
            if not self.error:
                self.error = message or code
            return
        if name == "END":
            self._finish_section()
            self._finish_sample()
            self._finish_tick()
            self.done = True
            return

    def _finish_section(self):
        if not self._section:
            return
        lines = self._section_lines
        if self._section == "heap":
            self._heap_lines = list(lines)
        elif self._section == "flags":
            self._flags_lines = list(lines)
        elif self._section == "histo":
            self._histo_lines = list(lines)
        elif self._section == "top":
            self._top_lines.extend(lines)
        self._section = None
        self._section_lines = []

    def _finish_sample(self):
        if not self._in_sample:
            return
        if self._sample_lines:
            raw = "\n".join(self._sample_lines)
            if not self._raw_stack:
                self._raw_stack = raw
            self._samples.append(parse_thread_dump(self._sample_lines))
        self._sample_lines = []
        self._in_sample = False

    def _finish_tick(self):
        tick = self._tick
        if not tick:
            return
        stat = tick.get("stat") or {}
        for key in STATUS_KEYS:
            if stat.get(key) is not None:
                stat[key.lower()] = stat[key]
        tick["rss_kb"] = tick.get("rss_kb") or stat.get("vmrss")
        tick["vsz_kb"] = tick.get("vsz_kb") or stat.get("vmsize")
        tick["threads"] = tick.get("threads") or stat.get("threads")

        cpu_pct = None
        prev = self._prev_tick
        if prev and prev.get("stat") and stat.get("utime") is not None and stat.get("stime") is not None:
            prev_stat = prev.get("stat") or {}
            try:
                clk = float(stat.get("clk") or prev_stat.get("clk") or 100)
                delta = ((stat.get("utime") or 0) - (prev_stat.get("utime") or 0) +
                         (stat.get("stime") or 0) - (prev_stat.get("stime") or 0))
                interval = float(self.meta.get("interval_ms") or 1000) / 1000.0
                if delta >= 0 and clk > 0 and interval > 0:
                    cpu_pct = round(delta / clk / interval * 100.0, 1)
            except (TypeError, ValueError, ZeroDivisionError):
                cpu_pct = None
        tick["cpu_pct"] = cpu_pct
        self._ticks.append(tick)
        self._prev_tick = tick
        self._tick = None

    # ---- 报告 --------------------------------------------------------
    def snapshot(self):
        return self._build(partial=True)

    def finish(self):
        self._finish_section()
        self._finish_sample()
        self._finish_tick()
        report = self._build(partial=False)
        report["findings"] = build_findings(report)
        report["partial"] = False
        return report

    @property
    def raw_stack(self):
        return self._raw_stack

    @property
    def raw_jstat(self):
        return "\n".join(self._jstat_lines)

    @property
    def raw_histo(self):
        return "\n".join(self._histo_lines)

    def _build(self, partial=False):
        jstat_rows = parse_jstat(self._jstat_lines)
        first = jstat_rows[0] if jstat_rows else {}
        last = jstat_rows[-1] if jstat_rows else {}
        heap_info = parse_heap_info(self._heap_lines)
        flags = parse_flags(self._flags_lines)
        sys_info = parse_sys(self._sys_lines)
        top_cpu = parse_top(self._top_lines)

        ticks = list(self._ticks)
        if partial and self._tick:
            # 运行中轮询时，当前这一秒还没等到下一个 @@TICK，也要能看到。
            ticks.append(dict(self._tick))
        last_tick = ticks[-1] if ticks else {}
        first_tick = ticks[0] if ticks else {}

        heap_from_jstat = _jstat_heap(last)
        heap_used = heap_from_jstat.get("heap_used_mb")
        heap_capacity = heap_from_jstat.get("heap_capacity_mb")
        if heap_used is None:
            heap_used = heap_info.get("heap_used_mb")
        if heap_capacity is None:
            heap_capacity = heap_info.get("heap_capacity_mb")
        max_heap = flags.get("max_heap_mb") or heap_capacity
        heap_pct = _pct(heap_used, max_heap) if (heap_used is not None and max_heap) else None

        regions = {
            "eden_mb": heap_from_jstat.get("eden_mb", heap_info.get("eden_mb")),
            "eden_capacity_mb": heap_from_jstat.get("eden_capacity_mb", heap_info.get("eden_capacity_mb")),
            "old_mb": heap_from_jstat.get("old_mb", heap_info.get("old_mb")),
            "old_capacity_mb": heap_from_jstat.get("old_capacity_mb", heap_info.get("old_capacity_mb")),
            "survivor_mb": heap_from_jstat.get("survivor_mb", heap_info.get("survivor_mb")),
            "survivor_capacity_mb": heap_from_jstat.get("survivor_capacity_mb"),
        }

        meta_used = heap_from_jstat.get("metaspace_mb", heap_info.get("metaspace_mb"))
        meta_cap = heap_from_jstat.get("metaspace_capacity_mb", heap_info.get("metaspace_capacity_mb"))
        meta_max = flags.get("max_metaspace_mb")
        metaspace_pct = _pct(meta_used, meta_max or meta_cap)

        ygct = (last.get("ygct") or 0) * 1000.0
        fgct = (last.get("fgct") or 0) * 1000.0
        first_ygct = (first.get("ygct") or 0) * 1000.0
        first_fgct = (first.get("fgct") or 0) * 1000.0
        gc_delta = {
            "ygc": (last.get("ygc") or 0) - (first.get("ygc") or 0) if jstat_rows else None,
            "ygct_ms": round(ygct - first_ygct, 1) if jstat_rows else None,
            "fgc": (last.get("fgc") or 0) - (first.get("fgc") or 0) if jstat_rows else None,
            "fgct_ms": round(fgct - first_fgct, 1) if jstat_rows else None,
        }
        window_seconds = float(self.meta.get("seconds") or 15)
        gc_time_pct = None
        if gc_delta.get("ygct_ms") is not None:
            gc_time_pct = round(
                ((gc_delta.get("ygct_ms") or 0) + (gc_delta.get("fgct_ms") or 0)) /
                max(1.0, window_seconds * 1000.0) * 100.0, 1)

        thread_agg = aggregate_threads(
            self._samples, top_cpu=top_cpu,
            stack_packages=tuple(self.meta.get("stack_packages") or ()),
        )
        thread_live = thread_agg.get("threads_total") or last_tick.get("threads")
        if thread_agg.get("states"):
            thread_states = thread_agg["states"]
        else:
            thread_states = {}

        series = self._series(jstat_rows, ticks)
        histo = parse_histo(self._histo_lines)
        top_classes = []
        heap_used_bytes = (heap_used or 0) * 1024 * 1024
        for item in histo[:50]:
            top_classes.append({
                "class": item["class"],
                "display": item["display"],
                "instances": item["instances"],
                "bytes": item["bytes"],
                "pct": _pct(item["bytes"], heap_used_bytes) if heap_used_bytes else None,
            })
        growing = self._growing(top_classes)

        error_codes = {item.get("code") for item in self.errors if isinstance(item, dict)}
        if "attach_denied" in error_codes:
            attach = "denied"
        elif error_codes & {"jre_mode", "jre_no_log"}:
            attach = "degraded"
        elif self._samples:
            attach = "ok"
        elif self.error:
            attach = "degraded"
        else:
            attach = "unknown"

        report = {
            "report_version": VERSION,
            "job": self.meta.get("job", ""),
            "project": self.meta.get("project", ""),
            "host": self.meta.get("host", ""),
            "started": self.meta.get("started", ""),
            "ended": self.meta.get("ended", ""),
            "duration": self.meta.get("duration"),
            "partial": bool(partial),
            "source": {
                "primary": "jvm" if self.java_major else "proc",
                "pid": int(self.pid) if str(self.pid or "").isdigit() else None,
                "pid_source": self.pid_source,
                "jdk": "%s" % self.java_major if self.java_major else "",
                "jdk_major": self.java_major,
                "jdk_home": self.jdk_home,
                "gc": flags.get("gc") or heap_info.get("gc_type") or "",
                "attach": attach,
                "actuator": None,
                "gc_log": None,
            },
            "window": {
                "seconds": self.meta.get("seconds"),
                "interval_ms": self.meta.get("interval_ms"),
                "ticks": len(ticks),
                "dumps": len(self._samples),
                "histo": self.meta.get("histo"),
            },
            "process": {
                "rss_mb": _kb_to_mb(last_tick.get("rss_kb")),
                "vsz_mb": _kb_to_mb(last_tick.get("vsz_kb")),
                "cpu_pct": last_tick.get("cpu_pct"),
                "threads": last_tick.get("threads"),
                "fds": last_tick.get("fds"),
                "fd_limit": last_tick.get("fd_limit"),
                "uptime_s": None,
                "ctxt_switches": {
                    "voluntary": (last_tick.get("stat") or {}).get("voluntary_ctxt_switches"),
                    "nonvoluntary": (last_tick.get("stat") or {}).get("nonvoluntary_ctxt_switches"),
                },
                "io": {},
            },
            "system": {
                "cores": sys_info.get("cores"),
                "load1": sys_info.get("load1"),
                "load5": sys_info.get("load5"),
                "load15": sys_info.get("load15"),
                "mem_total_mb": sys_info.get("mem_total_mb"),
                "mem_available_mb": sys_info.get("mem_available_mb"),
                "swap_used_mb": sys_info.get("swap_used_mb"),
                "disk": {
                    "path": self.meta.get("remote_root", ""),
                    "total_gb": round((sys_info.get("disk_total_kb") or 0) / 1048576.0, 1),
                    "used_pct": _pct(sys_info.get("disk_used_kb"), sys_info.get("disk_total_kb")),
                },
                "cgroup_limit_mb": None,
            },
            "jvm": {
                "version": "%s" % self.java_major if self.java_major else "",
                "max_heap_mb": max_heap,
                "heap": {
                    "used_mb": heap_used,
                    "committed_mb": heap_capacity,
                    "max_mb": max_heap,
                    "pct": heap_pct,
                },
                "regions": regions,
                "nonheap": {
                    "metaspace_mb": meta_used,
                    "metaspace_capacity_mb": meta_cap,
                    "metaspace_max_mb": meta_max,
                    "metaspace_pct": metaspace_pct,
                    "ccs_mb": heap_from_jstat.get("ccs_mb", heap_info.get("ccs_mb")),
                    "codecache_mb": None,
                },
                "gc": {
                    "ygc": last.get("ygc"),
                    "ygct_ms": round(ygct, 1) if jstat_rows else None,
                    "fgc": last.get("fgc"),
                    "fgct_ms": round(fgct, 1) if jstat_rows else None,
                    "gc_time_pct": gc_time_pct,
                    "last_cause": None,
                    "metaspace_pct": metaspace_pct,
                },
                "gc_delta": gc_delta,
                "threads": {
                    "live": thread_live,
                    "daemon": sum(1 for t in thread_agg.get("threads") or [] if t.get("daemon")),
                    "peak": None,
                    "states": thread_states,
                },
                "classes": None,
                "flags": {
                    "xmx": ("%sm" % int(max_heap)) if max_heap else "",
                    "xms": ("%sm" % int(flags.get("initial_heap_mb"))) if flags.get("initial_heap_mb") else "",
                    "gc": flags.get("gc") or "",
                    "nmt": bool(flags.get("nmt")),
                },
                "virtual_threads": {"supported": bool(self.java_major and self.java_major >= 21), "count": None},
            },
            "series": series,
            "threads": {
                "pools": thread_agg.get("pools", []),
                "top_cpu": thread_agg.get("top_cpu", []),
                "hot_methods": thread_agg.get("hot_methods", []),
                "hot_stacks": thread_agg.get("hot_stacks", []),
                "locks": thread_agg.get("locks", []),
                "deadlocks": thread_agg.get("deadlocks", []),
                "sample_count": thread_agg.get("sample_count", 0),
                "states": thread_states,
                "threads": thread_agg.get("threads", []),
                "threads_total": thread_agg.get("threads_total"),
            },
            "memory": {
                "histo_mode": self.meta.get("histo") if histo else None,
                "histo_pause_ms": None,
                "top_classes": top_classes,
                "growing": growing,
                "signals": [],
            },
            "findings": [],
            "ai": {"enabled": False, "model": None, "generated_at": None,
                   "summary": None, "hypotheses": []},
            "raw": {
                "stack_available": bool(self.raw_stack),
                "histo_available": bool(histo),
                "truncated": False,
            },
            "error": self.error or "",
            "errors": list(self.errors),
        }
        if not partial:
            report["findings"] = build_findings(report)
        return report

    def _series(self, jstat_rows, ticks=None):
        ticks = list(self._ticks if ticks is None else ticks)
        rows = []
        count = max(len(ticks), len(jstat_rows))
        for index in range(count):
            tick = ticks[index] if index < len(ticks) else {}
            jrow = jstat_rows[index] if index < len(jstat_rows) else {}
            heap = _jstat_heap(jrow)
            row = {
                "t": index,
                "ts": tick.get("ts"),
                "rss_mb": _kb_to_mb(tick.get("rss_kb")),
                "threads": tick.get("threads"),
                "fds": tick.get("fds"),
                "cpu_pct": tick.get("cpu_pct"),
                "heap_used_mb": heap.get("heap_used_mb"),
                "old_used_mb": heap.get("old_mb"),
                "metaspace_mb": heap.get("metaspace_mb"),
                "gc_ms": round(((jrow.get("ygct") or 0) + (jrow.get("fgct") or 0)) * 1000.0, 1)
                if jrow else None,
            }
            if any(value is not None for key, value in row.items() if key != "t"):
                rows.append(row)
        return rows

    def _growing(self, top_classes):
        previous = self.previous or {}
        prev_memory = previous.get("memory") or {}
        prev_top = prev_memory.get("top_classes") or []
        if not prev_top or not top_classes:
            return []
        prev_map = {item.get("class"): item for item in prev_top if item.get("class")}
        growing = []
        for item in top_classes:
            old = prev_map.get(item.get("class"))
            if not old:
                continue
            bytes_delta = (item.get("bytes") or 0) - (old.get("bytes") or 0)
            inst_delta = (item.get("instances") or 0) - (old.get("instances") or 0)
            if bytes_delta > 0:
                growing.append({
                    "class": item.get("class"),
                    "display": item.get("display"),
                    "instances_delta": inst_delta,
                    "bytes_delta": bytes_delta,
                    "since": previous.get("started") or "",
                })
        growing.sort(key=lambda item: -item["bytes_delta"])
        return growing[:10]
