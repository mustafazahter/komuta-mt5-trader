[English](../COMMANDS.md) · Türkçe

# Telegram komutları ve araçlar

> EN: Turkish Telegram commands (rule-based) and the bridge/MCP tools they call. Money-moving commands always
> show a preview with Confirm/Cancel buttons (unless `CONFIRM_TRADES=false`); MODE guards always apply.

Telegram varsayılan kanaldır; başka bir kanal için bkz. [CHANNELS.md](CHANNELS.md).

Her komutun panelde de bir karşılığı vardır (bot ve panel, MT5 + uzak ekranın üstündeki isteğe bağlı katmanlardır):
eşdeğerlik matrisi [ADMIN-UI.md → 2a](ADMIN-UI.md#2a-eylem-kaydı-telegram-eşdeğerliği). Panel kendi iki adımlı onayını (canlı
modda yazılı ifadeyle) kullanır, `CONFIRM_TRADES=false` iken de.

**Yalnız panelde olan korumalar.** Para eylemleri için canlı ifade, %50 yazım hatası koruması (güncel fiyattan uzak
fiyat/SL/TP, güncel fiyat yoksa `no_quote`), hız sınırları (dakikada 30 eylem, 5 açık onay) ve "kill-switch kapatması
sürerken yeni emir yok" yalnız panelde vardır. Telegram'da yalnız onay düğmesi vardır ve `CONFIRM_TRADES=false` iken
Telegram işlem komutları tek adımda çalışır (`/mod` ile bot/strateji başlatma düğmesini korur). Mod korumaları,
sınırlar ve `BOT_*` tavanları ikisinde de geçerlidir. Tam liste: [SAFETY.md](SAFETY.md).

Bot yalnız `ALLOWED_CHAT_IDS` içindeki sohbetlere yanıt verir; başkalarına yalnız `/id` ve `/start` (chat id'yi söyler).

## İşlem açma: `/al`, `/sat`

```
/al [sembol] [@fiyat|fiyat] [lot 0.1|0.1x] [sl N] [tp N] [risk 1%]
```

| Parça | Biçimler | Anlam |
|---|---|---|
| sembol | `XAUUSD`, `altin` | yoksa `DEFAULT_SYMBOL`; takma adlar `SYMBOL_ALIASES` (`altin=XAUUSD`) |
| fiyat | `2004`, `@2004`, `@ 2004` | **çıplak sayı fiyattır** → bekleyen emir. Yoksa piyasa emri |
| lot | `lot 0.1`, `lot=0.1`, `lot0.1`, `0.1lot`, `0.1x` | yoksa `DEFAULT_LOT`. Adıma aşağı yuvarlanır |
| sl / tp | `sl 1990`, `sl=1990`, `sl1990` | mutlak fiyat |
| risk | `risk 1%`, `risk 1`, `risk%1`, `%1`, `1%` | lotu SL mesafesinden hesapla (SL şart; lot ile birlikte verilmez) |

Ondalık virgül kabul edilir (`lot 0,25`).

**Limit / stop otomatik:** alışta fiyat güncel ask'ın altındaysa **limit**, üstündeyse **stop**; satışta fiyat bid'in
üstündeyse **limit**, altındaysa **stop**. Tür önizleme anında sabitlenir: onaylayana kadar piyasa fiyatı geçse bile
emir türü değişmez (EA geçersizse reddeder).

Örnekler:

| Yazdığın | Ne olur |
|---|---|
| `/al` | varsayılan sembol, varsayılan lot, piyasa |
| `/al 2004` | varsayılan sembol/lot, 2004'ten bekleyen (fiyat ask'ın altındaysa limit) |
| `/al altin lot 0.02 sl 1990 tp 2050` | XAUUSD 0.02 lot piyasa, SL/TP ile |
| `/sat XAUUSD @2100 risk 1% sl 2110` | 2100'den satış limit, bakiyenin %1'i SL'de kaybedilecek kadar lot |
| `/sat 0.1x` | varsayılan sembol, 0.1 lot, piyasa satış |

