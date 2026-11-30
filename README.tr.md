<div align="center">

<img src="assets/komuta-stack-banner.svg" alt="Komuta Stack" width="100%">

# 📈 mt5-trader

**Wine üzerinde MetaTrader 5, uzak ekranıyla; tek bir `komuta.yaml` ile [Komuta](https://komuta.io/tr)'da.**
Üstüne isteğe bağlı katmanlar: yönetim paneli, Telegram komut botu (Türkçe komutlar, düğmeli onay) ve köprü (MCP, webhook). Demo-öncelikli güvenlik. Kural tabanlı, kontrol sende.

[![Komuta Stack](https://img.shields.io/badge/Komuta-Stack-0A7EA4)](https://komuta.io/tr/docs/stacks/stacks)
[![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![MetaTrader 5](https://img.shields.io/badge/MetaTrader-5-1F6FEB)](mt5/KomutaBridgeEA.mq5)
[![MCP](https://img.shields.io/badge/MCP-Streamable%20HTTP-6E56CF)](docs/tr/BRIDGES.md)
[![Default: DEMO](https://img.shields.io/badge/default-DEMO-brightgreen)](docs/tr/SAFETY.md)
[![Tests](https://img.shields.io/badge/tests-pytest-success)](tests/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[English](README.md) · Türkçe · [Kurulum](docs/tr/SETUP.md) · [Komutlar](docs/tr/COMMANDS.md) · [Güvenlik kuralları](docs/tr/SAFETY.md) · [Güvenlik](docs/tr/SECURITY.md) · [Köprüler](docs/tr/BRIDGES.md) · [Kanallar](docs/tr/CHANNELS.md) · [EA protokolü](docs/tr/EA-PROTOCOL.md) · [SSS](docs/tr/FAQ.md)

</div>

---

> ⚠️ **Risk uyarısı ve sorumluluk reddi.**
> - **Bu bir geliştirme ortamıdır, bitmiş bir işlem ürünü değildir.** Olduğu gibi, hiçbir garanti olmadan paylaşılır ([LICENSE](LICENSE)).
> - **Her şeyi kendin test et.** Önce demo hesapta, yeniden başlatmaları, uyarıları ve kullanacağın her emir türünü görecek kadar uzun çalıştır. Gerçek MT5/Wine davranışı uçtan uca doğrulanmadı.
> - **Sorumluluk kabul edilmez.** Bu reponun yazarları ve katkıcıları, kullanımından doğan hiçbir kayıptan, kaçan işlemden, yanlış emirden, kesintiden veya başka bir zarardan sorumlu değildir. Açılan her işlem senin kararın ve senin sorumluluğundur.
> - **Yatırım tavsiyesi değildir.** Örnek strateji dahil buradaki hiçbir şey öneri değildir. Otomatik işlem gerçek hesapta para kaybettirebilir.
> - Varsayılan kurulum yalnız **DEMO** hesapta işlem yapar; canlıya geçmek bilinçli iki ayar ister. Önce [docs/tr/SAFETY.md](docs/tr/SAFETY.md) sayfasını oku.

## İçindekiler

- [Nedir?](#nedir)
- [Mimari](#mimari)
- [5 dakikada kur](#5-dakikada-kur)
- [Telegram'da nasıl görünür](#telegramda-nasıl-görünür)
- [Algo trading](#algo-trading)
- [Seçenekler](#seçenekler)
- [Yönetim arayüzü](#yönetim-arayüzü)
- [Güvenlik kuralları](#güvenlik-kuralları)
- [Güvenlik](#güvenlik)
- [Geliştirici alanı](#geliştirici-alanı)
- [Köprüler: MCP, ai-bot, n8n](#köprüler-mcp-ai-bot-n8n)
- [Bilmekte fayda var](#bilmekte-fayda-var)
- [SSS](#sss)
- [Lisans](#lisans)

## Nedir?

Tek bir Komuta servisi: içinde Wine üzerinde **uzak ekranlı MetaTrader 5** (çekirdek budur: hesabına tarayıcıdan girersin),
MT5'e bağlı **KomutaBridgeEA** ve Python **çekirdeği**. Üstünde hepsi isteğe bağlı:
**yönetim paneli** (`/ui`), **Telegram botu** ve **köprü** (HTTP, MCP, webhook).
Botla: Telegram'dan `/al altin lot 0.02 sl 1990` yazarsın, bot önizlemeyi **Onayla / İptal** düğmeleriyle gösterir, onaylayınca
EA emri MT5'te açar ve sonucu bildirir. Aynı işlemler köprü (HTTP), MCP (Claude) ve diğer stack'ler için araçtır (`mt5.buy` …)
ve panelde eylemdir ([Yönetim arayüzü](#yönetim-arayüzü)). Başka bir sohbet kanalı: [docs/tr/CHANNELS.md](docs/tr/CHANNELS.md).

| Özellik | Kısaca |
|---|---|
| 💬 Türkçe komutlar | `/al`, `/sat`, `/kapat 50%`, `/sl`, `/tp`, `/be`, `/iptal`, `/pozisyonlar`, `/bakiye`, `/fiyat`, `/risk`, `/mod` |
| 🎯 Akıllı emir | çıplak sayı = fiyat; limit/stop otomatik; lot veya `risk 1%` + SL'den lot hesabı; takma adlar (`altin`) |
| ✅ Onay | para hareketi yapan her şey önizleme + tek kullanımlık onay (Telegram düğmesi, MCP iki adım) |
| 🛡️ Mod korumaları | `demo` (yalnız DEMO hesap), `dry` (gönderim yok), `live` (yalnız `LIVE_ACK` ile) — çekirdek **ve** EA uygular |
| 🖥️ Uzak ekran | MT5 tarayıcında (noVNC): varsayılan manifestte kendi portunda, panel manifestinde yayınlanan tek portta `/ui/vnc/` üzerinden |
| 🧭 Yönetim paneli | isteğe bağlı `/ui`: canlı hesap, pozisyonlar, botlar, kurulum sihirbazı ve her Telegram eylemi ([aşağıda](#yönetim-arayüzü)) |
| 🔌 Köprü + MCP | kit protokolü v1: `/bridge/*`, `/mcp`, `/hook/*`; varsayılan **kapalı** |
| 📣 Olaylar | `order.opened`, `order.closed`, `order.error`, `pending.filled` → imzalı webhook (n8n) |
| 🧩 Plugin | `plugins/*.py`: kendi aracın, komutun, risk kuralın |
| 🔧 Çözülmüş MT5 sorunları | Wine 11.21 + Win11 kaydı, Exness sunucu listesi, WinINet yedeği, EA bekçisi (tradegram'dan) |

## Mimari

```mermaid
flowchart LR
    U[Sen<br/>Telegram] -- "/al altin sl 1990" --> BOT
    subgraph S["Komuta servisi (tek imaj, dz-premium)"]
        direction LR
        BOT[Telegram botu<br/>onay düğmeleri] --> CORE
        BR[Köprü / MCP / hook<br/>:8081 · varsayılan kapalı] --> CORE
        CORE[(mt5_trader çekirdeği<br/>kuyruk · mod korumaları · SQLite)]
        EAL[EA dinleyicisi<br/>127.0.0.1:8080 /ea/sync] --> CORE
        subgraph W[Wine]
            MT5[MetaTrader 5] --- EA[KomutaBridgeEA]
        end
        EA -- "her saniye senkron<br/>X-EA-Token" --> EAL
        VNC[noVNC :3000 ya da /ui/vnc/<br/>Komuta girişi + şifre] --- MT5
    end
    MT5 <--> BRK[(Aracı kurum<br/>ör. Exness)]
    CORE -- "imzalı webhook" --> N8N[n8n / başka sistem]
    CL[Claude / ai-bot] -. "köprü açıksa" .-> BR
```

Akış: komut → çekirdek doğrular (mod, risk, SL/TP tarafı, lot) → önizleme + onay → kuyruk → EA bir sonraki senkronda alır,
uygular, `ack` + `opened` olaylarını yollar → bot sonucu yazar, olay webhook'a gider. Ayrıntı: [EA-PROTOCOL.md](docs/tr/EA-PROTOCOL.md).

## 5 dakikada kur

### A) Komuta'da (önerilen)

1. Repoyu **fork'la** (`komuta.yaml`'daki repo adresi bir yer tutucudur; konsol repoyu Git bağlantının listesinden seçtirir).
2. `console.komuta.io/stacks/new` → **Kaynak** → **komuta.yaml** → dosyayı yapıştır (ya da yükle) → **Plan oluştur**.
3. Yer tutucuları elle doldurman **gerekmez**: plan oluşmadan önce konsol bir pencere açıp YAML'ın açık bıraktığı değerleri
   sorar (**proje**, **Git bağlantısı** ve o bağlantının repo listesinden **repo**) ve cevaplarını YAML'a yazar. Plan
   onaylanana kadar hiçbir şey çalışmaz. `komuta.yaml`'ı önceden elle doldurmak yine mümkündür ve isteğe bağlıdır.
4. Secret'ları gir: `bot-token` (BotFather), `vnc-password`, `allowed-chat-ids` (bilmiyorsan sonra `/id` ile öğren).
5. **Yayınla.** İlk açılışta MT5 kurulur (birkaç dakika).
6. Servis adresini aç (uzak ekran) → MT5'te **demo** hesabına gir → Telegram'da `/mod` yaz: `EA: bağlı`.

Komuta tarafı: [hızlı başlangıç](https://komuta.io/tr/docs/getting-started/quick-start) · [Stack'ler](https://komuta.io/tr/docs/stacks/stacks) · [komuta.yaml referansı](https://komuta.io/tr/docs/stacks/stack-manifest-reference).

**"Komuta'ya kur" bağlantısı (public repo için).** Konsol, herkese açık bir GitHub dosyasından şablon açabilir
(en çok 1 MiB; bağlantı yalnız dosyayı önceden yükler, onayın olmadan hiçbir şey çalışmaz):

```
https://console.komuta.io/stacks/new?template=https://github.com/mustafazahter/komuta-mt5-trader/blob/main/komuta.yaml
```

Bu repo özel (private) olduğu sürece yukarıdaki yapıştırma akışıyla kur.

> **Yeniden dağıtmadan önce MT5 düzenini kaydet:** **File → Profiles → Save As…** ve **Template → Save Template…**
> ile kaydettiğin grafikler, göstergeler ve çizimler geri gelir (ayrıntı: [docs/tr/SETUP.md](docs/tr/SETUP.md)).

> **Hesap bilgilerini uygulamak:** MT5 hesabı yalnızca açılırken okur. Panelde kaydettikten sonra üst çubuktaki **MT5'i yeniden
> başlat** düğmesine basın: onay penceresi nelerin yarıda kalacağını listeler (EA 1-3 dakika bağlı olmaz, EA botları ve
> stratejiler durur, açık pozisyon ve emirler KAPANMAZ, aracı kurumda kalır).

> **EA grafiğini açık tutun:** diğerlerinin üstüne açılan XAUUSD grafiği hesap bağlanana kadar boş görünür;
> KomutaBridgeEA orada çalışır. Grafik kapanırsa bekçi yaklaşık 4 dakika sonra MT5'i yeniden başlatır ve grafik yeniden açılır;
> emirler grafik geri gelince sürer.

> **MT5'te hesaba giriş:** uzak ekranda **File → Login to Trade Account** menüsünü kullanın (hesap numarası, şifre, sunucu).
> (**File → Open an Account** yeni hesap açmak içindir.) Ya da uzak ekranı atlayın: hesabı panelde
> (Hesap ve bağlantı) yazın ve **Hesaba otomatik gir** anahtarını açın.

Adım adım, ekran ve sorun giderme: [docs/tr/SETUP.md](docs/tr/SETUP.md). MCP ile kurulum: `.claude/skills/deploy-to-komuta`.

### B) Yerelde docker compose

```bash
scripts/setup.sh            # .env'i sorarak oluşturur, sırları yerelde üretir, hiçbir şey göndermez
docker compose up --build   # uzak ekran http://127.0.0.1:3000 · köprü http://127.0.0.1:8081
```

### C) Yalnız çekirdek (MT5'siz deneme)

```bash
uv venv --python 3.12 && uv pip install --python .venv/bin/python -e ".[dev]"
MODE=dry EA_TOKEN=yerel-ea-token-123 BRIDGE_TOKEN=yerel-kopru-token-123 .venv/bin/python -m mt5_trader.main
.venv/bin/python tests/ea_sim.py --url http://127.0.0.1:8080/ea/sync --token yerel-ea-token-123   # ikinci terminal
curl -s 127.0.0.1:8081/health
```

## Telegram'da nasıl görünür

```
Sen:  /al altin lot 0.02 sl 1990 tp 2050
Bot:  ⚠️ Onay gerekli / Confirmation required: mt5.buy
      AL / BUY XAUUSD 0.02 lot — piyasa / market
      Yaklaşık giriş / approx. entry: 2000.3
      SL: 1990
      TP: 2050
      Mod / mode: demo
      [ ✅ Onayla / Confirm ]  [ ❌ İptal / Cancel ]
Sen:  (Onayla)
Bot:  ✅ Açıldı (pozisyon) #100001 XAUUSD 0.02 lot @ 2000.3

Sen:  /al 1995
Bot:  … BUY XAUUSD 0.01 lot — limit (bekleyen)  Fiyat: 1995 …
```

Tüm komutlar, örnekler ve hata mesajları: [docs/tr/COMMANDS.md](docs/tr/COMMANDS.md).

## Algo trading

MT5'in algo trading özelliğini Telegram'dan yönet. İki katman, ikisi de aynı korumanın arkasında:

| | EA botu | Python stratejisi |
|---|---|---|
| Nereye | `experts/<ad>/` (`.ex5`/`.mq5` + `bot.yaml`) | `strategies/*.py` (`@strategy` + `async def on_bar`) |
| Başlat | `/botbaslat <ad> [sembol] [tf]` | `/strateji ac <ad>` |
| Nasıl çalışır | köprü EA yeni grafik açar, şablonla EA'nı yükler | çekirdek mumları ister (`GET_BARS`), emirler aynı kuyruktan |

- **Başlatma her zaman onay düğmesi** ister ve sınırları gösterir; `MODE=demo`'da yalnız DEMO hesap, live için `LIVE_ACK`.
- Her bot/strateji **kendi magic**'iyle; sınırlar: azami lot, azami açık pozisyon, günlük zarar (`BOT_*`; `bot.yaml` aşamaz).
- **Kill-switch:** sınır aşılınca bot durur, o magic'in pozisyonları kapanır, `bot.killed` + Telegram 🛑. EA sessiz kalırsa botlar durmuş sayılır.
- Diğer komutlar: `/botlar`, `/botdurdur`, `/botdurum`, `/otoislem`, `/strateji liste|kapat|durum`.
- Örnekler: [`experts/ornek/`](experts/ornek/) (yer tutucu, EA dosyası yok), [`strategies/ornek_ma_cross.py`](strategies/ornek_ma_cross.py) (kapalı; **yatırım tavsiyesi değildir**).
- Rehberler: [BOTS.md](docs/tr/BOTS.md) · [ADD-EA.md](docs/tr/ADD-EA.md) · [WRITE-A-STRATEGY.md](docs/tr/WRITE-A-STRATEGY.md).

> **İlk kurulumda doğrula:** bot şablonu (`.tpl`) biçimi ve `ChartApplyTemplate` davranışı henüz canlı MT5'te denenmedi;
> demo hesapta [ADD-EA → İlk kurulum kontrolü](docs/tr/ADD-EA.md#ilk-kurulum-kontrolu) adımlarıyla kontrol et.

## Seçenekler

| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `MODE` | `demo` | `demo` / `dry` / `live` |
| `LIVE_ACK` | — | canlı için birebir `I-ACCEPT-THE-RISK` |
| `CONFIRM_TRADES` | `true` | Telegram onay düğmesi |
| `DEFAULT_SYMBOL` | `XAUUSD` | Exness'te genelde `XAUUSDm` |
| `SYMBOL_ALIASES` | `altin=XAUUSD,gold=XAUUSD` | takma adlar |
| `DEFAULT_LOT` / `MAX_LOT` | `0.01` / `1` | lot varsayılanı ve üst sınırı |
| `MAX_RISK_PERCENT` | `2` | SL'de bakiyenin en fazla yüzdesi |
| `HTTP_HOST` / `HTTP_PORT` | `127.0.0.1` / `8081` | köprü + MCP |
| `EA_PORT` | `8080` | EA dinleyicisi (her zaman 127.0.0.1) |
| `BROKER_SERVERS` | `auto` | aracı kurumun MT5 sunucu listesini bir kez içe aktar: `auto` (giriş sunucusundan), kurum anahtarı (`exness`, `xm`, …) ya da `0` |
| `MT5_LOGIN` / `MT5_PASSWORD` / `MT5_SERVER` | — | isteğe bağlı otomatik giriş (şifre Secret ile) |
| `WEBHOOKS_OUT_URL` / `_SECRET` | — | olay webhook'u |
| `CMD_TTL_S` | `30` | gönderilemeyen komutun ömrü |
| `BOT_MAX_LOT` / `BOT_MAX_POSITIONS` / `BOT_DAILY_LOSS_PERCENT` | `0.1` (manifestlerde ve `.env.example`'da verilir; verilmezse `MAX_LOT`) / `3` / `3` | bot ve strateji üst sınırları ([SAFETY](docs/tr/SAFETY.md)) |
| `STRATEGY_POLL_S` | `10` | strateji mum kontrol aralığı |

| Manifest | Ne zaman | Aylık (yaklaşık) |
|---|---|---|
| [`komuta.yaml`](komuta.yaml) | varsayılan: Telegram + uzak ekran, köprü kapalı | dz-premium ~36 USD + disk `Small` (10 GB) |
| [`examples/komuta-kopru-acik.yaml`](examples/komuta-kopru-acik.yaml) | MCP / ai-bot / n8n araç çağıracaksa (yalnız köprü portu yayınlanır, uzak ekran yok: önce varsayılanla kurup MT5'e gir, sonra bunu uygula) | aynı |
| [`examples/komuta-n8n-ile.yaml`](examples/komuta-n8n-ile.yaml) | olayları n8n'e göndermek | aynı |
| [`examples/komuta-arayuz.yaml`](examples/komuta-arayuz.yaml) | yönetim paneli yayınlanır (köprü/panel portu birincil; uzak ekran panelde `/ui/vnc/` altından sunulur) | aynı |
| [`examples/komuta-ai-bot-ile-kopru.yaml`](examples/komuta-ai-bot-ile-kopru.yaml) | ai-bot tarafı (ayrı stack) | + dz-dev ~9 USD |
| `deploy/combined/Dockerfile` | ai-bot ile tek servis ([COMBINED.md](docs/tr/COMBINED.md)) | dz-premium ~36 USD |

Depolama: `/config` diskinde SQLite (yerleşik, ek bir şey gerekmez).

## Yönetim arayüzü

İmajın çekirdeği uzak ekranlı MetaTrader 5'tir; panel, Telegram botu ve köprü isteğe bağlı katmanlardır. Panel köprü
portunda `/ui` altındadır: büyük mod rozeti, hesap ve EA bağlantısı, canlı pozisyon/emir tabloları (sahip etiketi
magic'ten), botlar ve kullanım çubukları, komut kuyruğu, ayarlar, kurulum rehberi ve günlük. Açık/koyu tema, mobil uyumlu,
derleme adımı ve dış istek yok.

Panelde bugün olanlar (ayrıntı [docs/tr/ADMIN-UI.md](docs/tr/ADMIN-UI.md)):

- **İlk açılış sihirbazı:** dil, panel erişimi, Telegram, MT5 hesabı; ortamdan gelen değerler dolu ve maskeli görünür ([§1](docs/tr/ADMIN-UI.md#1-ekranlar)).
- **TR / EN anahtarı** üst çubukta, tarayıcıda ve sunucuda hatırlanır ([§1](docs/tr/ADMIN-UI.md#1-ekranlar)).
- **"VNC aç" düğmesi** (İngilizcede "Open remote screen") MT5 ekranını yayınlanan tek portta `/ui/vnc/` üzerinden açar; `VNC_PROXY_ENABLED=true` ister, tek kullanımlık 30 sn anahtar ([§3](docs/tr/ADMIN-UI.md#panel-üzerinden-uzak-ekran-uivnc)).
- **Hesap ve bağlantı sayfası:** geçerli ve açılış modu, maskeli hesap, EA bağlantısı, uzak ekran durumu, 4 adımlı liste ([§1](docs/tr/ADMIN-UI.md#1-ekranlar)).
- **Her Telegram komutu panelde de eylemdir:** sabit kayıt üzerinden, iki adımlı onay, canlı modda yazılı ifade ([§2a](docs/tr/ADMIN-UI.md#2a-eylem-kaydı-telegram-eşdeğerliği)).
- **Çalışma anı mod değiştirme** panelden ve Telegram `/mod` ile: seçim kaydedilir ve yeniden başlatmada geri yüklenir (canlı yalnız aynı hesap için), canlı ifadesi, her mod değişiminde çalışan birimler durur ([§2b](docs/tr/ADMIN-UI.md#2b-mod-değiştirme-modeset)).
- **Ayrı demo ve canlı MT5 hesabı** (isteğe bağlı profiller): mod değişince MT5 o hesapla yeniden başlar; canlı ancak canlı hesap görününce etkin olur, açık pozisyonlar açık onay ister ([§2b-1](docs/tr/ADMIN-UI.md#2b-1-hesap-profilleri-ayrı-demo-ve-canlı-mt5-hesabı)).
- **İskelet yükleyiciler ve yumuşak sayfa geçişleri**, hareket azaltma açıkken kapalı ([§1](docs/tr/ADMIN-UI.md#1-ekranlar)).

- **Yapabildikleri:** bir Telegram komutunun yapabildiği her şey (emir açma, SL/TP, kapatma / kısmi kapatma / tümünü
  kapatma, iptal, başa baş, bot ve strateji başlatma/durdurma) sabit bir eylem kaydıyla: önce önizleme, sonra kullanıcıya ve
  parametrelere bağlı tek kullanımlık onay (canlı modda ayrıca `XAUUSD BUY 0.01` gibi bir ifade yazılır), hep çekirdeğin
  mod/hesap/sınır/kill-switch korumalarından geçer. Yalnız `DEFAULT_SYMBOL`, `DEFAULT_LOT`, `SYMBOL_ALIASES` düzenlenir.
  Modu (dry/demo/live) çalışma anında `mode.set` eylemiyle değiştirebilir: iki adım, live için `LIVE I-ACCEPT-THE-RISK`
  yazılır + ön koşullar; seçim yeniden başlatmadan sağ çıkar (kayıtlı live yalnız aynı MT5 hesabı için).
- **Asla:** `MODE`/`LIVE_ACK`'i ortama yazma, `CONFIRM_TRADES`'i kapatma, sınır yükseltme, serbest araç çağırma, sırrı
  gösterme (yalnız `…son4`).
- **Kimlik:** varsayılan `UI_AUTH=auto` (kenar Komuta kimliğini iletiyorsa o, yoksa panel şifresi: ilk kurulum günlükteki tek kullanımlık kurulum koduyla, "Parolamı unuttum" günlüğe yeni kod yazar, ya da `UI_PASSWORD`; `UI_FORCE_PROTECTION=1` önerilir). `UI_AUTH=komuta` (yalnız kimlik) ve `UI_AUTH=password` (yalnız şifre) kullanılabilir.
- **Erişim:** varsayılan manifest köprüyü, onunla birlikte arayüzü de özel tutar. Arayüzü yayınlamak için
  [`examples/komuta-arayuz.yaml`](examples/komuta-arayuz.yaml) (noVNC'nin kendi portu yayınlanmaz; uzak ekran panelde `/ui/vnc/` altından sunulur, yukarıya bak).

```bash
MODE=dry UI_AUTH=password UI_PASSWORD=<8+ karakter> EA_TOKEN=<8+ karakter> DATA_DIR=/tmp/mt5-ui .venv/bin/python -m mt5_trader.main
# tarayıcı: http://127.0.0.1:8081/ui/
```

Ekranlar, güvenlik modeli ve ödünleşimler: [docs/tr/ADMIN-UI.md](docs/tr/ADMIN-UI.md).

> **NOT: `UI_ALLOWED_HOSTS`.** Panel yayınlanınca bir bant görebilirsin: "Kimlik doğrulamayı sıkılaştırmak için `UI_ALLOWED_HOSTS` ayarlayın."
> Değişken yokken Komuta kimlik jetonunun hedef kitlesi (`aud`) isteğin `Host` başlığına göre kontrol edilir; bu başlığı istemci
> değiştirebilir. Değişkenle yalnız senin host'ların kabul edilir. Bant bilgilendiricidir: her şey olduğu gibi çalışır. Bir kez gösterilir
> ve o tarayıcıda kalıcı gizleyen **Tekrar gösterme / Don't show again** düğmesi vardır (`localStorage` anahtarı
> `mt5ui.hide.config-banner`). Kalıcı olarak kaldırmak için `UI_ALLOWED_HOSTS`'a public host(ları) virgülle yaz (örneğin
> platform adresi + özel alan adı). Sade bir çalışma anı ortam değişikliğidir (servisi yeniden başlat).
>
> **`examples/komuta-arayuz.yaml`'ı kurarken:** konsol `servis-host` diye sorar (`UI_ALLOWED_HOSTS` değeri). Servisin host'u
> ilk dağıtımda atanır; bu yüzden **boş bırak** (yer tutucu metin olduğu gibi kalır), ilk dağıtımdan sonra Komuta'da
> servisin ayarlarından `UI_ALLOWED_HOSTS`'u gerçek host ile değiştir.

## Güvenlik kuralları

Sistem paranızı kısaca nasıl korur (tam kural tablosu, "şu olursa ne olur…" senaryoları ve akılda tutulacak sınırlar:
[docs/tr/SAFETY.md](docs/tr/SAFETY.md)):

- **Elle verdiğiniz emirler sizindir** (panel, Telegram, uzak ekran), stop loss'lu ya da stop loss'suz; sistem
  otomasyona ve hatalara karşı korur.
- **Varsayılan demo:** `live`, ortamda `LIVE_ACK` ya da `LIVE I-ACCEPT-THE-RISK` ifadesi ve ön koşullarla iki adımlı
  bir çalışma anı geçişi ister; yalnız panelden ya da Telegram'dan, asla köprüden, MCP'den ya da bir araçtan.
- **Hiçbir şey tek adımda para hareket ettirmez:** panel kimlikleri tek kullanımlık, 60 sn, kullanıcı + eylem + parametrelere bağlı; MCP her zaman iki adım.
- **Otomasyon stop loss taşımak zorundadır** (`BOT_REQUIRE_SL`, `BRIDGE_REQUIRE_SL`); birimlerin tavanları ve kill-switch'i vardır.
- **Mod değişimi birimleri durdurur** ama pozisyonları asla kapatmaz, bekleyen emirleri iptal etmez.
- **Çökmeden sonra** hiçbir şey geç gönderilmez, durmuş birimler asla otomatik kapatılmaz ve tek bir yeniden başlatma raporu gelir.
- **Sınırlar yalnız EA senkronlarında kontrol edilir**, aracı kurum stop'u boşlukla geçebilir ve uzak ekrandan elle
  yapılan işlemler sisteme görünmez. Gerçek bir stop loss kullanın ve önce demoda deneyin.

## Güvenlik

- **Demo öncelikli:** `MODE=demo`'da gerçek hesap → her işlem reddedilir (çekirdek ve EA). `live` yalnız `LIVE_ACK` ile; `dry`'da EA'ya hiçbir şey gitmez.
- **Onaysız para hareketi yok:** Telegram düğmesi, MCP'de zorunlu iki adım, tek kullanımlık argümana bağlı `confirm_id`.
- **Kapalı kapılar:** köprü/MCP varsayılan yalnız konteyner içinde; `/ea/sync` yalnız 127.0.0.1 (köprü portunda 404, testli).
- **Uzak ekran:** Komuta girişi + VNC şifresi. Klasik VNC şifresinin yalnız **ilk 8 karakteri** geçerlidir; bu yüzden
  köprüyü açan manifest uzak ekranı hiç yayınlamaz. Panelin arkasında (`/ui/vnc/`, `VNC_PROXY_ENABLED=true`) panel girişi, tek kullanımlık 30 sn anahtar ve `Origin` kontrolü eklenir.
- **Sırlar** yalnız Komuta Secret'ı; repoda, manifestte, logda değer yok. Sır taraması: `stack-spec/tools/validate_stack.py`.
- **Yönetim arayüzü** yalnız sabit, iki adımlı bir eylem kaydıyla işlem yapar (canlı modda yazılı ifade) ve sınırları değiştiremez; mod yalnız panelin `mode.set` eylemi ya da Telegram `/mod dry|demo|live` ile değişir (iki adım, canlı için `LIVE I-ACCEPT-THE-RISK` ifadesi + ön koşullar, hesap korumasıyla kaydedilir ve geri yüklenir), asla köprü, MCP ya da bir araçla; kimliksiz kapalı, yazma uçları CSRF'li ([docs/tr/ADMIN-UI.md](docs/tr/ADMIN-UI.md)).
- Ayrıntı ve köprüyü açmanın bedeli: [docs/tr/SECURITY.md](docs/tr/SECURITY.md), [docs/tr/BRIDGES.md](docs/tr/BRIDGES.md).

## Geliştirici alanı

`plugins/*.py` açılışta yüklenir: `@tool` (köprü/MCP aracı), `@command` (Telegram), `register_rule` (risk kuralı).
Örnekler: [`plugins/ornek_arac.py`](plugins/ornek_arac.py), [`plugins/ornek_komut.py`](plugins/ornek_komut.py).

```bash
.venv/bin/python -m pytest -q                                      # EA simülatörüyle uçtan uca
.venv/bin/python -m stack_kit tools --module mt5_trader.kit_module # tüm araçlar
```

Claude Code becerileri (`.claude/skills/`): `add-mt5-command`, `add-order-type`, `add-risk-rule`, `ea-protocol-change`, `add-ea-bot`, `add-python-strategy`, `add-channel` (Telegram dışı kanal: [docs/tr/CHANNELS.md](docs/tr/CHANNELS.md))
ve ortak `add-tool`, `add-hook`, `add-bridge`, `emit-event`, `add-mcp-client`, `deploy-to-komuta`, `validate-stack`.
Rehber: [docs/tr/DEVELOPER.md](docs/tr/DEVELOPER.md). Birleşik servis için dışa açık fonksiyon: `mt5_trader.setup(stack, bot=None)`.

## Köprüler: MCP, ai-bot, n8n

- **Claude / MCP:** `POST /mcp` (Bearer token), araçlar `mt5_buy`, `mt5_positions` …; işlem araçları iki adımlı.
- **ai-bot:** ayrı stack (`valueFrom.service`, hedef public olmalı) ya da tek serviste `BRIDGE_MT5_URL=local`.
- **n8n:** olaylar `WEBHOOKS_OUT_URL`'e imzalı; araç çağırmak için köprü açık olmalı.

Ayrıntı: [docs/tr/BRIDGES.md](docs/tr/BRIDGES.md) · [docs/tr/COMBINED.md](docs/tr/COMBINED.md) · Komuta: [MCP kurulumu](https://komuta.io/tr/docs/mcp/mcp-setup).

### MCP ile işlem açma ve kapatma

Yapay zekâ ajanı burada işlem masanıza dönüşür: Claude'u (ya da herhangi bir MCP istemcisini) bağlayın, pozisyonları
düz cümlelerle açın, düzenleyin ve kapatın; bir strateji fikrini önce EA yazmadan, dakikalar içinde demo hesapta
deneyin ve düşündüğünüz hızda geliştirin. Güvenlik rayları hep açık kalır: her emir önce önizlenir, ikinci bir onaylı
çağrı ister, zarar durdur taşır ve lot ile risk sınırlarınıza göre denetlenir.

Herhangi bir MCP istemcisi (Claude Code, Claude Desktop, kendi betiğiniz) `POST /mcp` üzerinden
`Authorization: Bearer $BRIDGE_TOKEN` ile işlem açıp kapatabilir. Token doğrudan panelden gelir: **Hesap ve bağlantı → Yapay
zekâ ajanı (MCP)** → *Token üret* (bir kez gösterilir); aynı kart Claude Code için hazır hızlı bağlantı prompt'unu da kopyalar,
ortam değişkeni düzenlemek gerekmez. Para hareket ettiren her araç iki çağrı ister: ilk
çağrı yalnız önizleme ve tek kullanımlık `_confirm_id` (120 sn) döner; aynı argümanlar + bu kimlikle yapılan ikinci çağrı
işlemi yürütür. Otomatik çağıranlar `sl` göndermek zorunda (`BRIDGE_REQUIRE_SL`); `MAX_RISK_PERCENT` / `MAX_LOT`
önizlemede denetlenir.

```bash
U=https://<servis-adresi>
H=(-H "Authorization: Bearer $BRIDGE_TOKEN" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream')
# 1) hesap ve mod (test ederken trade_mode demo olmalı)
curl -s -X POST $U/mcp "${H[@]}" -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"mt5_account","arguments":{}}}'
# 2) aç: ilk çağrı yalnız önizleme -> "CONFIRMATION REQUIRED" + _confirm_id
curl -s -X POST $U/mcp "${H[@]}" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"mt5_buy","arguments":{"symbol":"XAUUSD","volume":0.01,"sl":3612}}}'
#    yürüt: aynı argümanlar + önizlemedeki _confirm_id
curl -s -X POST $U/mcp "${H[@]}" -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"mt5_buy","arguments":{"symbol":"XAUUSD","volume":0.01,"sl":3612,"_confirm_id":"cf_..."}}}'
# 3) ticket ile kapat (ticket'ları mt5_positions listeler), yine önizleme + _confirm_id
curl -s -X POST $U/mcp "${H[@]}" -d '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"mt5_close","arguments":{"ticket":123456789}}}'
```

Diğer işlem araçları da aynı biçimde çalışır: `mt5_sell`, `mt5_modify`, `mt5_cancel`, `mt5_breakeven`, `mt5_close_all`.
2026-11-30'da Komuta'daki bir serviste MT5 demo hesabıyla doğrulandı (SL'li 0.01 lot XAUUSD açıldı, sonra kapatıldı).
Uç noktayı Claude'a eklemek için: `.claude/skills/add-mcp-client`.

## Bilmekte fayda var

- **İlk kurulumda EA derleme kontrolü:** `mt5/KomutaBridgeEA.mq5`, TradegramEA'nın derlenip çalışmış kodu esas alınarak
  yazıldı ve konteyner içinde MetaEditor ile derlenir (geliştirme makinesinde MetaEditor yok); ilk kurulumda konteyner
  logundaki `metaeditor: … Result: 0 errors` satırını kontrol et.
- **Docker build:** kök ve birleşik imaj tradegram'ın çalışan taban imajından başlar; yerelde
  `docker compose up --build` ile build edilir.
- **Nasıl test edildi:** çekirdek, EA'yı taklit eden simülatörle ve sahte Telegram API'siyle test edilir; gerçek uvicorn ile
  köprü ve MCP çağrıları curl ile doğrulandı. MCP ile piyasa emri açma ve kapatma 2026-11-30'da Komuta'daki bir serviste
  MT5 demo hesabıyla doğrulandı (EA bağlı, `trade_mode: demo`). Telegram komutlarına güvenmeden önce onları kendi botunla
  demo hesapta dene.
- **Komuta'da çalışıyor:** bu repodan kurulan bir servis orada MT5 demo hesabıyla çalışıyor; manifestler yerel doğrulayıcıdan da geçti.
- Algo katmanı: bot şablonunu ve `ChartApplyTemplate`'i ilk kurulumda demo hesapta kontrol et (yukarıdaki not).
- **Yeniden başlatmadan önce MT5 grafik düzenini yedekle:** Komuta'da platform, konteynerdeki bütün süreçlere aynı anda
  `SIGTERM` gönderiyor (loglarda Xvfb, x11vnc ve Wine süreçleri milisaniyeler içinde kapanıyor), bu yüzden MT5'in
  grafiklerini yazacak zamanı olmuyor. Çalışırken eklediğin ya da değiştirdiğin grafikler bir sonraki yeniden başlatmada
  kaybolabilir (**File → Profiles → Save As…** ile kaydet) ve KomutaBridgeEA her açılışta yeniden bağlanır
  (`deploy/mt5/chart-tidy.py` bunu tek boş varsayılan grafikte tutar). Hesap girişi olduğu gibi kalır.
- Tek replika olarak çalışır (onay kimlikleri bellekte). İmaj, tasarım belgesindeki `gmag11/metatrader5_vnc:1.1` tabanı
  yerine tradegram'ın sonradan geçtiği Debian + Wine 11.21 tabanını kullanır (neden: [Dockerfile](Dockerfile) başı).

## SSS

<details><summary><b>/al 2004 neden piyasa emri değil?</b></summary>

Çıplak sayı fiyattır: bekleyen emir kurulur (piyasanın altındaysa limit, üstündeyse stop). Lot için `lot 0.1` veya `0.1x`.
</details>

<details><summary><b>Gerçek hesabımda yanlışlıkla işlem açılır mı?</b></summary>

Varsayılan `MODE=demo`'da hayır: EA hesap türünü kontrol eder, çekirdek de. Canlı için `MODE=live` + `LIVE_ACK=I-ACCEPT-THE-RISK` gerekir.
</details>

<details><summary><b>Aracı kurumumun sunucusunu bulamıyorum.</b></summary>

`BROKER_SERVERS=auto` (varsayılan) kurumu giriş sunucusundan bulur ve sunucu listesini bir kez içe aktarır; yalnız VNC'den giriş yapacaksan kurumu adıyla yaz, ör. `BROKER_SERVERS=exness`. Log: `… sunucu listesi kopyalandı`. Bkz. [SETUP §6](docs/tr/SETUP.md#6-aracı-kurum-sunucu-listesi).
</details>

<details><summary><b>Claude benim yerime işlem açabilir mi?</b></summary>

Evet, köprü açıksa, her işlemde iki adımlı onayla; ilk çağrı yalnız önizleme döner.
</details>

Daha fazlası: [docs/tr/FAQ.md](docs/tr/FAQ.md).

## Lisans

[MIT](LICENSE)
