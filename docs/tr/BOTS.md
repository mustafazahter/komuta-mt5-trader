[English](../BOTS.md) · Türkçe

# Algo trading: EA botları ve Python stratejileri

> EN: Two ways to trade automatically, both behind the same guard (MODE, per-unit magic, max lot, max positions,
> daily loss limit, kill-switch): host your own MT5 Expert Advisor (`experts/<name>/`) or write a Python strategy
> (`strategies/*.py`). Everything starts OFF and needs a Telegram confirmation. Not investment advice.

> ⚠️ **Strateji ve EA kodu GÜVENİLİR kod olmalıdır.** Python stratejileri çekirdekle aynı süreçte çalışır (ortam
> değişkenlerine/sırlara erişir); EA'lar MT5 içinde DLL izniyle çalışır. Başkasından aldığın kodu çalıştırmadan önce oku.

## İki katman — hangisi ne zaman?

| | EA botu (`experts/<ad>/`) | Python stratejisi (`strategies/*.py`) |
|---|---|---|
| Ne | Hazır veya kendi yazdığın MT5 Expert Advisor'ı (`.ex5`/`.mq5`) | `async def on_bar(ctx, bars)` |
| Kim emir açar | EA, MT5 içinde **doğrudan** | çekirdek, köprü EA üzerinden (aynı kuyruk) |
| Emir öncesi kontrol | yok (EA kendi açar); sınırlar **sonradan izlenir**, aşılırsa kill-switch | her emirde: MODE, risk kuralları, strateji sınırları |
| Hız | tick düzeyi | kapanan mum (varsayılan 10 sn'de bir kontrol) |
| Gereken bilgi | MQL5 / hazır EA | Python |
| Dry mod | **yalnız demo/live'da başlar** | emirler kaydedilir, gönderilmez |
| Rehber | [ADD-EA.md](ADD-EA.md) | [WRITE-A-STRATEGY.md](WRITE-A-STRATEGY.md) |

Kısaca: elinde çalışan bir EA varsa birinci; MQL yerine Python tercih ediyorsan veya her emrin çekirdeğin korumasından geçmesini istiyorsan ikinci.

```mermaid
flowchart LR
    TG[Telegram<br/>/botbaslat · /strateji ac] -- "onay düğmesi + sınırlar" --> ALGO
    subgraph Çekirdek
      ALGO[AlgoManager<br/>sınırlar · kill-switch · watchdog]
      STR[strategies/*.py<br/>on_bar] --> Q[(komut kuyruğu<br/>MODE + risk)]
      ALGO --> Q
    end
    Q -- "OPEN · CLOSE_ALL{magic} · ATTACH_EA · DETACH_EA · GET_BARS" --> KB[KomutaBridgeEA]
    KB -- "ChartOpen + ChartApplyTemplate" --> BOT[Senin EA'n<br/>kendi grafiğinde]
    KB -- "pozisyonlar (magic) · kapanışlar · mumlar" --> ALGO
```

## Ortak koruma (aşılamaz)

1. **Onay:** bot/strateji başlatma her zaman Telegram düğmesi ister (`CONFIRM_TRADES=false` olsa bile) ve sınırları gösterir. MCP'de iki adım.
2. **Mod:** `MODE=demo` iken hesap DEMO değilse başlamaz; `live` yalnız `LIVE_ACK=I-ACCEPT-THE-RISK` ile; EA botu `dry`'da başlamaz.
3. **Magic ayrımı:** her bot/strateji kendi magic numarasıyla; köprü EA'nın/elle işlemlerin magic'iyle (`EA_MAGIC`) veya
   birbiriyle çakışan bot **ve** strateji devre dışı bırakılır. Kill-switch kapatma komutu her zaman birimin kendi magic'ini
   taşır; EA magic'siz/0 magic'li ya da köprü magic'ine yönelik kill-switch kapatmasını reddeder (elle açtığın pozisyon kapanmaz).
4. **Sınırlar** (her bot/strateji için; `bot.yaml`/`@strategy(limits=…)` yalnız DAHA DÜŞÜK verebilir):
   | Değişken | Varsayılan | Anlam |
   |---|---|---|
   | `BOT_MAX_LOT` | manifestlerde ve `.env.example`'da `0.1` verilir; verilmezse kod `MAX_LOT`'a döner (asla üstüne çıkmaz) | tek pozisyon azami lot |
   | `BOT_MAX_POSITIONS` | `3` | o magic'in azami açık pozisyonu |
   | `BOT_DAILY_LOSS_PERCENT` | `3` | bugünkü (UTC) gerçekleşen + açık zarar ≥ gün başı bakiyenin %'si |
5. **Kill-switch:** sınır aşılırsa ya da çalışırken mod/hesap koruması bozulursa (ör. demo modda gerçek hesaba geçildi):
   bot grafiği kapatılır / strateji durur, o magic'in pozisyonları kapatılır ve bekleyen emirleri silinir,
   `bot.killed` + `order.error` olayları yayılır, Telegram'a 🛑 bildirimi gider. Durum `killed` olur; yeniden başlatmak yeni onay ister.
   Kapatma başarısız olursa (aracı kurum reddi vb.) o magic'te pozisyon kaldıkça kapatma üstel geri çekilmeyle
   (5, 10, 20 … 300 sn) yeniden denenir ve her denemede Telegram'a bildirilir.
   Koruma `starting` durumundaki botları da kapsar (şablon uygulandı ama doğrulama henüz gelmedi).
6. **Watchdog:** EA sessiz kalırsa botlar **durmuş sayılır**; EA dönünce MT5'in geri yüklediği bot grafikleri kapatılır
   (onaysız yeniden çalışmasın diye). Strateji koşucusu EA bağlı değilken çalışmaz.
7. **EA tarafı bot politikası (sıkılaştırma):** köprü EA, mod işleme izin vermiyorsa ya da hesap/sunucu/hesap türü
   değiştiyse tüm bot grafiklerini kendisi kapatır (`bots_stopped` olayı); köprü EA her başladığında mod henüz bilinmediği
   için geri yüklenen bot grafikleri de kapatılır. En çok 8 bot aynı anda çalışır. Şablon, `bot.yaml`'daki `ea_file` adlı
   EA'yı yüklemeli ve adı "magic" içeren her girdi botun `magic`'ine eşit olmalı (çekirdek ve EA iki kez denetler).
   Kapanışlar pozisyonun kendi magic'iyle yazılır; çekirdek zararı ayrıca ticket→magic eşlemesiyle de birime atfeder.
8. **Strateji hatası** kendi içinde kalır, çekirdek çalışmaya devam eder: hata `strategy.error` olayı + Telegram bildirimi; 3 ardışık hatada strateji durur.
9. **Stop-loss:** her strateji emri `sl=` ister (`BOT_REQUIRE_SL`, varsayılan `true`; yoksa `sl_required` ile
   reddedilir), fiyata `SL_MAX_DISTANCE_PERCENT` (varsayılan 20) içinde olmalı (`sl_invalid`) ve `ctx.modify` SL'yi
   kaldıramaz. EA botları emirlerini MT5 içinde kendisi açar, çekirdek onlara SL
   zorlayamaz: EA'nızın SL koyduğundan emin olun (başlatma önizlemesi de söyler).
10. **Durmuş birimler ve yeniden başlatma:** çalışmayan birim (sizin, mod değişikliğinin ya da yeniden başlatma
    kuralının durdurduğu) asla otomatik öldürülmez ya da kapatılmaz. Açık pozisyonları bir sınırı aşarsa yüksek
    öncelikli uyarı gelir, her `LIMIT_BREACH_REMINDER_MIN` dakikada bir tekrarlanır (varsayılan 60, `0` = yok):
    pozisyonları kapatın (panel/Telegram) ya da birimi yeniden başlatın. Yeniden başlatmadan sonra ilk EA senkronu tek bir
    rapor gönderir (pozisyonlu birimler, kapalıyken kapanan pozisyonlar, geç GÖNDERİLMEYEN süresi dolmuş komutlar);
    yeniden denenen bir kill-switch kapatması denemeye devam eder.

Not: EA botunun emirleri MT5 içinde açılır; çekirdek onları **önceden** durduramaz. Koruma, her senkronda (≈1 sn)
pozisyonları izleyip sınırı aşınca kill-switch'tir. Kendi EA'nın da kendi risk ayarları olsun.

## Telegram

| Komut | Ne |
|---|---|
| `/botlar` | tüm botlar/stratejiler: durum, magic, pozisyon, bugünkü K/Z, tanım hataları |
| `/botbaslat <ad> [sembol] [tf]` | EA botunu başlat (onay + sınırlar) |
| `/botdurdur <ad> [kapat]` | grafiği kapat; `kapat` ile pozisyonlarını da kapat |
| `/botdurum [ad]` | ayrıntı: sınırlar, zarar sınırı tutarı, EA bağlantısı |
| `/otoislem` | MT5 AutoTrading durumu (yalnız rapor; uzak ekrandaki düğmeyle açıp kapat) |
| `/strateji liste\|durum\|ac <ad>\|kapat <ad>` | Python stratejileri |

Araçlar (köprü/MCP): `mt5.bots`, `mt5.bot_status`, `mt5.bot_start`, `mt5.bot_stop`, `mt5.strategies`,
`mt5.strategy_start`, `mt5.strategy_stop`, `mt5.autotrading`. Olaylar: `bot.killed`, `strategy.error`.

## AutoTrading

Konteyner açılışta terminalin "Algo Trading" düğmesini `common.ini` (`[Experts] Enabled=1`,
`deploy/mt5/mt5-settings.py`) ve başlangıç ayarıyla (`AllowLiveTrading=1`) açar. `/otoislem` kapalı derse uzak ekrandan
düğmeye bas. Bot şablonu `expertmode=5` ile EA'ya algo izni verir (ilk kurulumda doğrula, bkz. ADD-EA.md).

## İlk kurulumda doğrula

- Şablon (`.tpl`) biçimi ve `ChartApplyTemplate`'in `\Files\` yolundan yükleme davranışı henüz canlı MT5'te denenmedi.
  İlk kurulumda kontrol et: [ADD-EA.md → İlk kurulum kontrolü](ADD-EA.md#ilk-kurulum-kontrolu).
- KomutaBridgeEA'nın yeni komutları (ATTACH_EA, DETACH_EA, LIST_CHARTS, GET_BARS) EA simülatörüyle test edildi; ilk kurulumda
  derlendiklerini doğrula (konteyner logunda `metaeditor: … Result: 0 errors`).
