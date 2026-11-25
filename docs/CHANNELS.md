English · [Türkçe](tr/CHANNELS.md)

# Using a channel other than Telegram

> Telegram is the only channel mt5-trader ships with. This guide says what any other channel (WhatsApp, Slack,
> Teams, e-mail, a web chat, Signal, SMS ...) has to provide, the three routes to get one, and the safety rules that
> must hold on every channel. It only states what was checked in the code (see "What was verified" at the end).

## How Telegram is wired today

- `mt5_trader.setup(stack, bot=None)` registers the `/al`, `/sat`, `/kapat` ... commands on the stack
  (`stack.commands`, `src/mt5_trader/commands.py`). A command is an `async` function that receives a context
  (`ctx.args`, `ctx.reply`, `ctx.run_tool`, `ctx.confirm`) and returns the reply text.
- The kit's `TelegramBot` (`stack_kit/telegram.py`) is the channel: it checks `ALLOWED_CHAT_IDS`, routes `/name args`
  to `stack.commands`, and implements `ctx.run_tool` = preview + **Onayla / İptal** buttons + only the asking user
  can press them (120 s).
- Money-moving commands call `ctx.run_tool("mt5.buy" | "mt5.close" ...)`. The tool is `confirm=True`, so the first
  call only returns a preview and a single-use `confirm_id`; the tool runs only on the second call with that id
  ([SECURITY.md](SECURITY.md)).
- `CONFIRM_TRADES=false` (a core setting, default `true`) makes the commands skip the prompt and call the tool
  with the one-step shortcut. That setting applies to **every** channel that runs these commands.

So the real gate is not Telegram. It is `confirm=True` plus the `confirm_id` in the core. A channel only has to
**show the preview to the right person and carry their explicit answer back**.

## What a channel must provide

| Need | What it means for mt5-trader |
|---|---|
| Receive command text | Turn an inbound message `/al lot 0.01` into: `name = "al"`, `args = ["lot", "0.01"]`, then call `stack.commands["al"].func(ctx)`. Unknown name = a short "unknown command" reply. |
| A context object | The commands use `ctx.args`, `ctx.reply(text)` and `ctx.run_tool(name, args)`; `ctx.confirm(text)` is used by plugins. The kit's Telegram `CommandContext` has the same surface (`chat_id`, `user_id`, `text`, `command`, `args`, `arg_text`). |
| Send replies | Plain text, split to the provider's size limit. Turkish text with a few emoji (`✅ ⚠️ ❌`); do not depend on them. |
| An explicit approve / cancel bound to the asker | `ctx.run_tool` must (1) call the tool, (2) if `needs_confirmation`, show the preview to **the user who sent the command**, (3) accept an answer **only from that user in that conversation**, (4) call the tool again with the `confirm_id` only on "yes". Buttons are optional: a one-time code the user types back (`EVET 123456`) is as good. |
| Allow-list | Who may talk to the bot. **Empty = nobody**, never "everyone". Telegram: `ALLOWED_CHAT_IDS`. |
| Secrets | Provider tokens come from the environment / a Secret (`stack_kit.secret(...)` registers the value for log redaction), never from a file in the repo; never put a token, chat id, phone number or account number in a reply, log or error. |
| Not covered by a channel | The loopback EA listener (`/ea/sync`), the MODE guard and the risk rules live in the core. A channel cannot and must not change them. |

Not yet channel-neutral (be aware):

- **Alerts the bot starts itself** (kill-switch, bot/strategy errors, strategy `notify`) are sent by the core only to
  the Telegram bot: `setup()` calls `stack.telegram_bot.send(...)` for each chat in its `allowed_chat_ids`
  (`src/mt5_trader/__init__.py`). With no Telegram bot nobody receives them. Other systems can read the same
  events from `GET /bridge/events` or `WEBHOOKS_OUT_URL` ([BRIDGES.md](BRIDGES.md)); the result of a queued order
  (`⏳ Komut kuyrukta`) arrives as an event, not as a chat message.
- The admin UI (`/ui`) is a separate surface, not a channel ([ADMIN-UI.md](ADMIN-UI.md)).

## Three routes

| | Route | Use it when | You write |
|---|---|---|---|
| a | The combined image with ai-bot ([COMBINED.md](COMBINED.md)) and ai-bot's own channels | you want WhatsApp / Teams / Slack / e-mail and an AI chat, and you accept the status below | settings only (ai-bot's `*_ENABLED`, `*_ALLOWED_*`, secrets) |
| b | A small channel plugin against the kit / commands API | you want one specific channel and only the plain `/al`-style commands, no AI | `plugins/<name>.py`, about 100 lines; skill `add-channel` |
| c | The bridge / MCP route for an external system | n8n, another stack, Claude/MCP or a script already has its own chat or UI and just needs to place orders | nothing in this repo; the caller implements the two steps |

### Route a: combined image with ai-bot

How ai-bot's channels work (read from `../ai-bot`, see its `docs/CHANNELS.md`):

