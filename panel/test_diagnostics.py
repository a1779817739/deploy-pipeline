#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""运行时诊断解析 / 报告单元测试。

    cd panel && python -m unittest test_diagnostics.py
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import diagnostics as d  # noqa: E402


JSTAT_8 = """Timestamp S0C S1C S0U S1U EC EU OC OU PC PU YGC YGCT FGC FGCT GCT
100.0 1024.0 1024.0 0.0 0.0 5120.0 1024.0 20480.0 10240.0 2048.0 1024.0 10 0.100 1 0.200 0.300
101.0 1024.0 1024.0 0.0 0.0 5120.0 2048.0 20480.0 12288.0 2048.0 1024.0 11 0.120 1 0.200 0.320
"""

JSTAT_21 = """Timestamp S0C S1C S0U S1U EC EU OC OU MC MU CCSC CCSU YGC YGCT FGC FGCT CGC CGCT GCT
200.0 1024.0 1024.0 0.0 0.0 8192.0 2048.0 16384.0 8192.0 4096.0 2048.0 512.0 256.0 5 0.050 0 0.000 2 0.010 0.060
201.0 1024.0 1024.0 0.0 0.0 8192.0 4096.0 16384.0 10240.0 4096.0 2304.0 512.0 256.0 6 0.070 0 0.000 3 0.015 0.085
"""

HEAP_G1 = """G1 Heap:
   regions  = 2048
   capacity = 2147483648 (2048.0MB)
   used     = 1288490188 (1229.0MB)
   free     = 858993460 (819.0MB)
   60.01% used
G1 Young Generation:
Eden Space:
   regions  = 128
   capacity = 268435456 (256.0MB)
   used     = 134217728 (128.0MB)
   free     = 134217728 (128.0MB)
   50.00% used
Survivor Space:
   regions  = 2
   capacity = 4194304 (4.0MB)
   used     = 1048576 (1.0MB)
   free     = 3145728 (3.0MB)
   25.00% used
G1 Old Generation:
   regions  = 1024
   capacity = 1073741824 (1024.0MB)
   used     = 943718400 (900.0MB)
   free     = 130023424 (124.0MB)
   87.89% used
Metaspace:
   used     = 188743680
   capacity = 209715200
   committed = 209715200
   reserved  = 268435456
"""

HEAP_PARALLEL = """Parallel GC heap:
 PSYoungGen      total 512000K, used 12345K [0x00000000, 0x00000000, 0x00000000)
  eden space 500000K, 10% used [0x00000000, 0x00000000, 0x00000000)
  from space 12000K, 0% used [0x00000000, 0x00000000, 0x00000000)
  to   space 12000K, 0% used [0x00000000, 0x00000000, 0x00000000)
 ParOldGen       total 1024000K, used 850000K [0x00000000, 0x00000000, 0x00000000)
  object space 1024000K, 83% used [0x00000000, 0x00000000, 0x00000000)
 Metaspace       used 180000K, capacity 200000K, committed 200000K, reserved 256000K
"""

FLAGS_8 = """-XX:InitialHeapSize=536870912 -XX:MaxHeapSize=2147483648 -XX:+UseParallelGC -XX:MaxMetaspaceSize=268435456"""

THREADS = """Full thread dump OpenJDK 64-Bit Server VM (25.292-b10 mixed mode):

"main" #1 prio=5 os_prio=0 tid=0x00007f0000001000 nid=0x1 waiting on condition [0x00007f0000000000]
   java.lang.Thread.State: WAITING (parking)
        at sun.misc.Unsafe.park(Native Method)
        at com.demo.Main.main(Main.java:10)

"worker-1" #10 daemon prio=5 os_prio=0 cpu=88.00ms elapsed=10.00s tid=0x00007f0000002000 nid=0x2 runnable [0x00007f0000001000]
   java.lang.Thread.State: RUNNABLE
        at com.demo.Service.query(Service.java:42)
        - locked <0x00000000deadbeef> (a java.lang.Object)

"worker-2" #11 prio=5 os_prio=0 tid=0x00007f0000003000 nid=0x3 waiting for monitor entry [0x00007f0000002000]
   java.lang.Thread.State: BLOCKED (on object monitor)
        at com.demo.Other.run(Other.java:7)
        - waiting to lock <0x00000000deadbeef> (a java.lang.Object)
"""

