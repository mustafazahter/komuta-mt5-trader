---
name: configure-access
description: Manage who can reach this stack — admin panel sign-in (Komuta identity or password, first-time setup code, password change, sign out everywhere, protection switch) and the bridge gate (/bridge, /mcp, /hook on/off, tokens shown once). Use when the user asks to secure, open, close or reset access.
---

# Manage access

Threat model: the service is open to the internet, and anyone who knows the link can reach the address. The panel (`/ui`) and the machine paths (`/bridge/*`, `/mcp`, `/hook/*`) rely on their own protections.

## Panel sign-in (`stack_ui`)

| Situation | What to do |
|---|---|
| Published on Komuta | `UI_AUTH=komuta` (or `mount_ui(default_auth="komuta")` in code), sign-in + identity forwarding on in the Komuta console, `/health`, `/bridge/`, `/mcp`, `/hook/` without sign-in; `UI_ALLOWED_HOSTS=<public host>` |
| Password, first-time setup | `UI_AUTH=password` (or `default_auth="password"`) and no `UI_PASSWORD` → `/ui/setup`. The **setup code** is in the service's startup log: Komuta console → service → **Loglar** (Logs) → `Kurulum kodu`. The code is single-use and changes on restart; to supply your own, use `UI_SETUP_CODE`. The password is ≥ 10 characters and is written with scrypt to `DATA_DIR/ui-auth.json` (600). |
| Password from env | If `UI_PASSWORD` is given, setup is skipped; the password changes only through the env. |
| Change the password / sign everyone out | Panel → Erişim (Access) → "Parolayı değiştir" ("Change password", current + new) or "Tüm oturumları kapat" ("Close all sessions"). API: `POST /ui/api/auth/password`, `POST /ui/api/auth/sessions/revoke`. |
| Forgot the password | The **Parolamı unuttum** ("I forgot my password") link on the sign-in page (`/ui/reset`) writes a single-use **reset code**, valid for 15 minutes, to the service log (search the log for `sıfırlama`). Enter the code and the new password; on save all old sessions are closed. If `UI_PASSWORD` comes from the environment there is no reset; the password changes there. |
| Switch protection off (not recommended) | Panel → Erişim → password + `KORUMAYI KAPAT`. While off there is a red banner on every page; one click turns it back on. Strict setup: `UI_FORCE_PROTECTION=1` (switching off is refused). |

## First-run wizard, remote screen proxy, banner (mt5-trader)

- **First-run wizard:** While `GET /ui/api/wizard` returns `done: false`, the overview opens a 5-step wizard (language, panel access, Telegram, MT5 account, summary). Panel access there shows how you signed in; with `UI_AUTH=auto`/`password` and no `UI_PASSWORD` the setup code is in the service log (see the table above). Values given by the environment show as filled and masked; secrets are write-only. Reopen it from the "Setup wizard" menu item.
- **Remote screen through the panel (`/ui/vnc/`)**: off unless `VNC_PROXY_ENABLED=true`. What protects it, in order: the Komuta sign-in at the edge, the panel sign-in, a single-use WebSocket ticket from `POST /ui/api/vnc/ticket` (valid 30 s, bound to the user and host), an `Origin` check on the handshake, and finally the VNC password (noVNC asks for it). Anyone who passes all of them has a full desktop of the container: keep `UI_ALLOWED_EMAILS` tight. Details: `docs/ADMIN-UI.md` §3 and §4.
- **`UI_ALLOWED_HOSTS` banner:** advisory, not an error. Fix it by setting `UI_ALLOWED_HOSTS` to the public host(s); the **Tekrar gösterme** button only hides it in that browser (`localStorage` key `mt5ui.hide.config-banner`).

## Bridge gate (`stack_kit`)

```bash
python -m stack_kit gate status
python -m stack_kit gate disable mcp       # bridge | mcp | hook | all ; off = 404
python -m stack_kit gate enable bridge
python -m stack_kit gate rotate            # new bridge token, printed ONLY ONCE
python -m stack_kit gate rotate hook-secret
```

In the generic `stack_ui` the panel has an Erişim → Köprü kapısı (Bridge gate) page, but in mt5-trader the panel cannot see or change the gate (`bridge_panel=False`): use the CLI above. The env `BRIDGE_TOKEN` / `HOOK_SECRET` are valid together with the gate values. Initial values: `BRIDGE_ENABLED`, `MCP_ENABLED`, `HOOKS_ENABLED`.

Verify:

```bash
python -m pytest -q tests
```

Never: commit a token, password or setup code, or paste one into chat/an issue; leave protection off "temporarily".