- ai-bot has WhatsApp, Teams, Slack and e-mail channels. Each is off by default, has its own allow-list setting
  (`WHATSAPP_ALLOWED_NUMBERS`, `TEAMS_ALLOWED_USERS`, `SLACK_ALLOWED_USERS`, `EMAIL_ALLOWED_SENDERS`; empty = nobody)
  and verifies the provider signature.
- A message that starts with `/` or `!` (use `!` on Slack) and names a command on the shared stack runs that
  command, so `/al`, `/sat`, `/pozisyonlar` are available. ai-bot's `ChannelCommandContext.run_tool` shows the tool
  preview and asks for a one-time code: the **same sender** must reply `EVET <6 digits>` within the confirm
  timeout (120 s default); a wrong code, `HAYIR`, other text or a timeout is "no", one attempt only.
- A preview longer than 4000 characters is refused (nothing is executed).
- E-mail has no approver (`From` can be forged): ai-bot refuses every command that is not read-only there. The
  mt5 commands are registered without `readonly=True`, so on e-mail none of them runs.

Status of this route in this repo, honestly:

- The combined image is **not built** yet ([COMBINED.md](COMBINED.md)).
- **The webhook channels (WhatsApp, Teams, Slack) have no inbound address in the combined image today.** ai-bot
  serves them with `ai.channels.mount(app)` inside its own `ai_bot.main.build_app`. In the combined service the
  app is built by `mt5_trader.main.build_app`, which does not call it (`stack.app_ai_bot.channels` is created by
  `ai_bot.setup` but never mounted). Making them reachable needs a small change in `src/mt5_trader/main.py`
  (mount the router when `stack.app_ai_bot` exists, and exempt `/channels/*` from the Komuta sign-in). That change
  is not made here, so until then route (a) is **Telegram only**; this was read from the code, not run.
- The ai-bot channel setup page lives in ai-bot's own panel, which the combined image does not mount either; use
  environment variables.
- Alerts (kill-switch ...) still go to Telegram only (see above).

### Route b: a channel plugin (`add-channel` skill)

A plugin file in `plugins/` is loaded at startup by the kit after `setup()`, so `get_stack().commands` already
holds every mt5-trader command. The plugin builds a channel object, starts its receive loop with
`get_stack().background(...)` and stops it with `get_stack().on_shutdown(...)`. The channel needs only four parts:

1. an **allow-list** read from an environment variable (a new one, e.g. `SLACKISH_ALLOWED_USERS`), empty = nobody;
2. a **dispatcher** that maps `/name args` to `stack.commands[name].func(ctx)` and turns `ToolError` into a reply
   (through `redact`);
3. a **context** class with `reply`, `confirm`, `run_tool` and `args`;
4. an **approval** step: owner-bound, single attempt, timeout means no.

Inbound transport: polling or an outbound connection works from a plugin as is. A plugin can add `@hook("<name>")`
(`/hook/<name>`), but the kit authenticates it only with `HOOK_SECRET` (an `X-Signature` HMAC) or the bridge token, so a
provider that signs in its own scheme (Slack, WhatsApp ...) cannot call it directly (a relay such as n8n can); a
provider-signed route on the app needs a change in `src/mt5_trader/main.py`, which is not made here.

`tests/test_channel_guidance.py` contains this skeleton as an in-memory `MemoryChannel` and runs it against the real
commands and the EA simulator; the skill copies it. A real channel replaces `send` and the call to `handle` and keeps
everything else. Step by step: [`.claude/skills/add-channel/SKILL.md`](../.claude/skills/add-channel/SKILL.md).

### Route c: bridge / MCP for an external system

The caller talks to the bridge (`POST /bridge/call/<tool>`, or `POST /mcp`), not to a chat command. The bridge is
closed to the outside by default; to open it see [BRIDGES.md](BRIDGES.md). Rules of the two-step flow, as run in this repo
with `MODE=dry`:

1. Call `mt5.buy` with `{"args": {...}}`: the answer is `needs_confirmation: true`, a `preview` and a `confirm_id`
   (120 s). Nothing was executed.
2. Show the preview to a human on the external system. Only after their explicit yes, call again with **the same
   args** and `"confirm_id"`.
3. The `confirm_id` works once; a second call with it returns `confirm_unknown`. `{"confirmed": true}` without a
   `confirm_id` is refused for money tools (`needs_confirmation` again), unless someone turned on
   `BRIDGE_ALLOW_ONESTEP_CONFIRM=1`; do not.
4. Add an `idempotency_key` so a retry cannot open a second order ([BRIDGES.md](BRIDGES.md)).

Important: the kit binds a `confirm_id` to the tool and the arguments, **not to a person**. Whoever holds
`BRIDGE_TOKEN` and the id can execute. Keeping the preview in front of the right human, and never letting the
automation approve its own preview, is the caller's job. n8n: do not put "call" and "confirm" in one
node chain without a human step in between. MCP: the client is expected to show the preview
([SECURITY.md](SECURITY.md)).

## Rules that hold on every channel

1. **`confirm=True` is never skipped.** A command that moves money calls the tool through the two-step flow. Do not
   call `stack.call(..., confirmed=True)` from a channel; do not add a "quick" or "silent" mode.
