"""State and validation shared by the native and simulated Studio adapters."""

import io
import re
import secrets
import time
from dataclasses import dataclass, field

from PIL import Image, ImageChops

BOX = tuple[int, int, int, int]
POINT = tuple[int, int]
MAX_IMAGE = 1600
TTL = 120
PAGE_SIZE = 80


class Guard(ValueError):
    """A precondition failed. Never retry a physical action automatically."""


def require(condition, message):
    if not condition:
        raise Guard(message)


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    created: float
    exe: str
    title: str
    rect: BOX
    front: bool = True
    minimized: bool = False
    enabled: bool = True

    @property
    def identity(self):
        return self.hwnd, self.pid, self.created, self.exe

    def info(self):
        return {
            "hwnd": self.hwnd,
            "pid": self.pid,
            "exe": self.exe,
            "title": self.title,
            "foreground": self.front,
            "minimized": self.minimized,
            "enabled": self.enabled,
            "size": [self.rect[2] - self.rect[0], self.rect[3] - self.rect[1]],
        }


@dataclass
class Node:
    role: str
    name: str
    auto_id: str
    rect: BOX
    enabled: bool = True
    password: bool = False
    help_text: str = ""
    value: str = ""
    native: object = field(default=None, repr=False)
    parent: "Node | None" = field(default=None, repr=False, compare=False)

    def info(self, key, window):
        x, y = window.rect[:2]
        a, b, c, d = self.rect
        row = {
            "ref": key,
            "role": self.role,
            "name": self.name[:120] if not self.password else "***",
            "automation_id": self.auto_id[:100],
            "enabled": self.enabled and not self.password,
            "rect": [a - x, b - y, c - x, d - y],
        }
        if self.help_text and not self.password:
            row["help_text"] = self.help_text[:120]
        if self.value and not self.password:
            row["value"] = self.value[:120]
        return row


@dataclass
class Frame:
    image: Image.Image
    rect: BOX

    def point(self, x, y):
        require(
            0 <= x < self.image.width and 0 <= y < self.image.height,
            "坐标超出返回的截图范围",
        )
        a, b, c, d = self.rect
        return (
            a + int((x + 0.5) * (c - a) / self.image.width),
            b + int((y + 0.5) * (d - b) / self.image.height),
        )

    def check(self, now, point):
        require(
            (self.image.size, self.rect) == (now.image.size, now.rect),
            "截图尺寸或位置改变，请重新观察",
        )
        a, b, c, d = self.rect
        x, y = (
            int((point[0] - a) * self.image.width / (c - a)),
            int((point[1] - b) * self.image.height / (d - b)),
        )
        box = (
            max(0, x - 30),
            max(0, y - 20),
            min(x + 31, self.image.width),
            min(y + 21, self.image.height),
        )
        diff = ImageChops.difference(self.image.crop(box), now.image.crop(box)).convert(
            "L"
        )
        changed = sum(diff.histogram()[26:])
        require(
            changed <= diff.width * diff.height * 0.10, "目标附近画面已变化，请重新观察"
        )

    def png(self):
        buf = io.BytesIO()
        self.image.save(buf, format="PNG")
        return buf.getvalue()


def make_frame(image, rect):
    image = image.convert("RGB")
    image.thumbnail((MAX_IMAGE, MAX_IMAGE), Image.Resampling.LANCZOS)
    return Frame(image, rect)


@dataclass
class Shot:
    token: str
    timestamp: float
    window: Window
    nodes: dict[str, Node]
    screen: Frame | None
    ocr_only: bool = False


@dataclass
class Hit:
    point: POINT
    node: Node | None = None


