"""End-to-end stdio test, always against the simulated designer; no OS actions."""

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run():
    server = Path(__file__).with_name("server.py")
    params = StdioServerParameters(command=sys.executable, args=["-B", str(server), "--demo"])
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        tools = await client.list_tools()
        print("MCP tools:", ", ".join(t.name for t in tools.tools))
        assert len(tools.tools) == 8

        async def call(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            if result.isError:
                raise RuntimeError(result.content[0].text)
            return result

        async def see():
            result = await call("studio_observe", hwnd=101, view="both")
            assert result.content[1].type == "image" and result.content[1].mimeType == "image/png"
            state = json.loads(result.content[0].text)
            return state["snapshot"], {c["automation_id"]: c for c in state["controls"]}

        await call("studio_focus", hwnd=101)
        token, items = await see()
        await call(
            "studio_search_action", snapshot=token, field=items["search"]["ref"], keyword="打印日志"
        )
        token, items = await see()
        await call(
            "studio_insert_action",
            snapshot=token,
            item=items["log"]["ref"],
            drop_at=items["canvas"]["ref"],
        )
        token, items = await see()
        await call(
            "studio_set_value", snapshot=token, field=items["message"]["ref"], value="UI 测试 + 1"
        )
        token, items = await see()
        await call("studio_click", snapshot=token, target=items["ok"]["ref"])
        stale = await client.call_tool(
            "studio_click", {"snapshot": token, "target": items["ok"]["ref"]}
        )
        assert stale.isError
        token, items = await see()
        assert items["block0"]["name"] == "打印日志 UI 测试 + 1"
        print("PASS: observe -> search -> drag -> fill -> confirm -> reject replay -> read back")
        await call("studio_click", snapshot=token, target=items["block0"]["ref"], double=True)
        token, items = await see()
        assert items["message"]["name"] == "日志内容 UI 测试 + 1"
        await call("studio_set_value", snapshot=token, field=items["message"]["ref"], value="修复后")
        token, items = await see()
        assert items["message"]["name"] == "日志内容 修复后"
        await call("studio_click", snapshot=token, target=items["ok"]["ref"])
        _, items = await see()
        assert items["block0"]["name"] == "打印日志 修复后" and "block1" not in items
        print("PASS: open existing block -> check old value -> update in place -> verify no insertion")


if __name__ == "__main__":
    asyncio.run(run())
