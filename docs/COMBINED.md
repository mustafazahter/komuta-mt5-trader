English · [Türkçe](tr/COMBINED.md)

# Combined service: mt5-trader + ai-bot in one container

> Run ai-bot inside the mt5-trader process (one image, one Telegram bot, no network bridge):
> `deploy/combined/Dockerfile` installs the ai-bot package and `plugins/ai_bot_local.py` calls
> `ai_bot.setup(stack, bot)`. ai-bot reaches the mt5 tools with `BRIDGE_MT5_URL=local`. NOT BUILT YET.

## Separate services or combined?

| | Two separate stacks (bridge) | One combined service |
|---|---|---|
| Manifest | mt5-trader `examples/komuta-kopru-acik.yaml` + ai-bot `examples/komuta-ai-bot-ile-kopru.yaml` | mt5-trader `komuta.yaml`, `build.dockerfile: deploy/combined/Dockerfile` + ai-bot environment variables |
| Cost | dz-premium (~36) + dz-dev (~9) USD/month | only dz-premium (~36) USD/month |
| Telegram bot | two separate bots (two tokens) | one bot: `/al`, `/sat` … and the AI chat in the same place |
| Is the mt5 bridge open to the outside | **yes** (ai-bot connects over the network; Komuta sign-in goes away) | **no** (`BRIDGE_MT5_URL=local`, no network) |
| Independent update / scale | yes | no (one image, one replica) |
| Fault isolation | if one crashes the other keeps running | the same process |
| Confirmation rule | the same: money movement is a button in Telegram | the same |

In short: for single-person use the combined one is cheaper and does not open the bridge to the outside; separate services give independent releases and isolation.

## How it works

1. `deploy/combined/Dockerfile` is the same as the root Dockerfile and in addition installs the ai-bot package into the same Python environment and
   sets `AI_BOT_ENABLED=true`, `BRIDGE_MT5_URL=local` (`tests/test_repo.py` checks the difference from the root one).
2. When the core starts, `mt5_trader.setup(stack)` creates the Telegram bot and puts it in `stack.telegram_bot`.
3. `plugins/ai_bot_local.py` (the shell) calls `ai_bot.setup(stack, stack.telegram_bot)` if `AI_BOT_ENABLED=true` and `ai_bot` is installed.
   The contract is this signature; ai-bot's tools, commands and chat handler register with the same stack/bot.
4. ai-bot sees the `BRIDGE_MT5_URL=local` bridge through `Bridges.from_env()`: the `mt5.*` tools are called from the same process,
   and the confirmation rules are the same (if the AI says `mt5.buy`, the user confirms with a button).

## Build

Since the ai-bot repo is not published yet, the source is given with `ARG AI_BOT_SRC`:

```bash
# A) a local folder (must be inside the build context)
cp -R ../ai-bot vendor/ai-bot
docker build -f deploy/combined/Dockerfile -t mt5-ai .

# B) a git address
docker build -f deploy/combined/Dockerfile \
  --build-arg AI_BOT_SRC=https://github.com/<user>/km-ai.git --build-arg AI_BOT_REF=main -t mt5-ai .
```

`vendor/ai-bot/` is outside git (`.gitignore`). On Komuta: `komuta.yaml` → `build.dockerfile: deploy/combined/Dockerfile`;
for the local-folder option you need to commit `vendor/ai-bot` to your fork (Komuta sees only what is in the repo).

Extra environment variables/Secrets (see ai-bot's own documentation): at least `LLM_API_KEY` (a prompt Secret), `LLM_BASE_URL`,
`LLM_MODEL`. The Telegram token and allowed chats are shared with mt5-trader's.

## Status (honest)

- **Known limit: the combined image does NOT attach the admin UI (`/ui`).** The UI is attached only in the standalone service's entry point
  (`mt5_trader.main.build_app` → `mount_admin_ui`); in the combined service `setup(stack, bot)` registers only the tools,
  the commands and the EA listener. To use the panel run the standalone mt5-trader service
  (see [ADMIN-UI.md](ADMIN-UI.md)). The image still copies `stack_ui/` (for the package install), but there is no `/ui`.

- The combined image was **not built**; the ai-bot package was being written by another agent at the same time as this repo.
- The shell's contract was tested: `tests/test_repo.py::test_ai_bot_local_shell` uses a fake `ai_bot` module to verify
  that `setup(stack, bot)` is called with the right arguments, and only when `AI_BOT_ENABLED=true`.
- The two packages must use the same `stack_kit` version; after ai-bot is installed the Dockerfile puts mt5-trader's kit copy back in place.
