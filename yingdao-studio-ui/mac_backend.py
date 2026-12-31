"""macOS: app-only window list, Accessibility, on-device Vision and Quartz input."""

import logging
import subprocess
import tempfile
import time
from collections import deque
from dataclasses import replace

import AppKit as kit
import ApplicationServices as ax
import Quartz as q
from PIL import Image

from core import Guard, Node, Window, make_frame, require

BUNDLE = "com.yingdao.yd"
MANUAL_AX = "AXManualAccessibility"
logger = logging.getLogger(__name__)


def attr(element, key):
    err, value = ax.AXUIElementCopyAttributeValue(element, key, None)
    if err == 0:
        return value
    return None


def bounds(element):
    p, s = attr(element, "AXPosition"), attr(element, "AXSize")
    if p is None or s is None:
        return None
    ok, pos = ax.AXValueGetValue(p, ax.kAXValueCGPointType, None)
    good, size = ax.AXValueGetValue(s, ax.kAXValueCGSizeType, None)
    if ok and good:
        return tuple(
            map(round, (pos.x, pos.y, pos.x + size.width, pos.y + size.height))
        )
    return None


def window_id(obj):
    return int(obj["kCGWindowNumber"])


def visible():
    return (
        q.CGWindowListCopyWindowInfo(
            q.kCGWindowListOptionOnScreenOnly | q.kCGWindowListExcludeDesktopElements, 0
        )
        or ()
    )


def cg_box(win):
    r = win["kCGWindowBounds"]
    return tuple(
        round(k) for k in (r["X"], r["Y"], r["X"] + r["Width"], r["Y"] + r["Height"])
    )


def inside(point, box):
    x, y = point
    a, b, c, d = box
    return a <= x < c and b <= y < d


