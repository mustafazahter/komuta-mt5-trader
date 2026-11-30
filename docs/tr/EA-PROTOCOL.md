[English](../EA-PROTOCOL.md) · Türkçe

# EA ↔ çekirdek protokolü (v1)

> EN: The EA polls `POST /ea/sync` on the loopback-only EA listener every second with its account,
> quotes, positions, pending orders and queued events; the core answers with the mode, the symbols to
> watch and the commands to execute. Commands are idempotent (cmd_id), expire (`expires_at`) and only
> run when the mode allows it on BOTH sides.

Uygulayanlar: çekirdek `src/mt5_trader/core.py` + `ea_app.py`, EA `mt5/KomutaBridgeEA.mq5`,
simülatör `tests/ea_sim.py` (testler bu sözleşmeyi uçtan uca doğrular).

> ⚠️ **İlk kurulumda derleme kontrolü:** EA konteynerde MetaEditor ile derlenir (geliştirme makinesinde MetaEditor yok).
> EA tarafındaki kurallar simülatörde birebir yansıtılıp test edilir
> (`tests/test_ea_review2.py` her kuralın MQL kaynağında da bulunduğunu denetler); ilk kurulumda derleme logunda
> `Result: 0 errors` satırını kontrol et.

## Taşıma

| | |
|---|---|
| Uç | `POST http://127.0.0.1:<EA_PORT>/ea/sync` (varsayılan 8080) |
| Dinleyici | yalnız loopback (`EA_HOST` = 127.0.0.1 / ::1 / localhost; başka adres verilirse çekirdek açılmaz) |
| Kimlik | `X-EA-Token: <EA_TOKEN>`; yanlış/eksik → `401`. Sabit zamanlı karşılaştırma |
| Gövde | UTF-8 JSON, en çok 512 KiB (`413`); `protocol` ≠ 1 veya bozuk JSON → `400` |
| Sıklık | EA `OnTimer` ile `SyncIntervalMs` (varsayılan 1000 ms) |
| HTTP | EA önce `WebRequest` dener; MT5 izin listesi boşsa (hata 4014) ve DLL izni varsa WinINet'e geçer (`HttpMode=0`). `1` = yalnız WebRequest, `2` = yalnız WinINet |
| Köprü portu | `/ea/sync` köprü/MCP portunda **yoktur** (404) |

Yardımcı uçlar (aynı loopback dinleyicide, kimliksiz, salt okunur): `GET /ea/status`
(`{ok, ea_online, last_sync_age_s, mode}`; MT5 bekçisi kullanır), `GET /health`.

EA token'ı: `EaToken` girdisi boşsa EA `MQL5\Files\komuta_ea_token.txt` (sonra Common\Files) dosyasını
okur. Konteyner (`deploy/mt5/start-mt5.sh`) her açılışta `EA_TOKEN` değerini bu dosyalara yazar.

## İstek (EA → çekirdek)

```json
{
  "protocol": 1,
  "ea_version": "1.00",
  "magic": 770088,
  "events_dropped": 0,
  "account": {
    "login": 12345678, "server": "Exness-MT5Trial8", "currency": "USD",
    "balance": 10000.0, "equity": 10012.4, "margin": 40.1, "margin_free": 9972.3,
    "leverage": 500, "trade_mode": "demo", "margin_mode": "hedging",
    "trade_allowed": true, "trade_block_reason": ""
  },
  "quotes": [
    {"symbol": "XAUUSDm", "bid": 2000.12, "ask": 2000.32, "time": 1795109454,
     "digits": 2, "point": 0.01, "tick_size": 0.01, "tick_value": 1.0, "tick_value_loss": 1.0, "contract_size": 100.0,
     "volume_min": 0.01, "volume_step": 0.01, "volume_max": 200.0,
     "stops_level": 0, "trade_mode": "full"}
  ],
  "positions": [
    {"ticket": 100001, "symbol": "XAUUSDm", "type": "buy", "volume": 0.05,
     "price_open": 2000.30, "price_current": 2000.12, "sl": 1990.0, "tp": 2050.0,
     "profit": -0.9, "swap": 0.0, "magic": 770088, "comment": "kb:109474069", "time": 1795109400}
  ],
  "orders": [
    {"ticket": 100002, "symbol": "XAUUSDm", "type": "buy_limit", "volume": 0.01,
     "price": 1995.0, "sl": 0.0, "tp": 2005.0, "magic": 770088, "comment": "kb:109475001",
     "time": 1795109420}
  ],
  "events": [
    {"type": "ack", "cmd_id": 1795109474069, "ok": true, "message": ""},
    {"type": "opened", "cmd_id": 1795109474069, "ticket": 100001, "symbol": "XAUUSDm", "side": "buy",
     "volume": 0.05, "price": 2000.30, "sl": 1990.0, "tp": 2050.0},
    {"type": "placed", "cmd_id": 1795109475001, "ticket": 100002, "symbol": "XAUUSDm", "side": "buy",
     "order_type": "buy_limit", "volume": 0.01, "price": 1995.0, "sl": 0.0, "tp": 2005.0},
    {"type": "pending_filled", "order": 100002, "ticket": 100002, "deal": 500010, "symbol": "XAUUSDm",
     "side": "buy", "volume": 0.01, "price": 1995.0},
    {"type": "closed", "ticket": 100001, "deal": 500011, "symbol": "XAUUSDm", "price": 2050.0,
     "profit": 248.5, "swap": 0.0, "commission": 0.0, "reason": "tp", "magic": 770088,
     "position_magic": 770088, "volume": 0.05},
    {"type": "error", "cmd_id": 0, "message": "...", "time": 1795109500}
  ]
}
```

