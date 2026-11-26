---
name: deploy-to-komuta
description: Validate, plan and publish this stack on Komuta from komuta.yaml using the Komuta MCP tools, with secrets entered as prompt secrets. Use when the user wants to deploy or update the stack on Komuta.
---

# Publish to Komuta

Prerequisites: the Komuta MCP is connected in the Claude session; the target project **already exists** on Komuta (`apply.createMissingProject: false`); the repo is on a git connection Komuta can reach.

1. Local checks (all must be clean):
   ```bash
   python -m pytest -q tests
   python <stack-spec>/tools/validate_stack.py .
   python -m stack_kit doctor
   ```
2. Fill in the user-specific placeholders in `komuta.yaml` (`target.project`, `target.connections.git`, `source.repository`). **Never write** a secret value: `BRIDGE_TOKEN`, `HOOK_SECRET`, `TELEGRAM_BOT_TOKEN`, `*_TOKEN`, `*_SECRET` are always bound through `secrets` (source `prompt` or `generate`) + `valueFrom.secret`.
3. With the Komuta MCP, in order (show the output of each step to the user):
   1. `komuta_validate_stack`: validate the manifest; fix any error and repeat.
   2. `komuta_plan_stack`: show what will be created/changed; the user enters prompt secrets here / in the Komuta UI.
   3. `komuta_apply_stack`: **only after the user has explicitly approved the plan.**
   4. `komuta_get_stack_run`: follow the run's status.
4. After publishing: `GET https://<service-address>/health` → `{"ok": true, ...}`; for protected endpoints use `Authorization: Bearer <BRIDGE_TOKEN>`.

Post-deploy steps (panel layout, from the first real deploy):

1. The panel manifest is `examples/komuta-arayuz.yaml` (apply it as a revision with the same Stack name after the first install with `komuta.yaml` and the MT5 login). After the first apply the service's public host is known.
2. Set `UI_ALLOWED_HOSTS=<public host>` (comma-separated if there are several, e.g. the platform address plus a custom domain). It is a plain runtime env change on the service, then restart; it silences the panel's hint banner and tightens the identity audience check.
3. For the single-port layout (remote screen through the panel at `/ui/vnc/`) `VNC_PROXY_ENABLED=true` must be set; `examples/komuta-arayuz.yaml` already has it. Enable the identity forwarding and the sign-in exemptions in the Komuta console as written at the top of that manifest.
4. The MT5 auto-login variables (`MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER`) are an optional later revision; the first-run wizard and the remote screen work without them.
5. Blocker seen in practice: if the plan shows `SPENDING_LIMIT_EXCEEDED`, free budget or raise the cap in the Komuta account, then run `komuta_plan_stack` again before applying.

Rules: never apply without the user's approval; never write secrets into chat history, files or commits; on stacks that move money, do not change the default mode (e.g. `MODE=demo`).

Note: this skill was not tried with a real Komuta apply while the kit was developed (the repos are not published yet); the tool names were taken from the Komuta MCP tool list.

## Before you redeploy

The platform signals every process at once when it stops the service, so MetaTrader 5 does not save its chart layout.
Tell the user BEFORE a redeploy or restart: charts, indicators and drawings set up only on the remote screen can be lost;
back them up with **File → Profiles → Save As…** and **Template → Save Template…** (`docs/SETUP.md`, "Charts and redeploys").
The account login, positions, orders, the EA, the bot and the panel settings are not affected.
