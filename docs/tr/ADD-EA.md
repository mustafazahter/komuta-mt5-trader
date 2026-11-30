[English](../ADD-EA.md) · Türkçe

# Kendi EA'nı bot olarak ekle

> EN: Put your Expert Advisor in `experts/<name>/` with a `bot.yaml`, rebuild (or copy to the persistent disk),
> then `/botbaslat <name>`. The core generates a chart template and the bridge EA opens a chart and applies it.
> Check the template format and ChartApplyTemplate behaviour on the first start (they are yet to be tried on a live terminal).

## 1. Dosya yerleşimi

```
experts/
  benim-botum/
    bot.yaml            zorunlu
    BenimEA.ex5         ya da BenimEA.mq5 (konteynerde derlenir); yardımcı .mqh dosyaları da buraya
    benim.set           isteğe bağlı MT5 ön ayarı: değerleri şablonun girdilerine işlenir (bot.yaml inputs üstün)
```

Örnek yer tutucu: [`experts/ornek/`](../../experts/ornek/) (gerçek EA yok, `enabled: false`).

İki yol:
- **Repoya koy** (fork): imaj `/app/experts`'e kopyalar; yayından sonra kurulur.
- **Kalıcı diske elle yükle:** `/config/mt5-trader/experts/<ad>/` (aynı yapı). Kurulum betiği (repoda
  `deploy/mt5/install-bots.sh`, imajda `/komuta/install-bots.sh`) her MT5 açılışında ikisini de
  `MQL5/Experts/KomutaBots/<ad>/`'a kopyalar; elle: `docker exec <konteyner> /komuta/install-bots.sh`.
  Klasör adı yalnız `A-Z a-z 0-9 _ -` olabilir (betik ve çekirdek aynı kuralı uygular).
  Çekirdek bot tanımlarını açılışta okur: yeni bot için servisi yeniden başlat.

> Lisanslı/satın alınmış `.ex5` dosyalarını **public** repo yerine kalıcı disk yolunda tut.

## 2. `bot.yaml`

```yaml
name: benim-botum            # a-z 0-9 _ - (en çok 32); Telegram'daki ad
ea_file: BenimEA.ex5          # bu klasördeki dosya
symbol: XAUUSD                # varsayılan sembol (/botbaslat ile değişir)
timeframe: H1                 # M1 M5 M15 M30 H1 H4 D1 W1 MN1
magic: 910001                 # EA'nın KENDİ magic numarası
inputs:                       # EA input'ları (şablona yazılır); yalnız tek değer (metin/sayı/true-false),
  MagicNumber: 910001         # satır sonu, '<' ve '>' içeremez
  Lots: 0.01
preset: benim.set             # isteğe bağlı; .set'teki "Ad=değer||..." satırları şablona işlenir, inputs aynı adı ezer
limits:                       # isteğe bağlı; yalnız DAHA DÜŞÜK (üst sınır BOT_* ortam değişkenleri)
  max_lot: 0.05
  max_positions: 2
  daily_loss_percent: 2
description: Kısa açıklama
# enabled: false              # listeden gizler
```

Hatalı bir `bot.yaml` varken servis çalışmaya devam eder; bot `/botlar` altında ⚠️ ile görünür (`mt5.bots` → `errors`).

## 3. Magic seçimi

- Çekirdek botun pozisyonlarını, kapanışlarını ve kill-switch'i **magic'e göre** izler. EA'n emirlerini mutlaka bu magic ile açmalı:
  EA'nın magic girdisini `inputs` içinde aynı değere ayarla.
- Benzersiz olmalı: köprü EA (`EA_MAGIC`, varsayılan 770088), diğer botlar ve stratejiler (`@strategy` magic'i, varsayılan
  800000–899999 aralığından addan türetilir) ile çakışan tanım reddedilir. Botlar için 900000+ önerilir.

## 4. Derleme

`.mq5` verirsen konteyner MetaEditor ile derler; log: `[komuta-bots] benim-botum/BenimEA.mq5 derlendi` ya da
`DERLENEMEDİ` + MetaEditor çıktısı. `.ex5` verirsen olduğu gibi kullanılır (MT5 sürümüne uygun derle).

## 5. Başlat / durdur

