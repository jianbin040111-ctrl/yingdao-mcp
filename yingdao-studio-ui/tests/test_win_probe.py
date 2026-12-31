"""Offline read-only probe checks."""

import json
import unittest
from unittest.mock import Mock, patch

from core import Node
from probe_windows import scan, summarize


def control(role, name, auto_id="", **options):
    return Node(role, name, auto_id, (43876, 21987, 44567, 22789), **options)


class ProbeTests(unittest.TestCase):
    def test_export_uses_only_aggregate_and_known_modes(self):
        nodes = [
            control("Edit", "订单号测试", "secretId"),
            control("PrivateClass", "For 次数循环", "otherId"),
            control("Button", "保存", "PART_IsOpened"),
        ]
        report, labels = summarize(
            nodes, lambda node: ("Invoke", "Toggle", "unknownLabel")
        )
        self.assertEqual(report["controls"], 3)
        self.assertEqual(
            report["open_switches"],
            [{"modes": ("Invoke", "Toggle"), "enabled": True, "count": 1}],
        )
        self.assertEqual(
            {label[0] for label in labels}, {"For次数循环", "保存", "指令启用开关"}
        )
        output = json.dumps(report, ensure_ascii=False)
        for private in (
            "订单号测试",
            "secretId",
            "otherId",
            "43876",
            "PrivateClass",
            "unknownLabel",
            "For",
            "保存",
            "PART_IsOpened",
        ):
            self.assertNotIn(private, output)

    def test_writable_count_excludes_disabled_password_and_readonly_fields(self):
        nodes = [
            control("Edit", "a"),
            control("Edit", "b", enabled=False),
            control("Edit", "c", password=True),
            control("Edit", "d"),
            control("Document", "e"),
        ]
        modes = Mock(
            side_effect=lambda node: (
                ("ReadOnlyValue",) if node.name == "d" else ("Value",)
            )
        )
        report, _ = summarize(nodes, modes)
        self.assertEqual(modes.call_count, 4)
        self.assertEqual(report["controls"], 4)
        self.assertEqual(report["enabled_value_edits"], 1)

    def test_limited_scan_marks_incomplete_without_interaction(self):
        backend = Mock(spec=["nodes"])
        backend.nodes.return_value = (
            [control("Text", "打印日志"), control("Button", "确定")],
            "",
        )
        with patch("probe_windows.time.monotonic", side_effect=[10, 11, 23]):
            report, _ = scan(backend, object(), lambda node: ())
        self.assertTrue(report["partial"])
        self.assertEqual(report["controls"], 1)