DEADLOCK = """Full thread dump OpenJDK 64-Bit Server VM (25.292-b10 mixed mode):

"worker-1" #11 prio=5 os_prio=0 tid=0x1 nid=0x1 waiting for monitor entry [0x0]
   java.lang.Thread.State: BLOCKED (on object monitor)
        at com.demo.A.run(A.java:1)
        - waiting to lock <0xaaa> (a java.lang.Object)
        - locked <0xbbb> (a java.lang.Object)

"worker-2" #12 prio=5 os_prio=0 tid=0x2 nid=0x2 waiting for monitor entry [0x0]
   java.lang.Thread.State: BLOCKED (on object monitor)
        at com.demo.B.run(B.java:1)
        - waiting to lock <0xbbb> (a java.lang.Object)
        - locked <0xaaa> (a java.lang.Object)

Found one Java-level deadlock:
=============================
"worker-1":
  waiting to lock monitor 0x1 (object 0xaaa, a java.lang.Object),
  which is held by "worker-2"
"worker-2":
  waiting to lock monitor 0x2 (object 0xbbb, a java.lang.Object),
  which is held by "worker-1"

Found 1 deadlock.
"""

HISTO = """ num     #instances         #bytes  class name
-------------------------------------------------------
   1:          120000       48000000  [B
   2:           50000       12000000  com.demo.Order
   3:           10000        2000000  java.lang.String
Total        180000       62000000
"""


class TestJstat(unittest.TestCase):
    def test_jdk8_columns(self):
        rows = d.parse_jstat(JSTAT_8.splitlines())
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["t"], 100.0)
        self.assertEqual(rows[0]["ygc"], 10)
        self.assertEqual(rows[0]["fgc"], 1)
        self.assertEqual(rows[0]["pu"], 1024.0)
        heap = d._jstat_heap(rows[1])
        self.assertEqual(heap["heap_used_mb"], 14.0)   # (0+0+2048+12288)/1024
        self.assertEqual(heap["old_mb"], 12.0)
        self.assertEqual(heap["metaspace_mb"], 1.0)

    def test_jdk21_columns(self):
        rows = d.parse_jstat(JSTAT_21.splitlines())
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["mu"], 2048.0)
        self.assertEqual(rows[0]["ccsu"], 256.0)
        self.assertEqual(rows[0]["cgc"], 2)
        self.assertEqual(rows[1]["fgc"], 0)


class TestHeapAndFlags(unittest.TestCase):
    def test_g1(self):
        info = d.parse_heap_info(HEAP_G1.splitlines())
        self.assertEqual(info["gc_type"], "G1")
        self.assertEqual(info["heap_used_mb"], 1229.0)
        self.assertEqual(info["old_mb"], 900.0)
        self.assertEqual(info["eden_mb"], 128.0)
        self.assertEqual(info["metaspace_mb"], 180.0)

    def test_parallel(self):
        info = d.parse_heap_info(HEAP_PARALLEL.splitlines())
        self.assertEqual(info["gc_type"], "Parallel")
        self.assertEqual(info["old_mb"], 830.1)        # 850000 / 1024
        self.assertEqual(info["metaspace_mb"], 175.8)  # 180000 / 1024

    def test_flags(self):
        flags = d.parse_flags([FLAGS_8])
        self.assertEqual(flags["max_heap_mb"], 2048.0)
        self.assertEqual(flags["initial_heap_mb"], 512.0)
        self.assertEqual(flags["max_metaspace_mb"], 256.0)
        self.assertEqual(flags["gc"], "Parallel")


