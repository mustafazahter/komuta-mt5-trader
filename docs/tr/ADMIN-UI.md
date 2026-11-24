[English](../ADMIN-UI.md) · Türkçe

# Yönetim arayüzü (`/ui`)

mt5-trader küçük, okuma ağırlıklı bir yönetim paneli taşır: mod, hesap, EA bağlantısı, pozisyonlar, botlar,
komut kuyruğu, ayarlar, kurulum rehberi ve günlük. Düz HTML/CSS/JS'dir (derleme yok, dış CDN/yazı tipi yok),
`stack_ui` (vendor edilmiş, isteğe bağlı komuta-stack-ui paketi; `stack-ui/scripts/sync-ui.sh` ile güncellenir) üzerine kuruludur ve **köprü portunda** (`HTTP_PORT`, varsayılan 8081) `/ui` altında çalışır.

İçindekiler

1. [Ekranlar](#1-ekranlar)
2. [Panel neyi yapar, neyi asla yapmaz](#2-panel-neyi-yapar-neyi-asla-yapmaz)
3. [Kurulum](#3-kurulum)
4. [Güvenlik modeli](#4-güvenlik-modeli)
5. [Ödünleşimler](#5-ödünleşimler)
6. [Ortam değişkenleri](#6-ortam-değişkenleri)
7. [Geliştirici notları](#7-geliştirici-notları)
8. [Doğrulananlar ve doğrulanmayanlar](#8-doğrulananlar-ve-doğrulanmayanlar)

## 1. Ekranlar

| Sayfa | Ne gösterir | Eylem |
|---|---|---|
| **Genel bakış** (`/ui/`) | Büyük mod rozeti (DRY / DEMO / LIVE / KİLİTLİ), hesap (varlık, bakiye, serbest/kullanılan teminat, kaldıraç, hesap türü demo/gerçek, hesap no yalnız son 3 hane), EA bağlantısı (son senkron, sürüm; sessiz EA uyarısı), köprü/MCP (yerel mi açık mı, araç sayısı, Telegram), kill-switch, bugünkü K/Z (gerçekleşen + açık), ilk 8 pozisyon, son olaylar | — |
| **Pozisyonlar ve emirler** | Canlı tablolar (3 sn); sahip etiketi magic'ten: elle / köprü (`EA_MAGIC`), bot adı, strateji adı | Pozisyonu **kapat**, bekleyen emri **iptal et**, **tümünü kapat** (önizleme + onay) |
| **Botlar ve stratejiler** | `BOT_*` üst sınırları; her birim için durum, sembol/periyot/magic, pozisyon, açık K/Z, bugün gerçekleşen, kullanım çubukları (günlük zarar, açık pozisyon, en büyük lot), kill-switch nedeni | **Durdur**, botlarda **Durdur + pozisyonları kapat** (önizleme + onay). Başlatma yok: Telegram `/botbaslat`, `/strateji ac` |
| **Komutlar ve olaylar** | Komut kuyruğu durumları: sırada (`queued`), gönderildi (`sent`), onaylandı (`done`), başarısız (`failed`/`expired`/`unknown`), `dry`; olay günlüğü | Durum süzgeci |
| **Ayarlar** | Kilitli korumalar (MODE, LIVE_ACK, CONFIRM_TRADES, MAX_LOT, MAX_RISK_PERCENT, …), bot üst sınırları, takma adlar, panel erişimi, değişiklik kaydı | Yalnız `DEFAULT_SYMBOL`, `DEFAULT_LOT` (≤ `MAX_LOT`), `SYMBOL_ALIASES` düzenlenir / sıfırlanır |
| **Kurulum rehberi** | 4 adım canlı kontrol listesi: Telegram (token var mı, bot çalışıyor mu, izinli sohbet sayısı), MT5 hesabına VNC ile giriş adımları, EA derleme kontrol listesi (`install-ea.sh` yolları, `Result: 0 errors`), Exness sunucu notu; gizli değerlerin durumu (`…son4`) | — |
| **Günlük** | `order.error`, kill-switch ve strateji hataları; bu süreçteki WARNING+ uygulama kayıtları (sırlar `***`, iz kaydı yok) | Yenile |

Açık ve koyu tema (`prefers-color-scheme`, üst çubuktaki düğmeyle seçilebilir), 860 px altında alt menü
(Genel, İşlemler, Botlar, Geçmiş, Ayarlar; Kurulum ve Günlük Ayarlar'ın alt sekmeleri), 640 px altında tablolar
kart görünümüne geçer.

## 2. Panel neyi yapar, neyi asla yapmaz

Yapar (hepsi girişli, hepsi CSRF korumalı):

- **Risk azaltan eylemler**, iki adımda: sunucu Telegram ve MCP'nin kullandığı **aynı** `confirm=True` aracını
  (`mt5.close`, `mt5.close_all`, `mt5.cancel`, `mt5.bot_stop`, `mt5.strategy_stop`) kısayolsuz çağırır
  (`allow_shortcut=False`) → aracın kendi önizlemesi onay penceresinde gösterilir → tek kullanımlık, argümana bağlı
  `confirm_id` ile ikinci çağrı. Bu yüzden çekirdeğin tüm korumaları geçerlidir: `MODE=demo`'da gerçek hesap
  reddedilir (`not_demo_account`), `live` + `LIVE_ACK` yoksa kilitli (`live_not_acknowledged`), `dry`'da yalnız
  kaydedilir, EA kapalıysa `ea_offline`.
- **Güvenli ayarlar:** `DEFAULT_SYMBOL`, `DEFAULT_LOT` (asla `MAX_LOT` üstü), `SYMBOL_ALIASES`. Değer
  `DATA_DIR/ui-settings.db`'ye yazılır (izin 600), ortam değişkeninin üstüne geçer, yeniden başlatmada korunur;
  her değişiklik kim/ne zaman/eski/yeni olarak kaydedilir. "Sıfırla" ortam değerine döner.

Asla yapmaz (testler bu uçların **yokluğunu** doğrular, `tests/test_ui.py`):

- yeni emir açma (al/sat, limit/stop), bot veya strateji **başlatma** (Telegram onay akışı ister);
- modu değiştirme (`MODE`, `LIVE_ACK`), `CONFIRM_TRADES`'i kapatma, `MAX_LOT`/`BOT_*` gibi sınırları yükseltme;
- herhangi bir aracı serbestçe çağıran genel bir uç;
- sırrı geri gösterme: `TELEGRAM_BOT_TOKEN`, `BRIDGE_TOKEN`, `EA_TOKEN`, `HOOK_SECRET`, `PASSWORD` yalnız
  "tanımlı/tanımsız" ve `…son4` olarak görünür; arayüzden sır yazılmaz;
- köprü kapısını yönetme: `mount_ui(bridge_panel=False)` ile `/ui/api/bridge` (yüzey aç/kapat, köprü token'ı üretme)
  **yoktur**, çünkü bir köprü token'ı emir açabilir. Kapı yalnız CLI ile yönetilir (`docs/tr/BRIDGES.md`);
- giriş korumasını kapatma: `mount_ui(allow_protection_off=False)` ile bu akış mt5-trader'da yoktur (`UI_FORCE_PROTECTION`
  verilmese de koruma hep açık).

## 3. Kurulum

### a) Komuta, varsayılan manifest (`komuta.yaml`)

Köprü portu dışarı açık değildir (`HTTP_HOST=127.0.0.1`), yalnız uzak ekran (noVNC, 3000) yayınlanır. Arayüz
çalışır ama **dışarıdan görünmez**; `UI_AUTH=komuta` olduğu ve Komuta kimliği gelmediği için zaten kapalıdır.
Bu, ilk kurulum (MT5'e VNC ile giriş) için doğru moddur.

### b) Komuta, arayüz açık (`examples/komuta-arayuz.yaml`)

1. Önce varsayılan manifestle kurun ve uzak ekrandan MT5 hesabına girin (oturum `/config` diskinde kalır).
2. `examples/komuta-arayuz.yaml`'ı aynı Stack adıyla revizyon olarak uygulayın. Farklar: köprü/arayüz portu 8081
   birincil, `HTTP_HOST=0.0.0.0`, `access.signIn: true`, `UI_AUTH=komuta`, `UI_ALLOWED_HOSTS=<servis-host>`,
   `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true`; noVNC yayınlanmaz.
3. Komuta konsolu veya Komuta MCP'den (manifestte ifade edilemez):
   - **ziyaretçi kimliğini uygulamaya ilet** açık (`x-komuta-identity`, ES256 JWT);
   - makine yolları girişten **muaf**: `/health`, `/bridge/`, `/mcp`, `/hook/` (kendi token/HMAC korumaları sürer);
   - isterseniz yalnız belirli e-postalar: `UI_ALLOWED_EMAILS`.
4. `UI_ALLOWED_HOSTS`'a servisin public host'unu yazın (ör. `mt5-trader-xxxx.komuta.app`).
5. `https://<servis-host>/ui/` açın. Kimlik iletme kapalıysa "Erişim yok" sayfası görünür (403); bu, arayüzün
   kimlik olmadan açılmadığı güvenli varsayılandır.

Doğrulama: `python ../stack-spec/tools/validate_stack.py examples/komuta-arayuz.yaml --allow-placeholders --strict`.

### c) Kendi barındıran / docker compose (`UI_AUTH=password`)

Varsayılan `UI_AUTH=komuta` kalır (para riski); parola modunu bilerek seçin. `.env`:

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

## 4. Güvenlik modeli

| Konu | Koruma |
|---|---|
| Yer | `/ui` yalnız köprü uygulamasına bağlanır; EA dinleyicisinde (127.0.0.1:8080, `/ea/sync`) `/ui` yoktur ve köprüde `/ea` yoktur (testli). |
| Kimlik, `komuta` (varsayılan) | Yalnız `x-komuta-identity` JWT'si: ES256, yayımlanan anahtar kümesindeki `kid`, `iss=komuta-access`, `aud` = `UI_ALLOWED_HOSTS` (yoksa istek host'u), `exp`/`nbf`/`sid`/`sub`. `x-komuta-user-id`/`-email` başlıkları yok sayılır. Kimlik yoksa 403 + yönlendirme sayfası. `cryptography` paketi gerekir (bağımlılıklarda). |
| Kimlik, `password` | İlk kurulum kodu (günlükte, tek kullanımlık) + scrypt parola ya da `UI_PASSWORD` (≥ 8); imzalı HttpOnly + SameSite=Strict çerez (HTTPS'te Secure), IP başına 5 dk'da 5 hata → 429, parola değişince oturumlar düşer. Koruma kapatılamaz (`allow_protection_off=False`, testli). |
| Köprü kapısı | Panel kapıyı göremez/değiştiremez (`bridge_panel=False`, `/ui/api/bridge` 404, testli); kapı varsayılan açık, CLI ile yönetilir. |
| Yanlış yapılandırma | Bilinmeyen `UI_AUTH`, eksik parola, `off` ama `UI_ALLOW_INSECURE` yok → arayüz kapalı (403). |
| CSRF | Tüm yazma uçları (`POST/PUT/DELETE /ui/api/...`) `X-CSRF-Token` = `skui_csrf` çerezi ve aynı-host `Origin`/`Referer` ister (testli). |
| Çekirdek korumaları | Risk azaltan eylemler aracın kendisini çağırır: mod, demo hesap, LIVE_ACK, EA çevrimdışı ve kill-switch kontrolleri atlanamaz; onay tek kullanımlık ve argümana bağlı (başka ticket için kullanılamaz, testli). |
| Sır sızıntısı | API ve sayfalar sır değeri içermez (testli: tüm GET uçları + sayfalar taranır). Hata metinleri ve günlük `redact` ile maskelenir. Hesap numarası yalnız son 3 hane. |
| Başlıklar | Sıkı CSP (satır içi script/style yok, `frame-ancestors 'none'`), `X-Frame-Options: DENY`, `nosniff`, `/ui/api` `no-store`. |
| Denetim | Ayar değişiklikleri `ui-settings.db` denetim tablosunda; her onaylı eylem günlükte `UI action … by <kullanıcı>` satırı olarak görünür. |

## 5. Ödünleşimler

- **Dışarı açmak = köprüyü açmak.** Arayüz köprü portundadır; arayüzü yayınlamak `/bridge`, `/mcp`, `/hook`'u da
  yayınlar. Bunlar token/HMAC ile korunur ve `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true` ile MCP/HTTP'de onay kısayolu
  kapanır; yine de saldırı yüzeyi büyür.
- **Uzak ekran gider.** Komuta tek birincil port yayınlar; arayüz manifesti noVNC'yi yayınlamaz. MT5'e yeniden
  girmek gerekirse varsayılan manifeste dönün (oturum `/config`'te kalır).
- **Komuta girişi makineleri de engeller.** `access.signIn` servis geneline uygulanır; `/health`, `/bridge/`,
  `/mcp`, `/hook/` muafiyeti konsoldan/MCP'den verilmezse ai-bot, n8n ve MCP istemcileri köprüye ulaşamaz.
- **`UI_ALLOWED_HOSTS` boşsa** `aud` istek host'una göre kontrol edilir; host başlığı istemci tarafından
  değiştirilebildiği için başka bir Komuta servisine verilmiş kimliğin taşınmasına karşı doldurun.
- **Panelden yalnız risk azaltılır.** Emir açmak, bot başlatmak ve modu değiştirmek bilerek yalnız Telegram onay
  akışında (veya ortam değişkeninde) kalır; panel ele geçirilse bile para hareketi başlatılamaz, en kötü durumda
  pozisyonlar kapatılır / botlar durdurulur.
- **Tek replika.** Onay kimlikleri ve oturum iptalleri bellektedir.

## 6. Ortam değişkenleri

| Değişken | Varsayılan | Anlam |
|---|---|---|
| `UI_ENABLED` | `true` | `false` → `/ui` hiç bağlanmaz |
| `UI_AUTH` | `komuta` | `komuta`, `password`, `off` (yalnız `UI_ALLOW_INSECURE=1` ile; önerilmez) |
| `UI_ALLOWED_HOSTS` | — | kimlik jetonunun `aud`'u için kabul edilen host'lar (arayüz yayınlanınca doldurun) |
| `UI_ALLOWED_EMAILS` | — | izinli e-postalar (boşsa Komuta'nın izin verdiği herkes) |
| `UI_PASSWORD` | — | parola modu (≥ 8 karakter); boşsa ilk kurulum |
| `UI_SETUP_CODE` | rastgele (günlükte) | ilk kurulum kodu |
| `UI_FORCE_PROTECTION` | manifestlerde `1` | korumayı kapatmayı yasaklar; mt5-trader kodda zaten yasaklar |
| `UI_SESSION_SECRET` | rastgele | oturum imza anahtarı (kalıcı oturum için) |
| `UI_SESSION_TTL` | `43200` | oturum süresi (sn) |
| `UI_COOKIE_SECURE` | `auto` | `auto`, `true`, `false` |
| `DATA_DIR` | `data` (imajda `/config/mt5-trader`) | `ui-settings.db`, `ui-secrets.json` |

## 7. Geliştirici notları

- Kod: `src/mt5_trader/ui_api.py` (uçlar, `mount_admin_ui`), sayfalar `src/mt5_trader/ui/` (`app.js` ortak
  yardımcılar ve iki adımlı eylem, sayfa başına bir `.js`, `app.css` kitin belirteçleri üstüne). Bağlama:
  `main.build_app()` → `create_app` + `mount_admin_ui`.
- Yeni sayfa: beceri `add-ui-page`. Satır içi script/style yazmayın (CSP), metni `KUI.el`/`textContent` ile ekleyin.
- Yeni bir eylem eklerken yalnız risk azaltan, `confirm=True` bir aracı `two_step(...)` ile bağlayın ve
  `tests/test_ui.py::test_no_order_opening_mode_or_start_endpoints` içindeki yazma uçları listesini bilinçli güncelleyin.
- Testler: `.venv/bin/python -m pytest -q tests/test_ui.py`.

## 8. Doğrulananlar ve doğrulanmayanlar

Doğrulandı (bu makinede): pytest (`tests/test_ui.py`: kimliksiz 401/403, CSRF reddi, sır taraması, veri şeması,
çekirdek korumaları, yasak uçların yokluğu, kilitler); gerçek sunucu `MODE=dry` ve `MODE=demo` + `UI_AUTH=password`
ile çalıştırıldı, EA simülatörüyle canlı veri akıtıldı ve tüm sayfalar tarayıcıda 1440 px ve 375 px, açık ve koyu
temada gezildi; kapatma, iptal, bot durdurma ve ayar kaydetme akışları tarayıcıdan denendi; varsayılan
`UI_AUTH=komuta` ile kimliksiz istekte "Erişim yok" sayfası görüldü.

Doğrulanmadı: gerçek bir Komuta kimlik jetonuyla giriş (Komuta'da yayınlanmadı), Komuta yol kuralları ve kimlik
iletme ayarı, gerçek MT5/EA ile eylemler, imaj içindeki EA derleme durumu satırları (`ea_build_status`).