2. **The approval is bound to the asking user and conversation.** An answer from anyone else is ignored and leaves
   the request pending. A wrong or late answer is a refusal (not a retry). Timeout is a refusal.
3. **`confirm_id` is single use** (core rule, `ConfirmStore`; even a failed attempt burns it). A channel must not
   cache it or offer "approve again".
4. **The preview is shown in full or the action is refused.** If it does not fit the provider's limit, do not ask.
5. **MODE guard stays in the core.** Demo needs a DEMO account, live needs `LIVE_ACK=I-ACCEPT-THE-RISK`, dry sends
   nothing. No new channel may change the mode (only the built-in Telegram `/mod <mode>` and the panel `mode.set` can,
   and `/mod <mode>` refuses any non-Telegram context) or turn `CONFIRM_TRADES` off.
6. **The allow-list is non-empty before money tools are reachable.** Empty means nobody can talk to the bot; never
   treat "no list" as "allow all". Match the stable sender id the provider signs (not a display name, not a
   spoofable header such as e-mail `From` without authentication results). If the sender cannot be proven, the
   channel is read-only.
7. **No secrets echoed.** Tokens, chat ids and account numbers do not appear in replies, logs or error texts; pass
   outgoing text through `redact`, register tokens with `register_secret` / `secret()`.
8. **Inbound hardening.** Verify the provider's signature before parsing the body, de-duplicate by message id, limit
   the rate and the input length, ignore edits (an edit must not re-run a command).
9. **Do not touch** `stack_kit/`, `stack_ui/`, the EA listener (`/ea/sync` stays on loopback) or the risk limits.

## Checklist

- [ ] Route chosen (a, b or c) and the status notes above read.
- [ ] Provider secrets are environment variables / Secrets; `.env.example` and the repo carry no value.
- [ ] Allow-list variable exists, is empty by default and an empty list answers nobody.
- [ ] Sender identity is the provider-signed id; unsigned webhooks are rejected before parsing.
- [ ] `/mod` works and shows MODE and the EA state; MODE is `demo` or `dry` for the first run.
- [ ] A money command shows the full preview and does nothing before the answer.
- [ ] An answer from another user, a wrong code, a cancel and a timeout each execute nothing.
- [ ] The right answer executes once; repeating it does nothing.
- [ ] `CONFIRM_TRADES` is still `true`.
- [ ] Alerts: decided who receives kill-switch messages if Telegram is off (events/webhook).
- [ ] Docs: a line in `docs/CHANNELS.md` (+ `docs/tr/CHANNELS.md`) for the new channel.

## Verification recipe

Only commands that exist in this repo.

1. The guidance test (skeleton against the real commands, confirm flow and MODE guard, with the EA simulator):

   ```bash
   .venv/bin/python -m pytest -q tests/test_channel_guidance.py
   ```

   It asserts: a command reaches the core; a money command waits instead of executing; a foreign user, a
   non-allowed user, a wrong code, a cancel and a timeout do nothing; the owner's approval executes once; a
   second approval does nothing and the consumed `confirm_id` returns `confirm_unknown`; in `dry` mode an approved
   order is still not sent.

2. The whole suite: `.venv/bin/python -m pytest -q`.

3. A live dry run of your real channel. Start the core without MT5 and a simulated EA in two terminals:

   ```bash
   MODE=dry EA_TOKEN=<8+ chars> BRIDGE_TOKEN=<8+ chars> DATA_DIR=/tmp/mt5-ch .venv/bin/python -m mt5_trader.main
   .venv/bin/python tests/ea_sim.py --url http://127.0.0.1:8080/ea/sync --token <EA_TOKEN>
   ```

   From the new channel (an allowed account): send `/mod` (expect `Mod: 🧪 DRY ...`), then `/al lot 0.01` (expect
   a preview and a prompt, no order yet), answer with the wrong account (expect nothing), then answer correctly
   (expect `🧪 DRY: kaydedildi, MT5'e gönderilmedi`), then send the same answer again (expect nothing).

4. The bridge side (route c, same running core):

   ```bash
   curl -s -X POST http://127.0.0.1:8081/bridge/call/mt5.buy -H "Authorization: Bearer <BRIDGE_TOKEN>" \
     -H 'Content-Type: application/json' -d '{"args":{"volume":0.01}}'
   ```

   Expect `"needs_confirmation":true`, a `preview` and a `confirm_id`; repeat the call with the same args plus that
   `confirm_id` (once ok in dry mode, the second time `confirm_unknown`).

## What was verified

- **By test** (`tests/test_channel_guidance.py`, route b skeleton against the real mt5-trader commands and EA
  simulator): command dispatch, pending confirmation, owner binding, allow-list (including empty = nobody), wrong
  code / cancel / timeout, single execution, replay of a consumed `confirm_id`, MODE guard in dry mode.
- **By a manual run** (core in `MODE=dry` with the EA simulator): the bridge two-step flow, the second use of a
  `confirm_id`, and the refusal of `{"confirmed": true}`.
- **Only by reading the code:** ai-bot's channels and approval code (`../ai-bot`), the combined-image wiring and the gap that
  the webhook channels are not mounted there, the Telegram-only alert path. None of these was run end to end.
