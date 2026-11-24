[English](../SETUP.md) · Türkçe

# Kurulum

> EN: Deploy on Komuta by pasting `komuta.yaml` (fill the `<...>` placeholders, enter 3 secrets), then log in
> to your MT5 account once through the browser VNC screen. Local alternative: `scripts/setup.sh` +
> `docker compose up --build`. The first start installs Wine + MT5 (several minutes).

İçindekiler: [Komuta'da](#1-komutada-adım-adım) · [MT5 hesabına giriş (VNC)](#2-mt5-hesabına-giriş-vnc) ·
[EA'nın bağlandığını doğrula](#3-eanın-bağlandığını-doğrula) · [Docker compose](#4-yerelde-docker-compose) ·
[Yalnız çekirdek (MT5'siz)](#5-yalnız-çekirdek-mt5siz) · [Exness notları](#6-exness-ve-sunucu-listesi) ·
[Sorun giderme](#7-sorun-giderme)

## 1. Komuta'da adım adım

Ön koşullar: Komuta hesabı, panelde **önceden oluşturulmuş** bir proje, GitHub'a bağlı bir Git bağlantısı,
Telegram'da [@BotFather](https://t.me/BotFather) ile oluşturulmuş bir bot token'ı, bir MT5 **demo** hesabı.

1. Bu repoyu fork'la.
2. `komuta.yaml` içinde üç yer tutucuyu doldur:
   - `target.project` → panelindeki proje adı
   - `target.connections.git` → Komuta'daki Git bağlantının adı
   - `services[0].source.repository` → fork'unun adresi
   - (Exness kullanıyorsan `DEFAULT_SYMBOL` ve `SYMBOL_ALIASES` değerini `XAUUSDm` yap.)
3. İstersen yerelde doğrula (stack-spec reposu yan klasördeyse):
   ```bash
   python ../stack-spec/tools/validate_stack.py komuta.yaml --allow-placeholders --strict
   ```
4. `console.komuta.io/stacks/new` → **Kaynak** → **komuta.yaml** → dosyanın içeriğini yapıştır → **Planı incele**.
5. Sorulan Secret'ları gir:
   | Secret | Ne |
   |---|---|
   | `bot-token` | BotFather token'ı |
   | `vnc-password` | tarayıcıdan MT5 ekranına girerken soracağı şifre. **Uyarı:** klasik VNC şifresinin yalnız ilk 8 karakteri geçerlidir; asıl koruma Komuta girişidir (`access.signIn: true`), bu yüzden uzak ekranı Komuta girişi olmadan yayınlama |
   | `allowed-chat-ids` | botu kullanabilecek sohbet kimlikleri, virgülle. Bilmiyorsan önce herhangi bir sayı gir, bot açılınca `/id` yaz ve Secret'ı güncelle |

   `bridge-token` ve `ea-token`'ı Komuta üretir.
6. **Yayınla.** İlk açılış uzun sürer: imaj build'i + konteynerde Wine öneki, MT5 kurulumu, (Exness için) sunucu listesi,
   EA derlemesi. Servis logunda `[mt5]`, `[komuta-ea]` satırlarını izle.

Paket: `dz-premium` (2 CPU / 4 GiB, aylık ~36 USD) — Wine + MT5 için gerekli. Disk: `Small` (10 GB, katalog kodu `storage-small`) `/config`.

## 2. MT5 hesabına giriş (VNC)

1. Servisin genel adresini aç (port 3000, noVNC). Komuta girişi ister, sonra VNC şifresini (`vnc-password`).
2. MT5 penceresinde **Dosya → Ticaret Hesabına Giriş**: hesap numarası, şifre, sunucu (ör. `Exness-MT5Trial8`).
   "Şifreyi kaydet" işaretli olsun.
3. Üstteki **Algo Trading** düğmesi yeşil olmalı (başlangıç ayarı açar; kapalıysa tıkla).
4. EA grafiğe kendiliğinden bağlanır (`DEFAULT_SYMBOL` grafiği, H1). İlk kurulumda EA, MT5 kurulduktan **sonra**
   derlendiği için ilk açılışta grafikte olmayabilir: bekçi (`ea-once.sh`) MT5 5 dakikadır açıkken EA 3 dakika
   senkron yapmazsa MT5'i yeniden başlatır ve EA bağlanır. Beklemek istemezsen: **Gezgin → Uzman Danışmanlar →
   Komuta → KomutaBridgeEA**'yı grafiğe sürükle, "Algo Trading'e izin ver" ve "DLL içe aktarımına izin ver" işaretli olsun.

> Not (tradegram deneyimi): MT5 kayıtlı hesap şifresini makineye bağlı saklar; servis başka bir sunucuya taşınırsa
> "Accounts deleted due security reason" ile siler. O zaman VNC'den yeniden gir ya da her açılışta otomatik giriş için
> `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` değişkenlerini ver (şifreyi `secrets` + `valueFrom.secret` ile bağla).

## 3. EA'nın bağlandığını doğrula

- Telegram'da `/mod` → `EA: bağlı`, `Hesap türü: demo`.
- Servis logu: `[mt5-experts] … KomutaBridgeEA 1.00 started …` ve `core mode: demo`.
- EA derleme logu: `[komuta-ea] … metaeditor: … Result: 0 errors …` ve `compile OK`.
  **KomutaBridgeEA bu repoda derlenmeden yayınlandı**; ilk kurulumda bu satırları kontrol et. Hata varsa
  logdaki `metaeditor:` satırlarını issue olarak aç; geçici çözüm: VNC → MetaEditor (F4) → `Experts/Komuta/KomutaBridgeEA.mq5` → Derle (F7).
- `/fiyat` → alış/satış fiyatı geliyorsa senkron çalışıyor.

## 4. Yerelde: docker compose

```bash
scripts/setup.sh                 # .env'i sorarak oluşturur; sırları yerelde üretir, hiçbir şey göndermez
docker compose up --build        # imaj yalnız linux/amd64
```

Uzak ekran: `http://127.0.0.1:3000` (şifre `.env` → `PASSWORD`). Köprü/MCP: `http://127.0.0.1:8081` (yalnız bu makineden).

> Docker build bu repoda **denenmedi** (geliştirme makinesi amd64 Docker'ı çalıştırmadı). İmaj, tradegram'ın
> Komuta'da çalışan imajının aynısı üzerine kuruludur; farklar: paket adları, çekirdek, EA ve betiklerdeki adlar.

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

## 6. Exness ve sunucu listesi

tradegram'da çözülmüş sorun: temiz bir MT5 kurulumunda Exness sunucuları **yoktur**, sunucu adı tanınmaz ve giriş denenmez.
Bu imaj `EXNESS_SERVERS=1` (varsayılan) iken bir kez Exness'in kendi MT5 kurulumunu indirir, oluşan `servers.dat`'ı bu
terminalin ayar klasörüne kopyalar ve `/config/mt5-trader/exness-servers.dat` olarak saklar (en fazla 3 deneme; liste
kaybolursa saklanan kopyadan geri konur). Başka bir aracı kurum kullanıyorsan `EXNESS_SERVERS=0` yap ve VNC'de
**Dosya → Hesap Aç** ekranında şirket araması yap.

Sembol adları aracı kuruma göre değişir: Exness'te altın genelde `XAUUSDm` (standart hesap) veya `XAUUSDc` (cent).
`DEFAULT_SYMBOL` ve `SYMBOL_ALIASES`'i buna göre ayarla; yanlış adla `/al` "fiyat yok" diye reddedilir.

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
