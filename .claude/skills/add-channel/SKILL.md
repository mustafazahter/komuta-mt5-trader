---
name: add-channel
description: Add a chat channel other than Telegram (Slack-like, WhatsApp, Teams, e-mail, web chat, SMS...) to mt5-trader as a plugin that reuses the real commands, with an owner-bound approval in front of the confirm_id flow, plus a pytest proving the confirm gate cannot be bypassed. Use when the user wants to control mt5-trader from a messaging service other than Telegram.
---

# Add a channel (mt5-trader)

Read `docs/CHANNELS.md` first (three routes, rules, status). This skill is route **b**: a plugin that receives
messages, runs the existing `stack.commands` and carries the approval. Reference implementation and proof:
`tests/test_channel_guidance.py` (`MemoryChannel`); the skeleton below is the same code.

Decide first:
- The external system already has its own UI/chat and only needs to place orders: that is route **c** (bridge/MCP,
  two-step `confirm_id`), not this skill.
- ai-bot's channels (route a): they need no code here, but their webhooks are not mounted in the combined image
  (see `docs/CHANNELS.md`); do not claim they work.

## Facts the code gives you

- Commands live in `get_stack().commands` (`name -> Command(func, help)`), filled by `mt5_trader.setup()` before plugins load.
  A handler is `async def (ctx)` and returns the reply text or raises `ToolError`.