Akış: bot önizlemeyi **✅ Onayla / ❌ İptal** düğmeleriyle gösterir (120 sn). Onaylayınca komut EA'ya gider; sonuç:
`✅ Açıldı (pozisyon) #100001 XAUUSD 0.02 lot @ 2000.3`, bekleyen emirde `(bekleyen emir)`. Dry modda `🧪 DRY: kaydedildi, MT5'e gönderilmedi`.
EA 15 sn içinde yanıt vermezse `⏳ Komut kuyrukta` ve sonuç olay olarak gelir.

## Yönetim

| Komut | Örnek | Araç |
|---|---|---|
| `/kapat <ticket\|sembol> [yüzde]` | `/kapat 100001`, `/kapat 100001 50%`, `/kapat XAUUSD` | `mt5.close` |
| `/hepsinikapat [sembol]` | `/hepsinikapat`, `/hepsinikapat XAUUSD` | `mt5.close_all` |
| `/sl <ticket> <fiyat>` | `/sl 100001 1995` · `/sl 100001 0` (kaldır) | `mt5.modify` |
| `/tp <ticket> <fiyat>` | `/tp 100001 2060` | `mt5.modify` |
| `/be <ticket\|hepsi> [point]` | `/be 100001`, `/be hepsi 20` | `mt5.breakeven` |
| `/iptal <ticket>` | `/iptal 100002` | `mt5.cancel` |

Hepsi onay düğmesi ister. Bot yalnız kendi açtığı (magic numaralı) pozisyon/emirleri yönetir.

## Bilgi (onay istemez)

| Komut | Ne gösterir |
|---|---|
| `/pozisyonlar` | açık pozisyonlar (ticket, sembol, yön, lot, giriş, SL, TP, K/Z) |
| `/bekleyen` | bekleyen emirler |
| `/bakiye` | hesap, sunucu, hesap türü, bakiye, varlık, serbest marjin, kaldıraç |
| `/fiyat [sembol]` | alış/satış ve spread |
| `/risk [sembol] sl <fiyat> [risk 1%] [@giriş]` | lot hesaplayıcı (emir açmaz). Risk verilmezse %1 |
| `/mod` | mod (DEMO / DRY / CANLI / KİLİTLİ), açılış modu (`MODE`) ile etkin mod ve çalışma anı geçişinin bitişi, EA bağlantısı, son senkron, ayarlar |
| `/yardim` | komut listesi · `/help` kit'in otomatik listesi · `/id` sohbet kimliği |

### Modu değiştirme

| Komut | Ne yapar |
|---|---|
| `/mod dry` · `/mod demo` | onay düğmeli önizleme (eski → yeni, hesap, açık pozisyonlar); düğmeye yalnız gönderen basabilir |
| `/mod live` | aynı önizleme (maskeli hesap no, sunucu, demo/gerçek) + onay düğmesi, ardından **60 sn içinde aynı sohbette `LIVE I-ACCEPT-THE-RISK` gönder** (aynı kullanıcı); yanlış ifade ya da süre dolması hiçbir şeyi değiştirmez |
| hesap profilleriyle `/mod demo` · `/mod live` | hedef profil başka bir MT5 hesabıysa önizlemeye hesap değişimi (MT5 yeniden başlar, 1-3 dk bağlantı yok) ve ayrılan hesabın açık pozisyon / bekleyen emirleri eklenir. O hesap demo değilse ve bunlardan varsa düğmeden sonra (live için ifadeden sonra) **60 sn içinde aynı sohbette `ACIK` gönder**; yoksa hiçbir şey değişmez (`open_positions_ack_required`). Canlı geçiş "🔄 …" yanıtı verir ve ancak canlı hesap görününce canlı olur (uyarı); bkz. [KURULUM](SETUP.md) |

Hesap geçişi sürerken diğer her `/mod <mod>` reddedilir (`account_switch_pending`); `/mod <mevcut mod>` bekleyen geçişi
iptal eder (onay düğmesi; MT5 yine de diğer hesaba girebilir, hesap koruması hesap eşleşene kadar işlemi kapalı tutar);
mod `locked` iken `/mod dry` ya da `/mod demo` geçişi iptal edip oraya geçer.
Canlı kendi hesabına bağlı kalır: MT5 başka bir hesaba geçerse canlı durdurulur ve sohbete uyarı gider.

