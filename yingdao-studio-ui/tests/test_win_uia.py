"""Windows UIA contract with fake provider objects, no desktop or COM access."""

import asyncio
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

from core import Guard, Node, Studio, Window
from probe_windows import summarize
from server import build
from win_patterns import UIAOnly, patterns


class UIAContract(unittest.TestCase):
    def setUp(self):
        self.window = Window(
            16, 90, 12.3, "shadowbot.studio.exe", "test", (1, 2, 600, 300), front=False
        )
        self.active = 105
        self.value = SimpleNamespace(CurrentIsReadOnly=False, CurrentValue="3")
        self.value.SetValue = Mock(
            side_effect=lambda text: setattr(self.value, "CurrentValue", text)
        )
        self.invoke = Mock(spec=["Invoke"])
        self.toggle = SimpleNamespace(CurrentToggleState=1)
        self.toggle.Toggle = Mock(
            side_effect=lambda: setattr(
                self.toggle, "CurrentToggleState", 0 if self.toggle.CurrentToggleState else 1
            )
        )
        root = SimpleNamespace(process_id=90, handle=16)
        self.info = SimpleNamespace(process_id=90, handle=0, parent=root)
        self.field = Node(
            "Edit",
            "结束数",
            "end",
            (20, 25, 95, 58),
            native=SimpleNamespace(iface_value=self.value, element_info=self.info),
        )
        self.action = Node(
            "ListItem",
            "",
            "loop",
            (200, 30, 500, 100),
            native=SimpleNamespace(iface_invoke=self.invoke, element_info=self.info),
        )
        self.label = Node(
            "Text",
            "For 次数循环",
            "",
            (210, 40, 280, 72),
            native=SimpleNamespace(element_info=self.info),
            parent=self.action,
        )
        self.switch = Node(
            "Button",
            "",
            "PART_IsOpened",
            (320, 40, 350, 70),
            help_text="点击启用该指令",
            native=SimpleNamespace(iface_toggle=self.toggle, element_info=self.info),
        )
        self.backend = Mock(
            spec=["windows", "nodes", "validate", "perform", "focus", "frame"]
        )
        self.backend.windows.side_effect = lambda: [self.window]
        self.backend.nodes.side_effect = lambda w: (
            [self.field, self.action, self.label, self.switch],
            "",
        )
        self.ui = Studio(UIAOnly(self.backend, lambda: self.active), True)

    def tearDown(self):
        self.backend.perform.assert_not_called()
        self.backend.focus.assert_not_called()
        self.backend.frame.assert_not_called()

    def snap(self):
        return self.ui.observe(16)[0]["snapshot"]

    def write(self):
        return self.ui.act(self.snap(), "uia_set", "c1", text="2", expected="3")[
            "result"
        ]

    def test_tool_surface_has_no_desktop_actions(self):
        async def tools():
            return {t.name for t in await build(self.ui).list_tools()}

        read = {"studio_observe", "studio_windows"}
        self.assertEqual(
            asyncio.run(tools()),
            read | {"studio_uia_invoke", "studio_uia_set_value", "studio_uia_toggle"},
        )
        self.ui.editable = False
        self.assertEqual(asyncio.run(tools()), read)
        with self.assertRaises(Guard):
            self.write()

    def test_background_edit_requires_matching_value(self):
        result = self.write()
        self.assertTrue(result["readback_equal"])
        self.assertFalse(result["foreground_changed"])
        with self.assertRaises(Guard):
            self.write()
        self.value.SetValue.assert_called_once_with("2")

    def test_refuse_disabled_readonly_password_or_changed_parent(self):
        self.value.CurrentIsReadOnly = True
        self.assertEqual(patterns(self.field), ("ReadOnlyValue",))
        with self.assertRaises(Guard):
            self.write()
        self.value.CurrentIsReadOnly = False
        self.field.enabled = False
        with self.assertRaises(Guard):
            self.write()
        self.field.enabled = True
        self.field.password = True
        with self.assertRaises(Guard):
            self.write()
        self.field.password = False
        self.info.parent.handle = 99
        with self.assertRaises(Guard):
            self.write()
        self.value.SetValue.assert_not_called()

    def test_unconfirmed_result_and_focus_change(self):
        def receive():
            self.active = 16
            raise RuntimeError("response lost")

        self.invoke.Invoke.side_effect = receive
        snap = self.snap()
        r = self.ui.act(snap, "uia_invoke", "c2")["result"]
        self.assertTrue(r["foreground_changed"])
        self.assertIsNone(r["sent"])
        self.assertIn("warning", r)
        with self.assertRaises(Guard):
            self.ui.act(snap, "uia_invoke", "c2")
        self.invoke.Invoke.assert_called_once_with()

    def test_probe_reports_parent_without_calling_it(self):
        report, labels = summarize([self.label], patterns)
        self.assertEqual(report["test_candidates"]["action_label_or_parent_invoke"], 1)
        self.assertEqual(
            labels["For次数循环 上 1 层", "ListItem", ("Invoke",), True], 1
        )
        with self.assertRaises(Guard):
            self.ui.act(self.snap(), "uia_invoke", "c3")
        self.invoke.Invoke.assert_not_called()
        r = self.ui.act(self.snap(), "uia_invoke", "c2")["result"]
        self.assertTrue(r["sent"])
        self.invoke.Invoke.assert_called_once_with()

    def test_no_input_fallback_or_minimized_write(self):
        for op, target in [
            ("write", "c1"),
            ("click", "c2"),
            ("drag", "c2"),
            ("uia_set", "35,45"),
            ("double", "c2"),
        ]:
            with self.assertRaises(Guard):
                self.ui.act(self.snap(), op, target, text="2", expected="3")
        with self.assertRaises(Guard):
            self.ui.focus(16)
        with self.assertRaises(Guard):
            self.ui.observe(16, "screen")
        snap = self.snap()
        self.window = replace(self.window, minimized=True)
        with self.assertRaises(Guard):
            self.ui.act(snap, "uia_set", "c1", text="2", expected="3")
        self.value.SetValue.assert_not_called()

    def test_uia_toggle_reads_before_and_after_state(self):
        result = self.ui.act(self.snap(), "uia_toggle", "c4")["result"]
        self.assertEqual(result["method"], "UIA.TogglePattern")
        self.assertTrue(result["sent"])
        self.assertEqual(result["before_state"], 1)
        self.assertEqual(result["after_state"], 0)
        self.assertFalse(result["foreground_changed"])
        self.toggle.Toggle.assert_called_once_with()

    def test_default_still_requires_foreground(self):
        self.backend.uia_only = False
        self.backend.name = "ordinary"
        ui = Studio(self.backend, True)
        snap = ui.observe(16)[0]["snapshot"]
        with self.assertRaises(Guard):
            ui.act(snap, "write", "c1", text="2")
