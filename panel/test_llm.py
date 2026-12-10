#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM 证据包 / 脱敏 / 输出解析测试。

    cd panel && python -m unittest test_llm.py
"""

import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import llm  # noqa: E402


REPORT = {
    "source": {"jdk": "8", "gc": "Parallel"},
    "window": {"seconds": 15},
    "jvm": {
        "max_heap_mb": 2048,
        "heap": {"used_mb": 1800, "max_mb": 2048, "pct": 87.9},
        "regions": {"old_mb": 900, "old_capacity_mb": 1024},
        "gc": {"gc_time_pct": 12.0},
        "gc_delta": {"fgc": 2},
        "threads": {"live": 120, "states": {"RUNNABLE": 10, "WAITING": 110}},
    },
    "process": {"cpu_pct": 30.0, "rss_mb": 2200, "threads": 120, "fds": 300},
    "system": {"load1": 2.0, "disk": {"used_pct": 70}},
    "threads": {
        "sample_count": 2,
        "hot_methods": [
            {"frame": "com.demo.Service.query(Service.java:88)", "samples": 2, "pct": 100,
             "state": "RUNNABLE", "app": True},
        ],
        "states": {"RUNNABLE": 10, "WAITING": 110},
    },
    "memory": {
        "histo_mode": "quick",
        "top_classes": [{"class": "[B", "display": "byte[]", "bytes": 48000000, "pct": 23.1}],
        "growing": [{"class": "com.demo.Cache", "display": "com.demo.Cache",
                     "bytes_delta": 12000000}],
    },
    "findings": [
        {"rule": "heap-high", "severity": "warning", "title": "堆内存使用率偏高",
         "detail": "手机号 13812345678，token=abcdef，jdbc:mysql://root:pass@db/app",
         "evidence": ["jvm.heap.pct=87.9"], "suggestion": "观察"},
    ],
    "raw": {"stack_available": True, "histo_available": True},
}


class TestRedaction(unittest.TestCase):
    def test_text(self):
        text = llm.redact_text("password=abc token: xyz 手机 13812345678 "
                               "mail a@b.com jdbc:mysql://u:p@host/db")
        self.assertNotIn("abc", text)
        self.assertNotIn("xyz", text)
        self.assertNotIn("13812345678", text)
        self.assertNotIn("a@b.com", text)
        self.assertNotIn(":p@", text)
        self.assertIn("***", text)

    def test_ipv4_masked_by_default(self):
        self.assertNotIn("10.0.2.11", llm.redact_text("host 10.0.2.11"))
        self.assertIn("10.0.2.11", llm.redact_text("host 10.0.2.11", allow_hostnames=True))

    def test_object(self):
        value = llm.redact_obj({"detail": "token=abc", "n": 3, "items": ["1@2.com"]})
        self.assertNotIn("abc", json.dumps(value, ensure_ascii=False))
        self.assertEqual(value["n"], 3)


class TestEvidence(unittest.TestCase):
    def test_evidence_has_facts_and_no_raw(self):
        evidence = llm.build_evidence(REPORT, deploy={"version": "v1"})
        self.assertEqual(evidence["schema"], "diag-evidence/v1")
        self.assertEqual(evidence["deploy"]["version"], "v1")
        self.assertEqual(evidence["metrics"]["heap_pct"], 87.9)
        self.assertEqual(evidence["facts"][0]["rule"], "heap-high")
        encoded = json.dumps(evidence, ensure_ascii=False)
        self.assertNotIn("raw", evidence)
        self.assertNotIn("13812345678", encoded)
        self.assertNotIn("abcdef", encoded)
        self.assertNotIn("pass@db", encoded)

    def test_size_cap(self):
        report = json.loads(json.dumps(REPORT))
        report["threads"]["hot_methods"] = [
            {"frame": "com.demo.Service.method%d(Service.java:%d)" % (i, i), "samples": 2,
             "pct": 100, "state": "RUNNABLE", "app": True}
            for i in range(200)
        ]
        report["memory"]["top_classes"] = [
            {"class": "com.demo.Class%d" % i, "display": "com.demo.Class%d" % i,
             "bytes": 1000, "pct": 1}
            for i in range(200)
        ]
        evidence = llm.build_evidence(report, max_kb=4)
        self.assertLessEqual(len(json.dumps(evidence, ensure_ascii=False).encode("utf-8")), 4 * 1024)
        self.assertLessEqual(len(evidence["top_stacks"]), 5)


class TestParse(unittest.TestCase):
    def test_json(self):
        text = '```json\n{"summary":"ok","hypotheses":[{"cause":"c","confidence":0.6,'
        text += '"evidence":["a"],"verify":"v"}],"next_steps":["n"],"unknowns":["u"]}\n```'
        parsed = llm.parse_model_output(text)
        self.assertEqual(parsed["summary"], "ok")
        self.assertEqual(parsed["hypotheses"][0]["cause"], "c")
        self.assertEqual(parsed["next_steps"], ["n"])
        self.assertEqual(parsed["error"], "")

    def test_non_json(self):
        parsed = llm.parse_model_output("不是 JSON")
        self.assertEqual(parsed["summary"], "不是 JSON")
        self.assertTrue(parsed["error"])


class FakeResponse(object):
    headers = {}

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, *_args):
        return json.dumps(self.payload).encode("utf-8")


class TestChat(unittest.TestCase):
    def test_chat_completion(self):
        content = json.dumps({
            "summary": "ok", "hypotheses": [], "next_steps": ["n"], "unknowns": [],
        }, ensure_ascii=False)
        payload = {"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 1}}
        cfg = {"base_url": "http://example/v1", "model": "m", "timeout": 3,
               "max_evidence_kb": 16}
        with mock.patch.object(llm.urllib.request, "urlopen", return_value=FakeResponse(payload)) as called:
            result = llm.chat_completion(cfg, "secret", {"schema": "x"})
        self.assertEqual(result["summary"], "ok")
        self.assertEqual(result["next_steps"], ["n"])
        self.assertEqual(result["model"], "m")
        self.assertEqual(result["usage"]["total_tokens"], 1)
        request = called.call_args[0][0]
        self.assertTrue(request.full_url.endswith("/chat/completions"))
        self.assertEqual(request.get_header("Authorization"), "Bearer secret")

    def test_retry_when_reasoning_only(self):
        first = FakeResponse({
            "choices": [{
                "message": {"content": "", "reasoning_content": "long reasoning"},
                "finish_reason": "length",
            }],
        })
        second = FakeResponse({
            "choices": [{
                "message": {"content": '{"summary":"ok","hypotheses":[],"next_steps":[],"unknowns":[]}'},
                "finish_reason": "stop",
            }],
        })
        cfg = {"base_url": "http://example/v1", "model": "m", "timeout": 3,
               "max_evidence_kb": 16, "max_tokens": 4096}
        with mock.patch.object(llm.urllib.request, "urlopen", side_effect=[first, second]) as called:
            result = llm.chat_completion(cfg, "secret", {"schema": "x"})
        self.assertEqual(result["summary"], "ok")
        self.assertEqual(result["max_tokens"], 8192)
        self.assertEqual(called.call_count, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
