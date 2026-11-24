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

Kilitli/bilinmeyen modda EA hiçbir komut uygulamaz (fail closed). Mod Telegram, köprü veya MCP üzerinden
değiştirilemez; aracı yoktur.

**Canlıya geçmek** (gerçek para — kendi sorumluluğun): Komuta'da servis ortamında `MODE=live` ve `LIVE_ACK` değişkenini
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

## Bilinen sınırlar

- Onay kimlikleri ve olay tamponu bellekte: **tek replika** çalıştır (manifestte `replicas` yok = 1).
- EA bu repoda derlenmedi; ilk kurulumda derleme logunu kontrol et.
- `access` servis geneline uygulanır: köprüyü açarsan Komuta girişi kalkar; bu yüzden açık köprü manifesti uzak ekranı (3000) yayınlamaz (bkz. BRIDGES.md).
- Bu yazılım yatırım tavsiyesi değildir; otomatik işlem gerçek hesapta para kaybettirebilir.
