"""UI Automation pattern discovery and opt-in operation without the input backend."""

import sys
import time

from core import Guard, require

UNAVAILABLE = (AttributeError, KeyError, TypeError, ValueError, RuntimeError, OSError)
if sys.platform == "win32":
    from comtypes import COMError
    from pywinauto.uia_defines import NoPatternInterfaceError, get_elem_interface

    UNAVAILABLE += (COMError, NoPatternInterfaceError)


def _interface(node, kind):
    try:
        if kind == "legacy":
            if sys.platform != "win32":
                return None
            return get_elem_interface(
                node.native.element_info.element, "LegacyIAccessible"
            )
        return getattr(node.native, "iface_" + kind, None)
    except UNAVAILABLE:
        return None


def patterns(node) -> tuple[str, ...]:
    """Read provider capabilities only. Never invoke an action to discover it."""
    if node.password:
        return ()
    result = []
    for key, label in (
        ("invoke", "Invoke"),
        ("selection_item", "SelectionItem"),
        ("expand_collapse", "ExpandCollapse"),
        ("toggle", "Toggle"),
        ("text", "Text"),
    ):
        if _interface(node, key) is not None:
            result.append(label)
    value = _interface(node, "value")
    if value is not None:
        try:
            result.append("ReadOnlyValue" if value.CurrentIsReadOnly else "Value")
        except UNAVAILABLE:
            pass
    legacy = _interface(node, "legacy")
    if legacy is not None:
        try:
            if legacy.CurrentDefaultAction:
                result.append("LegacyDefault")
        except UNAVAILABLE:
            pass
    return tuple(result)


def belongs_to_window(node, window):
    """Reject detached, cross-process or reparented UIA elements."""
    info = node.native.element_info
    for _ in range(64):
        if info is None or info.process_id != window.pid:
            return False
        if info.handle == window.hwnd:
            return True
        info = info.parent
    return False


class UIAOnly:
    """Intentionally expose no input, frame or activation methods."""

    name = "Windows · 仅 UIA"
    uia_only = True

    def __init__(self, backend, foreground):
        self.windows = backend.windows
        self.nodes = backend.nodes
        self.validate = backend.validate
        self._foreground = foreground

    def describe(self, node, window):
        row = {"patterns": list(patterns(node))}
        if node.parent is not None:
            row["parent"] = {
                "role": node.parent.role,
                "rect": node.parent.info("", window)["rect"],
            }
        return row

    def execute(self, window, node, operation, text, expected):
        require(node is not None and node.enabled and not node.password, "控件不可用")
        require(
            operation in ("uia_invoke", "uia_set", "uia_toggle"),
            "仅支持 UIA Invoke、SetValue 或 Toggle",
        )
        if operation == "uia_set":
            require(node.role == "Edit", "只接受 Edit 控件")
            require(
                isinstance(expected, str)
                and all(
                    len(s) <= 2048 and (not s or s.isprintable())
                    for s in (text, expected)
                ),
                "必须给出原值和新值，且均为最多 2048 个可打印字符的单行文本",
            )
        try:
            self.validate(window, node)
            require(belongs_to_window(node, window), "控件与所选窗口不匹配")
            kind = {"uia_set": "value", "uia_invoke": "invoke", "uia_toggle": "toggle"}[
                operation
            ]
            iface = _interface(node, kind)
            require(iface is not None, "控件缺少所需的 UIA 模式，未发送输入")
            before_state = None
            if operation == "uia_set":
                require(not iface.CurrentIsReadOnly, "控件是只读的")
                require(iface.CurrentValue == expected, "原值不匹配，未写入")
                if expected == text:
                    return {
                        "method": "UIA.ValuePattern",
                        "sent": False,
                        "readback_equal": True,
                    }
            elif operation == "uia_toggle":
                before_state = int(iface.CurrentToggleState)
            require(window in self.windows(), "目标窗口状态变化，请重新观察")
        except Guard:
            raise
        except UNAVAILABLE as exc:
            raise Guard("无法验证控件，未发送输入") from exc

        before = self._foreground()
        method = {
            "uia_set": "UIA.ValuePattern",
            "uia_invoke": "UIA.InvokePattern",
            "uia_toggle": "UIA.TogglePattern",
        }[operation]
        result = {
            "method": method,
            "sent": None,
        }
        try:
            if operation == "uia_set":
                iface.SetValue(text)
            elif operation == "uia_toggle":
                iface.Toggle()
            else:
                iface.Invoke()
            result["sent"] = True
            time.sleep(0.25)
            if operation == "uia_set":
                result["readback_equal"] = iface.CurrentValue == text
            elif operation == "uia_toggle":
                result["before_state"] = before_state
                result["after_state"] = int(iface.CurrentToggleState)
        except UNAVAILABLE:
            result["warning"] = "结果未知，请重新查看目标，禁止直接重试"
        result["foreground_changed"] = self._foreground() != before
        return result
