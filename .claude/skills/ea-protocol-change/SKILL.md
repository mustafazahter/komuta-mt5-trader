---
name: ea-protocol-change
description: Change the EA <-> core sync protocol (POST /ea/sync) of mt5-trader safely: keep v1 compatible, update core, EA, simulator, docs and tests together, never expose /ea/sync. Use when adding a field, event or command to the EA contract.
---

# Change the EA <-> core protocol

Contract: `docs/EA-PROTOCOL.md`. Implemented by: the core `src/mt5_trader/core.py` (`handle_sync`,
`_handle_event`, `_build_response`), the EA `mt5/KomutaBridgeEA.mq5` (`BuildRequest`, `HandleResponse`,
`ExecuteCommand`, `TryResolveDeal`), the simulator `tests/ea_sim.py`.

Fixed rules:
- `/ea/sync` lives only on the EA listener (`EA_HOST` loopback, `create_ea_app`). **Never** add it to the bridge app (`create_app`); `tests/test_bridge.py::test_ea_sync_is_not_on_bridge_port` checks this.
- `X-EA-Token` is required, with a constant-time comparison.
- v1 compatibility: add only **optional** fields; no removing fields or changing their meaning. Both sides ignore unknown fields.
- A new **command** type: an old EA returns an ack with ok=false and `unknown command type` (safe). Ship the EA first, then let the core produce the command.
- A new **event**: the core must have a de-duplication key in `_handle_event` (`store.seen("<type>:<unique>")`); the EA resends events after a failed sync.
- Commands are idempotent: the EA keeps a `cmd_id` list and re-acks a repeat; it rejects a command whose `expires_at` has passed. Do not touch this logic.
- The mode guard (`ModeAllows`, `guard_trading`) is never loosened.

Steps:
1. Write the simulator change and the test first (`tests/test_protocol.py`), and see it fail:
   ```bash
   .venv/bin/python -m pytest -q tests/test_protocol.py
   ```
2. Change the core, make the test pass.
3. Change the EA to the same contract (JSON output with `JsonStr/JsonNum/JsonInt`, reading with `doc.GetString/GetNumber/GetLong/GetBool`). Compiling cannot be done on this machine; check the `metaeditor:` lines in the container log.
4. Everything:
   ```bash
   .venv/bin/python -m pytest -q
   ```
5. Update the JSON examples and field tables in `docs/EA-PROTOCOL.md`.
