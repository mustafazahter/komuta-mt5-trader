[English](../WRITE-A-STRATEGY.md) · Türkçe

# Python stratejisi yaz

> EN: `strategies/*.py` → `@strategy(name, symbols, timeframe)` on `async def on_bar(ctx, bars)`. Bars come from the
> EA (`GET_BARS` / CopyRates); `ctx.buy/sell/close/modify` go through the same queue, MODE guards, risk rules and the
> strategy's limits. Off by default; `/strateji ac <name>` + confirm. Not investment advice.

> ⚠️ **STRATEJİ KODU GÜVENİLİR KOD OLMALIDIR.** Strateji, çekirdekle **aynı süreçte** çalışır: ortam değişkenlerine
> ve sırlara (bot token'ı, köprü token'ı, MT5 şifresi verildiyse) erişebilir, ağa çıkabilir. `ctx` çekirdeğe referans
> taşımaz, ama bu bir **kum havuzu değildir**. Başkasından aldığın stratejiyi **çalıştırmadan önce oku.**

## En küçük strateji

```python
# strategies/benim.py
from mt5_trader.algo import strategy

@strategy("benim", symbols=["XAUUSD"], timeframe="H1", bars=60,
          limits={"max_lot": 0.01, "max_positions": 1, "daily_loss_percent": 1})
async def on_bar(ctx, bars):
    if bars[-1].close > bars[-2].close and not ctx.positions:
        await ctx.buy(0.01, sl=bars[-1].low)
```

Tam örnek: [`strategies/ornek_ma_cross.py`](../../strategies/ornek_ma_cross.py) (SMA kesişimi, **yatırım tavsiyesi değildir**).

## `@strategy(...)`