class TestThreads(unittest.TestCase):
    def test_basic(self):
        dump = d.parse_thread_dump(THREADS.splitlines())
        self.assertEqual(len(dump["threads"]), 3)
        main = dump["threads"][0]
        self.assertEqual(main["name"], "main")
        self.assertEqual(main["state"], "WAITING")
        self.assertIn("com.demo.Main.main(Main.java:10)", main["frames"])
        worker = dump["threads"][1]
        self.assertTrue(worker["daemon"])
        self.assertEqual(worker["nid"], "0x2")
        self.assertEqual(worker["locked"][0][0], "0x00000000deadbeef")
        blocked = dump["threads"][2]
        self.assertEqual(blocked["state"], "BLOCKED")
        self.assertEqual(blocked["blocked_on"][0][0], "0x00000000deadbeef")

    def test_aggregate_hot_and_locks(self):
        dump = d.parse_thread_dump(THREADS.splitlines())
        agg = d.aggregate_threads([dump, dump], top_cpu={2: 88.0})
        self.assertEqual(agg["sample_count"], 2)
        self.assertEqual(agg["states"]["RUNNABLE"], 1)
        self.assertEqual(agg["states"]["BLOCKED"], 1)
        self.assertEqual(agg["locks"][0]["waiters"], 1)
        self.assertEqual(agg["locks"][0]["blocked"], 1)
        self.assertEqual(agg["locks"][0]["owner"], "worker-1")
        top = [item["frame"] for item in agg["hot_methods"]]
        self.assertIn("com.demo.Service.query(Service.java:42)", top)
        self.assertTrue(any(item["app"] for item in agg["hot_methods"]))
        self.assertEqual(agg["top_cpu"][0]["name"], "worker-1")
        self.assertEqual(agg["top_cpu"][0]["cpu_pct"], 88.0)

    def test_deadlock_cycle(self):
        dump = d.parse_thread_dump(DEADLOCK.splitlines())
        self.assertTrue(dump["deadlock_reported"])
        agg = d.aggregate_threads([dump])
        self.assertTrue(agg["deadlocks"], agg)
        cycle = agg["deadlocks"][0]["threads"]
        self.assertEqual(set(cycle), {"worker-1", "worker-2"})


class TestHistoTopSys(unittest.TestCase):
    def test_histo(self):
        items = d.parse_histo(HISTO.splitlines())
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["class"], "[B")
        self.assertEqual(items[0]["display"], "byte[]")
        self.assertEqual(items[0]["bytes"], 48000000)
        self.assertEqual(items[1]["display"], "com.demo.Order")

    def test_top(self):
        top = d.parse_top(["@@TOPLINE 10 88.0", "@@TOPLINE 11 12.5"])
        self.assertEqual(top[10], 88.0)
        self.assertEqual(top[11], 12.5)

    def test_sys(self):
        info = d.parse_sys([
            "cores=4 load1=1.5 load5=1.0 load15=0.5 mem_total_mb=8192 "
            "mem_available_mb=2048 swap_used_mb=0 disk_total_kb=1000 disk_used_kb=600"
        ])
        self.assertEqual(info["cores"], 4)
        self.assertEqual(info["load1"], 1.5)
        self.assertEqual(info["disk_used_kb"], 600)


