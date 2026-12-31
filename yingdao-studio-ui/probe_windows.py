"""Read-only local Windows UIA capability report. No mouse, keyboard or screenshots."""

import json
import sys
import time
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

LABELS = frozenset(
    [
        "For次数循环",
        "打印日志",
        "确定",
        "取消",
        "搜索指令",
        "保存",
        "编辑",
        "结束数",
        "起始数",
        "递增值",
    ]
)
ROLES = frozenset(
    [
        "Button",
        "Edit",
        "Text",
        "Document",
        "Tree",
        "TreeItem",
        "List",
        "ListItem",
        "MenuItem",
        "ComboBox",
        "Custom",
        "Group",
        "CheckBox",
        "RadioButton",
        "SplitButton",
    ]
)
MODES = (
    "Invoke",
    "Value",
    "ReadOnlyValue",
    "Text",
    "SelectionItem",
    "ExpandCollapse",
    "LegacyDefault",
    "Toggle",
)


def summarize(nodes, inspect, *, partial=False):
    """Keep recognized labels separate from the strictly aggregate export."""
    rows, labels, switches = Counter(), Counter(), Counter()
    writable = 0
    for node in nodes:
        if node.password:
            continue
        role = node.role if node.role in ROLES else "Other"
        available = set(inspect(node))
        modes = tuple(mode for mode in MODES if mode in available)
        enabled = bool(node.enabled)
        rows[role, modes, enabled] += 1
        if (
            role == "Edit"
            and enabled
            and "Value" in modes
            and "ReadOnlyValue" not in modes
        ):
            writable += 1
        if node.auto_id == "PART_IsOpened":
            switches[modes, enabled] += 1
            labels["指令启用开关", role, modes, enabled] += 1
        label = "".join(node.name.split())
        if label in LABELS:
            labels[label, role, modes, enabled] += 1
            parent = node.parent
            for depth in (1, 2):
                if parent is None or parent.password:
                    break
                kind = parent.role if parent.role in ROLES else "Other"
                supported = set(inspect(parent))
                parent_modes = tuple(mode for mode in MODES if mode in supported)
                labels[
                    f"{label} 上 {depth} 层", kind, parent_modes, bool(parent.enabled)
                ] += 1
                parent = parent.parent
    summary = {
        "partial": bool(partial),
        "controls": rows.total(),
        "enabled_value_edits": writable,
        "test_candidates": {
            "action_label_or_parent_invoke": sum(
                total
                for (marker, _, caps, on), total in labels.items()
                if on
                and marker.split()[0] in {"For次数循环", "打印日志"}
                and "Invoke" in caps
            ),
            "confirm_label_or_parent_invoke": sum(
                total
                for (marker, _, caps, on), total in labels.items()
                if on and marker.split()[0] == "确定" and "Invoke" in caps
            ),
        },
        "open_switches": [
            {"modes": modes, "enabled": enabled, "count": count}
            for (modes, enabled), count in sorted(switches.items())
        ],
        "groups": [
            {"type": role, "modes": modes, "enabled": enabled, "count": count}
            for (role, modes, enabled), count in sorted(rows.items())
        ],
    }
    return summary, labels


def scan(backend, window, inspect):
    nodes, note = backend.nodes(window)
    deadline = time.monotonic() + 12

    def limited():
        for node in nodes:
            if time.monotonic() >= deadline:
                break
            yield node

    report, labels = summarize(limited(), inspect, partial=bool(note))
    if report["controls"] < sum(not n.password for n in nodes):
        report["partial"] = True
    return report, labels


def save(reports):
    with NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=Path(__file__).resolve().parent,
        prefix="uia-summary-",
        suffix=".json",
        delete=False,
    ) as out:
        json.dump(reports, out, indent=2)
        return Path(out.name).name


def main():
    if sys.platform != "win32":
        print("本工具需要 Windows 版影刀。")
        return
    from win_backend import Windows
    from win_patterns import patterns

    backend = Windows()
    reports = []
    print("只读检测。打开测试应用，保留窗口正常大小，允许其他窗口遮挡。")
    print("先扫描画布，再手动打开旧指令的参数框，回车刷新并选择参数窗口。")
    print("Invoke 只表示支持默认动作，无法据此确认能打开参数框或保持后台。")
    while True:
        windows = [w for w in backend.windows() if not w.minimized]
        if not windows:
            print("未发现可检测的影刀窗口。请检查影刀是否已打开并还原。")
        for i, w in enumerate(windows, 1):
            kind = "设计器" if "设计器" in w.title else "影刀窗口"
            print(
                i,
                kind,
                "前台" if w.front else "后台",
                "" if w.enabled else "已禁用，可能有弹窗",
            )
        choice = (
            input("输入窗口序号扫描，回车刷新，s 保存本次全部统计，q 退出 > ")
            .strip()
            .lower()
        )
        if choice == "q":
            return
        if choice == "s":
            if reports:
                try:
                    print("仅保存分组计数，按扫描顺序排列。文件", save(reports))
                except OSError:
                    print("无法写入检测目录。请检查是否已解压到可写目录。")
            else:
                print("尚未扫描。")
            continue
        if (
            not choice.isdecimal()
            or len(choice) > 5
            or not 1 <= int(choice) <= len(windows)
        ):
            continue
        window = windows[int(choice) - 1]
        if window not in backend.windows():
            print("窗口状态发生变化，请重新选择。")
            continue
        try:
            report, labels = scan(backend, window, patterns)
        except (OSError, RuntimeError, ValueError, AttributeError):
            print("无法完成扫描，请检查窗口是否仍可用及应用权限是否一致。")
            continue
        reports.append(report)
        print(
            f"第 {len(reports)} 次。控件 {report['controls']} 个，可写 Edit 候选 {report['enabled_value_edits']} 个。"
        )
        if report["partial"]:
            print("扫描未完整覆盖，缺少某项不能据此判断为不支持。")
        totals = Counter()
        for row in report["groups"]:
            for mode in row["modes"]:
                totals[mode] += row["count"]
        print("模式合计", dict(totals))
        if not labels:
            print("未发现匹配的测试标签，可能是自绘界面或标签不同。")
        for (label, role, modes, enabled), count in sorted(labels.items()):
            print(
                label,
                role,
                count,
                ", ".join(modes) or "未检测到模式",
                "" if enabled else "已禁用",
            )
        print(
            "上层统计按标签出现次数计。同名项可能来自指令库或画布，需结合当前窗口和参数框判断。"
        )


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        pass