| Parametre | Anlam |
|---|---|
| `name` | a-z 0-9 _ - (en çok 32); Telegram'daki ad |
| `symbols` | sembol listesi (takma adlar ve büyük/küçük harf `SYMBOL_ALIASES` ile çözülür) |
| `timeframe` | `M1 M5 M15 M30 H1 H4 D1 W1 MN1` |
| `bars` | her çağrıda istenen mum sayısı (2–500); yalnız **kapanmış** mumlar verilir (oluşan mum dahil edilmez) |
| `magic` | isteğe bağlı; yoksa addan türetilir (800000–899999). Pozisyonlar bu magic ile açılır. `EA_MAGIC` (köprü/elle işlemler) veya başka bot/stratejiyle aynı magic **reddedilir** (strateji devre dışı kalır, `/botlar`'da hata) |
| `limits` | `max_lot`, `max_positions`, `daily_loss_percent` — yalnız `BOT_*` üst sınırlarından düşük olabilir |

`on_bar` iki biçimde yazılabilir:

- **`async def on_bar`** → olay döngüsünde çalışır; `await ctx.buy(...)`. **Asla bloklama** (`time.sleep`, uzun CPU
  döngüsü, senkron ağ isteği): tüm çekirdeği (Telegram, EA senkronu) dondurur. Bloklayan async strateji tespit edilir
  ve durdurulur, ama bloklama sürdüğü sürece çekirdek bekler.
- **`def on_bar`** (senkron) → ayrı bir iş parçacığında çalışır; `ctx.buy(...)` sonucu doğrudan döndürür (`await` yok).
  Ağır hesap yapacaksan bunu seç.

Çekirdek her `STRATEGY_POLL_S` (10 sn) saniyede bir mumları ister; **yeni bir mum kapandıysa** `on_bar(ctx, bars)` bir kez
çağrılır. Süre sınırı `STRATEGY_TIMEOUT_S` (60 sn): aşan strateji durdurulur ve bildirilir (senkron iş parçacığı Python'da
zorla öldürülemez; arka planda bitene kadar sürer). Son işlenen mum SQLite'ta saklanır: yeniden başlatmadan sonra işlem bir sonraki yeni mumla sürer.

## `bars`

Eskiden yeniye `Bar` listesi: `time` (Unix UTC, açılış), `open`, `high`, `low`, `close`, `volume` (tick hacmi).
`bars[-1]` son **kapanmış** mum.

## `ctx`

| Üye | Ne |
|---|---|
| `ctx.symbol`, `ctx.timeframe`, `ctx.magic`, `ctx.strategy` | bağlam |
| `ctx.positions` | bu stratejinin (magic) bu semboldeki açık pozisyonları (EA'nın son raporu) |
| `ctx.account` | bakiye, varlık, hesap türü … |
| `await ctx.buy(volume=None, *, sl=None, tp=None, price=None, risk_percent=None)` | alış; `price` ile limit/stop otomatik |
| `await ctx.sell(...)` | satış |
| `await ctx.close(ticket=None)` | bu stratejinin pozisyon(lar)ını kapat |
| `await ctx.modify(ticket, *, sl=None, tp=None)` | SL/TP |
| `ctx.log(msg)` · `ctx.notify(msg)` | servis logu · Telegram bildirimi |

Emirler strateji başına **sırayla** işlenir (kilit): aynı anda birden çok `ctx.buy` sınırı aşamaz. `max_positions`
açık pozisyonları **+ bekleyen emirleri + kuyruktaki/gönderilmiş OPEN komutlarını** sayar.
Her emir: strateji açık mı → kill-switch kontrolü → `max_positions` → MODE koruması (`demo`'da DEMO hesap, `dry`'da yalnız
kayıt) → lot/SL/TP doğrulama ve risk kuralları (`MAX_LOT`, `MAX_RISK_PERCENT`, eklentilerdeki kurallar) → `max_lot` →
kuyruğa koymadan hemen önce strateji durumu ve sınırlar **yeniden** denetlenir (kill-switch o arada tetiklendiyse emir gitmez).
Engellenen emir `ToolError` fırlatır; yakalamazsan strateji hatası sayılır.

**Stop-loss zorunlu.** Her `ctx.buy` / `ctx.sell` `sl=<fiyat>` vermeli (mesafe değil fiyat seviyesi); yoksa emir
`sl_required` kodlu `ToolError` ile reddedilir (`BOT_REQUIRE_SL`, varsayılan `true`, yalnız ortam değişkeni).
`ctx.modify(ticket, sl=0)` (SL'yi kaldırmak) da aynı şekilde reddedilir; taşımak serbesttir. SL giriş / güncel
fiyata `SL_MAX_DISTANCE_PERCENT` (varsayılan 20) içinde olmalı, yoksa `sl_invalid`; nan / inf reddedilir
(`invalid_args`). Basit tut, ör. alışta son
mumların en düşüğü:

```python
recent = bars[-10:]
await ctx.buy(0.01, sl=min(b.low for b in recent))   # satış: sl=max(b.high for b in recent)
```

Bu kural yalnız örnektir (`strategies/ornek_ma_cross.py` de bunu kullanır); kendi kuralını koy.

## Hata yalıtımı

`on_bar`'daki istisna stratejinin içinde kalır, çekirdek çalışmaya devam eder: `strategy.error` olayı + Telegram ⚠️; **3 ardışık hatada** strateji durur
(`/strateji durum` nedeni gösterir). Başarılı bir çağrı sayacı sıfırlar.

## Aç / kapat

```
/strateji liste
/strateji ac benim          önizleme (semboller, magic, sınırlar) + Onayla
/strateji kapat benim       açık pozisyonlar kalır (kapatmak için /kapat)
```

Açık/kapalı durumu SQLite'ta saklanır; servis yeniden başlayınca açık stratejiler devam eder (mod izin veriyorsa).

## Test (`tests/ea_sim.py` ile)

```python
from conftest import Env, run
from mt5_trader.algo import StrategyDef

async def on_bar(ctx, bars):
    if not ctx.positions:
        await ctx.buy(0.01, sl=bars[-1].low - 5)   # stop-loss zorunlu (BOT_REQUIRE_SL)

def test_benim():
    async def go():
        s = StrategyDef("benim", ["XAUUSD"], "H1", on_bar, magic=820010, bars=30)
        e = Env(strategies={"benim": s})
        e.sim.bars[("XAUUSD", "H1")] = [[1_700_000_000 + i * 3600, 2000, 2001, 1999, 2000, 1] for i in range(31)]
        await e.sync()
        first = await e.stack.call("mt5.strategy_start", {"name": "benim"})
        await e.run(e.stack.call("mt5.strategy_start", {"name": "benim"}, confirm_id=first["confirm_id"]))
        await e.run(e.algo.run_once())        # mumları ister, on_bar'ı çağırır
        await e.sync()
        assert [p["magic"] for p in e.sim.positions] == [820010]
    run(go())
```

```bash
.venv/bin/python -m pytest -q
```

Gerçek akışı yerelde görmek için: çekirdeği ve EA simülatörünü başlat ([SETUP §5](SETUP.md#5-yalnız-çekirdek-mt5siz)),
`curl` ile `mt5.strategy_start`'ı iki adımda çağır; simülatör sabit mumlar üretir.

## Kurallar

- Strateji dosyası açılışta yüklenir; bozuk bir dosya varken servis çalışmaya devam eder (`/botlar` → hata).
- Sınırları/kill-switch'i kapatan kod yazma; çekirdeğin `trader.submit`'ini atlayıp EA'ya doğrudan komut kuyruğa koyma.
- Her emirde SL ver (`sl=`); SL'siz açmaya ya da sonradan kaldırmaya çalışma.
- Stratejini önce demo hesapta ileriye dönük dene.