| Alan | Not |
|---|---|
| `account.trade_mode` | `demo` \| `real` \| `contest` (MT5 `ACCOUNT_TRADE_MODE`). Demo korumasının temeli |
| `quotes` | grafik sembolü + çekirdeğin `watch` listesi (EA sembolü Market Watch'a ekler) |
| `quotes[].tick_value_loss` | **isteğe bağlı** (EA 1.00+ gönderir): `SYMBOL_TRADE_TICK_VALUE_LOSS`, kaybeden yöndeki tick değeri. Çekirdek risk/lot hesabında varsa bunu, yoksa `tick_value`'yu kullanır (eski EA'larla uyumlu) |
| `opened.ticket` | **pozisyon** bileti: işlem anlaşmasının `DEAL_POSITION_ID`'si (netting hesapta emir bileti pozisyon bileti değildir) |
| `positions`, `orders` | yalnız `magic == MagicNumber` olanlar, tüm semboller; `orders` yalnız bekleyen tipler |
| `events` | son başarılı senkrondan beri biriken olaylar (dosyada kalıcı). Yanıt 200 değilse aynı olaylar yeniden gönderilir |
| `closed.reason` | `tp`, `sl`, `manual`, `command`, `stopout`, `unknown` (MT5 `DEAL_REASON`) |
| `pending_filled` | bekleyen emir gerçekleşti (giriş anlaşması, emir tipi limit/stop) |
| `closed.magic` / `closed.position_magic` | kapanış anlaşmasının magic'i / pozisyonun **açılış** magic'i (**isteğe bağlı**, EA 1.00+ revizyon). EA artık kapatırken pozisyonun kendi magic'ini kullanır; eski EA köprü magic'iyle kapatırdı. Çekirdek zararı sırayla `magic` → `position_magic` → daha önce görülen ticket→magic eşlemesiyle birime atfeder (bilinmeyen magic'li kapanış da bot pozisyonuysa günlük zarara girer) |
| `events_dropped` | **isteğe bağlı**: kuyruk (1000) dolunca düşen olay sayısı. Çekirdek >0 ise uyarı yazar, `ea.events_dropped` kaydeder ve Telegram'a bildirir; EA bildirdiği kadarını sayaçtan düşer |
| sayısal alanlar | çekirdek sınırlar: para mutlak ≤ 1e12, fiyat 0…1e9, hacim 0…1e6, NaN/sonsuz yok (`docs/tr/SECURITY.md`) |

## Yanıt (çekirdek → EA)

```json
{
  "protocol": 1,
  "mode": "demo",
  "live_ack": false,
  "magic": 770088,
  "server_time": 1795109455,
  "watch": ["XAUUSDm", "EURUSDm"],
  "commands": [
    {"cmd_id": 1795109474069, "type": "OPEN", "expires_at": 1795109504,
     "symbol": "XAUUSDm", "direction": "buy", "order": "market", "volume": 0.05,
     "price": 0.0, "sl": 1990.0, "tp": 2050.0, "max_deviation": 2.0},
    {"cmd_id": 1795109475001, "type": "OPEN", "expires_at": 1795109505,
     "symbol": "XAUUSDm", "direction": "buy", "order": "limit", "volume": 0.01,
     "price": 1995.0, "sl": 0.0, "tp": 2005.0, "max_deviation": 0.0},
    {"cmd_id": 1795109476000, "type": "CLOSE", "expires_at": 1795109506, "ticket": 100001},
    {"cmd_id": 1795109476001, "type": "CLOSE_PARTIAL", "expires_at": 1795109506, "ticket": 100001, "volume": 0.02},
    {"cmd_id": 1795109476002, "type": "CLOSE_ALL", "expires_at": 1795109506, "symbol": ""},
    {"cmd_id": 1795109476003, "type": "MODIFY", "expires_at": 1795109506, "ticket": 100001, "sl": 1995.0},
    {"cmd_id": 1795109476004, "type": "CANCEL_PENDING", "expires_at": 1795109506, "ticket": 100002},
    {"cmd_id": 1795109476005, "type": "BREAKEVEN", "expires_at": 1795109506, "ticket": 0, "buffer_points": 20}
  ]
}
```

### Komutlar

| `type` | Alanlar | EA davranışı |
|---|---|---|
| `OPEN` | `symbol`, `direction` buy/sell, `order` market/limit/stop, `volume`, `price` (bekleyen), `sl`, `tp` (0 = yok), `max_deviation` (piyasa, fiyat cinsinden; en çok **200 point**, fazlası ret; çekirdek `MAX_DEVIATION_POINTS` 1..200) | **Netting hesapta** sembolde başka magic'li (elle açılmış `0` dahil) pozisyon varsa ret (`netting_foreign_position: …`). Hacim adıma **aşağı** yuvarlanır; min/max denetlenir. SL/TP doğru tarafta + stops level. `OrderCalcMargin` serbest marjinin %50'sini aşarsa reddeder. Piyasa emri requote'ta bir kez yeniden dener. Bekleyen: alış limit < ask < alış stop, satış stop < bid < satış limit; doldurma tipi önce RETURN, reddedilirse sembolün tipi. Yorum `kb:<cmd_id>` |
| `CLOSE` | `ticket` | yalnız bu EA'nın (magic) pozisyonu; zaten kapalıysa başarı |
| `CLOSE_PARTIAL` | `ticket`, `volume` | hacim aşağı yuvarlanır; kalan min lotun altına düşecekse reddeder; hacim **pozisyondan büyükse ret**, eşitse tamamını kapatır. Kapanış pozisyonun kendi magic'iyle |
| `CLOSE_ALL` | `symbol` ("" = hepsi) | magic'li pozisyonlar, 3 tur. Sembol verilip hiçbir pozisyon eşleşmezse `ok=false` ("no positions for symbol …"); sembolsüz ve pozisyon yoksa `ok=true` |
| `MODIFY` | `ticket`, `sl`?, `tp`? | alan yoksa değişmez, `0` kaldırır. Pozisyon veya bekleyen emir; **stop-limit emirler reddedilir** (OrderModify stoplimit fiyatını sıfırlar) |
| `CANCEL_PENDING` | `ticket` | magic'li bekleyen emri siler |
| `BREAKEVEN` | `ticket` (0 = hepsi), `buffer_points`, `magic`? | SL = giriş ± tampon; yalnız iyileştirir; fiyat girişi geçmemişse atlar. Hem tek ticket hem "hepsi" yalnız **açıkça verilen** `magic`'e (yoksa köprü magic'ine) dokunur; bot pozisyonu için `magic` gerekir |

