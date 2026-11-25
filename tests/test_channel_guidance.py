"""Proves docs/CHANNELS.md and .claude/skills/add-channel/SKILL.md.

``MemoryChannel`` is the minimal channel skeleton from the skill (route b): an allow-list, command dispatch to
the real ``stack.commands`` and an owner-bound, single-attempt approval prompt in front of the real two-step
``confirm_id`` flow. It runs against the real mt5-trader commands and the EA simulator. Keep the skeleton in the
skill identical to this class.
"""

import asyncio
import hmac
import re
import secrets

from stack_kit import Stack, ToolError, redact
from stack_kit.errors import ErrorCode

from conftest import Env, run

MAX_PREVIEW = 3000
APPROVAL_RE = re.compile(r"^\s*(evet|hay[ıi]r)\s+([0-9]{6})\s*$", re.IGNORECASE)


# --------------------------------------------------------------------------- skeleton (copied into the skill)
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


# --------------------------------------------------------------------------- helpers
async def wait_code(ch: MemoryChannel, sender: str = "alice", timeout: float = 3.0) -> str:
    for _ in range(int(timeout / 0.02)):
        for who, text in reversed(ch.outbox):
            found = re.search(r"EVET (\d{6})", text)
            if who == sender and found:
                return found.group(1)
        await asyncio.sleep(0.02)
    raise AssertionError(f"no approval prompt; outbox: {ch.outbox}")


def last_text(ch: MemoryChannel) -> str:
    return ch.outbox[-1][1]


# --------------------------------------------------------------------------- tests
def test_command_reaches_core_and_unknown_sender_is_dropped():
    async def go():
        e = Env()
        await e.sync()
        ch = MemoryChannel(e.stack, ["alice"])
        await ch.handle("alice", "/mod")
        assert last_text(ch).startswith("Mod:")              # the real /mod command ran
        n = len(ch.outbox)
        await ch.handle("mallory", "/al lot 0.01")
        await ch.handle("mallory", "/mod")
        assert len(ch.outbox) == n and not ch._pending       # not on the allow-list: silence
        assert e.sim.positions == []
        empty = MemoryChannel(e.stack, [])                   # empty allow-list = nobody
        await empty.handle("alice", "/mod")
        assert empty.outbox == []
        await e.aclose()
    run(go())


def test_money_command_waits_for_owner_approval_and_runs_once():
    async def go():
        e = Env()
        await e.sync()
        issued: list[str] = []
        real_issue = e.stack.confirmations.issue
        e.stack.confirmations.issue = lambda tool, args: issued.append(real_issue(tool, args)) or issued[-1]
        ch = MemoryChannel(e.stack, ["alice", "bob"])
        task = asyncio.ensure_future(ch.handle("alice", "/al lot 0.01"))
        code = await wait_code(ch)
        assert e.sim.positions == [] and not task.done()     # a pending confirmation, nothing executed
        await ch.handle("bob", f"EVET {code}")               # an allowed but foreign user
        await ch.handle("mallory", f"EVET {code}")           # not allowed at all
        await asyncio.sleep(0.05)
        assert e.sim.positions == [] and not task.done()     # still pending, still nothing
        await ch.handle("alice", f"EVET {code}")             # the asking user approves
        await e.run(task)
        assert len(e.sim.positions) == 1
        assert last_text(ch).startswith("✅ Açıldı")
        sent = len(ch.outbox)
        await ch.handle("alice", f"EVET {code}")             # second approval: nothing pending any more
        await asyncio.sleep(0.05)
        assert len(e.sim.positions) == 1 and len(ch.outbox) == sent
        # the core itself also refuses to replay the consumed confirm_id
        replay = await e.stack.call("mt5.buy", {"volume": 0.01}, confirm_id=issued[0])
        assert replay["ok"] is False and replay["error"]["code"] == ErrorCode.CONFIRM_UNKNOWN
        await e.aclose()
    run(go())


def test_wrong_code_cancel_and_timeout_execute_nothing():
    async def go():
        e = Env()
        await e.sync()
        ch = MemoryChannel(e.stack, ["alice"], confirm_timeout=0.3)
        wrong_code = lambda code: "EVET " + ("111111" if code != "111111" else "222222")
        answers = (wrong_code, lambda code: f"HAYIR {code}")      # a wrong code is one failed attempt
        for answer in answers:
            task = asyncio.ensure_future(ch.handle("alice", "/sat lot 0.01"))
            code = await wait_code(ch)
            await ch.handle("alice", answer(code))
            await task
            assert e.sim.positions == [] and "İptal edildi" in last_text(ch)
        task = asyncio.ensure_future(ch.handle("alice", "/sat lot 0.01"))
        await wait_code(ch)
        await task                                           # nobody answers: the timeout means no
        assert e.sim.positions == [] and any("Süre doldu" in t for _, t in ch.outbox)
        await e.aclose()
    run(go())


def test_mode_guard_still_applies_on_a_channel():
    async def go():
        e = Env(mode="dry")
        await e.sync()
        ch = MemoryChannel(e.stack, ["alice"])
        task = asyncio.ensure_future(ch.handle("alice", "/al lot 0.01"))
        code = await wait_code(ch)
        await ch.handle("alice", f"EVET {code}")
        await e.run(task)
        assert e.sim.positions == [] and "DRY" in last_text(ch)   # approved, still nothing sent to MT5
        await e.aclose()
    run(go())