- Handlers use only `ctx.args`, `ctx.reply`, `ctx.run_tool(name, args)` and (plugins) `ctx.confirm(text)`.
  `ctx.run_tool` is where money moves: it is YOUR channel's job to implement it as preview, then approval, then
  the second call with `confirm_id` (the kit's Telegram version is `TelegramBot.run_tool`).
- The core enforces `confirm=True` (preview + single-use `confirm_id`, bound to tool and arguments, 120 s), the MODE guard
  and the risk limits. It does NOT know who the human is: the channel binds the approval to the asking sender.
- `CONFIRM_TRADES=false` makes the core commands skip `ctx.run_tool` and call the tool directly. Leave it `true`.

## Steps

1. **Provider details**: how a message arrives (webhook or polling), how to verify it (signature / provider auth),
   the stable sender id the provider signs, the text size limit, how to send a reply. Secrets only from the
   environment (`stack_kit.secret("NAME")` registers it for log redaction); the allow-list from a new variable
   (`env_list("<NAME>_ALLOWED_USERS")`), empty = nobody. Never put a value in the repo, `.env.example` or a doc.
2. **`plugins/<name>.py`** (the kit loads it at startup; if the provider variables are missing the plugin must do nothing):
   - build the channel with `stack = get_stack()`, the allow-list and the transport;
   - `stack.background(channel.run)` for the receive loop (an `async def` without arguments), `stack.on_shutdown(channel.aclose)`;
   - inbound transport: polling or an outbound connection works from a plugin as is (prefer it). A plugin can add
     `@hook("<name>")` (`/hook/<name>`), but the kit authenticates it only with `HOOK_SECRET` (`X-Signature` HMAC) or
     the bridge token, so a provider that signs in its own scheme (Slack, WhatsApp ...) cannot call it directly (a
     relay such as n8n can). A provider-signed route on the app needs a deliberate change in
     `src/mt5_trader/main.py` (`build_app`) that the user approves; do not make it on your own.
   - the receive code calls `asyncio.create_task(channel.handle(sender_id, text))` per message: a command waits inside
     `handle` for its approval while the approval message arrives through another `handle` call.
3. **Skeleton** (allow-list, dispatcher, context, owner-bound single-attempt approval); keep every rule in it:

```python
class ChannelContext:
    """The surface mt5-trader commands use: ``args``, ``reply``, ``confirm``, ``run_tool``."""

    def __init__(self, channel: "MemoryChannel", sender: str, text: str, command: str, args: list[str]):
        self.channel, self.sender, self.text, self.command, self.args = channel, sender, text, command, args
        self.chat_id, self.user_id = sender, sender

    async def reply(self, text: str, **_) -> None:
        await self.channel.send(self.sender, text)

    async def confirm(self, text: str, timeout: float | None = None) -> bool:
        return await self.channel.ask(self.sender, text, timeout)

    async def run_tool(self, name: str, args: dict | None = None, via=None) -> dict:
        """Two-step call: preview, explicit approval from THIS sender, then the single-use confirm_id."""
        args = args or {}
        stack = self.channel.stack
        first = await stack.call(name, args)
        if not first.get("needs_confirmation"):
            return first
        preview = first.get("preview")
        body = preview if isinstance(preview, str) else str(preview)
        if len(body) > MAX_PREVIEW:  # never approve what the user cannot read in full
            return {"ok": False, "error": {"code": "cancelled", "message": "preview too long, not asked"}}
        if not await self.channel.ask(self.sender, f"Onay gerekli: {name}\n\n{body}"):
            return {"ok": False, "error": {"code": "cancelled", "message": "cancelled by user"}}
        return await stack.call(name, args, confirm_id=first["confirm_id"])


class MemoryChannel:
    """Transport-free channel: replace ``send`` and the call to ``handle`` with a real provider."""

    def __init__(self, stack: Stack, allowed: list[str], confirm_timeout: float = 120.0):
        self.stack = stack
        self.allowed = {str(a) for a in allowed}   # empty set = nobody (never "everyone")
        self.confirm_timeout = confirm_timeout
        self.outbox: list[tuple[str, str]] = []
        self._pending: dict[str, tuple[str, asyncio.Future]] = {}  # sender -> (code, future)

    async def send(self, sender: str, text: str) -> None:
        self.outbox.append((sender, text))

    async def ask(self, sender: str, text: str, timeout: float | None = None) -> bool:
        old = self._pending.pop(sender, None)
        if old and not old[1].done():
            old[1].set_result(False)
        code = f"{secrets.randbelow(10 ** 6):06d}"
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[sender] = (code, fut)
        await self.send(sender, f"{text}\n\nOnaylamak için aynen yaz: EVET {code}\nVazgeçmek için: HAYIR {code}")
        try:
            return bool(await asyncio.wait_for(fut, timeout or self.confirm_timeout))
        except asyncio.TimeoutError:
            await self.send(sender, "Süre doldu; işlem yapılmadı.")
            return False
        finally:
            if self._pending.get(sender, (None, None))[1] is fut:
                self._pending.pop(sender, None)

    def answer(self, sender: str, yes: bool, code: str) -> None:
        pending = self._pending.pop(sender, None)   # only the asker has an entry; popped = one attempt
        if pending is None or pending[1].done():
            return
        pending[1].set_result(bool(yes and hmac.compare_digest(code, pending[0])))

    async def handle(self, sender: str, text: str) -> None:
        """One inbound message. Call it as a task per message: a command waits here for its approval."""
        sender = str(sender)
        if sender not in self.allowed:
            return                                   # dropped silently, nothing is executed
        m = APPROVAL_RE.match(text)
        if m:
            self.answer(sender, m.group(1).lower() == "evet", m.group(2))
            return
        parts = text.split()
        if not parts or not parts[0].startswith("/"):
            return
        name = parts[0][1:].lower()
        cmd = self.stack.commands.get(name)
        if cmd is None:
            await self.send(sender, "Bilinmeyen komut. /yardim")
            return
        ctx = ChannelContext(self, sender, text, name, parts[1:])
        try:
            result = await cmd.func(ctx)
        except ToolError as exc:
            result = redact(exc.message)
        except Exception:  # noqa: BLE001 - one broken command must not stop the channel
            result = "Komut çalışırken hata oluştu."
        if isinstance(result, str) and result:
            await self.send(sender, result)

```

   Replace `send` with the provider call (split to its size limit; run text through `redact`), and call `handle` from your
   receive loop. Keep `ask`/`answer` semantics: the pending entry is keyed by the asking sender, popped on the first
   answer (one attempt), timeout = no, a new question cancels the old one.
4. **Hardening** before it receives real traffic: verify the provider signature before parsing the body; de-duplicate by the
   provider's message id; rate-limit per sender; cap the input length; ignore message edits; log no bodies and no ids.
5. **Test** `tests/test_<name>.py` with the EA simulator and a fake transport (never the real network). Reuse the
   pattern of `tests/test_channel_guidance.py` with YOUR channel class. The confirm-gate test must prove all of this:

```python
import asyncio, re
from conftest import Env, run

def test_confirm_gate_cannot_be_bypassed_on_<name>():
    async def go():
        e = Env()                       # demo mode + EA simulator
        await e.sync()
        ch = <YourChannel>(e.stack, allowed=["alice", "bob"], transport=FakeTransport())
        task = asyncio.ensure_future(ch.handle("alice", "/al lot 0.01"))
        code = await wait_code(ch)                      # the prompt carries the one-time code
        assert e.sim.positions == [] and not task.done()   # a pending confirmation, nothing executed
        await ch.handle("bob", f"EVET {code}")          # another ALLOWED user: ignored
        await ch.handle("mallory", f"EVET {code}")      # not on the allow-list: dropped
        await asyncio.sleep(0.05)
        assert e.sim.positions == []                    # still nothing
        await ch.handle("alice", f"EVET {code}")        # the asking user approves
        await e.run(task)
        assert len(e.sim.positions) == 1                # exactly once
        await ch.handle("alice", f"EVET {code}")        # a second approval does nothing
        await asyncio.sleep(0.05)
        assert len(e.sim.positions) == 1
        await e.aclose()
    run(go())
```

   Also add, as in the guidance test: a wrong code, a cancel and a timeout execute nothing; an empty allow-list answers nobody;
   an edited/duplicated provider message does not run the command twice; `Env(mode="dry")` approved order still shows `DRY`
   and sends nothing; a secret never appears in any outgoing text.
6. **Run**:
   ```bash
   .venv/bin/python -m pytest -q tests/test_<name>.py tests/test_channel_guidance.py
   .venv/bin/python -m pytest -q
   ```
   Then the live dry run in `docs/CHANNELS.md` (Verification recipe, step 3) with `MODE=dry`.
7. **Docs**: a section for the channel in `docs/CHANNELS.md` and `docs/tr/CHANNELS.md` (setup variables, what the channel
   cannot do, alerts), `.env.example` stays empty, the provider variables go into `komuta.yaml` only as names.

## Never

- Never skip `confirm=True` or call `stack.call(..., confirmed=True)` from a channel; never add a "silent", "auto-approve" or "always yes" mode.
- Never accept an approval from a user other than the asker, from a conversation other than the asking one, or a second time; never retry a wrong answer.
- Never approve a preview the user cannot see in full; never cache or re-use a `confirm_id`.
- Never treat an empty allow-list as "everyone"; never trust a spoofable sender (e-mail `From` without verified authentication, a display name).
- Never let a channel change the mode (only the built-in Telegram `/mod <mode>` and the panel `mode.set` may (the choice is persisted by `mode_control.py`); `/mod <mode>` refuses non-Telegram contexts), `MODE`, `LIVE_ACK`, `CONFIRM_TRADES`, limits or the algo safeguards; never open the EA listener or move `/ea/sync`.
- Never echo or log a token, chat id, phone number, e-mail address or account number; never commit one.
- Never send alerts to a channel by editing `stack_kit/`; never edit `stack_kit/` or `stack_ui/`.
- Never claim a channel works from reading alone: say what the test proved and what only a live provider could show.
