[English](../SETUP.md) · Türkçe

# Kurulum

> EN: Deploy on Komuta by pasting `komuta.yaml` (the console asks for the open values itself, enter 3 secrets), then log in
> to your MT5 account once through the browser VNC screen. Local alternative: `scripts/setup.sh` +
> `docker compose up --build`. The first start installs Wine + MT5 (several minutes).

> ⚠️ Bu, olduğu gibi ve garantisiz paylaşılan bir geliştirme ortamıdır. Her şeyi önce demo hesapta kendiniz test
> edin; reponun yazarları hiçbir kayıptan sorumlu değildir. Ayrıntı: [SAFETY](SAFETY.md).

İçindekiler: [Komuta'da](#1-komutada-adım-adım) · [MT5 hesabına giriş (VNC)](#2-mt5-hesabına-giriş-vnc) ·
[EA'nın bağlandığını doğrula](#3-eanın-bağlandığını-doğrula) · [Docker compose](#4-yerelde-docker-compose) ·
[Yalnız çekirdek (MT5'siz)](#5-yalnız-çekirdek-mt5siz) · [Aracı kurum sunucu listesi](#6-aracı-kurum-sunucu-listesi) ·
[Sorun giderme](#7-sorun-giderme)

## 1. Komuta'da adım adım

Ön koşullar: Komuta hesabı, panelde **önceden oluşturulmuş** bir proje, GitHub'a bağlı bir Git bağlantısı,
Telegram'da [@BotFather](https://t.me/BotFather) ile oluşturulmuş bir bot token'ı, bir MT5 **demo** hesabı.

1. Bu repoyu fork'la.
2. Yer tutucuları elle doldurman **gerekmez**. `komuta.yaml`'ı yapıştırıp ya da yükleyip (4. adım) **Plan oluştur**'a bastığında
   konsol önce YAML'ın açık bıraktığı değerleri soran bir pencere açar ve cevaplarını YAML'a yazar. Plan onaylanana kadar
   hiçbir şey çalışmaz. Sorulanlar:
   - **proje** (`target.project`) → panelindeki projeyi seç
   - **Git bağlantısı** (`target.connections.git`) → Komuta'daki Git bağlantını seç
   - **repo** (`services[0].source.repository`) → o bağlantının repo listesinden birini seç (fork'un)
   - dosyanın açık bıraktığı serbest metin değerler (boş bırakırsan olduğu gibi kalır); `examples/komuta-arayuz.yaml`'da
     bunlar arasında `servis-host` (`UI_ALLOWED_HOSTS`) vardır: servisin host'u ilk dağıtımda atanır, bu yüzden boş
     bırak ve ilk dağıtımdan sonra servis ayarlarından `UI_ALLOWED_HOSTS`'u doldur (bkz. [ADMIN-UI](ADMIN-UI.md))
   - (Exness kullanıyorsan `DEFAULT_SYMBOL` ve `SYMBOL_ALIASES` değerini `XAUUSDm` yap.)

   Bunları önce `komuta.yaml`'da elle doldurmak yine mümkündür ve isteğe bağlıdır.
3. İstersen yerelde doğrula (stack-spec reposu yan klasördeyse):
   ```bash
   python ../stack-spec/tools/validate_stack.py komuta.yaml --allow-placeholders --strict
   ```
4. `console.komuta.io/stacks/new` → **Kaynak** → **komuta.yaml** → dosyanın içeriğini yapıştır (ya da yükle) → **Plan oluştur** → konsolun sorularını cevapla → planı incele.
   Public bir repoda konsol onu tek bağlantıyla da açar:
   `https://console.komuta.io/stacks/new?template=https://github.com/mustafazahter/komuta-mt5-trader/blob/main/komuta.yaml`
   (dosya herkese açık ve en çok 1 MiB olmalı; bu repo özel (private) olduğu sürece dosyayı yukarıdaki gibi yapıştır).
5. Sorulan Secret'ları gir:
   | Secret | Ne |
   |---|---|
   | `bot-token` | BotFather token'ı |
   | `vnc-password` | tarayıcıdan MT5 ekranına girerken soracağı şifre. **Uyarı:** klasik VNC şifresinin yalnız ilk 8 karakteri geçerlidir; asıl koruma Komuta girişidir (`access.signIn: true`), bu yüzden uzak ekranı Komuta girişi olmadan yayınlama |
   | `allowed-chat-ids` | botu kullanabilecek sohbet kimlikleri, virgülle. Bilmiyorsan önce herhangi bir sayı gir, bot açılınca `/id` yaz ve Secret'ı güncelle |

   `bridge-token` ve `ea-token`'ı Komuta üretir.
6. **Yayınla.** İlk açılış uzun sürer: imaj build'i + konteynerde Wine öneki, MT5 kurulumu, (Exness için) sunucu listesi,
   EA derlemesi. Servis logunda `[mt5]`, `[komuta-ea]` satırlarını izle.

**Panelin ilk açılışı (isteğe bağlı).** Panele erişilebiliyorsa (`examples/komuta-arayuz.yaml` ya da kendi sunucun), ilk giriş
kurulum sihirbazını açar: giriş yap (iletilen Komuta kimliği ya da günlükteki tek kullanımlık kurulum koduyla belirlenen panel
parolası; **Parolamı unuttum** günlüğe yeni kod yazar), dili seç, sonra Telegram bot token'ını (*Test* `getMe` ile denetler),
izinli sohbet kimliklerini ve istersen MT5 otomatik girişini gir. Ortam değişkeni / Secret olarak verilmiş değerler dolu
görünür (gizliler maskeli) ve panelden ezilebilir; token ve sohbet kimlikleri tek başına serviste hemen, MT5 otomatik girişi
yeniden başlatmadan sonra uygulanır. Ayrıntı: [ADMIN-UI](ADMIN-UI.md#e-ilk-acilis-kurulum-sihirbazi). Sihirbazdaki her şey
isteğe bağlıdır: MT5 ve uzak ekran onsuz da çalışır.

Paket: `dz-premium` (2 CPU / 4 GiB, aylık ~36 USD) — Wine + MT5 için gerekli. Disk: `Small` (10 GB, katalog kodu `storage-small`) `/config`.

## 2. MT5 hesabına giriş (VNC)

1. Uzak ekranı aç. Varsayılan manifest (`komuta.yaml`): servisin genel adresi (port 3000, noVNC). Panel manifesti
   (`examples/komuta-arayuz.yaml`, tek port 8081): `https://<servis-host>/ui/` adresini aç; üst kısımdaki **VNC aç** düğmesi
   (veya hesap sayfasındaki adım listesi) uzak ekranı `/ui/vnc/` altında, 30 sn geçerli tek kullanımlık bir bağlantıyla yeni
   sekmede açar. İki durumda da Komuta girişi ister, sonra VNC şifresini (`vnc-password`).
2. MT5 penceresinde **Dosya → Ticaret Hesabına Giriş**: hesap numarası, şifre, sunucu (ör. `Exness-MT5Trial8`).
   "Şifreyi kaydet" işaretli olsun.
3. Üstteki **Algo Trading** düğmesi yeşil olmalı (başlangıç ayarı açar; kapalıysa tıkla).
4. EA grafiğe kendiliğinden bağlanır (`DEFAULT_SYMBOL` grafiği, H1; ortam değişkeni `EA_CHART_SYMBOL` bunu geçersiz kılar). Hesap
   sembolü aracı kurum ekiyle veriyorsa (Exness: `XAUUSDm`) başlatma betiği MT5'in daha önce gördüğü adı kullanır (kayıtlı grafikler,
   sembol başına geçmiş klasörleri) ya da giriş sunucusunun adına göre aracı kurum listesini `deploy/mt5/broker-symbols.json` kullanır (Exness `XAUUSDm`, XM `GOLD`, HFM, Admirals ve diğerleri, kaynaklarıyla; açılamayan ad bir sonraki yeniden başlatmada atlanır); hesapta olmayan bir sembolde MT5 EA'yı "symbol synchronization timeout" ile düşürür ve EA hiç bağlanmaz. İlk kurulumda EA, MT5 kurulduktan **sonra**
   derlendiği için ilk açılışta grafikte olmayabilir: bekçi (`ea-once.sh`) MT5 5 dakikadır açıkken EA 3 dakika
   senkron yapmazsa MT5'i yeniden başlatır ve EA bağlanır. Daha hızlı bağlamak için: **Gezgin → Uzman Danışmanlar →
   Komuta → KomutaBridgeEA**'yı grafiğe sürükle, "Algo Trading'e izin ver" ve "DLL içe aktarımına izin ver" işaretli olsun.

> Not (tradegram deneyimi): MT5 kayıtlı hesap şifresini makineye bağlı saklar; servis başka bir sunucuya taşınırsa
> "Accounts deleted due security reason" ile siler. O zaman VNC'den yeniden gir ya da her açılışta otomatik giriş için
> `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` değişkenlerini ver (şifreyi `secrets` + `valueFrom.secret` ile bağla).

**Otomatik giriş (isteğe bağlı, uzak ekran gerekmez).** `deploy/mt5/start-mt5.sh` **üçü de** verilmişse bu değişkenleri MT5'in
başlangıç dosyasına yazar (`/tmp` içinde, 60 sn sonra silinir); yoksa MT5 kayıtlı girişi kullanır. Kullanmak için bir revizyonda
ekle: üç `prompt` secret (ör. `mt5-login`, `mt5-password`, `mt5-server`) ve `valueFrom.secret` ile üç `env` girdisi
(`MT5_PASSWORD` `sensitive: true` olmalı). `examples/komuta-arayuz.yaml` bunu yorum satırı bloğu olarak taşır. Aynı üç değer panelin kurulum
sihirbazından da girilebilir (panel > ortam; şifre yalnız yazılır, geri gösterilmez; hesap maskeli) ve servis yeniden
başlayınca uygulanır.

**İşlem modunu değiştirmek.** **Açılış modu** ortamdır: `MODE` (`demo`/`dry`/`live`) ve `LIVE_ACK` Komuta konsolunda
(servis ortam değişkenleri) değiştirilir, ardından yeniden dağıtılır (redeploy); `live` ayrıca `LIVE_ACK=I-ACCEPT-THE-RISK`
ister. Çalışma anında mod ayrıca değiştirilebilir; seçim `DATA_DIR`'a kaydedilir ve yeniden başlatmadan sonra geri yüklenir
(kayıtlı live yalnız aynı MT5 hesabı için; değilse Telegram uyarısıyla açılış moduna dönülür):

- **Panel:** `mode.set` eylemi (Eylemler → "Modu değiştir") → önizleme (maskeli hesap, sunucu, demo/gerçek, açık
  pozisyonlar) → onay; live için ayrıca `LIVE I-ACCEPT-THE-RISK` yazılır. Panel korumalı (girişli) olmalı.
- **Telegram:** `/mod dry`, `/mod demo` veya `/mod live` → "Onayla" düğmesi; live için ardından 60 sn içinde aynı
  sohbette `LIVE I-ACCEPT-THE-RISK` gönderilir.
- Live için EA bağlı, hesap türü biliniyor, son 10 dakikada canlı geçiş yok ve son bir saatte 3'ten az olmalı. Canlı geçiş
  yalnız `MODE_OVERRIDE_TTL_HOURS` verilirse açılış moduna döner (varsayılan `0` = süresiz). Ortamda `MODE`'u değiştirip yeniden başlatırsanız kayıtlı seçim yok sayılır (uyarı) ve MT5
  yeni açılış modunun hesabıyla girer: ortam üstündür. `MODE=live` ve herhangi bir hesap profili değeri varsa canlı
  profili tamamlayın: aksi halde canlı kilitlenir (`live_profile_missing`). Hiç profil yoksa (tek hesap) `MODE=live`, MT5
  hangi hesaba girdiyse orada işlem yapar (hesap bağı yok). dry/demo'ya geçiş her
  zaman çalışır. Her mod değişikliği çalışan bot/stratejileri durdurur (pozisyonlar kapatılmaz; normal onayla yeniden
  başlatın). Gerçek hesapta demo/dry kapatma dahil her işlemi reddeder: açık pozisyonları uzak ekrandan yönetin ya da
  geri geçin. Ayrıntı: [GÜVENLİK](SECURITY.md#çalışma-anında-mod-değiştirme-yalnız-panel--telegram).

**Ayrı demo ve canlı hesap (hesap profilleri, isteğe bağlı).** Tek hesap yerine iki hesap verebilirsin: bir demo hesap ve
bir gerçek (canlı) hesap. O zaman demo'ya geçince MT5 demo hesaba, canlıya geçince gerçek hesaba girer; `dry` bağlı hesabı
değiştirmez. Hiç profil yoksa yukarıdakilerin hepsi olduğu gibi kalır.

- **İki hesabı ekle:** panel kurulum sihirbazı, "MT5 hesapları" grubu: `MT5_DEMO_LOGIN`, `MT5_DEMO_SERVER`,
  `MT5_DEMO_PASSWORD` ve `MT5_LIVE_LOGIN`, `MT5_LIVE_SERVER`, `MT5_LIVE_PASSWORD` (her hesap için üçü de; sunucu MT5'te
  göründüğü gibi, ör. `Exness-MT5Trial9` / `Exness-MT5Real8`). Ya da ortam değişkeni olarak (şifreler `sensitive: true`
  secret, `valueFrom.secret` ile). Şifreler yalnız yazılır, geri gösterilmez; hesap numaraları maskelidir.
- **MT5 hangi hesapla açılır:** kayıtlı mod seçimi (bekleyen hesap değişimi önce), yoksa açılış `MODE`'u (`live` → canlı
  hesap, `demo`/`dry` → demo hesap), yoksa tek `MT5_LOGIN` hesabı.
- **Geçiş ne yapar:** olağan onaylardan sonra çalışan bot/stratejiler durur, seçim kaydedilir ve MT5 diğer hesapla yeniden
  başlar. **Beklenen kesinti: yaklaşık 1-3 dakika** (MT5'in düzgün kapanması, açılış, aracı kurum girişi, EA'nın yeniden
  bağlanması); bu sürede emir gönderilemez. **Canlıya** geçiş ancak EA canlı hesabı bildirince etkin olur;
  `ACCOUNT_SWITCH_TIMEOUT_MIN` (varsayılan 10 dakika) içinde görünmezse geçiş iptal edilir ve mod olduğu gibi kalır
  (Telegram uyarısı). **Demo'ya** geçişte mod hemen değişir (demo gerçek hesapta asla işlem yapmaz). Canlı yine ifade ve
  tüm ön koşulları ister.
- **Açık pozisyonlar:** hesaptan çıkmak hiçbir şeyi kapatmaz; o hesabın pozisyonları ve bekleyen emirleri aracı kurumda
  açık kalır ve bu sistem onları artık yönetmez (geri geçene kadar panel ya da Telegram'dan SL/TP değişikliği, kapatma
  yok). Önizleme bunları listeler. Gerçek hesaptan açık pozisyon/emirle ayrılmak açık onay ister: panel penceresindeki
  kutu ya da Telegram'da ifadeden sonra `ACIK` yazmak. Açık kalmasını istemiyorsan önce kapat.

### Hesap bilgilerini uygulamak: MT5'i yeniden başlat

MT5 hesabı yalnızca açılırken okur. Hesabı panelde kaydettikten sonra (sihirbaz ya da Hesap ve bağlantı) üst çubuktaki (her
sayfada) **MT5'i yeniden başlat** düğmesine basın. Onay penceresi nelerin yarıda kalacağını listeler: EA yaklaşık 1-3 dakika
bağlı olmaz ve emir gönderilemez, EA botları ve stratejiler durur (pozisyonları kapanmaz), uzak ekrandaki MT5 oturumu kapanır
ve kaydedilmemiş grafikler kaybolabilir, açık pozisyon ve bekleyen emirler MT5 dönene kadar yönetilmeden aracı kurumda kalır.
Yalnızca korumalı panel yapabilir, 2 dakikada bir, hesap değişimi sürerken yapılamaz. Bot, köprü ya da MCP'den yeniden
başlatılamaz.

### EA grafiğini açık tutun

Diğerlerinin üstüne açılan XAUUSD H1 grafiği KomutaBridgeEA'nın grafiğidir. Hesap bağlanana kadar boş görünür (henüz fiyat yok)
ama EA orada çalışır. Kapatılırsa EA durur; bekçi (`deploy/mt5/ea-once.sh`) yaklaşık 3 dakika sonra fark edip MT5'i yeniden
başlatır ve grafik yeniden açılır. EA geri gelince bot ve panelin emirleri yeniden gider. Diğer grafikleri istediğiniz gibi kapatabilirsiniz.

### Grafikler ve yeniden dağıtım: önce MT5 düzenini yedekle

MetaTrader 5, profil ya da şablon olarak kaydettiğin düzeni geri getirir. **Uzak ekranda hazırladığın şeyleri (grafikler,
göstergeler, çizimler, profiller) bir sonraki yeniden başlatmadan ya da dağıtımdan önce kaydet.** Kendiliğinden korunanlar: hesap girişi, pozisyonlar ve emirler
(aracı kurumda durur), KomutaBridgeEA (her açılışta yeniden bağlanır), bot, panel ayarları ve veritabanı.

Her dağıtımdan ya da yeniden başlatmadan önce önemli olanı yedekle:

1. **File → Profiles → Save As…** (bir ad ver). Düzeni hemen diske yazar; dağıtımdan sonra File → Profiles ile yeniden aç.
2. Özelleştirdiğin her grafik için **grafiğe sağ tık → Template → Save Template…** (gösterge, çizim).
3. Önemli olanın kendi kopyasını sakla (ekran görüntüsü, kaydedilen şablonlar).

Bunlar MT5'in kendi kaydetme işlevleri ve hemen yazıyorlar; ilk yeniden dağıtımdan sonra kaydedilen dosyaların bu imajda
yerinde olduğunu bir kez kontrol et. `deploy/mt5/chart-tidy.py` yalnızca boş grafikleri `profiles/_tidy-backup/` altına
taşır: EA grafiğinin kopyaları, MT5'in açamadığı semboldeki grafikler ve sembolleri ekli veren hesapta (`XAUUSDm`) MT5'in eksiz
adlı varsayılan grafikleri (`EURUSD`). Gösterge ya da çizim eklenmiş grafiğe hiç dokunmaz, hiçbir şeyi silmez.

## 3. EA'nın bağlandığını doğrula

- Telegram'da `/mod` → `EA: bağlı`, `Hesap türü: demo`.
- Servis logu: `[mt5-experts] … KomutaBridgeEA 1.00 started …` ve `core mode: demo`.
- EA derleme logu: `[komuta-ea] … metaeditor: … Result: 0 errors …` ve `compile OK`.
  **Konteyner KomutaBridgeEA'yı ilk kurulumda derler**; o zaman bu satırları kontrol et. Hata varsa logdaki
  `metaeditor:` satırlarıyla bir issue aç ve bu arada elle derle: VNC → MetaEditor (F4) → `Experts/Komuta/KomutaBridgeEA.mq5` → Derle (F7).
- `/fiyat` → alış/satış fiyatı geliyorsa senkron çalışıyor.

## 4. Yerelde: docker compose

```bash
scripts/setup.sh                 # .env'i sorarak oluşturur; sırları yerelde üretir, hiçbir şey göndermez
docker compose up --build        # imaj yalnız linux/amd64
```

Uzak ekran: `http://127.0.0.1:3000` (şifre `.env` → `PASSWORD`). Köprü/MCP: `http://127.0.0.1:8081` (yalnız bu makineden).

`.env.example`'daki isteğe bağlı değişkenler: `MODE_OVERRIDE_TTL_HOURS=0` (panel/Telegram'dan canlı seçim bu kadar
saat sonra açılış moduna döner; 0 = dönmez), `VNC_PROXY_ENABLED=false` (`/ui/vnc/` altında uzak ekran),
`VNC_UPSTREAM_PORT=3000`, `VNC_MAX_SESSIONS=2` (1-2), `VNC_IDLE_TIMEOUT_S=900` (en az 30). Bkz. [ADMIN-UI](ADMIN-UI.md#6-ortam-değişkenleri).
`BOT_REQUIRE_SL=true` ve `BRIDGE_REQUIRE_SL=true`: strateji ve köprü/MCP emirleri stop-loss taşımalı (panel ve
Telegram emirleri hiç istemez); `LIMIT_BREACH_REMINDER_MIN=60`: pozisyonları sınırı aşan durmuş bot/strateji için
hatırlatma aralığı (`0` = hatırlatma yok). Bkz. [SECURITY](SECURITY.md#stop-loss-kuralı-ve-çökme-sonrası-kurtarma).

> İmaj, tradegram'ın Komuta'da çalışan imajının aynısı üzerine kuruludur; farklar: paket adları, çekirdek, EA ve
> betiklerdeki adlar. Yerelde amd64 bir makinede `docker compose up --build` ile build edilir.

## 5. Yalnız çekirdek (MT5'siz)

MT5 olmadan köprüyü, MCP'yi ve Telegram komutlarını denemek için:

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -e ".[dev]"
MODE=dry EA_TOKEN=yerel-ea-token-123 BRIDGE_TOKEN=yerel-kopru-token-123 .venv/bin/python -m mt5_trader.main
```

Başka bir terminalde EA simülatörü (gerçek EA'nın protokolünü konuşur):

```bash
.venv/bin/python tests/ea_sim.py --url http://127.0.0.1:8080/ea/sync --token yerel-ea-token-123
```

Sonra `curl -s 127.0.0.1:8081/health`. Demo mod denemesi için `MODE=demo` ile başlat (simülatör demo hesap bildirir;
`--real` verirsen çekirdek işlemleri reddeder).

## 6. Aracı kurum sunucu listesi

Temiz bir MT5 kurulumunda bazı kurumların sunucuları **yoktur** (bilinen örnek Exness, ilk tradegram'da çözüldü): sunucu adı
tanınmaz ve giriş denenmez. Kurumun kendi MT5 kurulumu sunucularıyla gelir; bu imaj onu bir kez çalıştırır, oluşan
`servers.dat`'ı bu terminalin ayar klasörüne kopyalar ve `/config/mt5-trader/broker-servers-<anahtar>.dat` olarak saklar (kurum
başına en fazla 3 deneme; liste kaybolursa ya da yerinde başka bir kurumun listesi varsa saklanan kopyadan geri konur; ilk içe
aktarmadan önceki liste bir kez `servers.dat.orig` olarak saklanır). Kurumu `BROKER_SERVERS` seçer:

| Değer | Ne olur |
|---|---|
| `auto` (varsayılan) | kurum giriş sunucusundan bulunur: imajın girdiği hesabın `Server=` değeri (`MT5_SERVER` ya da hesap profili), yoksa MT5 günlüğünün adını verdiği son giriş. Yalnız bu ilk sunucu sayılır; kurumu listede yoksa hiçbir şey indirilmez. MT5 listesinde olmayan bir sunucuya girişi günlüğe yazmayabilir; yalnız VNC'den giriyorsan kurum anahtarını yaz. |
| kurum anahtarı, ör. `exness` | o kurumun listesi, ilk girişten önce bile (yalnız VNC'den giriyorsan bunu kullan) |
| `0` | kapalı |

Kurumlar ve kurulumlar [`deploy/mt5/broker-symbols.json`](../../deploy/mt5/broker-symbols.json) listesinden gelir. MetaQuotes
CDN'de yanıt veren kurulumlar (HTTP 200, 2026-12-01'de kontrol edildi): `exness`, `xm`, `hfm`, `pepperstone`, `octa`, `tickmill`,
`roboforex`, `axi`; bu imajda şimdiye kadar yalnız Exness kurulumu çalıştırıldı, başka biriyle ilk açılışta `[mt5]` log satırlarına
bak. Kurulumu olmadan listede olanlar (yalnız sembol adları): `admirals`, `icmarkets`, `vantage`, `fusion`. Bunlar ve
diğer kurumlar için VNC'de **Dosya → Hesap Aç** ekranında şirketi ara; çoğu kurum orada bulunur. Eski `EXNESS_SERVERS=1`,
`BROKER_SERVERS` boşken hâlâ `exness` demektir (`0` = kapalı) ve daha önce yapılmış Exness içe aktarması tamamlanmış sayılır.

Sembol adları aracı kuruma göre değişir: Exness'te altın genelde `XAUUSDm` (standart hesap) veya `XAUUSDc` (cent).
Düz bir ad (`XAUUSD`, varsayılan, takma ad hedefi), EA tek bir ekli çeşit bildiriyorsa (grafik sembolü) hesabın yazımına eşlenir;
önizleme onaydan önce sembolü gösterir. Birden çok çeşit varsa (ya da hiç yoksa) `DEFAULT_SYMBOL` ve `SYMBOL_ALIASES`'i ayarla;
yanlış adla `/al` "fiyat yok" diye reddedilir.

## 7. Sorun giderme

| Belirti | Neden / çözüm |
|---|---|
| `/mod` → EA BAĞLI DEĞİL | Grafikte EA yok veya Algo Trading kapalı. Log: `[komuta-ea]` derleme, `[mt5-experts]` EA çıktısı. Bekçi 3 dk sessizlikte MT5'i yeniden başlatır |
| EA logunda `4014 WebRequest is not allowed` | İzin listesi boş; EA DLL izni varsa WinINet'e geçer (`switching to WinINet`). İkisi de yoksa EA özelliklerinde "DLL içe aktarımına izin ver"i aç |
| EA logunda `HTTP 401` | EA token'ı çekirdekle eşleşmiyor. `EaToken` girdisini boş bırak (dosyadan okur) ve MT5'i yeniden başlat |
| `MODE=demo ama MT5 hesabı DEMO değil` | Gerçek hesaba girmişsin; demo moddaki koruma. Demo hesaba geç (canlı için docs/tr/SECURITY.md) |
| `A debugger has been found` | Eski Wine. Bu imaj Wine 11.21 + Windows 11 kaydı kullanır; kendi tabanını kullanıyorsan Wine ≥ 11.6 olmalı |
| MT5 hızlı kapanıp duruyor | Log `[mt5] teşhis` satırları (disk, Wine süreçleri, journal). Disk dolduysa planı büyüt |
| Servis taşındıktan sonra giriş/şirket araması bozuk | `MT5_RESET_CONFIG=1` ile bir kez ayar klasörünü sıfırla; olmazsa `MT5_REINSTALL=1` ile öneki bir kez baştan kur (veritabanı korunur). Sonra değişkenleri kaldır |
| Fiyat yok (`/fiyat`) | Sembol adı yanlış (son ek) ya da EA bağlı değil |
