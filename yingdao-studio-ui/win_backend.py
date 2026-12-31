"""Visible ShadowBot windows only. Windows 10/11, Python 3.12 x64."""

import ctypes as ct
import time
import warnings
from collections import deque
from ctypes import wintypes as wt

warnings.filterwarnings("ignore", message="Revert to STA COM threading mode")
warnings.filterwarnings("ignore", category=SyntaxWarning, message=r".*invalid escape sequence.*")

user32 = ct.WinDLL("user32", use_last_error=True)
user32.GetAncestor.restype = wt.HWND
user32.GetAncestor.argtypes = (wt.HWND, wt.UINT)
if hasattr(user32, "SetProcessDpiAwarenessContext"):
    user32.SetProcessDpiAwarenessContext(ct.c_void_p(-4))  # per-monitor v2

import psutil
import win32api as api
import win32con as con
import win32gui as gui
import win32process as process
from comtypes import COMError
from PIL import ImageGrab
from pywinauto import Desktop
from pywinauto.uia_defines import NoPatternInterfaceError

from core import Guard, Node, Window, make_frame, require

EXES = {"shadowbot.studio.exe", "shadowbot.shell.exe", "shadowbot.exe"}
UIA_UNAVAILABLE = (
    COMError,
    NoPatternInterfaceError,
    AttributeError,
    OSError,
    RuntimeError,
    ValueError,
)


def _read_text_pattern(obj, limit=120):
    try:
        tp = getattr(obj, "iface_text", None)
        if tp is None:
            return ""
        raw = str(tp.DocumentRange.GetText(limit + 8) or "")
        return raw.rstrip("\r\n")[:limit]
    except UIA_UNAVAILABLE:
        return ""


def _read_value_pattern(obj, limit=120):
    try:
        vp = getattr(obj, "iface_value", None)
        if vp is None:
            return ""
        return str(vp.CurrentValue or "")[:limit]
    except UIA_UNAVAILABLE:
        return ""


def _menu_label(obj, name):
    if name and "ViewModel" not in name and not name.startswith("ShadowBot."):
        return name
    try:
        parts = []
        for child in obj.children():
            txt = str(child.element_info.name or "").strip()
            if txt and "ViewModel" not in txt and not txt.startswith("ShadowBot."):
                parts.append(txt)
        if parts:
            return " ".join(parts)
    except UIA_UNAVAILABLE:
        pass
    return name