Seçim kaydedilir ve yeniden başlatmadan sonra geri yüklenir (kayıtlı live yalnız aynı MT5 hesabı ve korumalı panelle;
değilse açılış moduna dönülür ve sohbete uyarı gider). `MODE_OVERRIDE_TTL_HOURS` (varsayılan 0 = süresiz) canlı seçimi bu
kadar saat sonra döndürebilir. Live için EA bağlı, hesap türü biliniyor, son 10 dakikada canlı geçiş yok ve saatte en çok 3
olmalı; dry/demo'ya geçiş her zaman çalışır. Onay düğmesi `CONFIRM_TRADES=false` olsa da gösterilir. Önizleme
durdurulacak bot/stratejileri listeler: her mod değişikliği (ve canlı sürenin dolması) çalışan birimleri pozisyonlarını
kapatmadan durdurur; normal onayla yeniden başlatın. Açık pozisyonlar kapatılmaz; geçişten önce bekleyen onaylar
geçersiz olur. Gerçek hesapta demo/dry kapatma dahil her işlemi reddeder (önizleme uyarır; pozisyonları uzak ekrandan
yönetin ya da geri geçin). Durdurulan birimlerin bekleyen emirleri İPTAL EDİLMEZ ve dolabilir: önizleme bunları sayar;
önce `/iptal` (ya da panel) ile iptal edin veya uzak ekranı kullanın. Yeniden başlatmadan sonra birim yalnız açılış
modunda başlatıldıysa devam eder. Panel bağlı ve korumasızsa `/mod live` reddedilir; izin listesi geçişten hemen önce
yeniden denetlenir. Bunu yalnız Telegram botu yapabilir (köprü, MCP, bir araç ya
da başka kanal değil); paneldeki eşi `mode.set` eylemidir.

## Algo trading (botlar ve stratejiler)

Ayrıntı: [BOTS.md](BOTS.md). Başlatma **her zaman** onay düğmesi ister (`CONFIRM_TRADES=false` olsa bile) ve sınırları gösterir.

| Komut | Örnek | Araç |
|---|---|---|
| `/botlar` | `/botlar` | `mt5.bots` |
| `/botbaslat <ad> [sembol] [tf]` | `/botbaslat benim-botum XAUUSDm M15` | `mt5.bot_start` |
| `/botdurdur <ad> [kapat]` | `/botdurdur benim-botum kapat` | `mt5.bot_stop` |
| `/botdurum [ad]` | `/botdurum benim-botum` | `mt5.bot_status` |
| `/otoislem` | `/otoislem` | `mt5.autotrading` |
| `/strateji liste\|durum` | `/strateji liste` | `mt5.strategies` |
| `/strateji ac <ad>` · `/strateji kapat <ad>` | `/strateji ac ornek_ma_cross` | `mt5.strategy_start` / `mt5.strategy_stop` |

Hatalar: `⚠️ bilinmeyen bot: …`, `⚠️ DRY modda EA botu başlatılamaz`, `⚠️ MODE=demo ama MT5 hesabı DEMO değil`,
`⚠️ … zaten çalışıyor`, `🛑 KILL-SWITCH <ad>: günlük zarar sınırı aşıldı …` (bildirim), `⚠️ strateji <ad> hata verdi (n/3)`.

## Hata mesajları

