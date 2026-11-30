[English](../SECURITY.md) · Türkçe

# Güvenlik

> EN: Safe by default: demo-only trading, preview + one-time confirmation for every money-moving action,
> bridge/MCP closed to the outside, the EA endpoint bound to loopback, secrets only as Komuta secrets.

## Varsayılanlar

| Konu | Varsayılan | Neden |
|---|---|---|
| Mod | `MODE=demo` | EA ve çekirdek, hesap **DEMO değilse** her işlemi reddeder |
| Onay | `CONFIRM_TRADES=true` | Telegram'da her para hareketi Onayla/İptal düğmesi |
| Köprü/MCP | `HTTP_HOST=127.0.0.1`, port manifestte yok | dışarıdan araç çağrılamaz |
| EA ucu | `EA_HOST` yalnız loopback | `/ea/sync` hiçbir koşulda dışarı açılamaz; köprü portunda yoktur (404, testli) |
| Uzak ekran | Komuta girişi (`access.signIn: true`) + VNC şifresi | MT5 ekranı internete açık ama iki kilitli. VNC şifresinin yalnız ilk 8 karakteri geçerli: asıl kilit Komuta girişi |
| Sırlar | `secrets` (prompt/generate) + `valueFrom.secret` | manifestte, repoda ve logda değer yok |
| Risk | `MAX_LOT=1`, `MAX_RISK_PERCENT=2`, EA'da serbest marjinin %50 sınırı | yanlış yazılan lot/risk engellenir |

## Modlar

| `MODE` | Davranış |
|---|---|
| `demo` | Komutlar yalnız MT5 hesabı DEMO ise kuyruğa girer **ve** EA tarafında yalnız DEMO hesapta uygulanır |
| `dry` | Komutlar SQLite'a kaydedilir, EA'ya **hiç gönderilmez**; EA de `dry` modunda gelen komutu reddeder |
| `live` | Yalnız `LIVE_ACK=I-ACCEPT-THE-RISK` (birebir) ile açılır. Değilse mod **kilitli**: işlem yok |

Kilitli/bilinmeyen modda EA hiçbir komut uygulamaz (fail closed). Yukarıdaki tablo **açılış modudur** (ortam).

### Çalışma anında mod değiştirme (yalnız panel + Telegram)