class Keyboard(ct.Structure):
    _fields_ = [
        ("vk", wt.WORD),
        ("scan", wt.WORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("extra", ct.c_size_t),
    ]


class Mouse(ct.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("data", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("extra", ct.c_size_t),
    ]


class Data(ct.Union):
    _fields_ = [("kb", Keyboard), ("mouse", Mouse)]


class Input(ct.Structure):
    _fields_ = [("kind", wt.DWORD), ("data", Data)]


def send(events):
    batch = (Input * len(events))(
        *(Input(1, Data(kb=Keyboard(vk, code, flags, 0, 0))) for vk, code, flags in events)
    )
    sent = user32.SendInput(len(batch), batch, ct.sizeof(Input))
    require(sent == len(batch), "键盘输入不完整，请检查窗口与进程权限后人工核实")


def literal(text):
    raw = text.encode("utf-16-le")
    return [
        (0, int.from_bytes(raw[i : i + 2], "little"), flag)
        for i in range(0, len(raw), 2)
        for flag in (4, 6)
    ]


class Windows:
    name = "Windows · 影刀"
    supports_toggle = True
    supports_document_write = True

    def __init__(self, title=""):
        self.title = title.casefold()
        self.desktop = None

    def _window(self, hwnd):
        if not gui.IsWindowVisible(hwnd):
            return None
        title = gui.GetWindowText(hwnd)
        if self.title not in title.casefold():
            return None
        pid = process.GetWindowThreadProcessId(hwnd)[1]
        proc = psutil.Process(pid)
        exe = proc.name().casefold()
        if exe not in EXES:
            return None
        return Window(
            hwnd,
            pid,
            proc.create_time(),
            exe,
            title,
            gui.GetWindowRect(hwnd),
            gui.GetForegroundWindow() == hwnd,
            bool(gui.IsIconic(hwnd)),
            bool(gui.IsWindowEnabled(hwnd)),
        )

    def windows(self):
        entries = []

        def put(hwnd, _):
            try:
                w = self._window(hwnd)
                if w and w.rect[2] > w.rect[0] and w.rect[3] > w.rect[1]:
                    entries.append(w)
            except (psutil.Error, OSError, gui.error):
                pass
            return True

        gui.EnumWindows(put, None)
        return entries

    def focus(self, w):
        if w.minimized:
            gui.ShowWindow(w.hwnd, con.SW_RESTORE)
        try:
            gui.SetForegroundWindow(w.hwnd)
        except gui.error:
            pass
        time.sleep(0.25)

    def _node(self, obj, w):
        info = obj.element_info
        rect = info.rectangle
        box = (rect.left, rect.top, rect.right, rect.bottom)
        x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
        if not (
            w.rect[0] <= x < w.rect[2]
            and w.rect[1] <= y < w.rect[3]
            and rect.right > rect.left
            and rect.bottom > rect.top
            and info.visible
        ):
            return None
        if info.element.CurrentIsPassword:
            return None
        role = str(info.control_type)
        name = str(info.name or "")[:200]
        if role == "MenuItem":
            name = _menu_label(obj, name)[:200]
        help_text = ""
        try:
            help_text = str(info.element.CurrentHelpText or "")[:120]
        except UIA_UNAVAILABLE:
            pass
        value = ""
        if role == "Edit":
            value = _read_value_pattern(obj)
        elif role == "Document":
            # Only preview short parameter inputs (RichTextBox), skip webview URLs/large code views.
            aid = str(info.automation_id or "")
            if aid in ("PART_SearchBox", "PART_TextEditor") or (
                rect.bottom - rect.top <= 160
            ):
                value = _read_text_pattern(obj)
        return Node(
            role,
            name,
            str(info.automation_id or "")[:120],
            box,
            bool(info.enabled),
            help_text=help_text,
            value=value,
            native=obj,
        )

    def nodes(self, w):
        if self.desktop is None:
            self.desktop = Desktop(backend="uia")
        try:
            top = self.desktop.window(handle=w.hwnd).wrapper_object()
        except Exception as error:
            raise Guard("无法访问 UIA，请改用 screen 单窗口截图") from error
        todo = deque([(top, None)])
        output = []
        count = skipped = 0
        until = time.monotonic() + 6
        while todo and count < 1600 and time.monotonic() < until:
            obj, parent = todo.popleft()
            node = None
            count += 1
            try:
                if obj is not top:
                    if obj.element_info.element.CurrentIsPassword:
                        continue
                    node = self._node(obj, w)
                    if node:
                        node.parent = parent
                        output.append(node)
                todo.extend((child, node or parent) for child in obj.children())
            except (COMError, OSError, RuntimeError, AttributeError, ValueError):
                skipped += 1
        note = f"未展开或失效的节点 {skipped}，可用 screen" if skipped else ""
        if todo:
            note = "扫描达到限制，可用 screen"
        return output, note

    def validate(self, w, n):
        try:
            real = self._node(n.native, w)
        except Exception as exc:
            raise Guard("UIA 控件已失效，请重新观察") from exc
        require(real and real == n and real.enabled, "控件状态已变化，请重新观察")

    def frame(self, w):
        im = ImageGrab.grab(window=w.hwnd)
        a, b, c, d = w.rect
        rect = w.rect
        if im.size != (c - a, d - b):
            _, _, width, height = gui.GetClientRect(w.hwnd)
            x, y = gui.ClientToScreen(w.hwnd, (0, 0))
            require(im.size == (width, height), "截图尺寸异常，请检查显示器缩放或改用 tree")
            rect = (x, y, x + width, y + height)
        require(im.convert("L").getextrema()[1] > 3, "窗口截图为空，请改用 tree")
        return make_frame(im, rect)

    def guard(self, w, point):
        require(
            self._window(w.hwnd) == w and gui.GetForegroundWindow() == w.hwnd, "焦点或窗口发生变化"
        )
        child = gui.WindowFromPoint(point)
        require(child and user32.GetAncestor(wt.HWND(child), 2) == w.hwnd, "目标被其他窗口覆盖")
        for key in (con.VK_CONTROL, con.VK_SHIFT, con.VK_MENU, con.VK_LWIN, con.VK_RWIN):
            require(not (api.GetAsyncKeyState(key) & 0x8000), "请先松开修饰键")

    def perform(self, w, op, targets, text, steps):
        t = targets[0]
        point = t.point
        if op == "toggle":
            require(t.node is not None, "toggle 需要控件 ref")
            self.guard(w, point)
            try:
                tog = t.node.native.iface_toggle
            except UIA_UNAVAILABLE as exc:
                raise Guard("此控件不支持 TogglePattern") from exc
            try:
                before = int(tog.CurrentToggleState)
                tog.Toggle()
                time.sleep(0.15)
                after = int(tog.CurrentToggleState)
            except UIA_UNAVAILABLE as exc:
                raise Guard("Toggle 执行失败，请重新观察后确认状态") from exc
            return {
                "method": "UIA.TogglePattern",
                "sent": True,
                "before_state": before,
                "after_state": after,
            }
        self.guard(w, point)
        if op == "write" and t.node and t.node.role == "Edit":
            try:
                field = t.node.native.iface_value
                require(not field.CurrentIsReadOnly, "只读输入框")
                field.SetValue(text)
                time.sleep(0.12)
                return {"method": "UIA.ValuePattern", "readback_equal": field.CurrentValue == text}
            except Guard:
                raise
            except UIA_UNAVAILABLE:
                pass
        if op == "drag":
            self.guard(w, targets[1].point)
        api.SetCursorPos(point)
        time.sleep(0.10)
        self.guard(w, point)
        require(api.GetCursorPos() == point, "光标移动中，已取消")
        if op == "scroll":
            api.mouse_event(con.MOUSEEVENTF_WHEEL, 0, 0, 120 * steps, 0)
        elif op == "right_click":
            self.guard(w, point)
            require(api.GetCursorPos() == point, "光标已移动")
            api.mouse_event(con.MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
            try:
                time.sleep(0.026)
            finally:
                api.mouse_event(con.MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
            time.sleep(0.12)
        else:
            for _ in range(2 if op == "double" else 1):
                self.guard(w, point)
                require(api.GetCursorPos() == point, "光标已移动")
                api.mouse_event(con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
                try:
                    if op == "drag":
                        time.sleep(0.14)
                        for i in range(1, 21):
                            point = tuple(
                                round(a + (b - a) * i / 20)
                                for a, b in zip(t.point, targets[1].point)
                            )
                            if i % 5 == 0:
                                self.guard(w, point)
                            api.SetCursorPos(point)
                            time.sleep(0.02)
                    else:
                        time.sleep(0.026)
                finally:
                    api.mouse_event(con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
                time.sleep(0.065)
        if op == "write":
            time.sleep(0.10)
            self.guard(w, point)
            send([(con.VK_CONTROL, 0, 0), (65, 0, 0), (65, 0, 2), (con.VK_CONTROL, 0, 2)])
            time.sleep(0.05)
            self.guard(w, point)
            send(literal(text) if text else [(8, 0, 0), (8, 0, 2)])
            time.sleep(0.15)
            if t.node and t.node.role == "Document":
                actual = _read_text_pattern(t.node.native, limit=max(120, len(text) + 16))
                return {
                    "method": "Windows input (TextPattern)",
                    "input_sent": True,
                    "readback_equal": actual == text,
                }
        time.sleep(0.18)
        return {"method": "Windows input", "input_sent": True, "verified": False}