| Mesaj | Neden |
|---|---|
| `⚠️ anlaşılmayan kelime: '…'` | dilbilgisine uymayan parça (ör. iki sembol, iki fiyat) |
| `⚠️ 'sl' değer bekliyor` · `lot sayı olmalı` · `… iki kez verildi` | eksik/hatalı/tekrarlı değer |
| `⚠️ lot ve risk birlikte verilemez` | ikisinden birini kullan |
| `⚠️ risk ile lot hesabı için SL gerekir` | `risk` verdin ama `sl` yok |
| `⚠️ alışta SL (…) giriş fiyatının (…) altında olmalı` | SL/TP yanlış tarafta |
| `⚠️ XAUUSD için fiyat yok: sembol adı doğru mu …` | yanlış sembol (son ek) ya da EA bağlı değil |
| `⚠️ lot … MAX_LOT sınırını aşıyor` · `bu işlem SL'de bakiyenin %… kaybettirir` | risk kuralları (`MAX_LOT`, `MAX_RISK_PERCENT`) |
| `⚠️ lot … en küçük lottan küçük` | sembolün `volume_min` değeri |
| `⚠️ EA bağlı değil` | MT5 kapalı / EA grafikte değil (`/mod`) |
| `⚠️ MODE=demo ama MT5 hesabı DEMO değil` | demo koruması |
| `⚠️ MODE=live ama LIVE_ACK=I-ACCEPT-THE-RISK verilmemiş` | canlı mod kilitli |
| `⚠️ EA: … (cmd …)` | EA reddetti; metin MT5'in nedenini içerir (ör. `10027 autotrading disabled`, `buy limit price … must be below ask …`) |
| `❌ İptal edildi` · `⌛ Onay süresi doldu` | düğmeye basılmadı / İptal |

## Köprü / MCP araçları

| Araç (MCP adı) | Tür | Parametreler |
|---|---|---|
| `mt5.buy` (`mt5_buy`), `mt5.sell` | trade, onay | `symbol?`, `price?`, `volume?`, `sl?`, `tp?`, `risk_percent?`, `order_type` auto/market/limit/stop |
| `mt5.close` | trade, onay | `ticket?` veya `symbol?`, `percent` (100) |
| `mt5.close_all` | trade, onay | `symbol?` |
| `mt5.modify` | trade, onay | `ticket`, `sl?`, `tp?` (0 = kaldır) |
| `mt5.cancel` | trade, onay | `ticket` |
| `mt5.breakeven` | trade, onay | `ticket?`, `buffer_points` |
| `mt5.positions`, `mt5.orders` | read | `symbol?` |
| `mt5.account`, `mt5.status` | read | — |
| `mt5.price` | read | `symbol?` |
| `mt5.bot_start` / `mt5.strategy_start` | trade, onay | `name`, (bot) `symbol?`, `timeframe?` |
| `mt5.bot_stop` / `mt5.strategy_stop` | trade, onay | `name`, (bot) `close_positions` |
| `mt5.bots`, `mt5.bot_status`, `mt5.strategies`, `mt5.autotrading` | read | (`name`) |

**Otomasyon (n8n, TradingView, betik):** işlem araçlarına üst düzey `idempotency_key` ver; aynı anahtar + aynı argümanlar
10 dk içinde yeniden gelirse emir **tekrar açılmaz** (`idempotent_replay: true` ile önceki sonuç döner):

Para araçlarında **iki adım zorunludur** (kit varsayılanı): önce çağır, yanıttaki `confirm_id` ile aynı argümanları ikinci
kez gönder; iki çağrıda da aynı anahtar:

```json
{"args": {"symbol": "XAUUSD", "volume": 0.01, "sl": 1990}, "idempotency_key": "tv-alarm-20261119-0915"}
{"args": {"symbol": "XAUUSD", "volume": 0.01, "sl": 1990}, "confirm_id": "cf_…", "idempotency_key": "tv-alarm-20261119-0915"}
```

`"confirmed": true` tek adım kısayolu `trade`/`admin` araçlarında **kapalıdır**; yalnız bilinçli bir otomasyon için
`BRIDGE_ALLOW_ONESTEP_CONFIRM=1` ile açılır (risk: token'ı ele geçiren ya da hatalı bir alarm önizlemesiz emir açar).
`BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true` bu ayarı da ezer ve kısayolu her durumda kapatır (dışa açık manifestlerde açık). Yanıtlar ve zaman aşımı (`outcome_unknown`) için: [BRIDGES.md](BRIDGES.md#otomasyonda-çift-emir-önleme-idempotency_key).
Telegram komutlarında gerekmez: düzenlenen mesaj komut çalıştırmaz, onay düğmesine yalnız komutu yazan kişi basabilir.

Olaylar: `order.opened`, `order.closed`, `order.error`, `pending.filled`, `bot.killed`, `strategy.error` (`GET /bridge/events`, `WEBHOOKS_OUT`).
