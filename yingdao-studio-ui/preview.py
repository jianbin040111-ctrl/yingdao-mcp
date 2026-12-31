"""Local read-only finder and Codex config printer. No input injection."""

import json
import sys
from pathlib import Path

from core import Guard, Studio


def config():
    here = Path(__file__).resolve().parent
    print("\n把下面这一段放入 Codex 配置文件即可注册独立的只读工具。")
    print("[mcp_servers.yingdao_studio_ui]")
    print("command = " + json.dumps(sys.executable, ensure_ascii=False))
    print("args = " + json.dumps(["-B", str(here / "server.py")], ensure_ascii=False))
    print("startup_timeout_sec = 60")
    print("tool_timeout_sec = 90")
    print('[mcp_servers.yingdao_studio_ui.env]\nPYTHONUTF8 = "1"')
    print("\n当前没有写入配置。编辑模式见 README.md。")


def inspect():
    if sys.platform == "darwin":
        from mac_backend import Mac

        backend, view = Mac(), "ocr"
        status = backend.permissions()
        print("Mac 辅助功能", "已授权" if status["accessibility"] else "未授权")
        if not status["screen"]:
            print(
                "请在「隐私与安全性 → 屏幕与系统录音」中允许终端录屏，再重启终端。也可以使用控件树。"
            )
            view = "tree"
    elif sys.platform == "win32":
        from win_backend import Windows

        backend, view = Windows(), "tree"
    else:
        print("该平台仅支持 selftest.py 演示。")
        return
    studio = Studio(backend, False)
    wins = studio.windows()["windows"]
    if not wins:
        print("未检测到可见的影刀窗口。请启动客户端，展开窗口后再试。")
        return
    print("只读查找界面文字。不会点击、启动流程或保存截图。")
    for index, w in enumerate(wins, 1):
        print(index, w["title"] or w["exe"], w["size"])
    choice = input("选择窗口序号，默认 1，输入 q 退出 > ").strip() or "1"
    if not choice.isdigit() or not 0 < int(choice) <= len(wins):
        return
    window = wins[int(choice) - 1]
    while True:
        phrase = input("输入界面上的文字，例如 我开发的应用，直接回车结束 > ").strip()
        if not phrase:
            break
        try:
            state, _ = studio.observe(window["hwnd"], view, phrase)
            print("本次匹配", state["matches"], "项。以下位置为相对窗口左上角的范围。")
            for n in state["controls"][:10]:
                print(n["name"], n["rect"])
            if state["note"]:
                print(state["note"])
        except Guard as exc:
            print(str(exc))
            break


if __name__ == "__main__":
    try:
        inspect()
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        config()
