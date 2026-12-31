"""No desktop or Apple frameworks required. Use a single simulated Electron app."""

import importlib
import sys
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from core import Guard, Hit, Node, Window


class MacAccessibility(unittest.TestCase):
    def setUp(self):
        self.ax = Mock()
        modules = {"AppKit": Mock(), "Quartz": Mock(), "ApplicationServices": self.ax}
        with patch.dict(sys.modules, modules):
            sys.modules.pop("mac_backend", None)
            self.module = importlib.import_module("mac_backend")
        self.mac = self.module.Mac(mac_ax=True)
        self.win = Window(
            5, 42, 10, "com.yingdao.yd", "影刀应用设计器", (0, 0, 100, 100)
        )
        self.app = Mock()
        self.birth = self.app.launchDate.return_value.timeIntervalSince1970
        self.birth.return_value = self.win.created
        self.mac.apps = Mock(return_value={self.win.pid: self.app})
        self.mac._ax_window = Mock(return_value=None)
        self.flag = False
        self.writes = []

        def write(root, key, value):
            self.assertEqual(key, "AXManualAccessibility")
            self.writes.append(value)
            self.flag = value
            return 0

        self.ax.AXUIElementCopyAttributeValue.side_effect = lambda root, key, out: (
            0,
            self.flag,
        )
        self.ax.AXUIElementSetAttributeValue.side_effect = write
        self.enterContext(patch.object(self.module, "time", Mock()))

    def test_enable_only_once_and_restore(self):
        self.mac.nodes(self.win)
        self.mac.nodes(replace(self.win, hwnd=6))
        self.assertEqual(self.writes, [True])
        self.mac.close()
        self.mac.close()
        self.assertEqual(self.writes, [True, False])

    def test_preserve_prior_state_or_unsupported(self):
        for flag in (True, None):
            self.flag = flag
            self.mac.nodes(self.win)
            self.mac.close()
        self.assertFalse(self.writes)

    def test_no_opt_in_or_permission(self):
        default = self.module.Mac()
        default._ax_window = Mock(return_value=None)
        default.nodes(self.win)
        self.ax.AXIsProcessTrusted.return_value = False
        self.mac.nodes(self.win)
        self.ax.AXUIElementCopyAttributeValue.assert_not_called()
        self.assertFalse(self.writes)

    def test_skip_unrelated_app_and_reused_pid(self):
        with self.assertRaises(Guard):
            self.mac.nodes(replace(self.win, exe="other"))
        self.mac.nodes(self.win)
        self.birth.return_value += 1
        with self.assertRaises(Guard):
            self.mac.nodes(self.win)
        self.mac.close()
        self.assertEqual(self.writes, [True])

    def test_do_not_reenable_after_external_change(self):
        self.mac.nodes(self.win)
        self.flag = False
        self.mac.nodes(self.win)
        self.mac.close()
        self.assertEqual(self.writes, [True])

    def test_service_disconnect_restores(self):
        import server

        def disconnect(**kwargs):
            self.mac.nodes(self.win)
            raise BrokenPipeError()

        self.enterContext(patch.object(sys, "argv", ["server.py", "--mac-ax"]))
        self.enterContext(patch.object(sys, "platform", "darwin"))
        self.enterContext(patch.dict(sys.modules, {"mac_backend": self.module}))
        self.enterContext(patch.object(server, "signal", Mock()))
        self.enterContext(patch.object(self.module, "Mac", return_value=self.mac))
        self.enterContext(
            patch.object(server, "build")
        ).return_value.run.side_effect = disconnect
        with self.assertRaises(BrokenPipeError):
            server.main()
        self.assertEqual(self.writes, [True, False])

    def test_reacquire_changed_field_without_second_write(self):
        old = Node("Edit", "", "", (12, 24, 52, 45), native="first")
        new = replace(old, native="second")
        self.mac.guard = Mock()
        self.mac.windows = Mock(return_value=[self.win])
        self.mac.nodes = Mock(return_value=([new], ""))
        self.ax.AXUIElementIsAttributeSettable.return_value = (0, True)
        self.ax.AXUIElementSetAttributeValue.side_effect = None
        self.ax.AXUIElementSetAttributeValue.return_value = 0
        self.ax.AXUIElementCopyAttributeValue.side_effect = lambda obj, key, out: (
            (0, "2") if obj == "second" else (-25202, None)
        )
        reply = self.mac.perform(self.win, "write", [Hit((20, 30), old)], "2", 0)
        self.assertTrue(reply["readback_equal"])
        self.ax.AXUIElementSetAttributeValue.assert_called_once_with(
            "first", "AXValue", "2"
        )
        for nodes in ([], [new, new], [replace(new, rect=(0, 0, 1, 1))]):
            self.mac.nodes.return_value = (nodes, "")
            self.assertFalse(self.mac._readback(self.win, old, "2"))

    def test_press_only_small_accessible_parent(self):
        label = Node("StaticText", "运行", "", (30, 20, 60, 40), native="label")
        self.mac.validate = Mock()
        self.ax.AXUIElementGetPid.return_value = (0, self.win.pid)
        self.ax.AXUIElementCopyActionNames.side_effect = lambda obj, out: (
            0,
            ["AXPress"] if obj == "parent" else [],
        )
        self.ax.AXUIElementCopyAttributeValue.side_effect = lambda obj, key, out: (
            0,
            {"AXParent": "parent", "AXRole": "AXGroup", "AXEnabled": True}.get(key),
        )
        self.ax.AXUIElementPerformAction.return_value = 0
        with (
            patch.object(self.module, "bounds", return_value=(0, 0, 500, 600)),
            self.assertRaises(Guard),
        ):
            self.mac._press(self.win, label)
        self.ax.AXUIElementPerformAction.assert_not_called()
        with patch.object(self.module, "bounds", return_value=(19, 17, 73, 49)):
            self.assertEqual(self.mac._press(self.win, label)["method"], "AXPress")
        self.ax.AXUIElementPerformAction.assert_called_once_with("parent", "AXPress")
