---
name: add-ea-bot
description: Host an MT5 Expert Advisor as a mt5-trader bot (experts/<name>/bot.yaml + EA file), started from Telegram with confirmation, limits and kill-switch, plus a simulator test. Use when the user wants to run their own or a bought EA under the stack.
---

# Add an EA bot

Guide: `docs/ADD-EA.md`. Safeguards: `docs/BOTS.md`.

1. Folder: `experts/<name>/` (`<name>`: a-z 0-9 _ -). Copy `experts/ornek/bot.yaml`:
   ```bash
   mkdir -p experts/my-bot && cp experts/ornek/bot.yaml experts/my-bot/bot.yaml
   ```
   Edit: `name`, `ea_file` (the `.ex5`/`.mq5` in this folder), `symbol`, `timeframe`, `magic` (unique; the same as the
   EA's magic input: write it under `inputs`), optionally `limits` (only lower ones). Delete the `enabled: false` line.
   Put the EA file in the folder. Do not put a licensed `.ex5` in a public repo: upload it to the persistent disk at `/config/mt5-trader/experts/<name>/`.
2. Is the definition valid:
   ```bash
   .venv/bin/python -c "from pathlib import Path; from mt5_trader.algo import load_bots; print(load_bots([Path('experts')]))"
   ```
   Errors show up in the second list.
3. Test (with the simulator; save the example in `docs/ADD-EA.md` §6 as `tests/test_<name>.py`):
   ```bash
   .venv/bin/python -m pytest -q
   ```
4. After deploying, in Telegram: `/botbaslat <name>` → preview + Confirm. For the first bot, follow `docs/ADD-EA.md` → "First-install check"
   (the template format and `ChartApplyTemplate` have not been verified on a live MT5).

Never: switch off the limits/kill-switch, add a start path without confirmation, use the bridge EA's magic (`EA_MAGIC`).

Note: MT5 does not save its chart layout when the service stops (README "Good to know"). Never rely on a manually arranged
chart for a bot; the bot's chart comes from its template and `bot.yaml`. Tell users that hand-made charts need a backup
(**File → Profiles → Save As…**, **Template → Save Template…**) before a redeploy.