Sahibin kararı: mod çalışma anında yalnız iki insan kanalından, her biri kendi iki adımlı akışıyla değiştirilebilir:
panel eylemi `mode.set` ([ADMIN-UI §2b](ADMIN-UI.md#2b-mod-değiştirme-modeset)) ve Telegram `/mod dry|demo|live`
([KOMUTLAR](COMMANDS.md)). Kod: `src/mt5_trader/mode_control.py`.

| Kural | Neden |
|---|---|
| **Araç yok.** Modu değiştiren yığın aracı, köprü yolu, MCP aracı veya eklenti kancası yoktur; `ModeControl` `panel`/`telegram` dışındaki her kanalı reddeder, diğer kanalların (ai-bot'un WhatsApp/Teams/Slack/e-posta) bağlamları da reddedilir | gözetimsiz bir yapay zekâ ajanı ya da sızmış bir köprü token'ı sistemi asla canlıya alamamalı (`tests/test_mode_switch.py` kaydı, köprü manifestini ve MCP `tools/list`'i tarar) |
| **Kaydedilir, korumalı geri yükleme.** Son çalışma anı seçimi (dry, demo ya da live) `DATA_DIR/mode-state.json` dosyasına kaydedilir (600, atomik geçici dosya+yeniden adlandırma, anahtarı `DATA_DIR/mode-state.key`'de duran HMAC, MT5 hesap no+sunucunun tuzlu parmak izi; ham hesap no ya da sır asla yazılmaz) ve açılışta geri yüklenir; ortamdaki `MODE`'a geri geçmek dosyayı siler. Eksik/okunamayan/değiştirilmiş/yanlış sürüm/süresi dolmuş dosya yok sayılır (WARNING + Telegram uyarısı, dosya `*.rejected` olur). Kayıtlı **live** yalnız ilk EA senkronunda, hesap parmak izi eşleşirse ve panel koruması kapalı değilse uygulanır; değilse açılış modu kalır, dosya silinir ve "canlı geri yüklenmedi, yeniden geçin" uyarısı gider. Ortamdaki `LIVE_ACK` asla kopyalanmaz: geri yüklenen live, kayıtlı iki adımlı geçişe dayanır. Yazma hatası geçişi reddeder | sahibin seçimi yeniden dağıtımdan sağ çıkar, ama asla başka bir hesaba ya da değiştirilmiş bir dosyayla |
| **Canlı hesap bağı; ortam üstün; aynı anda tek geçiş.** Bağ, canlı geçilmiş ya da geri yüklenmişse (kayıtlı hesap parmak izi) ya da ortamdan canlı açılışta canlı profil tamsa vardır: her senkron o hesabı bildirmelidir, yoksa canlı durdurulur (çalışma anı) ya da işlem kapatılır (`live_account_mismatch`); bir profil değeri varken canlı profili eksik ortam canlısı kilitlenir (`live_profile_missing`); çalışma anı canlısı hesap no + sunucusu olan bir hesap ister (`account_unknown`). Eski tek hesaplı ortam-canlı kurulumda (hiç profil değeri yok) bağ YOKTUR. Başka bir ortam `MODE`'u altında yapılmış kayıtlı seçim yok sayılır (çekirdek ve `mt5-ini` aynı denetimi paylaşır). Hesap geçişi sürerken diğer her geçiş reddedilir (`account_switch_pending`); mevcut mod (ya da `locked` iken `dry`/`demo`) onu iptal eder | bağın olduğu yerde canlı başka hesapta işlem yapmaz; bilinçli ortam değişikliği dosyayla ezilmez; iki geçiş yarışamaz |
| **İsteğe bağlı canlı zamanlayıcı.** `MODE_OVERRIDE_TTL_HOURS` (varsayılan `0` = süresiz, 0 … 720) canlı seçimi bu kadar saat sonra açılış moduna döndürür; bitiş zamanı mutlaktır ve kaydedilir, yeniden başlatmalarda da geçerlidir | varsayılan kapalı: canlı kullanan biri sessizce demo/dry'a düşmesin; güvenlik zamanlayıcısı olarak kullanılabilir |
| **Canlı ifadesi + ön koşullar.** Hedef live için `LIVE I-ACCEPT-THE-RISK` yazılır (panel: onay adımında; Telegram: onay düğmesinden sonra 60 sn içinde aynı sohbette aynı kullanıcıdan mesaj olarak), EA bağlı, hesap türü (demo/gerçek) biliniyor ve maskeli hesap no + sunucuyla gösteriliyor, panel koruması açık, son 10 dakikada canlı geçiş yok, süreç başına saatte en çok 3 canlı geçiş | insan hangi hesabın canlıya geçtiğini görür; yanlış bir tıkla ya da döngüyle çeviremez |
| **Bağ.** Panel: `confirm_id` kullanıcı + eylem + parametrelere bağlı (tek kullanım, 60 sn); korumasız panel her mod değişikliğini reddeder. Telegram: onay düğmesi ve ifade, soran sohbet VE kullanıcıya bağlı; yabancı sohbetler yok sayılır | her para eylemiyle aynı bağ |
| **Koruma sistemin özelliğidir.** Panel bağlıysa canlı için İKİ kanalda da "panel koruması açık" (girişli, `unprotected` değil, `UI_AUTH=off` değil) gerekir: korumasız panel Telegram'daki `/mod live`'ı da engeller. Her Telegram `/mod` (her hedef, panelli ya da panelsiz) yalnız boş olmayan `ALLOWED_CHAT_IDS` içindeki bir sohbetten çalışır (bot başkasına yanıt vermez); canlı ayrıca ifade ve diğer ön koşulları ister | zayıf korunan bir panel, Telegram geçişinin içinden geçtiği bir delik olmamalı |
| **Risk azaltmak kolay.** dry/demo'ya geçiş yalnız açık ikinci adım ister ve EA kapalıyken de çalışır | canlıdan çıkış asla engellenmemeli |
| **Yan etkiler.** Etkin modun her değişimi (iki yönde geçiş ve canlı sürenin dolması) çalışan/başlayan her EA botunu ve Python stratejisini pozisyonları KAPATMADAN ve kill-switch OLMADAN durdurur (botlara DETACH_EA da gider); önizleme bunları listeler (`units_to_stop`); normal onayla yeniden başlatın. Değişimden önce verilmiş onaylar (panel, Telegram düğmeleri, köprü, MCP) sonra reddedilir; EA yeni modu bir sonraki senkronda alır; açık pozisyon/emirler asla kapatılmaz | bir modda onaylanan başka modda çalışmaz: dry'da başlatılan strateji kendiliğinden canlı işleme başlayamaz |
| **Gerçek hesap + demo/dry.** İkisi de kapatma dahil her işlem komutunu reddeder. Önizleme uyarır: "bu mod kapatma dahil her işlemi reddeder; pozisyonlar açık kalır ve bu sistem onları yönetmez; uzak ekrandan yönetin ya da geri geçin". Gerçek hesapta canlı sürenin dolup demo/dry/kilitli moda dönmesi bunu WARNING olarak yazar ve izinli Telegram sohbetlerine gönderir. Hiçbir şey otomatik kapatılmaz | sahip, açık gerçek pozisyonların yönetimsiz kaldığını her zaman bilir |
| **Bekleyen emirler ve yeniden başlatma.** Durdurulan birimlerin bekleyen (limit/stop) emirleri İPTAL EDİLMEZ ve yeni modda dolabilir; gerçek hesapta demo/dry'da çekirdek onları artık iptal edemez. Önizleme her birimin bekleyen emir sayısını listeler ve uyarır: önce panel/Telegram iptal eylemiyle iptal edin ya da uzak ekranı kullanın. Yeniden başlatma da bir mod değişimidir: kayıtlı çalışan/başlayan birim yalnız açılış modunda başlatıldıysa (`mode_at_start`) devam eder; değilse (ya da bu alanı olmayan eski kayıtlarda) durdurulur, bot grafiği kapatılır, WARNING yazılır ve izinli Telegram sohbetleri uyarılır | sürpriz otomatik iptal yok; dry'da onaylanan birim yeniden dağıtımdan sonra asla canlı işlem yapmaz |
| **Denetim.** Her geçiş, ret ve süre dolması için WARNING satırı `MODE SWITCH actor=… channel=… <eski> -> <yeni> expires=…` (logger `mt5_trader.mode`) ve `mode.changed` günlük olayı | kim, nereden, ne zamana kadar |

`CONFIRM_TRADES`, `MAX_LOT`/`MAX_RISK_PERCENT`/`BOT_*` tavanları, `EA_TOKEN`/`BRIDGE_TOKEN` ve `UI_*` yalnız ortam
değişkenidir.

### Hesap profilleri (ayrı demo ve canlı hesap)

- **Canlı şifrenin saklanması.** Panel sihirbazında girilen `MT5_LIVE_PASSWORD` (ve `MT5_DEMO_PASSWORD`) yalnız yazılır
  olarak `DATA_DIR/ui-secrets.json`'da tutulur (izin 600, log maskelemesine kayıtlı; hiçbir yanıtta, log satırında, denetim
  olayında ya da süreç argümanında yer almaz; hesap numarası yalnız `…son3`). Diskte şifrelenmez: kapsayıcının kalıcı
  diskine erişen biri okuyabilir (kayıtlı MT5 girişi gibi). Diskte olmasını istemiyorsan Komuta `sensitive` secret
  (`valueFrom.secret`) kullan. Her MT5 açılışında `mt5-ini` yardımcısı seçilen profili geçici başlangıç dosyasına yazar
  (`/tmp` altında özel klasörde izin 600, 60 sn sonra silinir); kontrol karakteri içeren değerler reddedilir ve başka bir
  hesaba düşülmez.
- **Hesabı kim değiştirebilir.** Yalnız iki insan mod geçiş akışı (korumalı panelde `mode.set`, sohbet + kullanıcıya bağlı
  onay düğmeli Telegram `/mod`, live için ayrıca ifade). Köprü, MCP, araç, eklenti ya da webhook asla. Terminal yeniden
  başlatması TEK yerde yapılır (`mt5_control.py`: imajın içinde `supervisorctl restart mt5`; başka yerde reddedilir).
  Çalışan birimler yeniden başlatmadan önce durdurulur.
- **Bekleyen canlı geçişte hesap denetimi.** Canlıya geçiş live'ı hemen etkinleştirmez: EA, tuzlu parmak izi (hesap
  numarası + sunucu) canlı profille eşleşen hesabı bildirene ve panel koruması hâlâ AÇIK olana kadar mod değişmez; aksi
  halde `ACCOUNT_SWITCH_TIMEOUT_MIN` (varsayılan 10) sonra geçiş iptal edilir, kayıtlı seçim geri alınır ve uyarı gider.
  Bekleyen geçiş HMAC ile kaydedilir (değiştirilirse dosya reddedilir) ve yeniden başlatmadan sonra da geçerlidir.
- **Açık pozisyon koruması.** Hesaptan çıkmak hiçbir şeyi kapatmaz; pozisyonlar ve bekleyen emirler aracı kurumda açık
  kalır ve geri geçene kadar yönetilmez. Demo olmayan bir hesaptan bunlarla ayrılmak, insan açıkça onaylamadıkça
  (panel kutusu, Telegram `ACIK`) reddedilir (`open_positions_ack_required`). Yalnız EA'nın bildirdiği pozisyonlar (köprü ve
  birim magic'leri) sayılır; terminalde elle açılan işlemler görünmez.

**Canlıya geçmek** (gerçek para — kendi sorumluluğun): ya çalışma anında geç (yukarıda; kaydedilir ve yeniden
başlatmada aynı hesap için geri yüklenir) ya da canlıyı açılış modu yap: Komuta'da servis ortamında `MODE=live` ve `LIVE_ACK` değişkenini
`I-ACCEPT-THE-RISK` olarak ayarla, MT5'te gerçek hesaba gir. Önce `MAX_LOT` ve `MAX_RISK_PERCENT`'i küçült.

## Onay akışı

- Para hareketi yapan her araç `confirm=True`: ilk çağrı yalnız **önizleme** + `confirm_id` döner (120 sn, tek kullanımlık,
  araç adı + argüman özetine bağlı; yanlış denenen kimlik yanar).
- **MCP'de her zaman iki adım**; AI kendi başına onaylayamaz, istemcinin kullanıcıya göstermesi beklenir.
- HTTP köprüde de para araçlarında **iki adım zorunlu**: `"confirmed": true` kısayolu `trade`/`admin` araçlarında kit
  varsayılanıyla kapalıdır. Yalnız bilinçli bir otomasyon için `BRIDGE_ALLOW_ONESTEP_CONFIRM=1` açar (risk: token'a sahip
  her çağıran ya da hatalı bir alarm önizlemesiz emir açar). `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true` kısayolu her
  durumda kapatır (köprüyü dışarı açan manifestler bunu açık getirir).
- Telegram'da onay düğmesine yalnız komutu yazan kullanıcı, aynı ve izinli sohbetten basabilir; düzenlenen mesaj (edited_message) komut çalıştırmaz.
- **Yalnız panelde olan korumalar.** Para eylemleri için canlı ifade, %50 yazım hatası koruması (güncel fiyat yoksa
  `no_quote`), hız sınırları ve "kill-switch kapatması sürerken yeni emir yok" yalnız panelde vardır. Telegram'da yalnız
  onay düğmesi vardır ve `CONFIRM_TRADES=false` iken Telegram işlem komutları tek adımda çalışır (`/mod` ile
  bot/strateji başlatma düğmesini korur). Tam liste: [SAFETY.md](SAFETY.md).
- Otomasyonda çift emre karşı `idempotency_key` (bkz. BRIDGES.md).

## EA ↔ çekirdek

- Tek kanal: `POST 127.0.0.1:8080/ea/sync`, `X-EA-Token` (Komuta `ea-token` Secret'ı üretir; konteyner EA'nın token
  dosyasına yazar). Sabit zamanlı karşılaştırma.
- Komutlar `expires_at` taşır: MT5 bir süre kapalı kalırsa eski bir piyasa emri saatler sonra açılmaz.
- EA aynı `cmd_id`'yi iki kez uygulamaz; aynı magic ile ikinci EA kopyası başlamaz.
- EA yalnız kendi magic numaralı pozisyon/emirlerini yönetir; elle açtığın işlemlere dokunmaz.
- **EA tam güvenilir sınırdır.** `EA_TOKEN`'a sahip biri olay uydurabilir (açılış/kapanış/kâr-zarar) ve hesabın
  demo/gerçek bilgisini yanlış bildirebilir; çekirdek bunu doğrulayamaz. Bu yüzden EA dinleyicisi yalnız loopback'te
  (127.0.0.1) ve token'lıdır, token yalnız konteyner içinde durur. Savunma katmanı olarak çekirdek EA'nın sayılarını
  sınırlar: bakiye/kâr-zarar mutlak değeri ≤ 1e12, fiyat 0…1e9, hacim 0…1e6, NaN/sonsuz reddedilir; geçersiz parasal
  değer 0 sayılır (günlük zarar ve kill-switch bozulmaz), geçersiz bakiye son geçerli değeri korur, geçersiz fiyatlı
  kote yok sayılır ve her biri olay günlüğüne `ea.invalid_value` (alan adı, ham değer olmadan) olarak yazılır. Aşırı
  iç içe JSON 400 alır.

## Sırlar

- `bot-token`, `vnc-password`, `allowed-chat-ids` → `prompt`; `bridge-token`, `ea-token` → `generate`.
- MT5 hesap şifresi manifestte yok; VNC ile girersin. Otomatik giriş istersen `MT5_PASSWORD`'u **yalnız** Secret olarak bağla.
- `.env` git dışında; `scripts/setup.sh` dosyayı `600` izinle yazar, sırları ekrana basmaz.
- Kit token'ları log, hata mesajı, manifest ve `doctor` çıktısında maskeler. MT5 başlangıç dosyası (şifre içerebilir)
  kalıcı diske değil `/tmp`'ye yazılır ve 60 sn sonra silinir.
- Panel kurulum sihirbazı (`/ui/api/wizard*`, ADMIN-UI.md → e): Telegram token'ı, sohbet kimlikleri, MT5 hesap numarası ve
  şifresi `DATA_DIR/ui-secrets.json`'da (izin 600) tutulur, log maskelemesine kaydedilir ve asla geri gönderilmez (token
  `…son4`, her sohbet kimliği `…son4`, hesap `…son3`, şifre hiçbir şey). Ortam değerleri yalnız bildirilir, panel deposuna
  kopyalanmaz. getMe testi token'ı yalnız `api.telegram.org`'a gönderir. `MODE`, `LIVE_ACK`, `CONFIRM_TRADES`, limitler,
  `BOT_*`, `EA_TOKEN`, `BRIDGE_TOKEN`, `HOOK_SECRET`, VNC `PASSWORD` ve `UI_*` kimlik değişkenleri sihirbaz şemasında yoktur (404).
- Panel girişi: kod varsayılanı `auto` (iletilen Komuta kimliği, yoksa günlükteki tek kullanımlık kurulum kodu / `/ui/reset`
  koduyla panel parolası; `UI_AUTH` önceliklidir). Koruma asla kapatılamaz (`allow_protection_off=False`).

## Panel eylemleri (yazma yüzeyi)

Sahibin kararıyla Telegram botunun yapabildiği her şey panelden de yapılabilir; panel artık emir açabilir, SL/TP
değiştirebilir, kapatabilir, iptal edebilir, başa baş yapabilir ve bot/strateji başlatıp durdurabilir
(`POST /ui/api/actions/{id}` + `/confirm`, ADMIN-UI.md → 2a). Korumalar:

- **Sabit kayıt, genel araç çağrısı yok:** eylem kimliği `actions_api.py` içindeki sabit bir sözlükte aranır; her kayıt tipli
  ve sınırlı bir şemayla tek bir kayıtlı `confirm=True` araca eşlenir (lot ≤ `MAX_LOT`, risk ≤ `MAX_RISK_PERCENT`, tam sayı
  ticket, sembol karakter kümesi, piyasanın ±%50'si içinde fiyat). Bilinmeyen kimlik → 404, bilinmeyen parametre → 422.
- **Her zaman iki adım:** önizleme → rastgele, tek kullanımlık, 60 sn geçerli, giriş yapmış kullanıcıya, eyleme ve tam
  parametrelerin özetine bağlı bir `confirm_id`. `CONFIRM_TRADES=false` iken de. `live` modda para eylemleri ayrıca yazılı
  bir ifade ister (`SEMBOL YÖN LOT`, ör. `XAUUSD BUY 0.01`, ya da eylem kelimesi). `GET` ile hiçbir şey çalışmaz.
- **Aynı çekirdek yolu:** çalıştırma, bir Telegram düğmesi gibi `stack.call(araç, argümanlar)` → aracın kendi önizlemesi →
  `stack.call(..., confirm_id)` şeklindedir. MODE korumaları, DEMO hesap şartı, sınırlar, `BOT_*` üst sınırları, risk kuralları,
  kill-switch, magic ayrımı ve `outcome_unknown` değişmeden geçerlidir; `confirmed=True` asla kullanılmaz. Köprünün
  `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP` ayarına dokunulmaz (panel kendi iki adımını kullanır).
- **Zarf:** giriş, CSRF + aynı host'tan `Origin`, kullanıcı başına dakikada 30 eylem çağrısı ve 5 açık onay, her önizleme/onay/ret
  için bir denetim günlüğü satırı (kullanıcı, eylem, sınırlı parametreler, sonuç; sır yok, onay kimliği yok). Kill-switch
  temizliği sürerken yeni emir reddedilir.
- **Panelden (ve bottan) hâlâ imkânsız:** `MODE`, `LIVE_ACK`, `CONFIRM_TRADES`, `MAX_LOT` / `MAX_RISK_PERCENT` / `BOT_*`
  yükseltme, kill-switch atlatma, `EA_TOKEN`/`BRIDGE_TOKEN`, herhangi bir `UI_*`.
- **Boş `ALLOWED_CHAT_IDS`** panel eylemlerini engellemez: panel onayı kendi başına bir insan onayıdır. O durumda tek onay
  kanalı paneldir; giriş korumasını açık (kapatılamaz) ve `UI_ALLOWED_EMAILS`'i dar tutun. Girişli bir panel oturumunu ele
  geçiren kişi yukarıdaki sınırlar içinde para hareket ettirebilir.

## Stop-loss kuralı ve çökme sonrası kurtarma

- **SL yalnız otomasyona (sahibin kararı).** Python stratejilerinin (`ctx.buy` / `ctx.sell`; anahtar `BOT_REQUIRE_SL`,
  varsayılan `true`) ve `mt5.buy` / `mt5.sell`'i köprü / MCP / eklenti / AI üzerinden çağıranların (anahtar
  `BRIDGE_REQUIRE_SL`, varsayılan `true`) emirleri SL taşımalı; yoksa `sl_required` koduyla reddedilir. Otomasyon SL'yi
  taşıyabilir ama kaldıramaz (`sl=0`); SL'si giriş / güncel fiyata `SL_MAX_DISTANCE_PERCENT` (varsayılan 20) içinde
  olmalı, yoksa `sl_invalid` (altında `sl=0.01` stop değildir; en küçük stop mesafesi aracı kurumun denetimidir).
  nan / inf fiyat, SL, TP ya da lot insanlar dahil herkes için reddedilir. Bir kişinin panel eylem kaydı ya da Telegram komutlarıyla verdiği emir SL
  istemez ve serbestçe kapatılabilir: bu o kişinin özgürlüğü ve sorumluluğudur. Ayrım tek yerdedir (`origin.py`): iki
  insan kanalı kendi çağrılarını işaretler, işaretsiz her şey otomasyondur (güvenli varsayılan).
  `BRIDGE_REQUIRE_SL=false`, kendi sistemini bağlayanın sorumluluğu üstlenmesi demektir. İki anahtar da yalnız ortam
  değişkenidir (panelden değişmez).
- **EA botlarına uygulanamaz:** barındırılan MQL5 EA emirlerini MT5 içinde kendisi açar. Bot başlatma önizlemesi bunu
  söyler ("EA botları kendi stoplarını yönetir, EA'nızın SL koyduğundan emin olun").
- **Yeniden başlatma raporu:** her açılışta bir kez, ilk EA senkronunda tek birleşik uyarı (Telegram + panelde
  `restart_report`): geri yüklenen mod, açık pozisyonu olan her birim (çalışan ve durmuş, kâr ve zarar, sınır durumu,
  sınır aşıldıysa yüksek öncelik işareti), çekirdek kapalıyken kapanan pozisyonlar (aracı kurum SL/TP/stop-out; birim
  başına ve toplam sonuç) ve süresi dolan ya da onaysız kalan komutlar. Bir şey olmadıysa "Kapalıyken etkinlik yok";
  sahip yine de sistemin döndüğünü bilir.
- **Geç teslim yok:** her komut `expires_at` taşır. Süresi geçmiş kuyruktaki komut `expired` olarak biter ve yeniden
  başlatmadan sonra da asla gönderilmez (EA da süresi geçmiş komutu reddeder). Teslim edilip onayı gelmeyen komut süre
  payından sonra `unknown` olur ve her senkronda EA'nın listeleriyle uzlaştırılır (bu komutların hepsi, sayfa sayfa, sabit
  bir sayıda kesilmeden) (OPEN `kb:<cmd_id>` yorumuyla, CLOSE
  ticket'la, CLOSE_ALL magic'le): çözülür ya da bir kez bildirilir, asla yeniden gönderilmez. EA'ya ulaşmadan süresi
  dolan kapatma, pozisyonu açık sayılı bırakır ve uyarı verir.
- **Durmuş birimler asla otomatik kapatılmaz.** Mod değişikliği, yeniden başlatma kuralı ya da kullanıcı tarafından
  durdurulan birimleri kill-switch izlemez; sınırları her senkronda salt okunur değerlendirilir, sınırı aşan birim
  yüksek öncelikli uyarı verir ve sürdükçe her `LIMIT_BREACH_REMINDER_MIN` dakikada bir hatırlatılır (varsayılan 60,
  `0` = hatırlatma yok). Kurtarma kodu hiçbir şey açmaz, kapatmaz, yeniden başlatmaz; pozisyon kapatan tek şey çalışan
  birimlerin kill-switch'idir ve yeniden deneme durumu (`close_attempts`, `close_retry_at`) veritabanında saklanır,
  yeniden başlatmadan sonra sürer.

## Bilmekte fayda var

- Onay kimlikleri ve olay tamponu bellekte: **tek replika** çalıştır (manifestte `replicas` yok = 1).
- EA ilk kurulumda konteyner içinde MetaEditor ile derlenir; derleme logunda `metaeditor: … Result: 0 errors` satırını kontrol et.
- Panelin arkasında uzak ekran (`/ui/vnc/`, yalnız `VNC_PROXY_ENABLED=true` ile; `examples/komuta-arayuz.yaml` açar): panel
  portunda yeni bir yüzey. Koruma: kenarda Komuta girişi + sayfa için panel girişi + WebSocket için 30 sn geçerli, tek
  kullanımlık, HMAC imzalı anahtar (kullanıcıya ve panel host'una bağlı, CSRF korumalı bir POST'tan) ve aynı host'tan `Origin`
  + noVNC içinde VNC şifresi. Hedef `127.0.0.1:3000`'e sabit, yalnız noVNC dosyaları sunulur, en çok 2 oturum, boşta kalan
  oturum 15 dk sonra kapanır. Bunların hepsini geçen MT5 masaüstünü kullanır (varsayılan manifestteki noVNC gibi). Ayrıntı: ADMIN-UI.md.
- `access` servis geneline uygulanır: köprüyü açarsan Komuta girişi kalkar; bu yüzden açık köprü manifesti uzak ekranı (3000) yayınlamaz (bkz. BRIDGES.md).
- Bu yazılım yatırım tavsiyesi değildir; otomatik işlem gerçek hesapta para kaybettirebilir.
