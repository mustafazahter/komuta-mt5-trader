[English](../ADMIN-UI.md) · Türkçe

# Yönetim arayüzü (`/ui`)

mt5-trader'ın çekirdeği uzak ekranlı MetaTrader 5 imajıdır; panel, Telegram botu ve köprü üstüne eklenen isteğe bağlı
katmanlardır. Yönetim paneli mod, hesap, EA bağlantısı, pozisyonlar, botlar, komut kuyruğu, ayarlar, kurulum rehberi ve
günlüğü gösterir ve **bir Telegram komutunun yapabildiği her şeyi** (emir açma, SL/TP, kapatma, iptal, başa baş, bot ve
strateji başlatma/durdurma) sabit bir eylem kaydı ve iki adımlı onayla yapabilir
([§2a](#2a-eylem-kaydı-telegram-eşdeğerliği)). Düz HTML/CSS/JS'dir (derleme yok, dış CDN/yazı tipi yok),
`stack_ui` (vendor edilmiş, isteğe bağlı komuta-stack-ui paketi; `stack-ui/scripts/sync-ui.sh` ile güncellenir) üzerine kuruludur ve **köprü portunda** (`HTTP_PORT`, varsayılan 8081) `/ui` altında çalışır.

İçindekiler

1. [Ekranlar](#1-ekranlar)
2. [Panel neyi yapar, neyi asla yapmaz](#2-panel-neyi-yapar-neyi-asla-yapmaz)
   - [2a. Eylem kaydı (Telegram eşdeğerliği)](#2a-eylem-kaydı-telegram-eşdeğerliği)
3. [Kurulum](#3-kurulum)
   - [e) İlk açılış kurulum sihirbazı](#e-ilk-acilis-kurulum-sihirbazi)
4. [Güvenlik modeli](#4-güvenlik-modeli)
5. [Ödünleşimler](#5-ödünleşimler)
6. [Ortam değişkenleri](#6-ortam-değişkenleri)
7. [Geliştirici notları](#7-geliştirici-notları)
8. [Doğrulama durumu](#8-doğrulama-durumu)

## 1. Ekranlar

| Sayfa | Ne gösterir | Eylem |
|---|---|---|
| **Genel bakış** (`/ui/`) | Büyük mod rozeti (DRY / DEMO / LIVE / KİLİTLİ), hesap (varlık, bakiye, serbest/kullanılan teminat, kaldıraç, hesap türü demo/gerçek, hesap no yalnız son 3 hane), EA bağlantısı (son senkron, sürüm; sessiz EA uyarısı), köprü/MCP (yerel mi açık mı, araç sayısı, Telegram), kill-switch, bugünkü K/Z (gerçekleşen + açık), ilk 8 pozisyon, son olaylar; `GET /ui/api/overview` `mode`: `{configured, effective, live_acknowledged, confirm_trades, boot, override, override_expires_at}` | **Hızlı işlemler**: alış / satış (onay penceresinde emir formu), anlık fiyat, tümünü kapat |
| **Pozisyonlar ve emirler** | Emir formu (alış/satış, sembol, lot ya da risk %, emir tipi, fiyat, SL/TP; eylem kaydının `params` şemasından üretilir, anlık fiyat düğmesi) ve canlı tablolar (3 sn); sahip etiketi magic'ten: elle / köprü (`EA_MAGIC`), bot adı, strateji adı | Emir **aç**, pozisyonu **kapat** / **kısmi kapat**, **SL/TP değiştir**, **başa baş**, bekleyen emri **iptal et**, **sembolü kapat**, **tümünü kapat** (hepsi eylem kaydıyla, önizleme + onay) |
| **Botlar ve stratejiler** | `BOT_*` üst sınırları; her birim için durum, sembol/periyot/magic, pozisyon, açık K/Z, bugün gerçekleşen, kullanım çubukları (günlük zarar, açık pozisyon, en büyük lot), kill-switch nedeni | **Başlat** (botlarda isteğe bağlı sembol / periyot), **Durdur**, botlarda **Durdur + pozisyonları kapat** (`bot.start`, `bot.stop`, `strategy.start`, `strategy.stop`, [§2a](#2a-eylem-kaydı-telegram-eşdeğerliği)); pasif düğme nedenini gösterir (`unavailable_reason`) |
| **Hesap ve bağlantı** (`baglanti.html`) | Etkin ve açılış modu, geçici mod varken geri sayım, modun anlamı; hesap (maskeli numara, sunucu, demo/gerçek rozeti, kaldıraç, para birimi); EA bağlantısı; uzak ekran durumu; otomatik giriş durumu; `GET /ui/api/connection`'dan 4 adımlı kontrol listesi | **Modu değiştir** (`mode.set`, [§2b](#2b-mod-değiştirme-modeset); her hedef `mode_targets` ile açılır/kapanır), **VNC ile bağlan**, kurulum sihirbazını aç |
| **Komutlar ve olaylar** | Komut kuyruğu durumları: sırada (`queued`), gönderildi (`sent`), onaylandı (`done`), başarısız (`failed`/`expired`/`unknown`), `dry`; olay günlüğü | Durum süzgeci |
| **Ayarlar** | Kilitli korumalar (MODE, LIVE_ACK, CONFIRM_TRADES, MAX_LOT, MAX_RISK_PERCENT, …), bot üst sınırları, takma adlar, panel erişimi, değişiklik kaydı | Yalnız `DEFAULT_SYMBOL`, `DEFAULT_LOT` (≤ `MAX_LOT`), `SYMBOL_ALIASES` düzenlenir / sıfırlanır |
| **Kurulum rehberi** | 4 adım canlı kontrol listesi: Telegram (token var mı, bot çalışıyor mu, izinli sohbet sayısı), MT5 hesabına VNC ile giriş adımları, EA derleme kontrol listesi (`install-ea.sh` yolları, `Result: 0 errors`), aracı kurum adımı (`BROKER_SERVERS` ile sunucu listesi, sembol son eki); gizli değerlerin durumu (`…son4`) | — |
| **Günlük** | `order.error`, kill-switch ve strateji hataları; bu süreçteki WARNING+ uygulama kayıtları (sırlar `***`, iz kaydı yok) | Yenile |

Açık ve koyu tema (`prefers-color-scheme`, üst çubuktaki düğmeyle seçilebilir), 860 px altında alt menü
(Genel, İşlemler, Botlar, Hesap, Geçmiş, Ayarlar; Kurulum ve Günlük Ayarlar'ın alt sekmeleri), 640 px altında tablolar
kart görünümüne geçer.

**Her sayfada üst çubuk:** mod rozeti, EA rozeti, **TR | EN** dil düğmesi (telefonda tek 44 px düğme) ve **VNC aç**
düğmesi. Düğme `POST /ui/api/vnc/ticket` çağırır ve dönen `url`'yi yeni sekmede açar (sekme tıklamanın içinde açılır,
panelden ayrılır ve bilet gelince adrese yönlenir; açılır pencere engelleyicileri buna izin verir).
`connection.vnc.available` false iken düğme pasiftir (odaklanabilir kalır), ipucu / bildirim nedenini söyler: kapalı
(`VNC_PROXY_ENABLED=false`) ya da ulaşılamıyor. `/connection` 15 sn'de bir sorgulanır, sekme gizliyken durur.

**Dil (TR / EN).** Kaynak dil Türkçedir; `ui/i18n-en.js` İngilizce sözlüktür (statik işaretleme, çalışma anı metinleri,
hata kodu mesajları, API'nin `label_key` / `help_key` / adım ve mod anahtarları, çekirdeğin iki dilli önizleme satırları).
Seçim tarayıcıda (`kui-lang`) ve sunucuda (`PUT /ui/api/wizard/UI_LANGUAGE`) saklanır; ilk ziyarette sunucuda kayıtlı dil,
yoksa tarayıcı dili kullanılır. `<html lang>`, `<title>`, ipuçları ve aria etiketleri buna uyar; sayılar, tarihler ve para
etkin yerel ayarla (`Intl`) yazılır. Dil değişince sayfa yeniden yüklenir.

**Yeniden başlatma raporu (genel bakış).** `/overview` içinde `restart_report` varsa en üstte bir kart çıkar: yeniden
başlatma sonrası mod (geri yüklendi / canlı geri yükleme bekliyor), açık pozisyonlu her birim (durum rozeti, işaret, ok ve
kâr/zarar sözcüğüyle K/Z, sınır aşımı), kapalıyken kapanan pozisyonlar (toplamla) ve uygulanmayan komutlar (süresi doldu /
sonucu bilinmiyor) için açılır listeler, bildirim metni ve bir birim sınırı aşmışsa YÜKSEK ÖNCELİK uyarısı. Sessiz sürüm
sistemin geri geldiğini ve bir şey olmadığını söyler. **Kapat** her rapor (`at`) için tarayıcıda hatırlanır.

**Durduruldu ama sınır aşıldı.** `stopped_over_limit` olan birim (botlar sayfası, yeniden başlatma raporu) sınır nedeniyle
birlikte tehlike kutusu ve **Pozisyonları kapat** gösterir: tek pozisyon doğrudan `position.close` onayına gider, birden
fazlaysa her ticket için ayrı onaylı bir liste açılır. Hiçbir şey otomatik kapatılmaz.

**Mod geri yükleme, hesap profilleri.** Mod kartı "yeniden başlatma sonrası geri yüklendi", bekleyen canlı durumunu ("canlı,
hesap denetimini bekliyor") ve süre yoksa "süresiz" gösterir. Hesap ve bağlantı sayfası demo ve canlı profilleri (maskeli
numara, sunucu, kaynak, parmak iziyle eşleşen ETKİN), hesap kartında `account.profile` ve `profiles.switching.state`
`idle` değilken ilerleme panelini (MT5 yeniden başlatılıyor → hesap bekleniyor → etkin / başarısız) `timeout_at`'e geri
sayımla gösterir (sayfa `/connection`'ı 5 sn'de bir sorgular, sekme gizliyken durur). Sihirbazın 4. adımı "MT5 hesapları"
demo ve canlı profil kartları (`mt5_accounts` alanları, yalnız yazılan şifreler, ortam rozeti / geçersiz kıl / sıfırla) ve
yalnız hiçbir profil alanı dolu değilken tek hesap alanlarını içerir.

**Hesap değiştiren mod geçişi.** `mode.set` penceresi `mode_change.account_switch` (nereden → nereye, MT5 yeniden başlar,
önce birimler durur, ~1-3 dk, zaman aşımı) ve `account_note` gösterir. `open_positions.ack_required` ise ZORUNLU bir kutu
("ayrıldığım hesaptaki pozisyonlar brokerda açık ve yönetimsiz kalır", sayılar ve birimlerle) çıkar; işaretlenince
`ack_open_positions: true` ile yeni önizleme istenir (bayrak önizleme parametre özetine dahildir; yeni onay kimliği ve geri
sayım) ve Onayla ancak o zaman açılır. Bekleyen canlı sonucu, canlının canlı hesap bağlanınca uygulanacağını ve zaman
aşımında otomatik iptal edileceğini söyler. Emir formunda SL isteğe bağlıdır (stratejiler ve köprü çağıranlar SL vermeli;
`sl_required`).

**İsteğe bağlı panel şifresi (sihirbaz 2. adım).** `UI_AUTH=auto` ya da `password` ve henüz şifre yoksa adım
"Panel şifresi koymak ister misiniz? (isteğe bağlı)" diye sorar: **Şifre belirle** (yeni + tekrar) ya da **Şimdilik atla**
(yalnız bu çalıştırma için). Kayıtlı şifre varsa **Şifreyi değiştir** (mevcut + yeni + tekrar) sunar. Yalnız kitin CSRF
korumalı `POST /ui/api/auth/password` ucuna gönderir (`{new}`, kayıtlı şifre varsa ayrıca `current`), her gönderimden sonra
alanları temizler ve hiçbir şey saklamaz; sunucunun `weak_password` / `invalid_password` / `password_managed_by_env`
mesajları alanın altında görünür; başarıda diğer oturumlar kapatılır. `UI_AUTH=komuta` iken yalnız şifreyle girişin kapalı
olduğunu ve ortamda `UI_AUTH=auto` ile açıldığını anlatır (panelden değiştirilemez); `UI_PASSWORD` varsa şifrenin ortamdan
geldiğini söyler; korumasız oturumda salt okunurdur.

**İlk açılış kurulum sihirbazı.** `GET /ui/api/wizard` `done: false` dedikçe genel bakış 5 adımlı sihirbazı açar: dil,
panel erişimi (nasıl giriş yaptığınız; parola yoksa servis günlüğündeki kurulum kodu), Telegram (**Test et** düğmeli token,
izinli sohbet kimlikleri; isteğe bağlı), MT5 hesabı (yeniden başlatma notuyla otomatik giriş alanları ve seçenek olarak
**VNC ile bağlan**; isteğe bağlı) ve **Kurulumu tamamla** düğmeli özet (`POST /wizard/complete`). Her adım atlanabilir;
**Sonra** bu sekme oturumu için kapatır. Menüdeki **Kurulum sihirbazı**, bağlantı sayfası ve kurulum rehberinden yeniden
açılır. Her alan kendi başına kaydedilir (`PUT /wizard/{name}`, API'den satır içi hata); ortam değişkeninden gelen değer
maskeli önizleme, **ortamdan** rozeti ve **panelde geçersiz kıl** düğmesiyle dolu görünür; sırlar yalnız yazılır, kaydedince
alan temizlenir.

**Onay penceresi.** Her yazma işlemi tek bir erişilebilir pencereden geçer (odak tuzağı, Esc, telefonda alttan açılan
sayfa): 1. adım çekirdeğin kendi önizlemesini, parametreleri, PARA / CANLI rozetlerini ve 60 sn geri sayım halkasını
gösterir; `live_phrase_required` ise tam ifadeyi gösterir ve onay düğmesi yazılan metin eşleşince açılır (büyük/küçük harf
ve fazla boşluk önemsiz; son kararı sunucu verir). Onay bir kez gönderilir (çift tıklama koruması). Her hata kodunun açık bir
mesajı vardır; 504 `outcome_unknown` körlemesine yeniden denememeyi ve önce pozisyonlara bakmayı söyler. Her sonuçtan sonra
veriler tazelenir.

Yükleme ve hareket: her veri alanı ilk yanıt gelene kadar iskelet (skeleton) gösterir (ilk yükleme başarısızsa "Tekrar dene" düğmesi çıkar); tazelemeler değerleri yerinde günceller ve yalnız değişen değeri kısaca vurgular. Sekme gizliyken sorgulama durur, sekme görününce hemen tazelenir. Sayfalar arası geçişte belgeler arası view transition kullanılır (kabuk yerinde kalır, içerik geçiş yapar; desteklemeyen tarayıcıda düz geçiş) ve menü hedefleri üzerine gelince/odaklanınca önceden yüklenir. `prefers-reduced-motion` açıksa tüm hareket kapanır. `UI_ALLOWED_HOSTS` uyarı bandındaki **Tekrar gösterme** düğmesi bandı o tarayıcıda kalıcı olarak gizler (`localStorage`).

## 2. Panel neyi yapar, neyi asla yapmaz

Yapar (hepsi girişli, hepsi CSRF korumalı):

- **Her Telegram eylemi**, sabit eylem kaydı ve iki adımlı onayla ([§2a](#2a-eylem-kaydı-telegram-eşdeğerliği)): piyasa/limit/stop
  emri açma, SL/TP değiştirme, kapatma (tam veya kısmi, ticket veya sembolle), tümünü kapatma, bekleyen emri iptal,
  başa baş, EA botu ve Python stratejisi başlatma/durdurma, anlık fiyat okuma ve riskten lot hesaplama. Sunucu Telegram
  ve MCP'nin kullandığı **aynı** `confirm=True` aracını kısayolsuz çağırır (`allow_shortcut=False`, asla
  `confirmed=True` değil): önce aracın kendi önizlemesi gösterilir, ikinci çağrı çalıştırır. Bu yüzden çekirdeğin tüm
  korumaları geçerlidir: `MODE=demo`'da gerçek hesap reddedilir (`not_demo_account`), `live` + `LIVE_ACK` yoksa kilitli
  (`live_not_acknowledged`), `dry`'da emirler yalnız kaydedilir (EA botu başlamaz: `mode_dry`), EA kapalıysa
  `ea_offline`; sınırlar, risk kuralları, `BOT_*` üst sınırları, kill-switch ve magic ayrımı yürürlükte kalır.
- Eski, rota başına risk azaltan uçlar (`POST /positions/{ticket}/close`, `/positions/close-all`,
  `/orders/{ticket}/cancel`, `/units/{name}/stop`) istek/yanıt biçimini korur ve aynı motorda çalışır
  (kullanıcı/parametre bağı, tek kullanım, hız sınırı, denetim).
- **Güvenli ayarlar:** `DEFAULT_SYMBOL`, `DEFAULT_LOT` (asla `MAX_LOT` üstü), `SYMBOL_ALIASES`. Değer
  `DATA_DIR/ui-settings.db`'ye yazılır (izin 600), ortam değişkeninin üstüne geçer, yeniden başlatmada korunur;
  her değişiklik kim/ne zaman/eski/yeni olarak kaydedilir. "Sıfırla" ortam değerine döner.

Asla yapmaz (testler doğrular: `tests/test_ui.py::test_write_surface_is_known_and_money_only_through_the_registry`,
`tests/test_actions_api.py`):

- modu `mode.set` eylemi (§2b: iki adım, korumalı panel, canlı için ifade + ön koşullar, HMAC imzalı mod dosyasına kaydedilir) dışında
  herhangi bir yolla değiştirme, `MODE`/`LIVE_ACK`'i ortama yazma ya da modu kalıcı kaydetme, `CONFIRM_TRADES`'i
  kapatma, `MAX_LOT`, `MAX_RISK_PERCENT` veya `BOT_*` üst sınırlarını yükseltme, kill-switch'i atlatma, bir eylemle
  `EA_TOKEN`/`BRIDGE_TOKEN` ya da herhangi bir `UI_*` değerini ayarlama (bunlar yalnız ortam değişkenidir; Telegram botu
  da yapamaz);
- herhangi bir aracı serbestçe çağıran genel bir uç: eylem kimliği sabit bir sözlükte aranır, hiçbir istek alanı bir araç
  veya fonksiyon adı taşıyamaz, bilinmeyen parametre adları reddedilir;
- bir eylemi tek adımda, `GET` ile ya da başka bir kullanıcıya, başka bir eyleme veya başka parametrelere verilmiş bir
  `confirm_id` ile çalıştırma;
- sırrı geri gösterme: `TELEGRAM_BOT_TOKEN`, `BRIDGE_TOKEN`, `EA_TOKEN`, `HOOK_SECRET`, `PASSWORD` yalnız
  "tanımlı/tanımsız" ve `…son4` olarak görünür;
- giriş korumasını kapatma: `mount_ui(allow_protection_off=False)` ile bu akış mt5-trader'da yoktur (`UI_FORCE_PROTECTION`
  verilmese de koruma hep açık).

### 2a. Eylem kaydı (Telegram eşdeğerliği)

Kod: `src/mt5_trader/actions_api.py` (`REGISTRY`, `ActionEngine`). Uçlar `/ui/api` altında (her panel rotası gibi giriş +
CSRF/Origin):

| Yöntem + yol | Gövde | Sonuç |
|---|---|---|
| `GET /actions` | — | `{ok, mode, live, limits: {confirm_ttl_s, rate_per_min, max_pending}, actions: [...]}` |
| `POST /actions/{id}` | `{"params": {...}}` | para/risk azaltan eylem: `{ok, action, needs_confirmation: true, confirm_id, expires_in: 60, live_phrase_required, live_phrase, preview: {title, text, params, mode, risk}}`; okuma eylemi: `{ok, action, result}` (hemen çalışır, hiçbir şey değişmez) |
| `POST /actions/{id}/confirm` | `{"confirm_id": "...", "typed"?: "...", "params"?: {...}}` | `{ok, action, result}` (aracın kendi sonucu, ör. `status: done / pending / dry`) |

`actions` öğeleri: `{id, group, label, label_key, risk: read|low|money, needs_confirm, live_phrase_required, available,
unavailable_code, unavailable_reason, params: [{name, type: int|float|str|bool|choice, label, required, min, max, choices,
default}]}`. `label` ve `unavailable_reason` Türkçe metindir; `label_key` (`action.<id>`) sabittir. `available` mod, EA
bağlantısı, hesap türü, kill-switch ve bot/strateji varlığından çekirdeğin kendi korumalarıyla hesaplanır; aynı kontrol
önizlemeyi de reddeder.

**Onay kimliği** `uc_` + 24 rastgele bayttır; tek kullanımlıktır (reddedilen deneme dahil her deneme tüketir), 60 sn
geçerlidir, giriş yapmış kullanıcıya, eylem kimliğine ve doğrulanmış parametrelerin SHA-256 özetine bağlıdır. Onayla
birlikte `params` gönderilirse aynı özeti vermelidir. Çekirdeğin kendi stack onay kimliği sunucuda kalır. Kullanıcı başına
en çok 5 açık onay ve dakikada 30 eylem çağrısı (önizleme, onay, okuma ve rota başına uçlar aynı bütçeyi paylaşır). Hepsi
bellekte, süre dolunca temizlenir (tek replika).

**Canlı mod ifadesi.** Etkin mod `live` iken (`MODE=live` + `LIVE_ACK` ya da çalışma anı geçişi, §2b) her `money` eylemi ayrıca önizlemede dönen ifadeye
(`live_phrase`) eşit bir `typed` ister. Emirler: aracı kurumun sembolü ve planlanan lotla `SEMBOL YÖN LOT`, ör.
`XAUUSD BUY 0.01`. Diğer para eylemleri: eylem kelimesi, `DEGISTIR` (SL/TP), `BASABAS` (başa baş), `BASLAT`
(bot/strateji başlatma). Karşılaştırma büyük/küçük harf ve fazla boşluk gözetmez. Yanlış ya da eksik ifade reddedilir
(`phrase_mismatch` / `phrase_required`), hiçbir şey çalışmaz ve onay kimliği harcanır. Risk azaltan eylemler (`low`)
ifade istemez. `demo` ve `dry`'da açık ikinci adım yeterlidir. Riskle boyutlanan emirde ifadedeki lot, önizleme anında
planlanan lottur.

**Sınırlar** (422 `invalid_params`): lot 0.01 … `MAX_LOT`; `risk_percent` en çok `MAX_RISK_PERCENT`; ticket 1 … 2^63-1;
sembol `[A-Za-z0-9._#-]{1,32}`; fiyat/SL/TP sonlu, ≥ 0 ve güncel orta fiyatın ±%50'si içinde (yazım hatası koruması;
fiyat önce EA'dan istenir, fiyat/SL/TP verilmiş ama güncel fiyat alınamıyorsa eylem 409 `no_quote` ile reddedilir, asla
kontrolsüz geçmez; fiyat/SL/TP'siz piyasa emri fiyat gerektirmez); yüzde 1 … 100; `buffer_points` 0 … 100000; bot/strateji adları yalnız yüklü birimlerden; periyot sabit
listeden; mantıksal değerler JSON boolean olmalı; lot ile `risk_percent` birlikte verilmez; SL/TP değişikliği SL ya da TP
ister.

**Hata kodları** (gövde `{ok: false, error: {code, message}}`): 400 `bad_request`, `not_confirmable` (okuma eylemi);
404 `unknown_action`; 422 `invalid_params`; 429 `rate_limited`, `too_many_pending`; 409 `confirm_unknown`,
`confirm_expired`, `confirm_mismatch` (başka eylem/parametre; başka bir kullanıcının sunduğu `confirm_id` `confirm_unknown`
yanıtı alır ve sahibi için geçerli kalır), `no_quote`, `phrase_required`, `phrase_mismatch`,
`mode_changed`, `ea_offline`, `not_demo_account`, `live_not_acknowledged`, `mode_invalid`, `mode_dry`, `kill_switch`, mod değiştirme kodları (§2b: `unprotected`, `mode_unchanged`, `account_unknown`, `live_cooldown`, `live_hourly_cap`),
`unavailable` (bot/strateji yok) ve her çekirdek araç hatası (`not_found`, `no_price`, `invalid_price`,
`already_running`, risk kuralı kodları ...); araç zaman aşımına uğrayıp sonuç bilinmiyorsa 504 ve
`error.outcome_unknown: true` (tekrar denemeden önce durumu kontrol edin).

**Kill-switch.** Öldürülmüş bir birimin açık pozisyonları sürdükçe (temizlik devam ederken) yeni emir reddedilir
(`kill_switch`); anahtar önizleme ile onay arasında tetiklenirse de. Bir birimi başlatmak, sınırı hâlâ aşılmışsa ya da
kill-switch temizliği sürüyorsa reddedilir. Risk azaltan eylemler açık kalır.

**Onay kanalı.** Panel onayı kendi başına bir insan onayıdır: boş `ALLOWED_CHAT_IDS` (ya da hiç Telegram botu olmaması)
panel eylemlerini engellemez. O durumda tek onay kanalı paneldir; giriş korumasını açık tutun (mt5-trader'da kapatılamaz)
ve `UI_ALLOWED_EMAILS`'i dar tutun. Panel `CONFIRM_TRADES=false` iken de hep iki adım kullanır (bu ayar yalnız Telegram
düğmesini kaldırır).

**Eşdeğerlik matrisi** (bir Telegram komutu veya işlem aracı buraya girmeden ya da açıkça hariç tutulmadan eklenirse
`tests/test_actions_api.py` başarısız olur):

| Telegram komutu | Araç | Panel eylem kimliği | Risk | Onay |
|---|---|---|---|---|
| `/al` | `mt5.buy` | `order.buy` | money | 2 adım + canlı ifade `SEMBOL BUY LOT` |
| `/sat` | `mt5.sell` | `order.sell` | money | 2 adım + canlı ifade `SEMBOL SELL LOT` |
| `/kapat <ticket> [50%]` | `mt5.close` | `position.close` (`ticket`, `percent`) | low | 2 adım |
| `/kapat <sembol> [50%]` | `mt5.close` | `positions.close_symbol` (`symbol`, `percent`) | low | 2 adım |
| `/hepsinikapat [sembol]` | `mt5.close_all` | `positions.close_all` | low | 2 adım |
| `/sl`, `/tp` | `mt5.modify` | `position.modify` (`ticket`, `sl`, `tp`; 0 kaldırır) | money | 2 adım + canlı ifade `DEGISTIR` |
| `/be <ticket\|hepsi> [point]` | `mt5.breakeven` | `position.breakeven` | money | 2 adım + canlı ifade `BASABAS` |
| `/iptal` | `mt5.cancel` | `order.cancel` | low | 2 adım |
| `/botbaslat` | `mt5.bot_start` | `bot.start` (`name`, `symbol`, `timeframe`) | money | 2 adım + canlı ifade `BASLAT` |
| `/botdurdur [kapat]` | `mt5.bot_stop` | `bot.stop` (`name`, `close_positions`) | low | 2 adım |
| `/strateji ac` | `mt5.strategy_start` | `strategy.start` | money | 2 adım + canlı ifade `BASLAT` |
| `/strateji kapat` | `mt5.strategy_stop` | `strategy.stop` | low | 2 adım |
| `/fiyat` | `mt5.price` | `market.price` | read | yok |
| `/risk` | — (ortak `commands.risk_plan`) | `risk.calc` | read | yok (emir açmaz) |
| `/pozisyonlar`, `/bekleyen` | `mt5.positions`, `mt5.orders` | sayfa: `GET /ui/api/trading` | read | — |
| `/bakiye` | `mt5.account` | sayfa: `GET /ui/api/overview`, `GET /ui/api/connection` | read | — |
| `/mod` | `mt5.status` | sayfa: `GET /ui/api/overview`, `GET /ui/api/connection` (mod durumu) | read | — |
| `/mod dry\|demo\|live` | — (bilerek araç yok, `mode_control.py`) | `mode.set` (`mode`: `dry`/`demo`/`live`, isteğe bağlı bool `ack_open_positions`, grup `system`) | money | 2 adım; hedef live: `LIVE I-ACCEPT-THE-RISK` ifadesi + ön koşullar (§2b); hesap profilleri: açık pozisyon onayı = Telegram `ACIK` (§2b-1) |
| — (yalnız panel) | — (bilerek araç yok, `mode_control.py`) | `terminal.restart` (parametre yok, grup `system`) | low | 2 adım; üst çubuktaki "MT5'i yeniden başlat" düğmesi; önizleme nelerin yarıda kaldığını listeler (EA 1-3 dk bağlı olmaz, birimler durur, açık pozisyon/emirler aracı kurumda kalır, kaydedilmemiş MT5 grafikleri); yalnız korumalı panel; 3 dk bekleme (MT5 açılırken canlı hesap değişimi de reddedilir, `restart_in_progress`); hesap değişimi sürerken reddedilir; köprü, MCP, araç, eklenti, webhook ya da Telegram'dan asla |
| `/botlar`, `/botdurum`, `/strateji liste\|durum` | `mt5.bots`, `mt5.bot_status`, `mt5.strategies` | sayfa: `GET /ui/api/units` | read | — |
| `/otoislem` | `mt5.autotrading` | sayfa: `GET /ui/api/overview` (`account.terminal_trade_allowed`) | read | — |

Bilerek hariç: `/yardim` ve yerleşik `/help` (panel eylemlerini kendisi listeler), `/id` (Telegram sohbet kimliği, panelde
anlamsız), `/start` (Telegram karşılaması). Eklentilerin açılışta eklediği komutlar (`plugins/`) geliştirici alanıdır ve
kayda girmez. Ne botun ne panelin kapsamında: `MODE`/`LIVE_ACK`'i ortama yazma (yalnız §2b'deki çalışma anı geçişi
vardır), `CONFIRM_TRADES`, `MAX_LOT`/`MAX_RISK_PERCENT`/`BOT_*` yükseltme, kill-switch atlatma, `EA_TOKEN`/`BRIDGE_TOKEN`,
herhangi bir `UI_*`.

### 2b. Mod değiştirme (`mode.set`)

Sahibin kararı: mod panelden ve Telegram'dan (`/mod dry|demo|live`), canlıya geçiş dahil, çift onayla değiştirilebilir.
Kod: `src/mt5_trader/mode_control.py`; `mode.set` kayıt girdisinin **yığın aracı yoktur** (`tool=None`), bu yüzden
köprü, MCP, eklenti ya da yapay zekâ ajanı ona ulaşamaz (`tests/test_mode_switch.py` araç kaydını, köprü manifestini ve
MCP `tools/list`'i tarar).

- **Yeniden başlatmada korunur.** Açılış modu ortamdaki `MODE`'dur (+ `LIVE_ACK`). Geçiş etkin modu değiştirir ve
  seçimi `DATA_DIR/mode-state.json`'a kaydeder (600, atomik, `DATA_DIR/mode-state.key` ile HMAC imzalı; alanlar
  `version, mode, selected_at, actor (kimlikler maskeli), channel, expires_at, account_fp, live_ack_by_switch, hmac`;
  `account_fp` hesap no+sunucunun tuzlu özetidir, ham hesap no asla). Yazma bellekteki değişiklikle aynı adımdadır;
  başarısız olursa geçiş reddedilir (`mode_persist_failed`). Açılış moduna geri geçmek dosyayı siler. Ortama hiçbir şey
  yazılmaz. Canlıya geçiş çalışma anı LIVE_ACK'idir ve yalnız o geçişle verilir.
- **Açılışta geri yükleme.** Bozuk dosya (anahtar yok, okunamıyor, değiştirilmiş, başka sürüm, süresi dolmuş) WARNING ve
  Telegram uyarısıyla yok sayılır ve `*.rejected` olur. dry/demo hemen geri yüklenir. Kayıtlı live ilk EA senkronunda
  yalnız hesap parmak izi eşleşirse ve panel koruması kapalı değilse geri yüklenir; o zamana kadar açılış modu
  gösterilir (`restore_pending: true`); değilse açılış modu, dosya silinir, "canlı geri yüklenmedi" uyarısı. Geri yükleme
  `MODE RESTORED mode=… selected_at=… actor=…` yazar ve izinli sohbetleri uyarır; panelde `connection.mode.restored` /
  `restored_at` / `restored_note` gösterir. Birimler yeniden başlatmadan sonra yalnız `mode_at_start` geri yüklenen (ya da
  bekleyen) modla aynıysa devam eder.
- **Süre (isteğe bağlı).** `MODE_OVERRIDE_TTL_HOURS` (varsayılan `0` = süresiz): canlı seçim bu kadar saat sonra açılış
  moduna döner (mutlak, yeniden başlatmalarda korunur).
- **İki adım.** `POST /actions/mode.set` `{"params": {"mode": "live"}}` → önizleme (`preview.mode_change`: `from`, `to`,
  `boot_value`, `account: {login_masked, server, kind: demo|real|unknown}`, `ea_online`, `open_positions`,
  `pending_orders`, `units_to_stop` (`[{name, kind, pending_orders}]`), `pending_orders_warning` (metin ya da null), `real_account_warning` (metin ya da null), `expires_at`,
  `phrase_required`, `phrase`) → `confirm_id` ile `POST /actions/mode.set/confirm` (aynı
  bağ: kullanıcı + eylem + parametreler, tek kullanım, 60 sn). Hedef `live`: `typed` `LIVE I-ACCEPT-THE-RISK` olmalı
  (büyük/küçük harf ve fazla boşluk gözetilmez); yanlış ya da eksik ifade reddedilir ve kimliği harcar. Hedef
  `dry`/`demo`: açık ikinci adım yeterlidir. Sonuç: `{ok, action, result: {value, boot_value, boot_env, override,
  override_expires_at, ttl_hours, stopped_units}}`.
- **Ön koşullar** (önizlemede ve onayda yeniden denetlenir; kod `error.code`'da, saniye `error.retry_after_s`'de): panel
  oturumu korumalı (`komuta`/`password` girişi; korumasız panel her mod değişikliğini reddeder, `unprotected`); hedef
  mevcut moddan farklı (`mode_unchanged`). Yalnız live için: EA bağlı (`ea_offline`), hesap türü biliniyor
  (`account_unknown`), panel koruması sistem özelliği olarak açık (`unprotected`; aynı denetim Telegram `/mod live`'ı da
  engeller), son 10 dakikada canlıya geçiş yok (`live_cooldown`), süreç başına kayan bir saatte en çok 3 canlı
  geçiş (`live_hourly_cap`). dry/demo'ya geçiş her zaman serbesttir (EA kapalıyken de).
- **Yan etkiler.** Etkin modun her değişimi (geçiş ya da süre dolması) öncesinde verilmiş onayları geçersiz kılar: panel
  `confirm_id` → `mode_changed`; yığının kendi onay kimlikleri (Telegram düğmesi, köprü, MCP) → `confirm_expired`.
  Çalışan/başlayan her EA botu ve strateji pozisyonları kapatılmadan ve kill-switch olmadan durdurulur (botlara
  `DETACH_EA` da gider); normal onayla yeniden başlatın. EA etkin modu bir sonraki `/ea/sync`'te alır. Açık pozisyon ve
  emirler asla kapatılmaz. GERÇEK hesapta hedef demo/dry ise önizleme bu modun kapatma dahil işlemi reddettiğini uyarır
  (pozisyonlar açık ve yönetimsiz kalır; uzak ekranı kullanın ya da geri geçin); canlı sürenin dolup bu duruma dönmesi
  WARNING yazar ve izinli Telegram sohbetlerini uyarır. Durdurulan birimlerin bekleyen emirleri iptal edilmez (otomatik
  iptal yok) ve dolabilir: önizleme bunları birim başına sayar ve önce iptal eylemiyle iptal etmeyi ya da uzak ekranı
  kullanmayı söyler. Yeniden başlatmadan sonra birim yalnız açılış modunda başlatıldıysa (`mode_at_start`) devam eder;
  değilse `restart: mode differs / unknown` nedeniyle durdurulur.
- **Listeleme.** `GET /actions` içindeki `mode.set` girdisinde ayrıca `mode` (güncel `value`, `boot_value`, `override`,
  `override_expires_at`) ve `mode_targets: {dry|demo|live: {available, unavailable_code, unavailable_reason,
  retry_after_s, phrase_required}}` bulunur. `available` yalnız hiçbir geçiş mümkün değilse (korumasız panel) `false`
  olur; hedef bazında durum (ör. bekleme süresindeki live) `mode_targets`'tadır.
- **Denetim.** Her geçiş: WARNING satırı `MODE SWITCH actor=<panel:kullanıcı|telegram:kullanıcı@sohbet>
  channel=<panel|telegram> <eski> -> <yeni> expires=<iso|never>` (logger `mt5_trader.mode`), retler ve süre dolması da;
  ayrıca `mode.changed` günlük olayı (yalnız denetim, durum olarak geri okunmaz) ve olağan `UI action …` satırları.

### 2b-1. Hesap profilleri (ayrı demo ve canlı MT5 hesabı)

**Son incelemenin eklediği korumalar** (belirtildiği yerde profilli ve profilsiz):

- **Canlı kendi hesabına bağlı (her senkron).** Mod canlıyken EA'nın bildirdiği hesap, canlının uygulandığı parmak
  iziyle (kayıtlı `account_fp`; ortamdan canlı açılışta canlı profil varsa onun parmak izi; ikisi de yoksa bağ yok, tek
  hesap davranışı) eşleşmelidir. Eşleşmezse ya da hesap yoksa: birimler durur, WARNING + uyarı; çalışma anı canlısı
  açılış moduna döner (kayıtlı seçim geri alınır); ortamdan canlı açılış `locked` tutulur (`Settings.account_lock`,
  yalnız bellekte): EA `mode: locked`, `live_ack: false` alır, yeni işlem komutları reddedilir ve kuyruktakiler
  `live_account_mismatch` ile biter; hesap yeniden eşleşene kadar. Herhangi bir profil değeri varken canlı profili
  eksik ortam `MODE=live` `live_profile_missing` olarak kilitlenir. Çalışma anı canlısı hesap no + sunucusu olan bir
  hesap ister (`account_unknown`). `account` bloğu olmayan senkron hesap yok sayılır. EA'ya canlı izni yalnız hesap
  denetimi o senkronda tamamlandıysa verilir (kapalı başarısızlık). Eski tek hesaplı ortam-canlı kurulumda (hiç profil
  değeri yok) bağ YOKTUR. `connection.mode.account_lock` `live_account_mismatch` / `live_profile_missing` / `null` bildirir.
- **Bekleyen geçiş.** Zaman aşımı hesap eşleşmesinden önce denetlenir (süresi dolmuş geçiş, yeniden başlatmadan hemen
  sonra da, asla canlı uygulamaz). `account_switch` sürerken her geçiş reddedilir (`account_switch_pending`); yalnız
  mevcut mod (`locked` iken: `dry` ya da `demo`, iptal edip oraya geçer) onu iptal eder (iki adım, ifade yok; `preview.mode_change.cancel_pending: true`, `account_note: "switch.cancel"`): kayıtlı
  seçim geri alınır; MT5 yine de diğer hesaba girebilir ve hesap koruması hesap moda uyana kadar işlemi kapalı tutar.
- **Ortam üstündür.** Kayıt `boot_mode`'u (geçiş anındaki ortam `MODE`'u, HMAC içinde) taşır. Açılışta ortam `MODE`'u
  farklıysa: dosya `*.rejected` olur, "saved mode file ignored: MODE in the environment changed" uyarısı; `mt5-ini`
  yardımcısı aynı işlevi kullanır (`mode_state._record_problem(..., env_mode=...)`). `boot_mode` alanı olmayan eski
  dosyalar: kayıtlı live yalnız `MODE=live` iken geçerlidir.
- **Onay**, ayrılan hesabın pozisyonları ya da hesap türü bilinmiyorsa da gerekir.
- **Yeniden başlatma sonucu.** `supervisorctl restart` işçi iş parçacığında en çok 120 sn beklenir; sıfır olmayan çıkış
  ya da zaman aşımı bekleyen geçişi hemen iptal eder (live) / başarısız sayar (demo). Bekleyen geçişle çekirdek yeniden
  başlar ve ilk senkronda başka hesap bildirilirse yeniden başlatma bir kez daha istenir (ya da yapılamadığı bildirilir).
- **Başlangıç yardımcısı çıkış 5:** bir profil var (panel ya da ortam) ama hesap güvenle seçilemiyor (yardımcı çökerse
  de): giriş satırı yazılmaz, eski tek hesap asla kullanılmaz, MT5 kendi kayıtlı girişini kullanır ve canlı hesap
  koruması karar verir.
- Mod dosyası izinleri açılışta 600'e düzeltilir; panel kullanıcısı `panel:user-<8 hex>` olarak saklanır (e-posta asla).

Sahibin kararı: demo ve canlı mod iki ayrı MT5 hesabı kullanabilir. Kod: `mode_control.py` (geçiş), `mt5_control.py`
(tek yeniden başlatma yardımcısı), `runtime_config.py` (`mt5-ini` açılış seçimi), `mode_state.py` (kayıtlı dosyanın salt
okunur denetimi). **Hiç tam profil yoksa** aşağıdakilerin hiçbiri uygulanmaz (tek hesap, §2b olduğu gibi).

- **Profiller.** Sihirbaz grubu `mt5_accounts` (§3e): `MT5_DEMO_LOGIN/SERVER/PASSWORD`, `MT5_LIVE_LOGIN/SERVER/PASSWORD`.
  **Otomatik giriş anahtarı** `MT5_AUTO_LOGIN` (varsayılan açık; sihirbazın 4. adımı ve Hesap ve bağlantı sayfası, aynı API
  `PUT /wizard/MT5_AUTO_LOGIN`): açıkken MT5 her açılışta seçili moda ait hesapla kendisi girer ve mod geçişi MT5'i hedef
  hesapla yeniden başlatır. Kapalıyken `mt5-ini` 6 koduyla çıkar ve giriş satırı yazmaz (başlangıç betiği hiçbir hesap
  kullanmaz, ortam değişkenine de düşmez); mod geçişi hesabı değiştirmez ve MT5'i yeniden başlatmaz (`switch_plan`
  `auto_login_off` bildirir; canlı hesap zaten bağlı değilse `live` geçişi `auto_login_off` ile reddedilir, `demo`
  geçişi yalnız modu değiştirir) ve profil için hesap numarası ile sunucu yeterlidir (canlı modu hesaba bağlar; şifre
  saklanmaz, istenmez). Panel en fazla iki hesap gösterir (demo, canlı); tek hesap alanları (`MT5_LOGIN`...) yalnız
  otomatik giriş açıkken gelişmiş blok olarak kalır.
  Profil yalnız üç değer de varsa sayılır (panel > ortam). Sunucu adı MT5'te göründüğü gibi yazılmalı: hesap, hesap
  numarası + sunucuyla eşleştirilir.
- **Mod → profil.** `demo` demo profilini, `live` canlı profili seçer, `dry` hesabı hiç değiştirmez. Hedef profil yoksa
  geçiş §2b'deki gibi çalışır ve önizleme "hesap profili yok: hesap olduğu gibi kalır" der
  (`preview.mode_change.account_note: "profile.no_profile"`).
- **Geçiş akışı** (panel `mode.set`, Telegram `/mod`, olağan onaylardan sonra) hedef profilin hesabı EA'nın bildirdiği
  hesaptan farklıysa: (a) çalışan birimler durdurulur (`stop_units`); (b) seçim `mode-state.json`'a HEDEF profilin parmak
  izi, `profile` ve `account_switch: {target, requested_at, from_mode, from_profile}` ile kaydedilir (HMAC kapsar);
  (c) MT5 `mt5_control.TerminalControl` ile yeniden başlatılır: `supervisorctl -c /komuta/supervisord.conf restart mt5`;
  böylece `start-mt5.sh` terminali düzgün kapatır (grafik düzeni kaydedilir), yeniden açılır ve `mt5-ini` yardımcısı
  seçilen profille giriş yapar. İmajın dışında (supervisord ayarı/soketi/`supervisorctl` yok) canlı geçiş
  `terminal_restart_unavailable` ile reddedilir; demo geçişi o zaman yalnız modu değiştirir (`profile.restart_unavailable`).
- **Canlı hedef.** Etkin mod, canlı profilin parmak iziyle eşleşen hesap bir EA senkronunda görünene kadar değişmez; sonra
  panel koruması, EA bağlantısı, hesap türü ve süre yeniden denetlenir ve live uygulanır (`MODE APPLIED` WARNING + uyarı).
  O hesap `ACCOUNT_SWITCH_TIMEOUT_MIN` (varsayılan 10, 1-120) içinde görünmezse geçiş iptal edilir: kayıtlı seçim önceki
  mod/profile döner, uyarı "hesap değişimi başarısız, mod değişmedi". Terminal kendiliğinden yeniden başlatılmaz (uzak
  ekrandan bakın).
- **Demo hedef.** Mod hemen değişir (demo zaten gerçek hesabı reddeder) ve MT5 demo profiliyle yeniden başlar; demo hesap
  süresinde görünmezse aynı başarısızlık uyarısı gönderilir.
- **Açık pozisyon koruması.** Hesaptan çıkmak hiçbir şeyi kapatmaz: pozisyonlar ve bekleyen emirler aracı kurumda kalır,
  bu sistem onları artık yönetmez. Önizleme bunları listeler (`account_switch.open_positions: {count, orders, units:
  [{name, kind: bot|strategy|manual|other, magic, positions, orders}], account_kind, known, ack_required}`; yalnız EA'nın
  bildirdiği köprü ve birim magic'leri görünür). Demo olmayan bir hesaptan bunlarla ayrılmak ÖNİZLEME parametrelerinde
  `ack_open_positions: true` ister (parametre özetine bağlanır; onay penceresi bir kutu gösterir ve yeniden önizler);
  yoksa onay `open_positions_ack_required` ile reddedilir. Demo hesaptan ayrılırken yalnız sayılar gösterilir.
- **Önizleme / sonuç.** `preview.mode_change.account_switch`: `null` ya da `{from, to, restart: true, open_positions,
  timeout_min}`; `account_note`: `null` ya da `profile.no_profile` / `profile.same_account` /
  `profile.restart_unavailable` / `profile.dry_keeps_account`. Bekleyen canlı geçiş `result.pending: true` ve
  `result.account_switch` (aşağıdaki `switching` nesnesi) döner; `result.value` hâlâ eski moddur.
- **Raporlama.** `GET /ui/api/connection` ve `GET /ui/api/overview` içinde `profiles: {demo: {configured, login_masked,
  server, source: ui|env|null}, live: {…}, active: demo|live|none|unknown, configured_any, switching: {state:
  idle|restarting|waiting_for_account|failed, target, since, timeout_at, note_key, note}}` ve `account.profile`
  (= `active`) bulunur. Hiçbir tam profile uymayan hesapta `active` `none`, hesap yokken `unknown`'dır.
- **Yeniden başlatma.** Kayıtlı `account_switch` tek doğruluk kaynağıdır: süreç ya da kapsayıcı yeniden başlarsa MT5 hedef
  profille açılır, bekleyen canlı geçiş o hesap görününce uygulanır ve süre ilk `requested_at`'ten sayılmaya devam eder
  (süresi dolmuş canlı geçişte açılış yardımcısı önceki profili kullanır).
- **Açılış seçimi** (`mt5-ini`, her MT5 açılışı): geçerli kayıtlı seçimin bekleyen `account_switch`'i → hedefi, yoksa
  `profile`'ı, yoksa açılış `MODE`'u (`live` → canlı profil, `demo`/`dry` → demo profili), yoksa eski tek hesap. Çıkış kodu
  4 = seçilen profilde güvensiz karakter (hiçbir şey yazılmaz, başka hesaba düşülmez).
- **Denetim.** WARNING satırları `ACCOUNT SWITCH requested actor=… channel=… profile <eski> -> <yeni> mode …`,
  `MODE APPLIED mode=live profile=live …`, `ACCOUNT SWITCH cancelled|failed|complete …`; hesap numarası yalnız maskeli,
  şifre asla.

### 2c. Yeniden başlatma raporu ve sınırı aşan durmuş birimler (salt okunur)

- `GET /ui/api/overview` ve `GET /ui/api/connection` `restart_report` taşır: süreç başladıktan sonraki ilk EA
  senkronuna kadar `null`, sonra `recovery.py`'nin her açılışta bir kez kurduğu rapor (Telegram uyarısıyla aynı içerik):
  `{boot_at, at, mode: {value, boot_value, restored, restore_pending}` (mod bloğuyla aynı adlar)`, units: [{name, kind,
  state, positions, floating, result: profit|loss|flat, loss_today, loss_limit, breach (neden|null), high_priority,
  stopped_over_limit, kill_cleanup_pending}], other_positions: {positions, floating}, closed_while_down: {items:
  [{ticket, symbol, volume, price, reason (EA'nın bildirdiği: sl, tp, stopout, manual, command, unknown), result,
  unit|null}], per_unit: {<birim>|manual: sonuç}, total}, commands_not_executed: [{cmd_id, type, source, unit, status:
  expired|unknown, age_s, executed_late: false}], reconciled: [metin], units_stopped_by_restart: [ad], quiet,
  high_priority, text}`. Kâr ve zarar birlikte, çalışan ve durmuş birimler birlikte listelenir.
- `text` satırları "Türkçe / English" çiftleridir: İngilizcede önizleme ayrımıyla gösterin (`i18n-en.js`'deki
  `MT5_PREVIEW_RULES` + `actions.js`'deki genel ayrım).
- `GET /ui/api/units`: her birim `breach` (sınır nedeni ya da `null`, salt okunur hesaplanır) ve `stopped_over_limit`
  (açık pozisyonları sınırı aşan durmuş / başarısız / hiç başlatılmamış birim) taşır. Bu pozisyonlar asla otomatik
  kapatılmaz: kapatın (panel/Telegram) ya da birimi yeniden başlatın. Çalışan birimlerde kill-switch aynen sürer.
- Rapor için genel bakış kartı (§1) şu alanları okur: `restart_report.high_priority`, `.at`, `.quiet`,
  `.mode.value` / `.mode.restored`, `.units[]` (name, state, positions, floating, result, breach, high_priority,
  stopped_over_limit, kill_cleanup_pending), `.closed_while_down.total` / `.per_unit` / `.items[]` ve
  `.commands_not_executed[]` (type, unit, age_s, status).

## 3. Kurulum

### a) Komuta, varsayılan manifest (`komuta.yaml`)

Köprü portu konteyner içinde kalır (`HTTP_HOST=127.0.0.1`), yayınlanan port uzak ekrandır (noVNC, 3000). Arayüz
**içeride** çalışır: köprü portuna yalnız içeriden ulaşıldığı için arayüz dışarıya kapalı kalır.
Bu, ilk kurulum (MT5'e VNC ile giriş) için doğru moddur.

### b) Komuta, arayüz açık (`examples/komuta-arayuz.yaml`)

1. Önce varsayılan manifestle kurun ve uzak ekrandan MT5 hesabına girin (oturum `/config` diskinde kalır).
2. `examples/komuta-arayuz.yaml`'ı aynı Stack adıyla revizyon olarak uygulayın. Farklar: köprü/arayüz portu 8081
   birincil, `HTTP_HOST=0.0.0.0`, `access.signIn: true`, `UI_AUTH=auto`, `UI_ALLOWED_HOSTS=<servis-host>`,
   `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true`, `VNC_PROXY_ENABLED=true`; noVNC'nin kendi portu yayınlanmaz, uzak ekrana
   panel üzerinden `/ui/vnc/` ile ulaşılır (bkz. [Panel üzerinden uzak ekran](#panel-üzerinden-uzak-ekran-uivnc)).
3. Bunları Komuta konsolundan veya Komuta MCP'den ayarlayın (manifest dışında, konsol ayarıdır):
   - **ziyaretçi kimliğini uygulamaya ilet** açık (`x-komuta-identity`, ES256 JWT);
   - makine yolları girişten **muaf**: `/health`, `/bridge/`, `/mcp`, `/hook/` (kendi token/HMAC korumaları sürer);
   - isterseniz yalnız belirli e-postalar: `UI_ALLOWED_EMAILS`.
4. `UI_ALLOWED_HOSTS`'a servisin public host'unu yazın (ör. `mt5-trader-xxxx.komuta.app`). Host ilk dağıtımda atanır:
   manifesti kurarken konsol `servis-host` diye sorarsa boş bırakın, ilk dağıtımdan sonra servis ayarlarından
   `UI_ALLOWED_HOSTS`'u doldurun.
5. `https://<servis-host>/ui/` açın. Kimlik iletme kapalıysa "Erişim yok" sayfası görünür (403): güvenli varsayılan,
   arayüz yalnız kimlikle açılır.

Doğrulama: `python ../stack-spec/tools/validate_stack.py examples/komuta-arayuz.yaml --allow-placeholders --strict`.


### Panel üzerinden uzak ekran (`/ui/vnc/`)

`VNC_PROXY_ENABLED=true` ile (`examples/komuta-arayuz.yaml` açar; kodda ve noVNC'yi kendisi yayınlayan `komuta.yaml`'da
varsayılan kapalı) panel noVNC sayfasını sunar ve WebSocket'ini `/ui/vnc/` altında aktarır; böylece yalnız panel portu
yayınlıyken de işlem hesabına giriş (MT5: Dosya → İşlem Hesabına Giriş) yapılabilir.

- **Açma:** "VNC aç" düğmesi `POST /ui/api/vnc/ticket` çağırır ve dönen `url`'i yeni sekmede açar
  (`/ui/vnc/vnc.html?autoconnect=1&resize=scale&reconnect=0&path=websockify%3Fticket%3D…`). noVNC sonra
  eskisi gibi VNC şifresini (`PASSWORD` secret'ı) sorar. `/ui/vnc/` doğrudan açılırsa kısa bir yardım sayfası çıkar:
  anahtar (ticket) olmadan bağlantı kurulmaz.
- **Hedef:** her zaman `127.0.0.1:<VNC_UPSTREAM_PORT>` (varsayılan 3000, konteyner içindeki websockify). İstekteki hiçbir
  şey host'u veya portu seçemez.
- **Hesap bağlama sayfası API'si:** `GET /ui/api/connection` (salt okunur) mod bloğunu `{value (etkin), boot_value,
  override, override_expires_at, title, meaning, can_change_in_panel: true, live_requires, how_to_change: [panel,
  Telegram, canlı ön koşulları, süre, açılış modu için ortam, pozisyonlara dokunulmaz]}`, maskelenmiş hesabı, EA durumunu, `vnc.available` (vekil açık + hedef yanıt veriyor; yoklama ~5 sn
  önbellekli), otomatik giriş değişkenlerinin varlığını (şifre asla) ve 4 adımlı listeyi (`vnc`, `login`, `algo`, `ea`) döndürür.
- **Bunun yerine otomatik giriş:** `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` (üçü birlikte) `deploy/mt5/start-mt5.sh`
  tarafından MT5'in başlangıç dosyasına yazılır; bkz. [KURULUM](SETUP.md).

### c) Kendi barındıran / docker compose (`UI_AUTH=password`)

`UI_AUTH` verilmezse koddaki varsayılan `auto`'dur (aşağıda e); `.env.example` ve varsayılan manifestler de `UI_AUTH=auto` kullanır (kimlik iletiliyorsa o, yoksa panel şifresi). Yalnız parolalı panel için:

```bash
UI_AUTH=password
UI_FORCE_PROTECTION=1          # önerilen: panel korumasının kapatılmasını yasaklar
# UI_PASSWORD=<en az 8>        # verilirse ilk kurulum atlanır, parola yalnız env'den değişir
# UI_SESSION_SECRET=<...>      # verilirse yeniden başlatmada oturum düşmez
```

**İlk kurulum** (`UI_PASSWORD` boşsa): `/ui/` sizi `/ui/setup`'a yönlendirir. Form, sürecin günlüğüne açılışta
bir kez yazılan **kurulum kodunu** ister:

```
Kurulum kodu / setup code (one-time, changes on restart): XXXX-XXXX-XXXX
```

Docker'da `docker compose logs mt5-trader`, Komuta'da servisin **Loglar** sekmesi. Kod tek kullanımlıktır, yeniden
başlatınca değişir, büyük/küçük harf ve tire önemsizdir; IP başına 15 dk'da 5, toplam 20 yanlış denemede kurulum
kilitlenir (yeniden başlatın). Parola en az 12 karakter, scrypt ile `DATA_DIR/ui-auth.json`'da (izin 600) saklanır.
Parolayı unuttunuz: giriş sayfasında **Parolamı unuttum**'a basın (`/ui/reset`). Servis günlüğüne (Komuta konsolu → Loglar, `sıfırlama` diye aratın) tek kullanımlık, 15 dakika geçerli bir kod yazılır; kodu ve yeni parolayı girin, kaydedince tüm eski oturumlar kapanır. Parola `UI_PASSWORD` ortam değişkeninden geliyorsa orada değiştirin. Kendi kodunuz: `UI_SETUP_CODE`.

Panelde parola değiştirme ve tüm oturumları kapatma vardır. `stack_ui`'nin **korumayı kapatma** akışı mt5-trader'da
kapalıdır (`allow_protection_off=False`; testli). Manifestlerdeki `UI_FORCE_PROTECTION=1` aynı kuralı ortamda da
belirtir (çift güvence).

`docker compose up --build` sonrası `http://127.0.0.1:8081/ui/` (compose köprü portunu yalnız 127.0.0.1'e
yayınlar). Dış ağa açacaksanız önüne TLS'li bir ters vekil koyun.

### d) MT5'siz yerel deneme (bu makinede çalıştırıldı)

```bash
MODE=dry UI_AUTH=password EA_TOKEN=<8+ karakter> DATA_DIR=/tmp/mt5-ui .venv/bin/python -m mt5_trader.main
# günlükteki "Kurulum kodu / setup code" satırındaki kodla http://127.0.0.1:8081/ui/setup
# (ya da UI_PASSWORD=<8+ karakter> vererek ilk kurulumu atlayın)
# başka bir terminalde EA simülatörü (canlı veri):
.venv/bin/python tests/ea_sim.py --url http://127.0.0.1:8080/ea/sync --token <aynı EA_TOKEN>
# tarayıcı: http://127.0.0.1:8081/ui/
```

<a id="e-ilk-acilis-kurulum-sihirbazi"></a>

### e) İlk açılış kurulum sihirbazı

km-ai (ai-bot) gibi panel, ortam değişkeni düzenletmek yerine ilk girişte bir kurulum sihirbazı açar. Arka uç
`src/mt5_trader/setup_api.py` (uçlar) + `src/mt5_trader/runtime_config.py` (şema, depolar, canlı uygulama). Ürün MT5 + uzak
ekrandır; Telegram botu, panel ve köprü isteğe bağlıdır, bu yüzden sihirbazın her alanı isteğe bağlıdır.

**Önce giriş (panel parolası).** `mount_admin_ui` `default_auth="auto"` kullanır: kenarın ilettiği Komuta kimliği
(`x-komuta-identity`) giriş yaptırır; yoksa panel parolası zorunludur. Parola yokken ilk açılışta kit günlüğe tek
kullanımlık bir kurulum kodu yazar (`Kurulum kodu / setup code`), `/ui/setup` bu kodu ve yeni parolayı ister;
**Parolamı unuttum** (`/ui/reset`) günlüğe 15 dakikalık yeni bir kod yazar. `UI_AUTH` yine önceliklidir (`komuta` = yalnız
kimlik, `password` = yalnız parola); `UI_PASSWORD` kurulum kodunu atlatır. "Parola isteğe bağlı" yalnız şu demektir: Komuta
kimliği iletiliyorsa parola sorulmaz. Korumanın kendisi mt5-trader'da **asla** kapatılamaz (`allow_protection_off=False`,
`UI_FORCE_PROTECTION` anlamı değişmedi) ve başka bir atlatma yolu yoktur.
Not: `komuta.yaml`, `examples/komuta-arayuz.yaml` ve `.env.example` `UI_AUTH=auto`'yu açıkça verir; `examples/komuta-kopru-acik.yaml` bilerek `UI_AUTH=komuta` tutar (köprü portu kenarda Komuta girişi olmadan herkese açık, kimlik yoksa panel kapalı kalmalı).

**Öncelik:** panelde kaydedilen değer > ortam değişkeni > yerleşik varsayılan. Açılışta ortamdan hiçbir şey panel
depolarına kopyalanmaz; ortam değeri yalnız `source: "env"`, `filled: true` ve maskeli önizlemeyle bildirilir. Panelde
kaydetmek onu ezer; `DELETE` panel değerini siler ve ortam değeri yeniden geçerli olur.

**Uçlar** (`/ui/api` altında, her panel ucu gibi giriş + CSRF):

| Yöntem + yol | Gövde | Sonuç |
|---|---|---|
| `GET /wizard` | — | `{ok, done, completed_at, step_hint, language, can_edit, auth, fields, bot, notes, never_editable}` |
| `PUT /wizard/{name}` | `{"value": ...}` | `{ok, field, applied: {live, restart_required, reason, notes}, restart_required}`; şemada olmayan ad için 404 `not_found`, 422 `invalid_value` |
| `DELETE /wizard/{name}` | — | aynı biçim; alan önce ortama, sonra varsayılana döner |
| `POST /wizard/test-bot` | `{"token"?: "..."}` (varsayılan: kullanılan token) | `{ok, username, saved}`; 422 `missing` / `invalid_value` / `telegram_rejected`, 424 `telegram_unreachable` / `telegram_error` |
| `POST /wizard/complete` | — | sihirbazı bitmiş işaretler (`DATA_DIR/ui-setup.json`'da kalıcı); `GET` biçimini döner |
| `POST /wizard/reopen` | — | yeniden açar |

- Yazma, kimliği belli bir kullanıcı ister (Komuta kimliği ya da panel parolası; `mode.set` ile aynı kural): `UI_AUTH=off`
  ya da `unprotected` kullanıcıda her `PUT`/`DELETE`/`POST` 403 `unprotected` döner; `GET` o zaman `can_edit: false` (üst düzeyde
  ve her alanda) ve `note.unprotected_read_only` notunu döner.
- `auth`: `{mode, protection, password_set, password_source, setup_required, signed_in_with, protection_can_be_off}`.
- `bot`: `{configured, running, username, allowed_chats, live_apply}` (`username` yalnız kullanılan token'ın başarılı `test-bot` sonucundan).
- `step_hint`: `language` → `telegram` → `chat_ids` → `summary`, ya da `done`.
- Her alan: `{name, can_edit, kind, group, label_key, label, help_key, help, filled, source, preview, restart_required, restart_reason, overridden, env_set}`;
  gizli olmayan düz değerlerde `value`, seçimde `choices`, sohbet listesinde `count`. `kind`: `text`, `secret`, `list`,
  `choice` veya `number`; `source`: `ui`, `env` veya `default`.
- Kullanıcıya görünen metinler `{key, text}` olarak gelir (`text` Türkçe varsayılan); anahtarlar sabittir (`field.<AD>`,
  `field.<AD>.help`, `restart.mt5_start_script`, `restart.telegram_not_owned`, `applied.telegram_started`,
  `applied.telegram_restarted`, `applied.telegram_stopped`, `applied.allowlist_updated`, `applied.pref_updated`,
  `applied.saved`, `note.allowlist_empty`, `note.bot_optional`, `note.mt5_autologin_incomplete`, `note.never_editable`,
  `note.password_optional`). Tek kaynak: `runtime_config.TEXT`.

**Alanlar:**

| Ad | Tür | Saklandığı yer | Önizleme | Uygulanma |
|---|---|---|---|---|
| `UI_LANGUAGE` | seçim `tr`/`en` | `ui-settings.db` | değer | hemen (görünüm tercihi) |
| `TELEGRAM_BOT_TOKEN` | gizli, yalnız yazılır | `ui-secrets.json` | `…son4` | canlı (tek başına servis) |
| `ALLOWED_CHAT_IDS` | tam sayı listesi (eksi = grup; 0 yok) | `ui-secrets.json` | kimlik başına `…son4` + sayı | canlı (tek başına servis) |
| `MT5_LOGIN` | metin (rakam) | `ui-secrets.json` | `…son3` | yeniden başlatma |
| `MT5_SERVER` | metin | `ui-settings.db` | değer | yeniden başlatma |
| `MT5_PASSWORD` | gizli, yalnız yazılır | `ui-secrets.json` | yalnız `…` (hiç karakter yok) | yeniden başlatma |
| `MT5_AUTO_LOGIN` (grup `mt5_accounts`) | anahtar (true/false) | `ui-settings.db` | değerin kendisi | sonraki MT5 açılışı (`restart.mt5_profile`) |
| `MT5_DEMO_LOGIN`, `MT5_LIVE_LOGIN` (grup `mt5_accounts`) | metin (rakam) | `ui-secrets.json` | `…son3` | sonraki MT5 açılışı (`restart.mt5_profile`) |
| `MT5_DEMO_SERVER`, `MT5_LIVE_SERVER` | metin | `ui-settings.db` | değer | sonraki MT5 açılışı |
| `MT5_DEMO_PASSWORD`, `MT5_LIVE_PASSWORD` | gizli, yalnız yazılır | `ui-secrets.json` | yalnız `…` (hiç karakter yok) | sonraki MT5 açılışı |
| `DEFAULT_SYMBOL`, `DEFAULT_LOT` (≤ `MAX_LOT`), `SYMBOL_ALIASES` | metin / sayı | `ui-settings.db` (mevcut tercihler) | değer | hemen |

`ui-secrets.json` (izin 600) sohbet kimliklerini ve hesap numarasını, ayarlar sayfasının listelediği `ui-settings.db`
denetim tablosunun da dışında tutar. Gizli bir değer hiçbir yanıtta, log satırında veya hata mesajında yer almaz; getMe
testi token'ı yalnız `api.telegram.org`'a gönderir ve geri yansıtmaz.

**Canlı uygulama ve `restart_required`.**

- Telegram (tek başına servis): `main.py` botu `TelegramControl` ile sahiplenir. Yeni token önce eski botu durdurur (işleyici
  görevleri ve bekleyen tüm onaylar iptal edilir; eski bir düğme hiçbir aracı çalıştıramaz), sonra yenisini başlatır; izin
  listesi değişikliği çalışan bota bütün bir küme olarak uygulanır. İzin listesi boşken bot yalnız `/id` ve `/start`'a
  yanıt verir; para hareketi yapan komutlar eskisi gibi erişilemez kalır.
- Bot panelin değilse `restart_required: true` ve `restart.telegram_not_owned`: birleşik servis (`AI_BOT_ENABLED=true`,
  ai-bot sohbet işleyicisini bağladı), `setup(stack, bot)` çağıranın verdiği bot ya da bir eklentinin değiştirdiği bot.
  Birleşik serviste ai-bot `ALLOWED_CHAT_IDS`'i yalnız ortamdan okur; Telegram değerlerini orada verin.
- `MT5_LOGIN`/`MT5_PASSWORD`/`MT5_SERVER`: her zaman `restart.mt5_start_script`. `deploy/mt5/start-mt5.sh` MetaTrader
  açılırken `python -m mt5_trader.runtime_config mt5-ini <startup.ini>` çalıştırır; yardımcı üç değeri (panel > ortam, üçü
  de gerekli) geçici başlangıç dosyasına yazar (izin 600, 60 sn sonra silinir) ve yalnız maskeli hesap numarasını yazdırır.
  Yardımcı çalışmazsa betik eskisi gibi ortam değişkenlerini kullanır (ortamda `MT5_DEMO_LOGIN`/`MT5_LIVE_LOGIN` varsa
  kullanmaz). Hesap profilleri varsa yardımcı profili seçer (§2b-1).
- Profil alanları: `restart.mt5_profile` (sonraki MT5 açılışında okunur: hesabı değiştiren mod geçişi ya da servis yeniden
  başlatma); notlar `note.mt5_profiles`, `note.mt5_profile_incomplete`.

**Panelden kayıtlı ayar olarak asla değiştirilemez** (şemada yok, `PUT`/`DELETE` 404 döner; §2b'deki mod geçişi ayrı, HMAC imzalı `mode-state.json`'da tutulur): `MODE`, `LIVE_ACK`, `CONFIRM_TRADES`, `MAX_LOT`,
`MAX_RISK_PERCENT`, `MAX_DEVIATION_POINTS`, `CMD_TTL_S`, `BOT_*` tavanları, `EA_TOKEN`, `EA_HOST`/`EA_PORT`/`EA_MAGIC`,
`BRIDGE_TOKEN`, `HOOK_SECRET`, `PASSWORD` (VNC), `HTTP_HOST`/`HTTP_PORT`, `DATA_DIR`, `VNC_*`, `AI_BOT_ENABLED` ve tüm `UI_*`
kimlik/oturum değişkenleri (`UI_LANGUAGE` tek görünüm tercihidir). Liste `runtime_config.NEVER_EDITABLE`'dır (içe
aktarmada ve `tests/test_setup_api.py`'de denetlenir).

## 4. Güvenlik modeli

| Konu | Koruma |
|---|---|
| Herkese açık dosyalar | `/ui/brand/logo.svg` ve `/ui/brand/logo.png` (uygulama logosu; sekme ve iOS ana ekran ikonu istekleri çerez taşımaz) girişsiz sunulan tek panel dosyalarıdır; `mount_brand` yalnızca bu iki adı sunar (testli). Kitin `/ui/_kit/` yolu eskisi gibi herkese açıktır. |
| Yer | `/ui` yalnız köprü uygulamasına bağlanır; EA dinleyicisinde (127.0.0.1:8080, `/ea/sync`) `/ui` yoktur ve köprüde `/ea` yoktur (testli). |
| Kimlik, `komuta` (varsayılan) | Yalnız `x-komuta-identity` JWT'si: ES256, yayımlanan anahtar kümesindeki `kid`, `iss=komuta-access`, `aud` = `UI_ALLOWED_HOSTS` (yoksa istek host'u), `exp`/`nbf`/`sid`/`sub`. `x-komuta-user-id`/`-email` başlıkları yok sayılır. Kimlik yoksa 403 + yönlendirme sayfası. `cryptography` paketi gerekir (bağımlılıklarda). |
| Kimlik, `auto` (kod varsayılanı) | Geçerli bir iletilen `x-komuta-identity` yukarıdaki gibi giriş yaptırır; yoksa (ya da geçersizse) aşağıdaki `password` kuralları geçerlidir. |
| Kimlik, `password` | İlk kurulum kodu (günlükte, tek kullanımlık) + scrypt parola ya da `UI_PASSWORD` (≥ 8); imzalı HttpOnly + SameSite=Strict çerez (HTTPS'te Secure), IP başına 5 dk'da 5 hata → 429, parola değişince oturumlar düşer. Koruma kapatılamaz (`allow_protection_off=False`, testli). |
| Köprü kapısı | `bridge_panel=True` (sahibin kararı, 2026-12-01): **Hesap ve bağlantı → Yapay zekâ ajanı (MCP)** MCP'yi açıp kapatır, köprü + MCP token'ını üretir / yeniler / iptal eder (bir kez gösterilir, özeti saklanır) ve hızlı bağlantı prompt'unu verir (`/ui/api/bridge`, giriş + CSRF, testli). Panel token'ıyla MCP'deki her para aracı iki adımlı kalır ve mod değiştirilemez ([BRIDGES.md](BRIDGES.md)). CLI (`stack_kit gate`) de çalışmaya devam eder. |
| Yanlış yapılandırma | Bilinmeyen `UI_AUTH`, eksik parola, `off` ama `UI_ALLOW_INSECURE` yok → arayüz kapalı (403). |
| CSRF | Tüm yazma uçları (`POST/PUT/DELETE /ui/api/...`) `X-CSRF-Token` = `skui_csrf` çerezi ve aynı-host `Origin`/`Referer` ister (testli). |
| Çekirdek korumaları | Her eylem kayıtlı aracın kendisini önizleme → onay yoluyla çağırır: mod, demo hesap, LIVE_ACK, EA çevrimdışı, sınırlar, `BOT_*` üst sınırları, risk kuralları ve kill-switch kontrolleri atlanamaz. Yalnız sabit kayda ulaşılır (genel araç çağrısı yok, bilinmeyen parametre reddedilir); panel onay kimliği tek kullanımlık, 60 sn, kullanıcı + eylem + parametreye bağlı; canlı modda ayrıca yazılı ifade gerekir (testli). |
| Mod değiştirme | Yalnız `mode.set` (yığın aracı yok; köprü/MCP/eklentiler ulaşamaz), yalnız korumalı panel, kullanıcı + parametrelere bağlı iki adım, live için `LIVE I-ACCEPT-THE-RISK` ifadesi, live için EA bağlı + hesap türü biliniyor + 10 dk bekleme + saatte 3, HMAC imzalı `mode-state.json`'a kaydedilir ve yeniden başlatmada geri yüklenir (live yalnız aynı hesap parmak izi ve korumalı panelle; değiştirilmiş/süresi dolmuş dosya uyarıyla yok sayılır), isteğe bağlı canlı zamanlayıcı `MODE_OVERRIDE_TTL_HOURS` (varsayılan 0), önceki onaylar geçersiz, çalışan bot/stratejiler pozisyon kapatmadan ve kill-switch olmadan durdurulur, gerçek hesap uyarısı, WARNING denetim satırı (testli, `tests/test_mode_switch.py`). |
| Hesap profilleri | Ayrı demo/canlı hesap (§2b-1): şifreler yalnız yazılır, `ui-secrets.json` (600); hesabı değiştiren geçiş yalnız aynı iki insan akışıyla, önce birimler durur, yeniden başlatma yalnız `mt5_control.py` ile, live yalnız canlı profilin hesap parmak izi görününce (koruma AÇIK yeniden denetlenir), süre dolunca iptal, demo olmayan hesapta açık pozisyon onayı (testli, `tests/test_account_profiles.py`). |
| Sır sızıntısı | API ve sayfalar sır değeri içermez (testli: tüm GET uçları + sayfalar taranır). Hata metinleri ve günlük `redact` ile maskelenir. Hesap numarası yalnız son 3 hane. |
| Başlıklar | Sıkı CSP (satır içi script/style yok, `frame-ancestors 'none'`), `X-Frame-Options: DENY`, `nosniff`, `/ui/api` `no-store`. Yalnız `/ui/vnc/` kendi CSP'sini alır: aynı kurallar + `connect-src ws://<host> wss://<host>` (doğrulanmış istek host'u), `img-src data: blob:`, `frame-ancestors 'self'`; yine `unsafe-eval`/`unsafe-inline` yok; ayrıca `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` (testli: diğer sayfalar sıkı CSP'yi korur). noVNC'nin `vnc.html` dosyasında satır içi bir modül script'i var; vekil bunu aynı kökenden `vnc-inline-N.js` dosyasına çıkarır, böylece CSP'ye `unsafe-inline` gerekmez. |
| Uzak ekran `/ui/vnc/` | `VNC_PROXY_ENABLED=true` değilse kapalı (her yerde 404). Statik dosyalar: `/ui` ile aynı panel girişi, noVNC ağacında izinli dosya türleri listesi, `..`/kodlanmış ayraç/dizin listesi reddedilir, hiçbir istek başlığı iletilmez (çerez, kimlik yok), yalnız `Content-Type`/`Last-Modified` döner, boyut sınırı ve zaman aşımı. WebSocket: `POST /ui/api/vnc/ticket` (giriş + CSRF) ile alınan anahtar: süreç başına rastgele anahtarla HMAC imzalı, 30 sn geçerli, tek kullanımlık (reddedilen deneme de yakar), kullanıcıya ve panel host'una bağlı; el sıkışma ayrıca o host'un `Origin`'ini ister, yoksa 1008 ile kapanır. En çok 2 oturum, 4 MiB mesaj sınırı, 15 dk boşta kalma süresi. Hedef `127.0.0.1`'e sabit (SSRF yok). Günlük: kullanıcı kimliği ve süreyle açılış/kapanış; uvicorn satırlarında `ticket=` maskelenir. VNC şifresini yine noVNC sorar. |
| Denetim | Ayar değişiklikleri `ui-settings.db` denetim tablosunda; her eylem önizlemesi, onayı ve reddi bir `UI action <aşama> user=… action=… params=… -> <sonuç>` günlük satırı yazar (logger `mt5_trader.ui.actions`; onay ve retler WARNING düzeyinde, böylece Günlük sayfasında da görünür; sır yok, onay kimliği yok). |
| Hız sınırı | Kullanıcı başına dakikada 30 eylem çağrısı ve 5 açık onay (429). |

## 5. Ödünleşimler

- **Dışarı açmak = köprüyü açmak.** Arayüz köprü portundadır; arayüzü yayınlamak `/bridge`, `/mcp`, `/hook`'u da
  yayınlar. Bunlar token/HMAC ile korunur ve `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true` ile MCP/HTTP'de onay kısayolu
  kapanır; yine de saldırı yüzeyi büyür.
- **Uzak ekran panelin arkasına geçer.** Komuta tek birincil port yayınlar; arayüz manifesti noVNC'yi kendi portu yerine
  `/ui/vnc/` altında aktarır (`VNC_PROXY_ENABLED=true`). Uzak ekran konteynerin tam masaüstüdür: Komuta girişini, paneli ve
  VNC şifresini geçen herkes MT5'i doğrudan kullanabilir; `UI_ALLOWED_EMAILS`'i dar tutun.
- **Komuta girişi makineleri de kapsar.** `access.signIn` servis geneline uygulanır; `/health`, `/bridge/`,
  `/mcp`, `/hook/` muafiyetini konsoldan/MCP'den verin, böylece ai-bot, n8n ve MCP istemcileri köprüye ulaşır.
- **`UI_ALLOWED_HOSTS` boşsa** `aud` istek host'una göre kontrol edilir; host başlığı istemci tarafından
  değiştirilebildiği için başka bir Komuta servisine verilmiş kimliğin taşınmasına karşı doldurun.
  Uyarı bandı bilgilendiricidir. Kalıcı olarak kaldırmak için `UI_ALLOWED_HOSTS`'a public host(ları) virgülle
  yazın (sade bir çalışma anı env değişikliği); **Tekrar gösterme** bandı yalnız o tarayıcıda gizler
  (`localStorage` anahtarı `mt5ui.hide.config-banner`).
- **Panel para hareket ettirebilir.** Sahibin "botun yapabildiği her şey panelden de yapılabilmeli" kararından beri, girişli bir
  panel oturumunu ele geçiren kişi emir açabilir ve bot başlatabilir (`MAX_LOT`, risk kuralları, `BOT_*` üst sınırları ve
  kill-switch içinde, ikinci adımla ve canlı modda yazılı ifadeyle). Mod değiştirilebilir (ifade ve ön koşullarla `mode.set`;
  seçim kaydedilir ve yeniden başlatmada geri yüklenir, canlı yalnız aynı hesap için); `CONFIRM_TRADES` ve sınırlar yine panelden
  değiştirilemez. Girişi dar tutun (`UI_ALLOWED_EMAILS`) ve kuruluma güvenene kadar `demo` tercih edin.
- **Tek replika.** Onay kimlikleri ve oturum iptalleri bellektedir.

## 6. Ortam değişkenleri

| Değişken | Varsayılan | Anlam |
|---|---|---|
| `UI_ENABLED` | `true` | `false` → `/ui` hiç bağlanmaz |
| `UI_AUTH` | kodda `auto` (`komuta.yaml`, `examples/komuta-arayuz.yaml` ve `.env.example` da `auto` verir; yalnız `examples/komuta-kopru-acik.yaml` `komuta` verir) | `auto` (iletilirse Komuta kimliği, yoksa panel parolası), `komuta`, `password`, `off` (yalnız `UI_ALLOW_INSECURE=1` ile; önerilmez) |
| `UI_ALLOWED_HOSTS` | — | kimlik jetonunun `aud`'u için kabul edilen host'lar (arayüz yayınlanınca doldurun) |
| `UI_ALLOWED_EMAILS` | — | izinli e-postalar (boşsa Komuta'nın izin verdiği herkes) |
| `UI_PASSWORD` | — | parola modu (≥ 8 karakter); boşsa ilk kurulum |
| `UI_SETUP_CODE` | rastgele (günlükte) | ilk kurulum kodu |
| `UI_FORCE_PROTECTION` | manifestlerde `1` | korumayı kapatmayı yasaklar; mt5-trader kodda zaten yasaklar |
| `UI_SESSION_SECRET` | rastgele | oturum imza anahtarı (kalıcı oturum için) |
| `MODE_OVERRIDE_TTL_HOURS` | `0` | kaydedilen canlıya geçiş (§2b) bu kadar saat sonra açılış moduna döner; `0` = süresiz (0 … 720) |
| `ACCOUNT_SWITCH_TIMEOUT_MIN` | `10` | hesabı değiştiren geçiş (§2b-1) hedef hesap bu kadar dakika içinde senkron olmazsa iptal edilir (canlı) ya da başarısız bildirilir (demo) (1 … 120); yalnız ortam |
| `BOT_REQUIRE_SL` | `true` | strateji emirleri (`ctx.buy` / `ctx.sell`) stop-loss taşımalı (`sl_required`); yalnız ortam değişkeni |
| `BRIDGE_REQUIRE_SL` | `true` | köprü / MCP / eklenti emirleri (`mt5.buy` / `mt5.sell`) stop-loss taşımalı; panel ve Telegram emirleri hiç istemez; yalnız ortam değişkeni |
| `LIMIT_BREACH_REMINDER_MIN` | `60` | pozisyonları sınırı aşan durmuş birim için hatırlatma aralığı (§2c); `0` = hatırlatma yok (0 … 10080) |
| `UI_SESSION_TTL` | `43200` | oturum süresi (sn) |
| `UI_COOKIE_SECURE` | `auto` | `auto`, `true`, `false` |
| `DATA_DIR` | `data` (imajda `/config/mt5-trader`) | `ui-settings.db`, `ui-secrets.json`, `ui-setup.json` (sihirbaz durumu) |
| `VNC_PROXY_ENABLED` | `false` (`examples/komuta-arayuz.yaml`'da `true`) | `/ui/vnc/` altında uzak ekran |
| `VNC_UPSTREAM_PORT` | `3000` | konteyner içindeki websockify portu (host her zaman `127.0.0.1`) |
| `VNC_MAX_SESSIONS` | `2` | eşzamanlı uzak ekran oturumu (1-2) |
| `VNC_IDLE_TIMEOUT_S` | `900` | boşta kalan uzak ekran oturumu kapanır (≥ 30) |

## 7. Geliştirici notları

- Kod: `src/mt5_trader/ui_api.py` (uçlar, `mount_admin_ui`), sayfalar `src/mt5_trader/ui/` (`app.js` ortak
  yardımcılar ve iki adımlı eylem, sayfa başına bir `.js`, `app.css` kitin belirteçleri üstüne). Bağlama:
  `main.build_app()` → `create_app` + `mount_admin_ui`.
- Yeni sayfa: beceri `add-ui-page`. Satır içi script/style yazmayın (CSP), metni `KUI.el`/`textContent` ile ekleyin.
- Yeni bir panel eylemi, `actions_api.py`'deki `REGISTRY`'ye kayıtlı TEK bir `confirm=True` araca, tipli ve sınırlı bir
  parametre şemasıyla (ve `telegram=` içinde karşılığı olan Telegram komutuyla) eşlenen yeni bir kayıttır; yukarıdaki
  eşdeğerlik matrisine (iki dilde) ve `tests/test_actions_api.py`'ye ekleyin. Asla genel bir araç ucu veya tek adımlı yol
  eklemeyin. Yazma rotaları listesi `tests/test_ui.py::test_write_surface_is_known_and_money_only_through_the_registry`
  içinde doğrulanır.
- Kurulum sihirbazı: `setup_api.py` (uçlar) + `runtime_config.py` (`FIELDS`, `NEVER_EDITABLE`, `TelegramControl`); yeni bir
  sihirbaz alanı `FIELDS` + `TEXT`'e girer ve asla bir para/güvenlik kilidi olamaz.
- Testler: `.venv/bin/python -m pytest -q tests/test_ui.py tests/test_setup_api.py tests/test_actions_api.py`.

## 8. Doğrulama durumu

Doğrulandı (bu makinede): pytest (`tests/test_ui.py`: kimliksiz 401/403, CSRF reddi, sır taraması, veri şeması,
çekirdek korumaları, yasak uçların yokluğu, kilitler); gerçek sunucu `MODE=dry` ve `MODE=demo` + `UI_AUTH=password`
ile çalıştırıldı, EA simülatörüyle canlı veri akıtıldı ve tüm sayfalar tarayıcıda 1440 px ve 375 px, açık ve koyu
temada gezildi; kapatma, iptal, bot durdurma ve ayar kaydetme akışları tarayıcıdan denendi; varsayılan
`UI_AUTH=komuta` ile kimliksiz istekte "Erişim yok" sayfası görüldü.

Uzak ekran (`/ui/vnc/`, `tests/test_vnc_proxy.py`): yalnız yerel sahte bir hedefe karşı (websockify yerine küçük bir
dosya ağacı + WebSocket yankı sunucusu) ve bir kez 127.0.0.1'de gerçek uvicorn altında doğrulandı (statik dosya,
anahtar, yankı, anahtarın ikinci kullanımı reddi, günlükte `ticket=***`). Canlı kurulumda doğrulanacaklar: gerçek noVNC sayfasının
kapsamlı CSP ile `/ui/vnc/` altında çalışması, gerçek x11vnc/websockify oturumu, girişi açık Komuta kenarından WebSocket geçişi.

Eylem kaydı (`tests/test_actions_api.py`): EA simülatörüne karşı `demo` ve `dry`'da her eylem (önizleme çalıştırmaz, onay
tam bir kez çalıştırır ve EA komutu bir kez uygular, ikinci onay reddedilir), kullanıcı/eylem/parametre/süre bağı, canlı
ifade, kilitli canlı mod, EA kapalı, demo'da gerçek hesap, kill-switch, sınırlar, hız sınırı ve denetim satırları.
Tarayıcı (Chromium, EA simülatörüne karşı `mode.set` ile `MODE=dry` → `demo` → `live`): emir formu (önizleme → onay,
simülatör pozisyonu açtı), SL değişikliği, kapatma, strateji başlat/durdur, canlı ifade (`XAUUSD BUY 0.01`, `BASLAT`,
`LIVE I-ACCEPT-THE-RISK`), geri sayımın dolması, `phrase_mismatch` ve 504 `outcome_unknown` (son ikisi taklit yanıtlarla),
ortamdan token verilmiş sihirbaz, 320/375/768/1440 px'te TR/EN.
Canlı kurulumda doğrulanacaklar: gerçek MT5/EA, gerçek bir botla `bot.start` (deneme yüklü bot olmadan yapıldı), Firefox/Safari.

Komuta'da doğrulanacaklar: gerçek bir Komuta kimlik jetonuyla giriş (bunun için panelin Komuta'da yayınlanması gerekir), Komuta yol kuralları ve kimlik
iletme ayarı, gerçek MT5/EA ile eylemler, imaj içindeki EA derleme durumu satırları (`ea_build_status`).