### Kurallar

1. **Mod (iki taraf da uygular).** EA komutu yalnız `mode == "demo"` ve hesap `ACCOUNT_TRADE_MODE_DEMO` ise ya da
   `mode == "live"` ve `live_ack == true` ise uygular. `dry`, `locked`, eksik/bilinmeyen mod → ack `ok=false`.
   Çekirdek `dry`'da hiç komut göndermez, `demo`'da hesap demo değilse komutları gönderilmeden `failed` yapar,
   `live`'da `live_ack` yalnız `LIVE_ACK=I-ACCEPT-THE-RISK` ise `true` olur (değilse mod `locked`).
2. **Sıra ve ack.** Komutlar sırayla uygulanır; her biri için önce varsa sonuç olayı (`opened`/`placed`/`bars`/…) dosyaya
   yazılır, sonra komut durumu ve `ack` (ok/değil). Arada çökme olursa sonuç kaybolmaz; komut "pending" kalır ve
   tekrar gelirse "interrupted, check positions" ile ack edilir.
   Biri bozuk iskeletliyse (cmd_id/type yok) yanıttaki hiçbir komut uygulanmaz.
3. **Tekrar engelleme (idempotency).** EA uyguladığı `cmd_id`'leri `MQL5\Files\komuta_<magic>_cmds.txt`'de tutar (son 200;
   uygulamadan önce "pending" yazılır). Aynı id tekrar gelirse uygulamaz, kayıtlı sonucu yeniden ack eder.
   Çekirdek ack almadığı komutu her senkronda yeniden gönderir.
