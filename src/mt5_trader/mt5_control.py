"""The ONE place that restarts the MetaTrader 5 terminal (account profile switch of the runtime mode switch).

How the image supervises MT5 (``deploy/mt5/supervisord.conf``): supervisord runs ``[program:mt5]`` =
``/komuta/start-mt5.sh`` with ``autorestart=true``, ``stopsignal=TERM``, ``stopwaitsecs=25`` and
``killasgroup=true``. The script traps TERM and closes the terminal gracefully (window close message, so the chart
layout with KomutaBridgeEA is saved, then ``wineserver -k``). Every start runs the ``mt5-ini`` helper
(``python -m mt5_trader.runtime_config mt5-ini``), which picks the account profile from the persisted mode
selection (``DATA_DIR/mode-state.json``).

So a restart is ``supervisorctl -c /komuta/supervisord.conf restart mt5``: the graceful stop path of the script
runs (no hard kill of the Wine process that could lose the EA chart), then supervisord starts the script again
and the start-up ini logs in with the selected profile. The core runs as the same user (uid 1000) under the same
supervisord, so the control socket (``/tmp/supervisor/supervisor.sock``) is reachable without extra rights; the
``core`` program is not touched.

The command is started in the background (``supervisorctl restart`` blocks for the stop + start, up to about a
minute) through an injectable ``runner`` so tests never restart anything. Outside the image (no config, no socket
or no ``supervisorctl``) :meth:`TerminalControl.restart` refuses with :class:`TerminalUnavailable`
(``terminal_restart_unavailable``); the caller refuses the switch.
"""

from __future__ import annotations

import inspect
import logging
import shutil
import stat
import subprocess
import threading
from pathlib import Path
from typing import Callable, Sequence

log = logging.getLogger("mt5_trader.mt5_control")

SUPERVISOR_CONF = "/komuta/supervisord.conf"
SUPERVISOR_SOCK = "/tmp/supervisor/supervisor.sock"
PROGRAM = "mt5"
UNAVAILABLE_CODE = "terminal_restart_unavailable"
RESTART_WAIT_S = 120.0   # the worker thread waits at most this long for ``supervisorctl restart``


class TerminalUnavailable(Exception):
    """The terminal cannot be restarted from here (not inside the image, or the command could not start)."""

    code = UNAVAILABLE_CODE


def _default_runner(argv: Sequence[str], on_done: Callable[[int | None], None] | None = None,
                    wait_s: float | None = None) -> None:
    """Start ``argv`` detached (no shell, no inherited stdio). A daemon thread waits at most ``wait_s`` (then kills
    it) and reports the exit code (``None`` = timeout) to ``on_done``; the thread always ends. Raises ``OSError``."""
    proc = subprocess.Popen(list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
    wait_s = RESTART_WAIT_S if wait_s is None else wait_s

    def _wait() -> None:
        try:
            code: int | None = proc.wait(timeout=wait_s)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            code = None
        if on_done is not None:
            on_done(code)

    threading.Thread(target=_wait, name="mt5-restart-wait", daemon=True).start()


class TerminalControl:
    def __init__(self, runner: Callable[[Sequence[str]], None] | None = None, *, conf: str = SUPERVISOR_CONF,
                 sock: str = SUPERVISOR_SOCK, which: Callable[[str], str | None] = shutil.which):
        self.runner = runner or _default_runner
        self.conf = conf
        self.sock = sock
        self.which = which
        self.requests = 0
        self.last_failure: dict | None = None   # {"request_no", "reason"} of a restart that failed (read by the core)

    def available(self) -> tuple[bool, str | None]:
        """``(True, None)`` inside the image, else ``(False, reason)`` (reason never contains a secret)."""
        if not Path(self.conf).is_file():
            return False, "supervisord config not found (not running inside the mt5-trader image)"
        try:
            if not stat.S_ISSOCK(Path(self.sock).stat().st_mode):
                return False, "supervisord control socket missing"
        except OSError:
            return False, "supervisord control socket missing"
        if not self.which("supervisorctl"):
            return False, "supervisorctl not installed"
        return True, None

    def restart(self, reason: str) -> None:
        """Ask supervisord to restart the MT5 program (graceful stop + start). Raises :class:`TerminalUnavailable`."""
        ok, why = self.available()
        if not ok:
            log.warning("MT5 terminal restart refused: %s", why)
            raise TerminalUnavailable(why or "unavailable")
        argv = [self.which("supervisorctl") or "supervisorctl", "-c", self.conf, "restart", PROGRAM]
        request_no = self.requests + 1
        try:
            if _accepts_callback(self.runner):
                self.runner(argv, lambda code: self._done(request_no, code))
            else:
                self.runner(argv)
        except OSError as exc:
            log.warning("MT5 terminal restart could not start: %s", type(exc).__name__)
            raise TerminalUnavailable(f"restart command failed ({type(exc).__name__})") from None
        self.requests = request_no
        log.warning("MT5 terminal restart requested via supervisord (%s)", str(reason)[:120])


    def _done(self, request_no: int, code: int | None) -> None:
        """Worker thread: log the result; a non-zero exit or a timeout marks the request failed (the core then
        cancels / fails the pending account switch early instead of waiting for the account timeout)."""
        if code == 0:
            log.info("MT5 terminal restart finished (exit 0)")
            return
        reason = "timeout" if code is None else f"exit code {code}"
        log.warning("MT5 terminal restart failed: %s", reason)
        self.last_failure = {"request_no": request_no, "reason": reason}


def _accepts_callback(runner: Callable) -> bool:
    try:
        params = [p for p in inspect.signature(runner).parameters.values()
                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    except (TypeError, ValueError):
        return False
    return len(params) >= 2


__all__ = ["TerminalControl", "TerminalUnavailable", "SUPERVISOR_CONF", "SUPERVISOR_SOCK", "PROGRAM",
           "UNAVAILABLE_CODE"]
