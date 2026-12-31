"""Offline checks. These tests never touch the desktop."""

import unittest
from dataclasses import replace

from PIL import Image

from core import Guard, Node, Studio, make_frame
from demo_backend import Demo


class Contract(unittest.TestCase):
    def setUp(self):
        self.demo = Demo()
        self.ui = Studio(self.demo, True)

    def snap(self, view="tree", query=""):
        return self.ui.observe(101, view, query)[0]["snapshot"]

    def test_readonly(self):
        self.ui.editable = False
        with self.assertRaises(Guard):
            self.ui.focus(101)
        with self.assertRaises(Guard):
            self.ui.act(self.snap(), "click", "c2")

    def test_window_must_exist(self):
        with self.assertRaises(Guard):
            self.ui.observe(202)

    def test_drag_confirm(self):
        self.ui.act(self.snap(), "write", "c1", text="日志")
        self.ui.act(self.snap(), "drag", "c3", dest="c2")
        self.ui.act(self.snap(), "write", "c1", text="原样 + [订单] % 🖥")
        self.ui.act(self.snap(), "click", "c2")
        self.assertEqual(self.demo.blocks, ["原样 + [订单] % 🖥"])

    def test_screenshot_double_cancel(self):
        snap, png = self.ui.observe(101, "screen")
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.ui.act(snap["snapshot"], "double", "100,130")
        self.assertTrue(self.demo.dialog)
        self.ui.act(self.snap("both"), "click", "300,275")
        self.assertFalse(self.demo.dialog)
        self.assertFalse(self.demo.blocks)

    def test_edit_only_second_of_two_matching_blocks(self):
        self.demo.blocks = ["相同", "相同", "保留"]
        state, _ = self.ui.observe(101, query="打印日志 相同")
        self.assertEqual(state["matches"], 2)
        self.ui.act(state["snapshot"], "double", state["controls"][1]["ref"])
        self.assertEqual(self.demo.value, "相同")
        self.ui.act(self.snap(), "write", "c1", text="新值")
        self.ui.act(self.snap(), "click", "c2")
        self.assertEqual(self.demo.blocks, ["相同", "新值", "保留"])

    def test_cancel_edit_leaves_old_value_and_next_insert_appends(self):
        self.demo.blocks = ["原文"]
        self.ui.act(self.snap(query="原文"), "double", "c1")
        self.ui.act(self.snap(), "write", "c1", text="丢弃")
        self.ui.act(self.snap(), "click", "c3")
        self.assertEqual(self.demo.blocks, ["原文"])
        self.ui.act(self.snap(), "double", "c3")
        self.ui.act(self.snap(), "write", "c1", text="新增")
        self.ui.act(self.snap(), "click", "c2")
        self.assertEqual(self.demo.blocks, ["原文", "新增"])

    def test_filter(self):
        key = self.snap(query="打印")
        self.ui.act(key, "double", "c1")
        self.assertTrue(self.demo.dialog)

    def test_readback(self):
        result = self.ui.act(self.snap("both"), "write", "c1", text="未命中")
        self.assertTrue(result["result"]["readback_equal"])
        self.assertEqual(len(self.demo.nodes(self.demo.win)[0]), 2)

    def test_no_replay(self):
        key = self.snap()
        self.ui.act(key, "double", "c3")
        with self.assertRaises(Guard):
            self.ui.act(key, "click", "c2")
        self.assertFalse(self.demo.blocks)

    def test_stale(self):
        key = self.snap()
        self.snap()
        with self.assertRaises(Guard):
            self.ui.act(key, "double", "c3")

    def test_timeout(self):
        self.ui.clock = lambda: 0
        key = self.snap()
        self.ui.clock = lambda: 121
        with self.assertRaises(Guard):
            self.ui.act(key, "click", "c1")

    def test_changed_window(self):
        for delta in (
            {"title": "别的工程"},
            {"front": False},
            {"enabled": False},
            {"created": 32},
            {"rect": (100, 100, 700, 300)},
            {"pid": 99},
        ):
            self.demo.win = Demo().win
            key = self.snap()
            self.demo.win = replace(self.demo.win, **delta)
            with self.assertRaises(Guard):
                self.ui.act(key, "double", "c3")

    def test_disappeared(self):
        key = self.snap()
        self.demo.search = "hello"
        with self.assertRaises(Guard):
            self.ui.act(key, "double", "c3")

    def test_changed_pixel_region(self):
        key = self.snap("screen")
        self.demo.frame = lambda w: make_frame(Image.new("RGB", (800, 500), "red"), w.rect)
        with self.assertRaises(Guard):
            self.ui.act(key, "double", "100,130")

    def test_bad_input(self):
        for value in ("x\n", "x\t", "\x00", "z" * 2049):
            with self.assertRaises(Guard):
                self.ui.act(self.snap(), "write", "c1", text=value)
        with self.assertRaises(Guard):
            self.ui.act(self.snap(), "write", "c3", text="打印日志")
        with self.assertRaises(Guard):
            self.ui.act(self.snap(), "scroll", "c1", steps=9)

    def test_bounds(self):
        for point in ("-1,20", "200,800", "800,0", "0,500", "c999", "$cmd"):
            with self.assertRaises(Guard):
                self.ui.act(self.snap("both"), "double", point)
        with self.assertRaises(Guard):
            self.ui.act(self.snap(), "click", "120,300")

    def test_retina_and_negative_origin(self):
        frame = make_frame(Image.new("RGB", (3840, 2160)), (-1920, -900, 0, 180))
        self.assertEqual(frame.image.size, (1600, 900))
        self.assertEqual(frame.point(800, 450), (-960, -360))
        self.assertEqual(frame.point(1599, 899), (-1, 179))

    def test_ocr(self):
        self.demo.ocr = lambda f: [Node("OCR", "打印日志", "", (70, 210, 270, 250))]
        state, png = self.ui.observe(101, "ocr", "日志")
        self.assertIsNone(png)
        self.assertEqual(state["matches"], 1)
        self.assertEqual(state["controls"][0]["rect"], [20, 110, 220, 150])
        with self.assertRaises(Guard):
            self.ui.act(state["snapshot"], "click", "1,2")

    def test_redact(self):
        self.demo.nodes = lambda w: (
            [Node("Edit", "secret", "id", (0, 0, 1, 1), password=True, help_text="pw_help", value="pw_val")],
            "",
        )
        info, _ = self.ui.observe(101)
        self.assertNotIn("secret", str(info))
        self.assertNotIn("pw_help", str(info))
        self.assertNotIn("pw_val", str(info))
        self.assertEqual(info["matches"], 0)

    def test_helptext_value_and_multi_query(self):
        self.demo.nodes = lambda w: (
            [
                Node("Button", "", "", (70, 150, 110, 180), help_text="自定义指令管理"),
                Node("Document", "", "PART_SearchBox", (200, 200, 500, 240), value="3"),
                Node("List", "", "PART_ListView", (310, 150, 825, 585)),
            ],
            "",
        )
        info_ht, _ = self.ui.observe(101, query="自定义指令管理")
        self.assertEqual(info_ht["matches"], 1)
        self.assertEqual(info_ht["controls"][0]["help_text"], "自定义指令管理")
        info_multi, _ = self.ui.observe(101, query="自定义指令管理|PART_ListView")
        self.assertEqual(info_multi["matches"], 2)
        info_val, _ = self.ui.observe(101, query="3")
        self.assertEqual(info_val["matches"], 1)
        self.assertEqual(info_val["controls"][0]["value"], "3")

    def test_document_write_and_right_click_contract(self):
        self.demo.supports_document_write = True
        self.demo.nodes = lambda w: (
            [Node("Document", "", "PART_TextEditor", (200, 200, 500, 240), value="old")],
            "",
        )
        calls = []
        self.demo.perform = lambda w, op, targets, text, steps: (
            calls.append((op, targets[0].node.role, text))
            or {"method": "mock", "readback_equal": True}
        )
        r1 = self.ui.act(self.snap(), "write", "c1", text="new")
        self.assertTrue(r1["result"]["readback_equal"])
        r2 = self.ui.act(self.snap(), "right_click", "c1")
        self.assertEqual(r2["action"], "right_click")
        self.assertEqual(calls, [("write", "Document", "new"), ("right_click", "Document", "")])


if __name__ == "__main__":
    unittest.main()