4. **Süre.** `expires_at` **zorunludur**: alanı olmayan ya da `<= 0` olan komut reddedilir (`command without expires_at
   refused`); böylece son 200 kaydın dışına düşmüş eski bir `cmd_id` yeniden oynatılamaz. `expires_at` (Unix UTC) + 5 sn
   geçmişse EA reddeder (`command expired`). Çekirdek: hiç gönderilemeyen komut
   `CMD_TTL_S` (30 sn) sonunda `expired`; gönderilip ack gelmeyen komut `expires_at + 300 sn` sonunda `unknown` olur ve
   `order.error` yayılır ("pozisyonları kontrol et").
5. **`cmd_id`** zaman tabanlıdır (ms) ve hep büyür; veritabanı silinse bile EA'nın listesindeki eski bir id'ye denk gelmez.
6. **Olaylar idempotent.** Çekirdek `ack:<cmd_id>`, `opened:<cmd_id>:<ticket>`, `closed:<deal>:<hacim>`, `filled:<deal>`
   anahtarlarını SQLite'ta tutar; yeniden gönderilen olaylar ikinci kez yayılmaz.
7. **Tek kopya.** Aynı terminalde aynı magic ile ikinci EA `INIT_FAILED`. Kilit bayrağı `kb_lock_<magic>`
   `GlobalVariableSetOnCondition(0→1)` ile atomik alınır; sahip grafik kimliği `kb_lock_<magic>_hi` / `_lo` olarak **iki
   32 bitlik parçada** saklanır (grafik kimliği ~1.3e17, double'ın 53 bitine sığmaz; tek değişkende saklamak kilidi
   bozuyordu). `OnDeinit` yalnız sahibiyse bırakır. Ölü grafiğe ait kilit devralınır. **Yarış:** bayrağı alan kopya
   `SetOnCondition` ile `WriteLockOwner` arasında iken ikinci kopya bayrağı 1, sahibi 0 görür; artık hemen devralmaz,
   10 × 50 ms sahibin yazılmasını bekler, ancak hâlâ 0 ise (kazanan yazamadan öldü) devralır. Mantık `tests/ea_sim.py`
   `split_id/join_id` ve `take_instance_lock` ile testlidir.
8. **Gönderilmiş komut ve mod değişimi.** Çekirdek mod/hesap kontrolünü yalnız henüz gönderilmemiş (`queued`) komutlara
   uygular. Gönderilmiş (`sent`) bir komut mod değişse bile `failed` yapılmaz ve yeniden gönderilmez; sonucunu EA'nın ack'i
   (ya da ack bekleme süresi) belirler.

## Algo katmanı eklemeleri (geriye uyumlu, docs/tr/BOTS.md)

Hepsi **isteğe bağlı** alan/komut: eski EA bilinmeyen komutu `unknown command type` ile reddeder (güvenli), bilinmeyen alanı yok sayar.

**Yanıt** `bot_magics: [910001, 820001]` — barındırılan bot ve strateji magic'leri. EA bu magic'lerin pozisyon/emirlerini
`positions`/`orders`'ta raporlar, kapanışlarını `closed` (alan `magic`) olarak yollar ve bu magic'lerle komut kabul eder.

