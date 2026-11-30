[English](../DEVELOPER.md) · Türkçe

# Geliştirici rehberi

> EN: Fork, add `plugins/*.py` (tools with `@tool`, Telegram commands with `@command`, risk rules with
> `register_rule`), test with the EA simulator, publish your fork on Komuta. Core API: `mt5_trader.setup(stack, bot)`,
> `mt5_trader.get_trader()`.

## Ortam

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest -q
```

## Kod haritası

| Dosya | Sorumluluk |
|---|---|
| `src/mt5_trader/__init__.py` | `setup(stack, bot=None)`: araçlar, komutlar, EA dinleyicisi, (token varsa) Telegram botu; `get_trader()` |
| `src/mt5_trader/main.py` | bağımsız servis: köprü `HTTP_HOST:HTTP_PORT` (8081) + EA dinleyicisi (8080, loopback) |
| `src/mt5_trader/core.py` | `Trader`: EA durumu, `plan_open`, `submit`, `guard_trading`, `handle_sync` |
| `src/mt5_trader/tools.py` · `commands.py` | `mt5.*` araçları · Türkçe Telegram komutları |
| `src/mt5_trader/parser.py` · `sizing.py` · `risk.py` | dilbilgisi · lot/risk/limit-stop · risk kuralları |
| `src/mt5_trader/db.py` | SQLite: `commands`, `events`, `seen_events`, `settings` (`DATA_DIR/mt5-trader.db`) |
| `src/mt5_trader/ea_app.py` | `/ea/sync`, `/ea/status`, `/health` (yalnız loopback) |
| `mt5/KomutaBridgeEA.mq5` | EA (protokol: [EA-PROTOCOL.md](EA-PROTOCOL.md)) |
| `tests/ea_sim.py` | EA simülatörü |

## Plugin yaz

`plugins/` içindeki her `*.py` açılışta yüklenir (`_` ile başlayanlar hariç); hata verirse diğerleri çalışır, hata
`/bridge/manifest` → `plugin_errors`'a yazılır. Örnekler: `plugins/ornek_arac.py` (`mt5x.spread`),
`plugins/ornek_komut.py` (`/spread`).

```python
import mt5_trader
from stack_kit import ToolError, tool

@tool("mt5x.acik_lot", "Açık pozisyonların toplam lotu", scope="read")
def acik_lot() -> dict:
    trader = mt5_trader.get_trader()
    return {"lot": round(sum(float(p["volume"]) for p in trader.positions), 2)}
```

Emir açan/kapatan kendi aracını yazıyorsan `confirm=True, scope="trade"` ve çekirdeğin yolunu kullan:

```python
@tool("mt5x.yarim_kapat", "Pozisyonun yarısını kapat", confirm=True, scope="trade")
async def yarim_kapat(ticket: int) -> dict:
    trader = mt5_trader.get_trader()
    pos = trader.require_position(ticket)
    trader.guard_trading()                      # MODE korumaları
    return await trader.submit("CLOSE_PARTIAL", {"ticket": ticket, "volume": round(float(pos["volume"]) / 2, 2)})
```

`trader.submit` komutu kuyruğa koyar (dry modda yalnız kaydeder), EA'nın ack'ini bekler ve sonucu döner.

Risk kuralı: [`add-risk-rule`](../../.claude/skills/add-risk-rule/SKILL.md). Telegram komutu: [`add-mt5-command`](../../.claude/skills/add-mt5-command/SKILL.md).

## stack_kit CLI ile araçları görmek

```bash
.venv/bin/python -m stack_kit tools  --module mt5_trader.kit_module
.venv/bin/python -m stack_kit call mt5.status '{}' --module mt5_trader.kit_module
MODE=dry .venv/bin/python -m stack_kit call mt5.buy '{"volume":0.01}' --confirmed --module mt5_trader.kit_module
# -> yalnız önizleme + confirm_id (para araçlarında iki adım zorunlu; kısayol varsayılan kapalı)
BRIDGE_ALLOW_ONESTEP_CONFIRM=1 MODE=dry .venv/bin/python -m stack_kit call mt5.buy '{"volume":0.01}' --confirmed --module mt5_trader.kit_module
# -> yerel deneme: tek adımda çalışır (dry: kaydeder, göndermez). Üretimde bu ayarı vermeyin.
```

(Sunucusuz çalışır; EA bağlı olmadığında demo modda işlem araçları `ea_offline` döner, dry modda kaydeder.)

## Test

`tests/conftest.py` → `Env`: çekirdek + EA simülatörü ASGI üzerinden bağlı (soket yok).

```python
from conftest import Env, run

def test_ornek():
    async def go():
        e = Env()                                  # MODE=demo, simülatör DEMO hesap bildirir
        await e.sync()                             # EA bir kez senkron yaptı
        r = await e.call("mt5.buy", {"volume": 0.01})   # önizleme + onay, EA arka planda senkron yapar
        assert r["ok"] and len(e.sim.positions) == 1
    run(go())
```

Kapsam: dilbilgisi, lot/risk, limit/stop, onay akışı, MODE korumaları (iki taraf), protokol (ack/opened/closed/hata,
kayıp yanıt → yeniden gönderim, tek uygulama, olay tekrar engelleme, süre dolumu), `/ea/sync`'in köprü portunun dışında kalması,
manifest, MCP iki adım, Telegram düğmeleri, SQLite kalıcılığı, plugin'ler, manifest doğrulaması.

## MT5 grafikleri hakkında söz vermeden önce bunu bil

Platform servisi durdururken konteynerdeki bütün süreçlere aynı anda sinyal gönderiyor; MT5 kapanamıyor ve grafik düzenini
kaydetmiyor (README "Bilmekte fayda var"). Kayıtlı düzene dayanan özellik yazma ve kullanıcılara grafik ya da profillerin
yeniden dağıtımdan sonra kalacağını söyleme. Değişikliğin yeniden dağıtım gerektiriyorsa kullanıcıya önce yedek almasını
söyle (**File → Profiles → Save As…**, **Template → Save Template…**; `docs/tr/SETUP.md`). `deploy/mt5/chart-tidy.py` yalnızca
varsayılan EA grafiğinin boş kopyalarını silebilir; gösterge, nesne ya da EA içeren grafiği asla silmez.

## Kendi sürümünü yayınla

1. Fork → değişiklik → `.venv/bin/python -m pytest -q`.
2. `python ../stack-spec/tools/validate_stack.py . --allow-placeholders` (sır taraması dahil).
3. [SETUP.md](SETUP.md) §1 ile Komuta'ya yayınla (beceri: `deploy-to-komuta`).

## Kit güncellemesi

`stack_kit/` vendor edilmiş kopyadır: değişikliği kit reposunda yap, sonra eşitle:

```bash
scripts/sync-kit.sh ../stack-kit
```
