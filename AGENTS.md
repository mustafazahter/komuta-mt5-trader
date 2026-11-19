# AGENTS.md — mt5-trader

Bu repo bir Komuta stack'idir: MetaTrader 5 + Telegram komut botu (AI yok). Ayrıntılı harita ve
kurallar için `CLAUDE.md`; buradaki özet her kodlama ajanı içindir.

## Hızlı başlangıç

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest -q
```

## Yapı

| Yol | İçerik |
|---|---|
| `src/mt5_trader/` | çekirdek: `setup(stack, bot=None)`, araçlar, Telegram komutları, EA senkronu, SQLite |
| `mt5/KomutaBridgeEA.mq5` | MT5 EA (MetaEditor ile konteynerde derlenir; burada derlenemez) |
| `deploy/mt5/`, `Dockerfile` | Wine + MT5 imajı (tradegram'dan alınmış çalışan düzeltmeler) |
| `deploy/combined/` | mt5-trader + ai-bot tek imaj |
| `plugins/` | geliştirici araçları/komutları (açılışta yüklenir) |
| `experts/<ad>/`, `strategies/` | algo katmanı: EA botları (`bot.yaml`) ve Python stratejileri (`docs/BOTLAR.md`) |
| `tests/ea_sim.py` | EA'yı taklit eden simülatör (testler ve elle deneme) |
| `komuta.yaml`, `examples/` | Komuta manifestleri |
| `src/mt5_trader/ui_api.py`, `src/mt5_trader/ui/` | yönetim arayüzü `/ui` (okuma ağırlıklı; `docs/ARAYUZ.md`) |
| `stack_kit/`, `stack_ui/` | vendor edilmiş köprü kütüphanesi ve panel paketi — düzenleme |

## Beceriler (`.claude/skills/`)

Ortak: `add-tool`, `add-hook`, `add-bridge`, `emit-event`, `add-mcp-client`, `deploy-to-komuta`, `validate-stack`.
mt5-trader: `add-mt5-command`, `add-order-type`, `add-risk-rule`, `ea-protocol-change`, `add-ea-bot`, `add-python-strategy`, `add-ui-page`.

## Asla

- Sır/chat id/hesap bilgisi commit'leme.
- `confirm=True` akışını, Telegram onay düğmesini veya MODE korumasını (demo/dry/live + LIVE_ACK) gevşetme.
- `/ea/sync`'i dışarı açma (yalnız 127.0.0.1 EA dinleyicisi).
- Algo korumalarını/kill-switch'i devre dışı bırakma, bot/strateji başlatma onayını atlama.
- Arayüze emir açma, bot başlatma, mod değiştirme veya `CONFIRM_TRADES` kapatma ekleme; sırrı geri gösterme (yalnız `…son4`).
- `stack_kit/` içinde düzenleme; git commit/push.