**İstek** `charts: [{"id": "133264412435452046", "symbol": "XAUUSD", "timeframe": "H1", "expert": "BenimEA", "bot": "benim-botum", "self": false}]`
(grafik kimliği **metin**: ~1.3e17, double'a sığmaz). `account.terminal_trade_allowed` (AutoTrading düğmesi).

| Komut | Alanlar | EA | Olay |
|---|---|---|---|
| `ATTACH_EA` (işlem: mod koruması geçerli) | `bot`, `symbol`, `timeframe`, `magic` (bot_magics içinde), `expert` (**zorunlu**, beklenen EA adı), `template` (.tpl metni) | Yazmadan önce şablon doğrulanır: `name=<expert>` satırı olmalı ve `<inputs>` içinde adı "magic" içeren her girdi beyan edilen `magic`'e eşit olmalı (çekirdek aynı kuralı başlatmadan önce uygular). En çok **8** bot grafiği. Sonra şablonu `MQL5\Files\kb_bot_<bot>.tpl`'e yazar (UTF-16), `ChartOpen`, `ChartApplyTemplate(id, "\Files\kb_bot_<bot>.tpl")`; bot→grafik eşlemesini `komuta_<magic>_charts.txt`'de tutar. **Şablon biçimini ve davranışı ilk kurulumda doğrula** | `ea_attached {cmd_id, bot, chart_id, symbol, timeframe, magic}` |
| `DETACH_EA` (kontrol) | `bot`, `chart_id` ("" = eşlemeden bul) | `chart_id` yalnız **bu EA'nın açtığı** (eşlemedeki) bir grafik olabilir; değilse ret (kullanıcı grafikleri ve başka EA'lar kapatılamaz). Bekleyen doğrulama silinir (sahte `ea_attach_failed` olmaz). Verilen grafiği **ve** botun eşlemedeki grafiğini (farklıysa) `ChartClose`; eşleme yalnız grafik gerçekten kapandıysa silinir; köprü EA'nın kendi grafiğini kapatmaz | `ea_detached {cmd_id, bot, chart_id, closed}` |
| `LIST_CHARTS` (kontrol) | — | açık grafikler | `charts {cmd_id, charts}` |
| `GET_BARS` (kontrol) | `symbol`, `timeframe`, `count` (1–500) | `CopyRates`, eskiden yeniye | `bars {cmd_id, symbol, timeframe, bars: [[t, o, h, l, c, tick_volume], …]}` (t: Unix UTC) |
| `OPEN` + `magic` | strateji emri | emir o magic ile açılır (yalnız bot_magics) | — |
| `CLOSE_ALL` + `magic`, `cancel_pending`, `kill` | kill-switch | yalnız o magic'in pozisyonları; `cancel_pending` ile bekleyen emirleri de siler. `magic` alanı **varsa** pozitif olmalı (`0`/negatif → ret; köprü magic'ine düşmez); `kill:true` köprü magic'ini hedefleyemez | — |
| (EA kendisi) | ATTACH sonrası 20 sn | grafikte `CHART_EXPERT_NAME` beklenen EA mı (boş ad hiçbir zaman doğrulanmaz)? Doğrulama listesi `komuta_<magic>_verify.txt`'de kalıcı | `ea_verified {bot, chart_id, expert}` ya da grafiği kapatıp `ea_attach_failed {bot, chart_id, reason}` |
| (EA kendisi) bot politikası | açılışta ve her yanıtta | mod işleme izin vermiyorsa (mod bilinmiyor/`dry`/`locked`, demo modda gerçek hesap, live_ack yok) ya da hesap anahtarı (login\|sunucu\|hesap türü) değiştiyse **tüm bot grafiklerini kapatır**. Köprü EA'nın her başlangıcında mod bilinmediği için geri yüklenen bot grafikleri de kapatılır; yeniden başlatma Telegram onayı ister | `bots_stopped {reason, bots: [...]}` → çekirdek `running/starting` birimleri `stopped` yapar (kill-switch'te olan `killed` kalır), Telegram'a bildirir |

**Bot politikası neden:** bot EA'lar kendi emirlerini köprü EA'nın `ModeAllows` kontrolünden geçmeden açar. Demo modda
hesap gerçeğe dönerse bot gerçek parayla işlem yapabilirdi. Bu bir **sıkılaştırmadır** (MODE koruması gevşemez).
Risk azaltan `CLOSE`/`CLOSE_ALL` için demo-hesap şartı bilerek değiştirilmedi: demo modda gerçek hesapta EA kapatma
komutlarını da reddeder; bu durumda pozisyonlar MT5'ten elle kapatılmalıdır.

**Kontrol komutları** (`GET_BARS`, `LIST_CHARTS`, `DETACH_EA`) salt okunur ya da riski azaltır: çekirdek bunları **her modda**
(dry dahil) gönderir, EA mod korumasını uygulamaz (yalnız `expires_at`). `ATTACH_EA` bir işlem komutudur: demo modda DEMO hesap,
live'da `live_ack` ister; çekirdek dry modda EA botunu hiç başlatmaz.

## Çekirdeğin yaydığı olaylar (köprü, webhook)

| EA olayı | Kit olayı (`emit`) |
|---|---|
| `opened` | `order.opened` (`kind: "market"`) |
| `placed` | `order.opened` (`kind: "pending"`) |
| `pending_filled` | `pending.filled` |
| `closed` | `order.closed` |
| `ack ok=false`, `error`, süre dolumu, ack yok | `order.error` (`reason`: `rejected`, `ea_error`, `expired`, `no_ack`, `mode`, `not_demo_account`, `kill_switch`) |
| (çekirdek) sınır aşımı | `bot.killed {unit, kind, magic, reason}` |
| (çekirdek) strateji istisnası | `strategy.error {strategy, symbol, error, count}` |
