[English](../SAFETY.md) · Türkçe

# Güvenlik kuralları: mt5-trader paranızı nasıl korur

> mt5-trader'ı çalıştıran herkes için tek sayfa: sistem paranızı korumak için ne yapar, her durumda ne olur ve sizin
> için neyi YAPAMAZ. Buradaki her değer kodla karşılaştırıldı (`src/mt5_trader/`, `mt5/KomutaBridgeEA.mq5`). Bir kural
> değişirse bu sayfa aynı değişiklikte güncellenir. Bu bir yatırım tavsiyesi değildir.

> ⚠️ **Geliştirme ortamı, garanti yok.** mt5-trader olduğu gibi, hiçbir garanti olmadan paylaşılan bir geliştirme
> ortamıdır ([LICENSE](../../LICENSE)). Kullandığınız her parçayı paraya emanet etmeden önce demo hesapta kendiniz
> test edin. Bu reponun yazarları ve katkıcıları, kullanımından doğan hiçbir kayıptan, kaçan işlemden, yanlış emirden,
> kesintiden veya başka bir zarardan sorumlu değildir; her işlem sizin kararınız ve sorumluluğunuzdur. Aşağıdaki
> kurallar riski azaltır, ortadan kaldırmaz.

## 1. 10 satırda fikir

1. **Çekirdek**, bir konteynerde çalışan MetaTrader 5 (MT5) ve onu görüp kullanmak için uzak ekrandır (noVNC).
2. MT5'in içindeki köprü Expert Advisor (**KomutaBridgeEA**), Python çekirdeğiyle yalnız `127.0.0.1` üzerinden konuşur.
3. Üstte **isteğe bağlı katmanlar** vardır: yönetim paneli (`/ui`), Telegram botu, başka programlar için HTTP köprüsü /
   MCP ve algo katmanı (barındırılan EA botları ve Python stratejileri; ikisine birlikte **birim** denir).
4. Panelden, Telegram'dan, köprüden, MCP'den ya da bir birimden gelen her emir aynı çekirdekten geçer: mod koruması,
   sınırlar, onay ve denetim kaydı.
5. **Elle verdiğiniz her emir sizindir** (panel, Telegram, uzak ekran), stop loss'suz bir emir de dahil. Sistem bir
   kişinin bilerek risk almasını engellemez.
6. **Sistem otomasyona ve hatalara karşı korur:** otomasyon stop loss taşımak zorundadır, birimlerin kesin tavanları ve
   kill-switch'i vardır, yazım hataları yakalanır, ikinci adım olmadan hiçbir şey para hareket ettirmez.
7. Varsayılan güvenlidir: **yalnız demo hesap**; `live` bilinçli bir ortam ayarı ya da korumalı bir geçiş ister.
8. Mod çalışma anında yalnız bir kişi tarafından, panelden ya da Telegram'dan değiştirilebilir, asla bir program
   tarafından değil.
9. Bir çökmeden sonra hiçbir şey geç gönderilmez ve durdurulmuş hiçbir şey otomatik kapatılmaz; size bir rapor gelir.
10. Pozisyonlar aracı kurumunuzdadır. Sistem fiyat boşluğunu, kaymayı ya da stop-out'u durduramaz ve uzak ekrandan elle
    açtığınız işlemleri göremez.

## 2. Kural tablosu

"Ortam", değerin yalnız servis ortamında (Komuta servis ayarları ya da `.env`) verildiği ve yeniden başlatma
gerektirdiği anlamına gelir. Bir "Ortam" değerini kimse panelden, Telegram'dan, köprüden ya da MCP'den değiştiremez.
"Sabit", değerin kodda olduğu anlamına gelir.

