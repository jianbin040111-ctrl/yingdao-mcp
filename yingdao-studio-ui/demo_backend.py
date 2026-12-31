"""In-memory Studio-shaped fixture. No native imports, network or real input."""

from dataclasses import replace

from PIL import Image, ImageDraw

from core import Guard, Node, Window, make_frame, require


class Demo:
    name = "DEMO · 内存演示"

    def __init__(self):
        self.win = Window(101, 10, 1, "demo", "影刀 UI 演示", (50, 100, 850, 600))
        self.reset()

    def reset(self):
        self.search = ""
        self.dialog = False
        self.edit_index = None
        self.value = ""
        self.blocks = []

    def windows(self):
        return [self.win]

    def focus(self, w):
        self.win = replace(w, front=True)

    def nodes(self, w):
        if self.dialog:
            return [
                Node("Edit", "日志内容 " + self.value, "message", (290, 280, 610, 330)),
                Node("Button", "确定", "ok", (500, 355, 610, 395)),
                Node("Button", "取消", "cancel", (300, 355, 410, 395)),
            ], ""
        nodes = [
            Node("Edit", "搜索指令", "search", (70, 150, 270, 188)),
            Node("Pane", "主流程", "canvas", (310, 150, 825, 585)),
        ]
        if self.search in "打印日志":
            nodes.append(Node("ListItem", "打印日志", "log", (70, 210, 270, 250)))
        for i, text in enumerate(self.blocks[:8]):
            y = 180 + 45 * i
            nodes.append(Node("Text", "打印日志 " + text, f"block{i}", (330, y, 795, y + 37)))
        return nodes, ""

    def validate(self, w, n):
        require(n in self.nodes(w)[0], "控件已改变")

    def frame(self, w):
        im = Image.new("RGB", (800, 500), "#eef2f9")
        g = ImageDraw.Draw(im)
        g.text(
            (20, 12),
            "DEMO     |     ShadowBot Studio UI    -    sandbox",
            fill="#243558",
            font_size=17,
        )
        for node in self.nodes(w)[0]:
            a, b, c, d = node.rect
            r = (a - 50, b - 100, c - 50, d - 100)
            g.rounded_rectangle(r, 5, fill="#ffffff", outline="#3e61ac")
            g.text((r[0] + 8, r[1] + 8), node.auto_id, fill="#1b3354", font_size=16)
        return make_frame(im, w.rect)

    def perform(self, w, op, targets, text, steps):
        def what(t):
            if t.node:
                return t.node.auto_id
            x, y = t.point
            for n in reversed(self.nodes(w)[0]):
                a, b, c, d = n.rect
                if a <= x < c and b <= y < d:
                    return n.auto_id
            return None

        key = what(targets[0])
        if op == "write" and key in ("search", "message"):
            if key == "search":
                self.search = text
            else:
                self.value = text
            return {"method": "demo", "readback_equal": True}
        if key == "log" and (op == "double" or (op == "drag" and what(targets[1]) == "canvas")):
            self.dialog, self.value = True, ""
            self.edit_index = None
        elif op == "double" and key and key.startswith("block"):
            self.edit_index = int(key.removeprefix("block"))
            self.dialog, self.value = True, self.blocks[self.edit_index]
        elif op == "click" and key in ("ok", "cancel"):
            if key == "ok":
                if self.edit_index is None:
                    self.blocks.append(self.value)
                else:
                    self.blocks[self.edit_index] = self.value
            self.edit_index = None
            self.dialog = False
        elif op != "scroll":
            raise Guard("演示仅支持搜索和插入打印日志、编辑内容、确定或取消")
        return {"method": "demo", "input_sent": True, "verified": False}
