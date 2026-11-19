"""Bridge port (stack_kit create_app): /ea/sync must NOT exist here; manifest; MCP two-step confirm."""

from conftest import EA_TOKEN, Env, run
from mt5_trader.tools import READ_TOOLS, TRADE_TOOLS

ALGO_READ = ("mt5.bots", "mt5.bot_status", "mt5.autotrading", "mt5.strategies")
ALGO_TRADE = ("mt5.bot_start", "mt5.bot_stop", "mt5.strategy_start", "mt5.strategy_stop")

MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


def test_ea_sync_is_not_on_bridge_port():
    async def go():
        e = Env()
        body = e.sim.request_body()
        for path in ("/ea/sync", "/ea/status"):
            r = await e.bridge.post(path, json=body, headers={"X-EA-Token": EA_TOKEN})
            assert r.status_code in (404, 405), (path, r.status_code)
            r = await e.bridge.get(path)
            assert r.status_code == 404, (path, r.status_code)
        assert not any(getattr(rt, "path", "").startswith("/ea") for rt in e.bridge_app.routes)
    run(go())


def test_bridge_requires_token():
    async def go():
        e = Env()
        r = await e.bridge.get("/health")
        assert r.json()["ok"] is True
        r = await e.bridge.get("/bridge/manifest", headers={"Authorization": "Bearer nope-nope-nope"})
        assert r.status_code == 401
        r = await e.bridge.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                headers={"Authorization": ""})
        assert r.status_code == 401
    run(go())


def test_manifest_lists_tools_events_commands():
    async def go():
        e = Env()
        m = (await e.bridge.get("/bridge/manifest")).json()
        tools = {t["name"]: t for t in m["tools"]}
        assert set(READ_TOOLS) | set(TRADE_TOOLS) | set(ALGO_READ) | set(ALGO_TRADE) == set(tools)
        for name in TRADE_TOOLS + ALGO_TRADE:
            assert tools[name]["confirm"] is True and tools[name]["scope"] == "trade", name
        for name in READ_TOOLS + ALGO_READ:
            assert tools[name]["confirm"] is False and tools[name]["scope"] == "read", name
        assert {"order.opened", "order.closed", "order.error", "pending.filled"} <= set(m["events"])
        assert {"al", "sat", "kapat", "hepsinikapat", "be", "iptal", "risk", "mod"} <= {c["name"] for c in m["commands"]}
    run(go())


def test_http_bridge_call_preview_then_confirm():
    async def go():
        e = Env()
        await e.sync()
        r = (await e.bridge.post("/bridge/call/mt5.buy", json={"args": {"volume": 0.03}})).json()
        assert r["needs_confirmation"] is True and "0.03 lot" in r["preview"]
        task = e.bridge.post("/bridge/call/mt5.buy", json={"args": {"volume": 0.03}, "confirm_id": r["confirm_id"]})
        res = (await e.run(task)).json()
        assert res["ok"] and res["result"]["status"] == "done"
        # the confirm_id is single-use
        again = (await e.bridge.post("/bridge/call/mt5.buy",
                                     json={"args": {"volume": 0.03}, "confirm_id": r["confirm_id"]})).json()
        assert again["error"]["code"] == "confirm_unknown"
    run(go())


def test_mcp_tools_list_and_two_step_call():
    async def go():
        e = Env()
        await e.sync()
        r = await e.bridge.post("/mcp", headers=MCP_HEADERS, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}})
        assert r.json()["result"]["serverInfo"]["name"] == "mt5-trader"
        r = await e.bridge.post("/mcp", headers=MCP_HEADERS, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in r.json()["result"]["tools"]}
        assert {"mt5_buy", "mt5_sell", "mt5_close", "mt5_price", "mt5_status"} <= names

        call = {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "mt5_buy", "arguments": {"volume": 0.02}}}
        first = (await e.bridge.post("/mcp", headers=MCP_HEADERS, json=call)).json()["result"]
        text = first["content"][0]["text"]
        assert "NOT executed" in text and e.sim.positions == []
        confirm_id = first["structuredContent"]["confirm_id"] if "structuredContent" in first else \
            text.split("_confirm_id")[1].split('"')[2]
        call["params"]["arguments"] = {"volume": 0.02, "_confirm_id": confirm_id}
        res = (await e.run(e.bridge.post("/mcp", headers=MCP_HEADERS, json=call))).json()["result"]
        assert res["isError"] is False, res
        assert len(e.sim.positions) == 1

        # MCP has no single-step shortcut: an extra "confirmed" argument is rejected
        call["params"]["arguments"] = {"volume": 0.02, "confirmed": True}
        res = (await e.bridge.post("/mcp", headers=MCP_HEADERS, json=call)).json()["result"]
        assert res["isError"] is True and len(e.sim.positions) == 1
    run(go())


def test_mcp_read_tool_runs_directly():
    async def go():
        e = Env()
        await e.sync()
        r = await e.bridge.post("/mcp", headers=MCP_HEADERS, json={
            "jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "mt5_status", "arguments": {}}})
        res = r.json()["result"]
        assert res["isError"] is False and '"effective_mode": "demo"' in res["content"][0]["text"]
    run(go())