class Studio:
    def __init__(self, backend, editable=False, clock=time.monotonic):
        self.backend = backend
        self.uia_only = getattr(backend, "uia_only", False) is True
        self.editable = editable
        self.clock = clock
        self.shot = None

    def windows(self):
        return {
            "backend": self.backend.name,
            "edit": self.editable,
            "windows": [w.info() for w in self.backend.windows()],
        }

    def get(self, hwnd):
        found = [w for w in self.backend.windows() if w.hwnd == hwnd]
        require(len(found) == 1, "未找到该影刀窗口，请重新调用 studio_windows")
        return found[0]

    def focus(self, hwnd):
        require(self.editable, "当前为只读模式")
        require(not self.uia_only, "仅 UIA 模式不激活窗口")
        self.shot = None
        w = self.get(hwnd)
        require(w.enabled, "该窗口有模态对话框，请选择对话框")
        self.backend.focus(w)
        actual = self.get(hwnd)
        require(
            actual.identity == w.identity and actual.front,
            "系统未允许切换焦点，请手动切到目标窗口",
        )
        return actual.info()

    def observe(self, hwnd, view="tree", query="", page=0):
        self.shot = None
        require(not self.uia_only or view == "tree", "仅 UIA 模式只读取控件树")
        require(
            view in ("tree", "screen", "both", "ocr"),
            "view 必须为 tree、screen、ocr 或 both",
        )
        require(0 <= page < 1000 and len(query) <= 120, "过滤参数无效")
        require(
            view != "screen" or (not query and not page),
            "纯截图模式请勿设置 query 或 page",
        )
        w = self.get(hwnd)
        require(not w.minimized, "请先还原窗口")
        nodes, warning = [], ""
        if view in ("tree", "both"):
            nodes, warning = self.backend.nodes(w)
        screen = self.backend.frame(w) if view != "tree" else None
        if view == "ocr":
            require(hasattr(self.backend, "ocr"), "该平台暂不支持 OCR，请选择 both")
            nodes = self.backend.ocr(screen)
        q = query.casefold().strip()
        terms = [part.strip() for part in q.split("|") if part.strip()] if q else []
        matches = [
            n
            for n in nodes
            if not n.password
            and (
                not terms
                or any(
                    term
                    in f"{n.name} {n.auto_id} {n.role} {n.help_text} {n.value}".casefold()
                    for term in terms
                )
            )
        ]
        start = page * PAGE_SIZE
        shown = {
            f"c{i + 1}": n
            for i, n in enumerate(matches[start : start + PAGE_SIZE], start=start)
        }
        controls = [n.info(k, w) for k, n in shown.items()]
        if self.uia_only:
            for n, control in zip(shown.values(), controls, strict=True):
                control.update(self.backend.describe(n, w))
        now = self.get(hwnd)
        require(
            now.identity == w.identity and now.rect == w.rect and now.title == w.title,
            "读取期间目标窗口有变化，请重新观察",
        )
        token = secrets.token_hex(8)
        self.shot = Shot(token, self.clock(), now, shown, screen, view == "ocr")
        info = {
            "snapshot": token,
            "expires_s": TTL,
            "window": now.info(),
            "backend": self.backend.name,
            "edit": self.editable,
            "controls": controls,
            "matches": len(matches),
            "more": start + PAGE_SIZE < len(matches),
            "page": page,
            "note": warning,
        }
        if screen and view != "ocr":
            info["screenshot_px"] = list(screen.image.size)
            info["coordinates"] = "使用返回图像左上角为原点的 x,y，控件优先使用 ref。"
        return info, screen.png() if screen and view != "ocr" else None

    def _resolve(self, shot, ref):
        if ref in shot.nodes:
            n = shot.nodes[ref]
            require(n.enabled and not n.password, "控件不可用或不允许操作")
            if n.role != "OCR":
                self.backend.validate(shot.window, n)
            a, b, c, d = n.rect
            return Hit(((a + c) // 2, (b + d) // 2), n)
        m = re.fullmatch(r"([0-9]{1,5}),\s*([0-9]{1,5})", ref)
        require(
            m and shot.screen and not shot.ocr_only,
            "请使用当前快照返回的控件 ref，或用截图中的 x,y",
        )
        img = shot.screen
        x, y = map(int, m.groups())
        require(
            0 <= x < img.image.width and 0 <= y < img.image.height,
            "坐标超出返回的截图范围",
        )
        return Hit(img.point(x, y))

    def act(
        self, token, operation, target, *, text="", dest="", steps=0, expected=None
    ):
        require(self.editable, "当前为只读模式，未执行任何输入")
        s = self.shot
        require(s and token == s.token, "快照不存在、已用过或被新观察替换，请重新观察")
        self.shot = None
        require(self.clock() - s.timestamp <= TTL, "快照已过期，请重新观察")
        w = self.get(s.window.hwnd)
        require(
            w.identity == s.window.identity
            and w.title == s.window.title
            and w.rect == s.window.rect,
            "窗口已更换、移动或改名，请重新观察",
        )
        if self.uia_only:
            require(w.enabled and not w.minimized, "窗口最小化或被弹窗阻塞，请重新观察")
            require(
                operation in ("uia_invoke", "uia_set", "uia_toggle")
                and target in s.nodes,
                "仅 UIA 模式只接受原生操作和当前控件树中的 ref",
            )
            result = self.backend.execute(w, s.nodes[target], operation, text, expected)
            return {
                "action": operation,
                "hwnd": w.hwnd,
                "result": result,
                "next": "重新列出窗口并回读。焦点变化、弹窗或结果不明时停止写入，不要重复调用。",
            }
        require(
            w.front and w.enabled and not w.minimized,
            "目标窗口未激活或已被对话框阻塞，请先聚焦并重新观察",
        )
        if operation == "press":
            require(
                getattr(self.backend, "mac_ax", False)
                and target in s.nodes
                and not s.ocr_only,
                "AXPress 需要 --mac-ax 和控件树 ref",
            )
        elif operation == "toggle":
            require(
                getattr(self.backend, "supports_toggle", False)
                and target in s.nodes
                and not s.ocr_only,
                "toggle 仅支持当前控件树中的可切换控件 ref",
            )
        else:
            require(
                operation in ("write", "click", "double", "right_click", "drag", "scroll"),
                "未知动作",
            )
        targets = [self._resolve(s, target)]
        if operation == "drag":
            targets.append(self._resolve(s, dest))
        if operation == "write":
            require(
                len(text) <= 2048 and (not text or text.isprintable()),
                "只接受最多 2048 个可打印字符的单行文本",
            )
            allowed_roles = (
                ("Edit", "Document")
                if getattr(self.backend, "supports_document_write", False)
                else ("Edit",)
            )
            require(
                not targets[0].node or targets[0].node.role in allowed_roles,
                "请选择输入框控件；自绘输入框请核对截图后使用坐标",
            )
        if operation == "scroll":
            require(0 < abs(steps) <= 8, "滚轮步数范围为 -8 至 8，且不能为 0")
        visual = [t for t in targets if not t.node or t.node.role == "OCR"]
        if visual:
            current = self.backend.frame(w)
            for hit in visual:
                s.screen.check(current, hit.point)
        for hit in targets:
            x, y = hit.point
            a, b, c, d = w.rect
            require(a <= x < c and b <= y < d, "操作位置不在目标窗口中")
        result = self.backend.perform(w, operation, targets, text, steps)
        return {
            "action": operation,
            "hwnd": w.hwnd,
            "result": result,
            "next": "重新调用 studio_windows / studio_observe 检查弹窗、画布或字段。未确认结果前不要重复操作。",
        }