class Mac:
    name = "macOS · 影刀"

    def __init__(self, title="", *, mac_ax=False):
        self.title = title.casefold()
        self.mac_ax = mac_ax
        self._changed_ax = {}

    def apps(self):
        return {
            app.processIdentifier(): app
            for app in kit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(
                BUNDLE
            )
        }

    def _same_app(self, w):
        app = self.apps().get(w.pid) if w.exe == BUNDLE else None
        launch = app.launchDate() if app else None
        return bool(launch and launch.timeIntervalSince1970() == w.created)

    def _enable_tree(self, w):
        require(self._same_app(w), "影刀进程已切换或无法核实，请重新观察")
        key = (w.pid, w.created)
        root = ax.AXUIElementCreateApplication(w.pid)
        current = attr(root, MANUAL_AX)
        if current:
            return ""
        if current is None:
            return "无法读取影刀的 AXManualAccessibility，保留默认控件树"
        if key in self._changed_ax:
            return "影刀的辅助功能已关闭，本次会话不再自动开启"
        # Record the original value before the native call in case of interruption.
        self._changed_ax[key] = (w, root, current)
        if ax.AXUIElementSetAttributeValue(root, MANUAL_AX, True):
            return "影刀未接受 AXManualAccessibility 请求，保留默认控件树"
        time.sleep(1.0)  # Electron populates its accessibility tree asynchronously.
        return "" if attr(root, MANUAL_AX) else "未确认影刀辅助功能已开启"

    def close(self):
        for w, root, old in self._changed_ax.values():
            try:
                if not self._same_app(w):
                    continue
                if attr(root, MANUAL_AX) == old:
                    continue
                result = ax.AXUIElementSetAttributeValue(root, MANUAL_AX, old)
                if result or attr(root, MANUAL_AX) != old:
                    logger.error("未能确认影刀进程 %s 的辅助功能状态已恢复", w.pid)
            except Exception:
                logger.exception("恢复影刀进程 %s 的辅助功能状态时出错", w.pid)
        self._changed_ax.clear()

    def permissions(self):
        return {
            "accessibility": bool(ax.AXIsProcessTrusted()),
            "screen": bool(q.CGPreflightScreenCaptureAccess()),
            "running": bool(self.apps()),
        }

    def windows(self):
        apps = self.apps()
        wins = []
        active_pid = set()
        for w in visible():
            pid = w["kCGWindowOwnerPID"]
            if pid not in apps or w["kCGWindowLayer"] != 0:
                continue
            app = apps[pid]
            rect = cg_box(w)
            if rect[2] - rect[0] < 70 or rect[3] - rect[1] < 35:
                continue
            title = str(w.get("kCGWindowName") or "")
            front = app.isActive() and pid not in active_pid
            active_pid.add(pid)
            if self.title not in title.casefold():
                continue
            launch = app.launchDate()
            wins.append(
                Window(
                    window_id(w),
                    pid,
                    launch.timeIntervalSince1970() if launch else 0,
                    BUNDLE,
                    title,
                    rect,
                    front,
                )
            )
        return wins

    def _ax_window(self, w):
        require(
            ax.AXIsProcessTrusted(),
            "macOS 未授权辅助功能，请检查运行 MCP 的宿主应用权限",
        )
        root = ax.AXUIElementCreateApplication(w.pid)
        ax.AXUIElementSetMessagingTimeout(root, 1.0)
        candidates = []
        for it in attr(root, "AXWindows") or ():
            box = bounds(it)
            if box and all(abs(a - b) <= 3 for a, b in zip(box, w.rect)):
                candidates.append(it)
        if len(candidates) > 1:
            candidates = [it for it in candidates if attr(it, "AXTitle") == w.title]
        return candidates[0] if len(candidates) == 1 else None

    def focus(self, w):
        win = self._ax_window(w)
        app = self.apps().get(w.pid)
        require(app is not None, "应用已退出")
        app.activateWithOptions_(kit.NSApplicationActivateIgnoringOtherApps)
        if win:
            ax.AXUIElementPerformAction(win, "AXRaise")
        time.sleep(0.3)

    def _node(self, obj):
        role = str(attr(obj, "AXRole") or "")
        if role in (
            "AXWindow",
            "AXGroup",
            "AXScrollArea",
            "AXSplitGroup",
            "AXWebArea",
            "",
        ):
            return None
        if attr(obj, "AXSubrole") == "AXSecureTextField":
            return None
        rect = bounds(obj)
        if not rect or rect[2] - rect[0] < 2 or rect[3] - rect[1] < 2:
            return None
        name = (
            attr(obj, "AXTitle")
            or attr(obj, "AXDescription")
            or attr(obj, "AXPlaceholderValue")
            or ""
        )
        if role == "AXStaticText" and not name:
            name = attr(obj, "AXValue") or ""
        label = (
            "Edit"
            if role in ("AXTextField", "AXTextArea", "AXSearchField")
            else role[2:]
        )
        return Node(
            label,
            str(name)[:200],
            str(attr(obj, "AXIdentifier") or "")[:120],
            rect,
            attr(obj, "AXEnabled") not in (False, 0),
            native=obj,
        )

    def nodes(self, w):
        if not ax.AXIsProcessTrusted():
            return [], "缺少辅助功能权限；请在系统设置中检查启动端。"
        status = self._enable_tree(w) if self.mac_ax else ""
        top = self._ax_window(w)
        if top is None:
            return [], "未能唯一匹配辅助功能窗口，请用 ocr 或 screen"
        queue = deque([top])
        nodes = []
        deadline = time.monotonic() + 6
        count = 0
        while queue and count < 1800 and time.monotonic() < deadline:
            obj = queue.popleft()
            count += 1
            node = self._node(obj)
            if node and inside(
                (
                    (node.rect[0] + node.rect[2]) // 2,
                    (node.rect[1] + node.rect[3]) // 2,
                ),
                w.rect,
            ):
                nodes.append(node)
            queue.extend(attr(obj, "AXChildren") or ())
        note = "控件扫描达到限制" if queue else ""
        if len(nodes) < 8:
            note = "可访问控件较少，建议用 view=ocr 或 screen"
        return nodes, "。".join(part for part in (status, note) if part)

    def validate(self, w, n):
        now = self._node(n.native)
        require(now and now == n and now.enabled, "控件状态有变化，请重新观察")

    def _readback(self, w, node, text):
        if attr(node.native, "AXValue") == text:
            return True
        if not self.mac_ax:
            return False
        # Electron can replace the input element on change. Re-read once, never retype.
        time.sleep(0.35)
        if w not in self.windows():
            return False
        nodes, note = self.nodes(w)
        expected = replace(node, native=None)
        matches = [
            item
            for item in nodes
            if item.role == node.role and replace(item, native=None) == expected
        ]
        return (
            not note
            and len(matches) == 1
            and attr(matches[0].native, "AXValue") == text
            and w in self.windows()
        )

    def _press(self, w, node):
        # A toolbar label can be nested in a small clickable group. Do not walk
        # all the way to an enclosing panel, row, or canvas.
        require(
            node is not None and node.role in ("Button", "RadioButton", "StaticText"),
            "请提供控件树里的按钮或按钮文字 ref",
        )
        obj = node.native
        left, top, right, bottom = node.rect
        for depth in range(3 if node.role == "StaticText" else 1):
            if not obj or ax.AXUIElementGetPid(obj, None) != (0, w.pid):
                break
            if depth:
                rect = bounds(obj)
                if not rect or attr(obj, "AXRole") not in (
                    "AXGroup",
                    "AXButton",
                    "AXRadioButton",
                ):
                    break
                a, b, c, d = rect
                if not (
                    a <= left
                    and b <= top
                    and c >= right
                    and d >= bottom
                    and c - a <= right - left + 80
                    and d - b <= bottom - top + 42
                ):
                    break
            err, actions = ax.AXUIElementCopyActionNames(obj, None)
            if not err and "AXPress" in (actions or []):
                require(attr(obj, "AXEnabled") not in (False, 0), "目标按钮已禁用")
                self.validate(w, node)
                status = ax.AXUIElementPerformAction(obj, "AXPress")
                require(status == 0, "AXPress 返回错误，请先回读，不要重复操作")
                time.sleep(0.18)
                return {"method": "AXPress", "input_sent": True, "verified": False}
            obj = attr(obj, "AXParent")
        raise Guard("此控件没有可确认的 AXPress 动作，未发送点击")

    def frame(self, w):
        require(
            q.CGPreflightScreenCaptureAccess(), "缺少 macOS 屏幕录制权限，未截取窗口"
        )
        # -l selects one window, -o removes shadows. Discard the private temporary PNG.
        with tempfile.TemporaryDirectory(prefix="yd-view-") as temp:
            path = temp + "/window.png"
            proc = subprocess.run(
                [
                    "/usr/sbin/screencapture",
                    "-x",
                    "-o",
                    "-l",
                    str(w.hwnd),
                    "-t",
                    "png",
                    path,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=10,
                check=False,
            )
            require(
                proc.returncode == 0, "无法截取所选窗口，请确保影刀可见且已有录屏权限"
            )
            with Image.open(path) as im:
                x, y, r, b = w.rect
                require(
                    abs((im.width / (r - x)) / (im.height / (b - y)) - 1) < 0.018,
                    "窗口和截图比例不一致，请重新观察",
                )
                return make_frame(im, w.rect)

    def ocr(self, frame):
        import Vision as v

        req = v.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(v.VNRequestTextRecognitionLevelAccurate)
        req.setRecognitionLanguages_(["zh-Hans", "en-US"])
        req.setUsesLanguageCorrection_(False)
        data = frame.png()
        blob = kit.NSData.dataWithBytes_length_(data, len(data))
        handler = v.VNImageRequestHandler.alloc().initWithData_options_(
            blob, kit.NSDictionary.dictionary()
        )
        ok, err = handler.performRequests_error_([req], None)
        require(ok, f"Apple Vision 无法识别该窗口：{err}")
        a, b, r, d = frame.rect
        width, height = r - a, d - b
        items = []
        for obs in req.results() or ():
            top = obs.topCandidates_(1)
            if not top or top[0].confidence() < 0.30:
                continue
            box = obs.boundingBox()
            x, y = box.origin.x, 1 - box.origin.y
            rect = (
                a + round(width * x),
                b + round(height * (y - box.size.height)),
                a + round(width * (x + box.size.width)),
                b + round(height * y),
            )
            items.append(Node("OCR", str(top[0].string()), "", rect))
        return items

    def guard(self, w, point):
        require(ax.AXIsProcessTrusted(), "辅助功能未授权")
        actual = next((win for win in self.windows() if win.hwnd == w.hwnd), None)
        require(actual == w and actual.front, "焦点或窗口发生变化，已停止")
        # The Dock may own a transparent, full-screen overlay. Verify actual
        # hit-testing via AX as well as the top normal window at the point.
        err, item = ax.AXUIElementCopyElementAtPosition(
            ax.AXUIElementCreateSystemWide(), *point, None
        )
        require(
            err == 0
            and item is not None
            and ax.AXUIElementGetPid(item, None) == (0, w.pid),
            "目标控件无法确认或被其他应用遮挡",
        )
        require(attr(item, "AXSubrole") != "AXSecureTextField", "禁止操作密码框")
        for it in visible():
            if it["kCGWindowLayer"] != 0 or it.get("kCGWindowAlpha", 1) <= 0:
                continue
            if inside(point, cg_box(it)):
                require(window_id(it) == w.hwnd, "目标被其他窗口或菜单遮住")
                return
        raise Guard("屏幕上未找到该目标")

    @staticmethod
    def _mouse(kind, point, clicks=1, button=None):
        btn = q.kCGMouseButtonLeft if button is None else button
        event = q.CGEventCreateMouseEvent(None, kind, point, btn)
        q.CGEventSetIntegerValueField(event, q.kCGMouseEventClickState, clicks)
        q.CGEventSetFlags(event, 0)
        q.CGEventPost(q.kCGHIDEventTap, event)

    @staticmethod
    def _key(key, flags=0, text=None):
        for down in (True, False):
            e = q.CGEventCreateKeyboardEvent(None, key, down)
            q.CGEventSetFlags(e, flags)
            if text:
                q.CGEventKeyboardSetUnicodeString(
                    e, len(text.encode("utf-16-le")) // 2, text
                )
            q.CGEventPost(q.kCGHIDEventTap, e)

    def perform(self, w, op, targets, text, steps):
        t = targets[0]
        point = t.point
        self.guard(w, point)
        if op == "press":
            return self._press(w, t.node)
        if op == "write" and t.node:
            require(
                ax.AXUIElementIsAttributeSettable(t.node.native, "AXValue", None)
                == (0, True),
                "该输入框不支持直接写入 AXValue",
            )
            status = ax.AXUIElementSetAttributeValue(t.node.native, "AXValue", text)
            require(
                status == 0, "控件不支持 AXValue 写入。请重新截图确认输入框后再使用坐标"
            )
            time.sleep(0.12)
            try:
                verified = self._readback(w, t.node, text)
            except (Guard, OSError, RuntimeError, TypeError):
                verified = False
            return {"method": "AXValue", "readback_equal": verified, "input_sent": True}
        if op == "scroll":
            self._mouse(q.kCGEventMouseMoved, point)
            time.sleep(0.09)
            self.guard(w, point)
            event = q.CGEventCreateScrollWheelEvent(
                None, q.kCGScrollEventUnitLine, 1, steps
            )
            q.CGEventSetLocation(event, point)
            q.CGEventPost(q.kCGHIDEventTap, event)
        elif op == "drag":
            dest = targets[1].point
            self.guard(w, dest)
            self._mouse(q.kCGEventLeftMouseDown, point)
            try:
                time.sleep(0.14)
                for i in range(1, 21):
                    point = tuple(
                        round(a + (b - a) * i / 20) for a, b in zip(t.point, dest)
                    )
                    if i % 5 == 0:
                        self.guard(w, point)
                    self._mouse(q.kCGEventLeftMouseDragged, point)
                    time.sleep(0.02)
            finally:
                self._mouse(q.kCGEventLeftMouseUp, point)
        elif op == "right_click":
            self.guard(w, point)
            self._mouse(q.kCGEventRightMouseDown, point, 1, q.kCGMouseButtonRight)
            time.sleep(0.025)
            self._mouse(q.kCGEventRightMouseUp, point, 1, q.kCGMouseButtonRight)
        else:
            for i in range(1, 3 if op == "double" else 2):
                self.guard(w, point)
                self._mouse(q.kCGEventLeftMouseDown, point, i)
                time.sleep(0.025)
                self._mouse(q.kCGEventLeftMouseUp, point, i)
                time.sleep(0.06)
            if op == "write":
                time.sleep(0.1)
                self.guard(w, point)
                root = ax.AXUIElementCreateApplication(w.pid)
                field = attr(root, "AXFocusedUIElement")
                if field:
                    require(
                        attr(field, "AXSubrole") != "AXSecureTextField", "不写入密码框"
                    )
                # One-line literal input only. Never touch the system clipboard.
                self._key(0, q.kCGEventFlagMaskCommand)
                time.sleep(0.06)
                self.guard(w, point)
                if not text:
                    self._key(51)
                for start in range(0, len(text), 10):
                    self.guard(w, point)
                    self._key(0, text=text[start : start + 10])
                    time.sleep(0.02)
        time.sleep(0.18)
        return {"method": "Quartz", "input_sent": True, "verified": False}