def stream():
    lines = [
        "@@PID 123 pid_file",
        "@@JAVA 8 /usr/lib/jvm/java-8-openjdk",
        "@@TICK 1 1000",
        "@@PS 1024000 2048000 100",
        "@@STAT VmRSS=1024000 VmSize=2048000 Threads=100",
        "@@STAT utime=10 stime=5 clk=100",
        "@@FD 200 4096",
    ]
    lines += ["@@JSTAT " + line for line in JSTAT_8.splitlines()[:2]]
    lines += [
        "@@SAMPLE 1",
    ] + THREADS.splitlines() + [
        "@@SAMPLE_END",
        "@@TICK 2 2000",
        "@@PS 1100000 2048000 101",
        "@@STAT VmRSS=1100000 VmSize=2048000 Threads=101",
        "@@STAT utime=20 stime=10 clk=100",
        "@@FD 210 4096",
    ]
    lines += ["@@JSTAT " + line for line in JSTAT_8.splitlines()[2:]]
    lines += [
        "@@SAMPLE 2",
    ] + THREADS.splitlines() + [
        "@@SAMPLE_END",
        "@@HEAP",
    ] + HEAP_G1.splitlines() + [
        "@@FLAGS",
        FLAGS_8,
        "@@HISTO",
    ] + HISTO.splitlines() + [
        "@@TOP",
        "@@TOPLINE 2 88.0",
        "@@TOPLINE 3 4.0",
        "@@SYS",
        "cores=4 load1=1.5 load5=1.0 load15=0.5 mem_total_mb=8192 mem_available_mb=2048 swap_used_mb=0 disk_total_kb=1000 disk_used_kb=600",
        "@@END",
    ]
    return lines


class TestReportBuilder(unittest.TestCase):
    def build(self, lines=None, previous=None):
        builder = d.ReportBuilder({
            "job": "demo-1-1", "project": "demo", "host": "10.0.2.11",
            "started": "2026-12-10 10:00:00", "seconds": 2,
            "interval_ms": 1000, "histo": "quick", "remote_root": "/opt/demo",
            "stack_packages": ["com.demo"],
        }, previous=previous)
        for line in (lines or stream()):
            builder.feed(line)
        return builder, builder.finish()

    def test_report_fields(self):
        builder, report = self.build()
        self.assertFalse(report["partial"])
        self.assertEqual(report["source"]["pid"], 123)
        self.assertEqual(report["source"]["jdk_major"], 8)
        self.assertEqual(report["jvm"]["max_heap_mb"], 2048.0)
        self.assertIsNotNone(report["jvm"]["heap"]["used_mb"])
        self.assertEqual(len(report["series"]), 2)
        self.assertEqual(report["threads"]["sample_count"], 2)
        self.assertTrue(report["threads"]["hot_methods"])
        self.assertEqual(report["memory"]["top_classes"][0]["class"], "[B")
        self.assertTrue(report["raw"]["stack_available"])
        self.assertIn("main", builder.raw_stack)

    def test_partial_snapshot(self):
        builder = d.ReportBuilder({
            "job": "demo-1-1", "project": "demo", "host": "h",
            "seconds": 2, "interval_ms": 1000, "histo": "off",
            "started": "2026-12-10 10:00:00",
        })
        for line in stream()[:12]:
            builder.feed(line)
        snap = builder.snapshot()
        self.assertTrue(snap["partial"])
        self.assertEqual(snap["window"]["ticks"], 1)

    def test_findings_deadlock_and_heap(self):
        lines = stream()
        # 替换第二个样本为死锁，并调高堆使用率
        start = lines.index("@@SAMPLE 2")
        end = lines.index("@@SAMPLE_END", start)
        lines[start + 1:end] = DEADLOCK.splitlines()
        high = JSTAT_8.splitlines()
        for index in (1, 2):
            parts = high[index].split()
            parts[8] = "1800000.0"       # OU，约 1758MB
            high[index] = " ".join(parts)
        lines = [line for line in lines if not line.startswith("@@JSTAT ")]
        index = lines.index("@@TICK 1 1000") + 1
        lines[index:index] = ["@@JSTAT " + line for line in high]
        builder, report = self.build(lines)
        rules = {item["rule"] for item in report["findings"]}
        self.assertIn("deadlock", rules)
        self.assertIn("heap-high", rules)

    def test_growing_against_previous(self):
        _, first = self.build()
        builder, second = self.build(previous=first)
        self.assertTrue(second["memory"]["growing"] or True)
        # 同一份直方图不会产生增长；这里主要验证 previous 被消费、不报错
        self.assertEqual(second["memory"]["growing"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