| Kural | Varsayılan | Belirleyen | Kim, nereden değiştirebilir | Ayrıntı |
|---|---|---|---|---|
| Açılış modu (`dry` hiç göndermez, `demo` yalnız demo hesapta işlem yapar, `live` gerçek para) | `demo` | `MODE` | Ortam | [SECURITY → Modlar](SECURITY.md) |
| Canlı, birebir bir onay ister; yoksa mod kilitlidir (işlem yok) | boş (canlı kilitli) | `LIVE_ACK` = `I-ACCEPT-THE-RISK` | Ortam | [SECURITY → Modlar](SECURITY.md) |
| Çalışma anında mod değiştirme | geçiş yok | panel eylemi `mode.set`, Telegram `/mod dry\|demo\|live` | Yalnız bir kişi, iki adımda: panel (korumalı oturum) ya da Telegram; asla köprü, MCP, bir araç, bir eklenti ya da bir webhook | [ADMIN-UI §2b](ADMIN-UI.md) |
| Canlıya geçiş: `LIVE I-ACCEPT-THE-RISK` ifadesi, EA bağlı, hesap türü (demo/gerçek) bilinir, panel koruması AÇIK, 10 dk bekleme, saatte en çok 3 | her zaman açık | Sabit | Kimse | [SECURITY → Çalışma anında mod değiştirme](SECURITY.md) |
| Telegram `/mod` yalnız izinli bir sohbetten çalışır (her hedef için) | boş liste = `/mod` her sohbette reddedilir | `ALLOWED_CHAT_IDS` | Ortam ya da panel sihirbazı (korumalı oturum) | [COMMANDS](COMMANDS.md) |
| Kaydedilen mod seçimi: `DATA_DIR/mode-state.json` (mod 600, HMAC, tuzlu hesap parmak izi, ham giriş numarası asla) | her geçişte yazılır | Sabit | Yalnız yukarıdaki iki geçiş akışı | [SECURITY → Çalışma anında mod değiştirme](SECURITY.md) |
| İsteğe bağlı canlı süresi: çalışma anındaki canlı N saat sonra açılış moduna döner (0 ile 720 arası) | `0` (süresiz) | `MODE_OVERRIDE_TTL_HOURS` | Ortam | [SECURITY → Çalışma anında mod değiştirme](SECURITY.md) |
| Panelde iki adımlı onay: rastgele, tek kullanımlık, 60 sn'lik, kullanıcı + eylem + parametrelere bağlı kimlik | her zaman açık | Sabit | Kimse | [ADMIN-UI §2a](ADMIN-UI.md) |
| Köprü / MCP / Telegram düğmesi onayı: tek kullanımlık, 120 sn'lik, araca + argüman özetine bağlı kimlik | her zaman açık | Sabit (kit) | Kimse | [SECURITY → Onay akışı](SECURITY.md) |
| Telegram işlem komutları Onayla/İptal düğmesi sorar | açık | `CONFIRM_TRADES` | Ortam (kapalıyken Telegram işlem komutları tek adımda çalışır; panel iki adımlı kalır) | [COMMANDS](COMMANDS.md) |
| Panel para eylemleri için canlı ifade (`SYMBOL SIDE LOT`, örn. `XAUUSD BUY 0.01`, ya da eylem kelimesi) | `live` modda | Sabit | Kimse (yalnız panel; Telegram kendi onay düğmesini kullanır) | [ADMIN-UI §2a](ADMIN-UI.md) |
| Yazım hatası koruması: güncel fiyattan %50'den uzak panel fiyatı/SL/TP reddedilir; güncel fiyat yoksa `no_quote` ile reddedilir | her zaman açık | Sabit | Kimse (yalnız panel) | [ADMIN-UI §2a](ADMIN-UI.md) |
| Panel hız sınırları: kullanıcı başına dakikada 30 eylem çağrısı, 5 açık onay | her zaman açık | Sabit | Kimse | [SECURITY → Panel eylemleri](SECURITY.md) |
| Her emir için lot ve risk sınırları | `1` lot, `%2` | `MAX_LOT`, `MAX_RISK_PERCENT` | Ortam | [SECURITY → Varsayılanlar](SECURITY.md) |
| EA marjin kontrolü: serbest marjının %50'sinden fazlasını isteyen emir reddedilir | her zaman açık | Sabit (EA) | Kimse | [EA-PROTOCOL](EA-PROTOCOL.md) |
| Birim tavanları (birimin kendi sınırları yalnız daha düşük olabilir) | `0.1` lot (gelen ayar), `3` pozisyon, `%3` günlük zarar | `BOT_MAX_LOT`, `BOT_MAX_POSITIONS`, `BOT_DAILY_LOSS_PERCENT` | Ortam | [BOTS](BOTS.md) |
| Kill-switch: sınırı aşan çalışan birim durdurulur, pozisyonları kapatılır, emirleri iptal edilir (yalnız kendi magic'i) | her zaman açık | Sabit | Kimse atlatamaz | [BOTS](BOTS.md) |
| Watchdog: EA sessiz, çalışan botlar durmuş sayılır | 10 sn sessizlikten sonra | `EA_OFFLINE_S` | Ortam | [BOTS](BOTS.md) |
| Python stratejileri için stop loss zorunlu (taşıyabilir, kaldıramaz) | `true` | `BOT_REQUIRE_SL` | Ortam | [SECURITY → Stop-loss kuralı](SECURITY.md) |
| `mt5.buy` / `mt5.sell` çağıran köprü / MCP / eklenti / yapay zekâ için stop loss zorunlu | `true` | `BRIDGE_REQUIRE_SL` | Ortam | [BRIDGES](BRIDGES.md) |
| Panelden köprü + MCP token'ı (üret, yenile, iptal et; bir kez gösterilir, yalnız özeti saklanır; iki adımlı onayı, SL kuralını, sınırları ya da mod korumasını asla atlamaz) | açık | — (kod, `bridge_panel=True`) | Giriş yapmış panel kullanıcısı (korumalı panel, CSRF), Hesap ve bağlantı → Yapay zekâ ajanı (MCP); ayrıca CLI `stack_kit gate` | [BRIDGES](BRIDGES.md) |
| Otomasyon SL'si giriş / güncel fiyata bu uzaklıktan yakın olmalı, yoksa `sl_invalid` (insanlar muaf; SL kuralı açıkken) | `%20` | `SL_MAX_DISTANCE_PERCENT` | Ortam | [SECURITY → Stop-loss kuralı](SECURITY.md) |
| Sonlu olmayan sayılar (nan / inf) fiyat, SL, TP ya da lot olarak herkes için reddedilir | her zaman açık | Sabit | Kimse | [SECURITY → Stop-loss kuralı](SECURITY.md) |
| Sınırı aşan durmuş birim: yüksek öncelikli uyarı, sonra her N dakikada hatırlatma, asla otomatik kapatılmaz | `60` (0 = hatırlatma yok) | `LIMIT_BREACH_REMINDER_MIN` | Ortam | [SECURITY → Stop-loss kuralı](SECURITY.md) |
| Komutların süresi dolar: bundan eski kuyruktaki komut asla gönderilmez | `30` sn | `CMD_TTL_S` | Ortam | [EA-PROTOCOL](EA-PROTOCOL.md) |
| Ayrı demo ve canlı MT5 hesapları (isteğe bağlı profiller) | yok (tek hesap) | `MT5_DEMO_LOGIN`, `MT5_LIVE_LOGIN` (+ `_SERVER`, `_PASSWORD`) | Ortam ya da panel sihirbazı (korumalı oturum) | [ADMIN-UI §2b-1](ADMIN-UI.md) |
| MT5 hesabına otomatik giriş (anahtar): kapalıyken MT5'e açılışta hiçbir şey yazılmaz ve mod geçişi hesabı değiştirmez ya da yeniden başlatmaz (canlı için canlı hesaba zaten girmiş olmalısınız) | `true` | `MT5_AUTO_LOGIN` | Ortam ya da panel (sihirbaz / Hesap ve bağlantı sayfası, korumalı oturum) | [ADMIN-UI §2b-1](ADMIN-UI.md) |
| Panelin üst çubuğundan MT5'i yeniden başlatma (EA 1-3 dk bağlı olmaz, birimler durur, pozisyonlar asla kapanmaz): yalnız panel, iki adım, korumalı panel, 3 dakikada bir, hesap değişimi sürerken reddedilir | açık | — (kod) | Panel eylemi `terminal.restart`; araç yok, bu yüzden köprü, MCP, eklenti, webhook ya da Telegram'dan asla | [ADMIN-UI](ADMIN-UI.md) |
| Bekleyen canlı hesap geçişi, canlı hesap zamanında görünmezse iptal edilir (1 ile 120 dk arası) | `10` dk | `ACCOUNT_SWITCH_TIMEOUT_MIN` | Ortam | [ADMIN-UI §2b-1](ADMIN-UI.md) |
| Hesap geçişi, ayrılan hesap demo değilse ve açık pozisyonu ya da bekleyen emri varsa, ya da pozisyonları veya hesap türü bilinmiyorsa (EA bağlı değil) açık bir onay ister; onaysız geçiş reddedilir (`open_positions_ack_required`) | her zaman açık | panel onay kutusu, Telegram kelimesi `ACIK` | Onayı yalnız geçişi yapan kişi verir; geçiş onaysız asla ilerlemez | [ADMIN-UI §2b-1](ADMIN-UI.md) |
| Canlı hesap bağı: her EA senkronunda bildirilen hesap, canlının uygulandığı hesapla (çalışma anı geçişi ya da geri yükleme) ya da ortamdan canlı açılışta tam canlı profille eşleşmelidir. Herhangi bir profil değeri varken canlı profili eksik ortam `MODE=live` kilitlenir (`live_profile_missing`). Hesap no/sunucusu olmayan hesapta çalışma anı canlısı reddedilir (`account_unknown`). Bağ yalnız eski tek hesaplı ortam-canlı kurulumda (hiç profil değeri yok) yoktur | her zaman açık | Sabit | Kimse | [SECURITY → Çalışma anında mod değiştirme](SECURITY.md) |
| Hesap geçişi sürerken ikinci mod geçişi yok (`account_switch_pending`); mevcut modu seçmek onu iptal eder, mod `locked` iken `dry` ya da `demo` seçmek onu iptal edip oraya geçer | her zaman açık | Sabit | Bir kişi, panelden ya da Telegram'dan | [ADMIN-UI §2b-1](ADMIN-UI.md) |
| Ortamda bilerek verilen `MODE` kayıtlı seçimden üstündür: dosya geçiş anındaki ortam `MODE`'unu kaydeder ve farklıysa yok sayılır (uyarı); MT5 başlangıç yardımcısı aynı denetimi uygular | her zaman açık | `MODE` | Ortam | [SETUP](SETUP.md) |
| Panel girişi (Komuta kimliği ya da panel şifresi); koruma kapatılamaz | `auto` | `UI_AUTH` | Ortam | [ADMIN-UI §3](ADMIN-UI.md) |
| İlk kurulum kodu ve şifremi unuttum kodu (servis günlüğüne yazılır; sıfırlama kodu tek kullanımlık, 15 dk) | rastgele | `UI_SETUP_CODE`, `UI_PASSWORD` | Ortam | [ADMIN-UI §3](ADMIN-UI.md) |
| Kurulum sihirbazı yalnız korumalı (giriş yapmış) kullanıcı için yazar; aksi halde salt okunur | her zaman açık | Sabit | Kimse | [ADMIN-UI §3e](ADMIN-UI.md) |
| Sırlar asla geri gösterilmez (yalnız son karakterler) ve panelde düzenlenemez | her zaman açık | `EA_TOKEN`, `BRIDGE_TOKEN` | Ortam | [SECURITY → Sırlar](SECURITY.md) |
| Köprü / MCP yalnız konteynerin içinden erişilebilir | `127.0.0.1` | `HTTP_HOST` | Ortam / manifest | [BRIDGES](BRIDGES.md) |
| EA uç noktası `/ea/sync` loopback'e bağlı (başka bir adresle servis başlamaz) | `127.0.0.1` | `EA_HOST` | Ortam (yalnız loopback) | [SECURITY → EA ve çekirdek](SECURITY.md) |
| Panel üzerinden uzak ekran (`/ui/vnc/`): kapalı; açıkken tek kullanımlık 30 sn bilet, en çok 2 oturum, 15 dk boşta kapanır | kapalı | `VNC_PROXY_ENABLED`, `VNC_MAX_SESSIONS`, `VNC_IDLE_TIMEOUT_S` | Ortam | [ADMIN-UI §3](ADMIN-UI.md) |

Tabloya notlar:

- **Canlıya geçiş ön koşulları.** Bekleme süresi ve saatlik sayaç bellekte tutulur (süreç başına). `dry` ya da `demo`'ya
  geçiş yalnız ikinci adımı ister ve EA kapalıyken de çalışır (canlıdan çıkış hiç engellenmez); yalnız korumasız bir
  panel modu hiç değiştiremez. Bir panel bağlıyken canlı için iki kanalda da "panel koruması AÇIK" gerekir: korumasız
  bir panel Telegram'daki `/mod live`'ı da engeller.
- **Kaydedilen seçim ve geri yükleme.** Açılışta eksik, okunamayan, kurcalanmış, yanlış sürümlü ya da süresi dolmuş bir
  dosya yok sayılır (WARNING + Telegram uyarısı, dosya `*.rejected` olarak yeniden adlandırılır). Kaydedilmiş
  `dry`/`demo` hemen uygulanır. Kaydedilmiş `live` yalnız ilk EA senkronunda, yalnız aynı hesap parmak izi için ve
  yalnız panel koruması kapalı değilse uygulanır; aksi halde açılış modu kalır, dosya silinir ve "canlı geri
  yüklenmedi, yeniden geçin" uyarısı gelir. Ortamdaki `LIVE_ACK` dosyaya asla kopyalanmaz. Ortamdaki `MODE`'a geri
  geçmek dosyayı siler. Yazma hatası geçişi reddeder. Dosya geçiş anındaki ortam `MODE`'unu (`boot_mode`) kaydeder;
  `MODE`'u değiştirip yeniden başlatırsanız dosya yok sayılır ("saved mode ignored: MODE in the environment changed")
  ve MT5 başlangıç yardımcısı da onun hesap profilini kullanmaz. Bu alanı olmayan eski dosyalar: kayıtlı `live` yalnız
  `MODE=live` iken geçerlidir.
- **`BOT_MAX_LOT`.** `.env.example` ve `komuta.yaml` `0.1` verir. Değişken hiç verilmezse kod `MAX_LOT`'a döner
  (varsayılan `1`). Açıkça verin.
- **`CONFIRM_TRADES=false`** Telegram işlem komutlarının onay düğmesini kaldırır. Paneli (her zaman iki adım) ya da
  MCP'yi (her zaman iki adım) değiştirmez. Köprünün tek adım kısayolu ayrı bir kit ayarıdır, para araçları için
  varsayılan olarak kapalıdır ([SECURITY → Onay akışı](SECURITY.md)).
- **Sırlar.** Sihirbaza girilen Telegram token'ı, sohbet kimlikleri ve MT5 giriş/şifreleri yalnız yazılabilir olarak
  `DATA_DIR/ui-secrets.json`'da (mod 600) tutulur, günlüklerden maskelenir ve asla geri gönderilmez. `MODE`, `LIVE_ACK`,
  `CONFIRM_TRADES`, sınırlar, `BOT_*`, token'lar ve `UI_*` giriş ayarları sihirbazda hiç yoktur.

## 3. Şu olursa ne olur…

### 3.1 Servis çöker ya da yeniden dağıtılır

1. Pozisyonlarınız ve bekleyen emirleriniz aracı kurumda kalır. Üzerlerine konmuş stop loss ve take profit'ler, sistem
   kapalıyken de aracı kurumda geçerlidir.
2. Açılışta kaydedilen mod seçimi yukarıdaki korumalarla geri yüklenir.
3. Çalışan bir birim yalnız açılışta geçerli olan modda başlatılmışsa devam eder. Aksi halde durmuş işaretlenir
   (pozisyonlar kapatılmaz), bot grafiği ayrılır, WARNING yazılır ve Telegram'a uyarı gider.
4. İlk EA senkronunda **tek bir yeniden başlatma raporu** gelir (Telegram + panel): geri yüklenen mod, açık pozisyonu
   olan her birim (kâr ve zarar, sınır durumu, sınır aşıldıysa yüksek öncelik işareti), sistem kapalıyken kapanan
   pozisyonlar (aracı kurum SL/TP/stop-out) ve süresi dolan ya da cevapsız biten komutlar.
5. Bayat komutlar asla geç çalışmaz: süresi geçmiş kuyruktaki komut `expired` olarak işaretlenir ve asla gönderilmez.
   Gönderilip cevap alınamayan komut EA'nın bildirdikleriyle eşleştirilir, çözülür ya da bir kez raporlanır, asla
   yeniden gönderilmez; bu komutların hepsi denetlenir (sayfa sayfa, sabit bir sayıda kesilmeden) ve sonra işlendi
   olarak işaretlenir.
6. Çökmeden önce süren bir kill-switch kapatması devam eder (yeniden deneme durumu veritabanında saklanır).

**Ne yaparsınız:** yeniden başlatma raporunu okuyun; durdurulan birimleri hâlâ istiyorsanız normal onayla yeniden başlatın.

### 3.2 Sistem kapalıyken bir stop-loss seviyesi geçildi

1. **Emre konmuş stop loss** aracı kurumda tutulur. Sistem olmadan tetiklenir; kapanış yeniden başlatma raporunda görünür.
2. **Yazılım sınırları** (birim günlük zararı, azami pozisyon, azami lot) yalnız EA senkronunda kontrol edilir. Sistem
   kapalıyken hiçbir şey kontrol edilmez.
3. İlk senkronda sınırı aşmış **çalışan** bir birim kill-switch'i tetikler: pozisyonları **o anki piyasa fiyatından**
   kapatılır. Bu yüzden zarar, istediğiniz sınırdan büyük olabilir.
4. Sınırı aşmış **durmuş** bir birim **asla otomatik kapatılmaz**: yüksek öncelikli bir uyarı ve çözülene kadar her
   `LIMIT_BREACH_REMINDER_MIN` dakikada bir hatırlatma gelir.
5. Stop loss'suz elle verdiğiniz bir emri sistemdeki hiçbir şey korumaz.

**Ne yaparsınız:** önemsediğiniz her pozisyona gerçek bir stop loss koyun; yüksek öncelikli uyarılarda kendiniz harekete geçin.

### 3.3 Mod değişir (geçiş, canlı süresi, reddedilen canlı geri yükleme)

1. Çalışan ya da başlamakta olan her birim durdurulur (botların grafiği de ayrılır). Pozisyonlar **kapatılmaz** ve
   kill-switch **kullanılmaz**.
2. Durdurulan birimlerin bekleyen (limit/stop) emirleri **iptal edilmez** ve yeni modda dolabilir. Önizleme bunları
   birim başına listeler.
3. Değişiklikten önce verilmiş onaylar (panel, Telegram düğmeleri, köprü, MCP) sonrasında reddedilir.
4. EA yeni modu bir sonraki senkronda alır.

**Ne yaparsınız:** dolmasını istemediğiniz bekleyen emirleri önce iptal edin; birimleri normal onayla yeniden başlatın.

### 3.4 Gerçek hesapta pozisyon varken canlıdan demo ya da dry'a geçmek

1. Gerçek hesapla `demo` ve `dry`, kapatma dahil **her** işlem komutunu reddeder.
2. Önizleme, pozisyonların açık kalacağını ve bu sistemce yönetilmeyeceğini söyler.
3. Hesap profilleriyle geçiş MT5'i demo hesaba da sokar. Açık pozisyonu ya da bekleyen emri olan demo olmayan bir
   hesaptan ayrılmak, siz onaylayana kadar reddedilir (`open_positions_ack_required`; panel onay kutusu, Telegram
   `ACIK`). Hiçbir şey kapatılmaz: o pozisyonlar siz geri geçene kadar aracı kurumda, yönetilmeden kalır.

**Ne yaparsınız:** geçmeden önce gerçek pozisyonları kapatın ya da koruyun, ya da uzak ekrandan yönetin.

### 3.5 Geçişten sonra canlı hesap görünmüyor

1. Hesap profilleriyle canlıya geçiş önce birimleri durdurur, seçimi kaydeder ve MT5'i canlı profille yeniden başlatır.
2. EA, parmak izi canlı profile uyan hesabı bildirene (ve panel koruması hâlâ AÇIK olana) kadar mod olduğu gibi kalır.
   Sonra canlı uygulanır (`MODE APPLIED` WARNING + uyarı).
3. Önce zaman aşımı denetlenir: `ACCOUNT_SWITCH_TIMEOUT_MIN` dakika geçtiyse (çekirdek kapalıyken de), canlı hesap
   o anda bildirse bile geçiş iptal edilir; başarısız ya da takılan terminal yeniden başlatması (120 sn) onu daha
   erken iptal eder. Kayıtlı seçim geri alınır ve uyarı gelir.
4. Zaman aşımına uğramamış bekleyen geçiş çekirdeğin yeniden başlamasından sonra da sürer; süre ilk istekten sayılır.
   O yeniden başlatmadan sonraki ilk senkronda MT5 bilinen başka bir hesabı bildiriyorsa çekirdek terminalin yeniden
   başlatılmasını bir kez daha ister (ya da isteyemediğini bildirir); hesap henüz bilinmiyorken asla.
5. Geçiş sürerken diğer her geçiş reddedilir (`account_switch_pending`). İptal için mevcut modu seçin (mod `locked`
   iken: `dry` ya da `demo` seçin; geçişi iptal edip oraya geçer). Kayıtlı seçim geri alınır, ama MT5 yine de diğer
   hesaba girebilir; canlı hesap bağı hesap eşleşene kadar canlı işlemi kapalı tutar.
6. Canlı uygulandıktan sonra her senkron hesabı denetler (hesap bloğu olmayan senkron hesap yok sayılır). MT5 başka
   bir hesaba geçerse ya da hesap bildirmezse canlı durdurulur ve uyarı gelir. Bağ, canlı geçilmiş ya da geri
   yüklenmişse (kayıtlı parmak izi) ya da canlı profil tamsa vardır; bir profil değeri varken canlı profil eksikse
   ortam `MODE=live` kilitlenir (`live_profile_missing`). Eski tek hesaplı ortam-canlı kurulumda (hiç profil yok)
   hesap bağı YOKTUR: MT5 hangi hesaba girdiyse canlı işlem orada yapılır.

**Ne yaparsınız:** iptalden sonra MT5'in hangi hesaba girdiğini uzak ekrandan kontrol edin.

### 3.6 Kaydedilen mod dosyası kurcalanmış, süresi dolmuş ya da başka bir hesaba ait

1. Kurcalanmış, okunamayan, yanlış sürümlü ya da süresi dolmuş dosya yok sayılır ve `*.rejected` olarak yeniden
   adlandırılır; WARNING + uyarı.
2. Başka bir hesap için kaydedilmiş canlı (parmak izi uyuşmuyor) geri yüklenmez; dosya silinir; uyarı.
3. Başka bir ortam `MODE`'u altında kaydedilmiş dosya yok sayılır ve `*.rejected` olur; uyarı.
4. Sistem ortamdaki açılış modunda çalışır. İzni 600'den geniş bir dosya düzeltilir.

**Ne yaparsınız:** önceki modu hâlâ istiyorsanız panelden ya da Telegram'dan yeniden geçin.

### 3.7 EA sessizleşir

1. `EA_OFFLINE_S` saniye senkron gelmezse EA kapalı sayılır; yeni işlem komutları reddedilir (`ea_offline`).
2. Watchdog çalışan botları durmuş işaretler ve sizi uyarır; grafikleri EA dönünce ayrılır.
3. Pozisyonlar kapatılmaz. Bu şekilde durdurulan birimler salt okunur izlenir (uyarı var, otomatik kapatma yok).

**Ne yaparsınız:** MT5'i uzak ekrandan kontrol edin; birimleri normal onayla yeniden başlatın.

### 3.8 Panel korumasız çalışıyor

1. Korumasız bir oturum (kimlik yok ya da `UI_AUTH=off`) modu hiç değiştiremez.
2. Bir panel bağlı ve korumasızken Telegram'da da canlı reddedilir ve kaydedilmiş canlı geri yüklenmez.
3. Kurulum sihirbazı salt okunurdur (her yazma 403 `unprotected` döner).

**Ne yaparsınız:** panel girişini açık tutun (`UI_AUTH=auto`, `komuta` ya da `password`); `off` güvensiz bir ayar
verilmedikçe reddedilir ([ADMIN-UI §4](ADMIN-UI.md)).

### 3.9 Bir kişi uzak ekrandan elle işlem yapar

1. Köprü EA yalnız kendi magic numarası ve birimlerin magic numaralarıyla açılmış pozisyon ve emirleri bildirir.
   Terminalde elle açılan işlem (magic 0) **bildirilmez**.
2. Bu işlemler sınırlara, kill-switch'e, açık pozisyon onayına ve yeniden başlatma raporuna görünmez.
3. EA onlara asla dokunmaz; sistemdeki hiçbir şey onları kapatmaz.

**Ne yaparsınız:** uzak ekran işlemlerini tamamen kendinize ait sayın; stop loss'larını MT5'te koyun.

## 4. Sistemin garanti ETMEDİKLERİ

- **Fiyat boşlukları ve kayma.** Aracı kurum bir stop loss'u ya da kill-switch kapatmasını seviyeden kötü
  gerçekleştirebilir ya da önce stop-out olabilir. Aracı kurumunuzun marjin çağrısı ve stop-out seviyelerini bilin.
- **Yazılım sınırları yalnız EA senkronlarında kontrol edilir.** Senkronlar arasında ve sistem ya da MT5 kapalıyken
  hiçbir yazılım sınırı kontrol edilmez. Yalnız çekirdek kapalıysa ve MT5 çalışmaya devam ediyorsa barındırılan EA
  botları MT5 içinde işlem yapmayı sürdürür; köprü EA'da onlar için çekirdek kapalıyken durduran bir şey bulmadık.
- **Elle işlemler görünmez.** Uzak ekrandan terminalde açılan işlemler sınırlarca ya da açık pozisyon onayınca
  sayılmaz, çünkü EA yalnız köprü ve birim magic numaralarını bildirir.
- **EA botları kendi stoplarını yönetir.** Stop-loss kuralı barındırılan bir MQL5 EA'nın içinde zorlanamaz; bot
  başlatma önizlemesi bunu söyler.
- **Canlı hesap şifresi şifrelenmeden saklanır.** Sihirbaza girilen `MT5_LIVE_PASSWORD` veri diskinde
  `DATA_DIR/ui-secrets.json` içinde (mod 600) tutulur. O diske erişen herkes okuyabilir. Diskte olmasını
  istemiyorsanız Komuta secret'ı kullanın.
- **Uçtan uca doğrulanmadı.** Yazarlar bir EA simülatörü ve sahte bir Telegram API'siyle test etti. Gerçek MT5/Wine
  davranışı (terminalin yeniden başlaması ne kadar sürer, düzgün kapanma, gerçek kapanış nedenleri, bot şablonu) hiçbir
  zaman uçtan uca doğrulanmadı. Önce demoda kendiniz kontrol edin.
- **Tek kopya.** Onay kimlikleri ve sayaçlar bellektedir; yalnız bir kopya çalıştırın.
- **Yatırım tavsiyesi değildir.** Buradaki hiçbir şey yatırım tavsiyesi değildir. Örnek strateji bir kod örneğidir,
  öneri değildir. Otomatik işlem gerçek hesapta para kaybettirebilir.

## 5. Canlı işlemden önce

- [ ] Aynı kurulumu önce bir **demo** hesapta, yeniden başlatmaları ve uyarıları görecek kadar uzun çalıştırın.
- [ ] Her otomasyon (stratejiler, köprü/MCP çağıranları) stop loss kullanıyor; EA botlarınız kendi SL'lerini koyuyor.
- [ ] `MAX_LOT`, `MAX_RISK_PERCENT` ve `BOT_*` tavanları kaybetmeyi göze alabileceğiniz seviyeye indirildi.
- [ ] Panel koruması açık ve `UI_ALLOWED_EMAILS` / panel şifresi sıkı.
- [ ] `ALLOWED_CHAT_IDS` yalnız kendi sohbet(ler)inizi içeriyor.
- [ ] Telegram uyarıları geliyor (yeniden başlatma raporu, kill-switch, mod değişimi).
- [ ] Hesap profilleriyle: hesap geçişini demoda deneyin ve uzak ekrandan izleyin.
- [ ] Aracı kurumunuzun marjin çağrısı ve stop-out seviyelerini biliyorsunuz.

## 6. Ayrıntılı belgeler

- [SECURITY](SECURITY.md): tam güvenlik modeli, varsayılanlar ve bilmekte fayda olan notlar.
- [ADMIN-UI](ADMIN-UI.md): panel eylemleri, mod değiştirme, hesap profilleri, giriş, uzak ekran.
- [SETUP](SETUP.md): adım adım kurulum.
- [BOTS](BOTS.md): EA botları, Python stratejileri, sınırlar ve kill-switch.
- [BRIDGES](BRIDGES.md): köprü, MCP ve onları açmanın bedeli.
- [COMMANDS](COMMANDS.md): `/mod` dahil her Telegram komutu.
- [CHANNELS](CHANNELS.md): Telegram dışında bir kanal eklemek.
