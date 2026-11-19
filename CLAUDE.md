# CLAUDE.md — mt5-trader

MetaTrader 5 + Telegram komut botu (AI yok) olarak bir Komuta stack'i. Tek servis imajı: Wine + MT5 +
KomutaBridgeEA + Python çekirdeği (`mt5_trader`). Köprü/MCP/webhook altyapısı vendor edilmiş `stack_kit`.
Tasarım: `../docs/superpowers/specs/2026-11-19-komuta-stack-design.md` §8.

## Harita

- `src/mt5_trader/` çekirdek
  - `__init__.py` `setup(stack, bot=None)` (dışa açık), `get_trader()` · `main.py` bağımsız servis (iki dinleyici)
  - `config.py` ortam ayarları, MODE/LIVE_ACK, EA_HOST loopback zorunluluğu
  - `core.py` `Trader`: EA durumu, komut kuyruğu, `/ea/sync` işleme, mod korumaları, emir planlama
  - `ea_app.py` loopback EA dinleyicisi (`/ea/sync`, `/ea/status`, `/health`) · `db.py` SQLite
  - `tools.py` köprü/MCP araçları (`mt5.*`) · `commands.py` Telegram komutları · `parser.py` `/al` dilbilgisi
  - `sizing.py` lot/risk/limit-stop · `risk.py` risk kuralları · `kit_module.py` stack_kit CLI için
  - `algo.py` algo katmanı: EA botları (`experts/`), Python stratejileri (`strategies/`), sınırlar, kill-switch, watchdog · `algo_ui.py` araçlar + Telegram
  - `ui_api.py` yönetim arayüzü uçları (`/ui/api/*`, `mount_admin_ui`) · `ui/` sayfalar (düz HTML/CSS/JS; `docs/ARAYUZ.md`)
- `mt5/KomutaBridgeEA.mq5` EA (bu makinede DERLENEMEZ)
- `deploy/mt5/` imaj betikleri (tradegram'ın çalışan çözümleri) · `deploy/combined/` mt5 + ai-bot tek imaj
- `plugins/` geliştirici alanı · `experts/<ad>/` EA botları (`bot.yaml`) · `strategies/*.py` Python stratejileri
- `tests/` pytest + `ea_sim.py` (EA simülatörü; bot/strateji komutları dahil)
- `komuta.yaml` varsayılan manifest · `examples/` seçenekli manifestler · `docs/` belgeler
- `stack_kit/` VENDOR (düzenleme; `scripts/sync-kit.sh`) · `stack_ui/` panel VENDOR (düzenleme; `../stack-ui/scripts/sync-ui.sh`) · `.claude/skills/` beceriler

## Komutlar (hepsi doğrulandı)

- Kurulum: `uv venv --python 3.12 && uv pip install --python .venv/bin/python -e ".[dev]"`
- Test: `.venv/bin/python -m pytest -q`
- Çekirdek (MT5'siz): `MODE=dry .venv/bin/python -m mt5_trader.main` (köprü 127.0.0.1:8081, EA 127.0.0.1:8080)
- Arayüz: `MODE=dry UI_AUTH=password EA_TOKEN=<8+> DATA_DIR=/tmp/mt5-ui .venv/bin/python -m mt5_trader.main` → `http://127.0.0.1:8081/ui/setup` (kurulum kodu günlükte; ya da `UI_PASSWORD=<8+>`)
- EA simülatörü: `.venv/bin/python tests/ea_sim.py --url http://127.0.0.1:8080/ea/sync --token <EA_TOKEN>`
- Araçlar: `.venv/bin/python -m stack_kit tools --module mt5_trader.kit_module`
- Manifest: `python ../stack-spec/tools/validate_stack.py komuta.yaml --allow-placeholders --strict`
- Kit + panel güncelle: `scripts/sync-kit.sh` (`../stack-kit` ve `../stack-ui`) · `.env`: `scripts/setup.sh`
- Köprü kapısı: `DATA_DIR=<veri> .venv/bin/python -m stack_kit gate status|enable|disable ...`

## Kurallar

- Python 3.12+, tanımlayıcılar İngilizce, kullanıcı metinleri TR (+EN). Her değişiklik testli.
- EA protokolü değişirse çekirdek + EA + `tests/ea_sim.py` + `docs/EA-PROTOKOLU.md` birlikte (beceri: `ea-protocol-change`).
- README/beceri/belgeye yalnız çalıştırıp doğruladığın komutu yaz.

## ASLA yapma

- Sır, token, chat id, hesap numarası/şifresi commit'leme (`.env` ignore'da, `.env.example` boş).
- `confirm=True`'yu kaldırma; Telegram'da onay düğmesini atlayan yol ekleme; MCP'ye tek adımlı onay.
- MODE korumasını gevşetme (demo'da DEMO hesap şartı, live'da `LIVE_ACK=I-ACCEPT-THE-RISK`, dry'da gönderim yok); modu Telegram/araçla değiştirilebilir yapma.
- `/ea/sync`'i köprü portuna taşıma veya `EA_HOST`'u loopback dışına açma.
- Algo korumalarını (sınırlar, `BOT_*` üst sınırları, kill-switch, watchdog, magic ayrımı) devre dışı bırakma veya gevşetme; bot/strateji başlatma onayını atlama; stratejiden `trader.submit` dışında EA'ya komut koyma.
- Repoya gerçek/lisanslı EA dosyası (`.ex5`) koyma (`experts/ornek` yalnız yer tutucu).
- Yönetim arayüzüne emir açma, bot/strateji başlatma, mod değiştirme (`MODE`/`LIVE_ACK`), `CONFIRM_TRADES` kapatma, sınır yükseltme veya genel araç çağırma ucu ekleme; arayüzde yalnız risk azaltan `confirm=True` araçlar, iki adımla (`two_step`).
- Sırrı arayüzde/API'de/hata mesajında geri gösterme (yalnız `…son4`); `/ui`'yi EA dinleyicisine bağlama.
- `stack_kit/` veya `stack_ui/` içinde düzenleme (kendi repolarında yap, sync et); `mount_ui`'de `bridge_panel=False` ve `allow_protection_off=False`'u değiştirme.
- git commit/push (kullanıcı yapar).
