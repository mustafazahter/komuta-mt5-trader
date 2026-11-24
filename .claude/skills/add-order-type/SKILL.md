---
name: add-order-type
description: Add a new order kind or option to mt5-trader end to end (parser, core planning, EA command field, simulator, tests, docs) without breaking EA protocol v1. Use when the user wants e.g. stop-limit orders, order expiry or trailing parameters.
---

# Add a new order type / option

An order type lives in four places; change them all together and test in order:

| Layer | File | What |
|---|---|---|
| Grammar | `src/mt5_trader/parser.py` | `/al … <new keyword>` → an `OpenRequest` field |
| Planning | `src/mt5_trader/core.py` → `plan_open()` | validation, a `payload` field, the preview text (`describe_open`) |
| Tool | `src/mt5_trader/tools.py` → `mt5.buy` / `mt5.sell` | new parameter (type hint = JSON schema); also add it to the `buy_preview`/`sell_preview` signature |
| EA | `mt5/KomutaBridgeEA.mq5` → `ExecOpen()` | read and apply the new field in the command |
| Simulator | `tests/ea_sim.py` → `execute()` | imitate the EA behaviour |

Rules (protocol v1, `docs/EA-PROTOCOL.md`):
- The new field must be **optional**; without it the EA keeps the old behaviour. Do not change the meaning of an existing field or remove a field.
- If you add a new value for `order` (e.g. `"stop_limit"`), an old EA **rejects** it with `invalid order type` (safe). Update the EA first, then the core.
- `confirm=True` and the MODE guards stay untouched.

Steps:
1. Parser + its test (`tests/test_parser.py`):
   ```bash
   .venv/bin/python -m pytest -q tests/test_parser.py
   ```
2. Core + simulator + end-to-end test (the `tests/test_protocol.py` pattern: `await e.call("mt5.buy", {...})`, then check `e.sim.orders` / `e.sim.positions`):
   ```bash
   .venv/bin/python -m pytest -q tests/test_protocol.py
   ```
3. Edit the EA. It cannot be compiled on this machine: `tests/test_repo.py::test_ea_source_covers_protocol` only does a rough check. Real compilation happens in the container through `install-ea.sh`; look for the `metaeditor: … Result: 0 errors` line in the log.
4. All tests:
   ```bash
   .venv/bin/python -m pytest -q
   ```
5. Update `docs/EA-PROTOCOL.md` (field table) and `docs/COMMANDS.md`.