```
/botbaslat benim-botum               (sembol ve periyot bot.yaml'dan)
/botbaslat benim-botum XAUUSDm M15
/botdurum benim-botum
/botdurdur benim-botum               grafiği kapatır (pozisyonlar kalır)
/botdurdur benim-botum kapat         + pozisyonlarını kapatır
```

Başlatma: önizleme (EA, sembol, periyot, magic, sınırlar) + Onayla. Ardından köprü EA yeni bir grafik açar
(`ChartOpen`), çekirdeğin ürettiği şablonu `MQL5\Files\kb_bot_<ad>.tpl`'e yazar ve `ChartApplyTemplate(id, "\Files\kb_bot_<ad>.tpl")` uygular.

Durumlar: `starting` (şablon uygulandı, doğrulama bekleniyor — **sınırlar ve kill-switch bu durumda da geçerli**) →
`running`. `ChartApplyTemplate` asenkron çalışır ve EA dosyası yoksa bile `true` dönüp boş grafik bırakabilir; bu yüzden
köprü EA 20 sn içinde grafikte gerçekten EA'nın çalıştığını (`CHART_EXPERT_NAME`) doğrular: olursa `running`, olmazsa
grafiği kapatır ve durum `failed` olur (Telegram'a bildirilir). Çekirdek 60 sn içinde doğrulama göremezse grafiği kapatır.

<a id="ilk-kurulum-kontrolu"></a>

## İlk kurulum kontrolü

Şablon biçimi ve `ChartApplyTemplate` davranışı **henüz canlı bir terminalde denenmedi**; ilk botta kontrol et:

1. `/botbaslat <ad>` → `✅ Tamam`. Servis logunda `[mt5-experts] … bot <ad> attached on chart …` satırı.
2. Uzak ekranda yeni grafikte EA'nın adı ve sağ üstte gülen yüz/şapka simgesi görünmeli. Görünmüyorsa **Uzmanlar** sekmesinde
   EA'nın init satırına ve hata koduna bak.
3. `/botdurum <ad>` → `chart_open` / grafik listede mi.
4. EA girdileri doğru mu: grafikte EA'ya sağ tık → Özellikler → Girdiler.
5. Sorun varsa: MT5'te EA'yı elle bir grafiğe ekle, girdileri ayarla, **Grafikler → Şablon → Şablonu kaydet** ile `.tpl`
   kaydet ve `src/mt5_trader/algo.py` → `build_template()` çıktısıyla karşılaştır (issue aç). Bu arada botu elle
   grafiğe ekle; çekirdek onu magic'e göre izlemeye ve kill-switch'e devam eder (`/botbaslat` gerekmez; `/botdurdur` kendi açtığı grafikleri yönettiği için o grafiği MT5'te elle kapat).

## 6. Test (MT5'siz)

EA simülatörü bot komutlarını taklit eder (`tests/ea_sim.py`: `ATTACH_EA`, `DETACH_EA`, `bot_open(magic)`, `set_profit`):

```python
from conftest import Env, run
from mt5_trader.algo import BotSpec

def test_benim_botum():
    async def go():
        b = BotSpec(name="benim-botum", ea_file="BenimEA.ex5", symbol="XAUUSD", timeframe="H1", magic=910001,
                    folder="benim-botum", limits={"daily_loss_percent": 1})
        e = Env(algo_bots={"benim-botum": b})
        await e.sync()
        first = await e.stack.call("mt5.bot_start", {"name": "benim-botum"})
        await e.run(e.stack.call("mt5.bot_start", {"name": "benim-botum"}, confirm_id=first["confirm_id"]))
        assert e.sim.charts
        p = e.sim.bot_open(910001)
        e.sim.set_profit(p["ticket"], -200)          # %1 sınırını aşar
        await e.sync(3)
        assert e.algo.state["benim-botum"]["state"] == "killed" and not e.sim.positions
    run(go())
```

```bash
.venv/bin/python -m pytest -q
```

## Riskler

- EA kendi emirlerini açar: kill-switch tepki süresi ≈ bir senkron (1 sn) + kapatma süresi; boşluk (gap) ve hızlı piyasada zarar sınırı aşılabilir.
- Çekirdek EA'nın stratejisini bilmez; yalnız sınırları uygular. Önce demo hesapta günlerce dene.
- Yalnız güvendiğin kaynaktan `.ex5` kullan: DLL çağıran EA konteynerde DLL iznine sahiptir (WinINet için açık).
