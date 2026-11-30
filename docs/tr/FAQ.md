[English](../FAQ.md) · Türkçe

# Sık sorulan sorular

> EN: FAQ — modes, safety, brokers, costs, bridges, good to know.

**Gerçek parayla işlem açabilir mi?**
Varsayılanda hayır. `MODE=demo` iken hem çekirdek hem EA, MT5 hesabı DEMO değilse her işlemi reddeder. Canlı için
`MODE=live` **ve** `LIVE_ACK=I-ACCEPT-THE-RISK` gerekir; biri eksikse mod kilitlenir ve hiçbir işlem gitmez.

**AI var mı?**
Çekirdek kural tabanlıdır: komutlar sabit bir dilbilgisiyle ayrıştırılır. AI eklemek için ai-bot stack'ini köprüyle ya da birleşik serviste bağla
([COMBINED.md](COMBINED.md)); AI da işlem için Telegram onayından geçmek zorundadır.

**`/al 2004` neden piyasa emri açmadı?**
Çıplak sayı **fiyattır**: 2004'ten bekleyen emir kurulur (piyasanın altındaysa limit, üstündeyse stop). Lot vermek için
`lot 0.1` ya da `0.1x` yaz.

**Onay düğmesini kapatabilir miyim?**
`CONFIRM_TRADES=false` ile Telegram'da düğme sorulmaz; MODE korumaları ve risk kuralları yine çalışır. MCP her zaman iki adımlıdır.

**Hangi aracı kurumlar?**
MT5 sunan her kurum. `deploy/mt5/broker-symbols.json` listesinde kurulumu bilinen kurumlarda (Exness, XM, HFM, Pepperstone, Octa, Tickmill, RoboForex, Axi) sunucu
listesi otomatik içe aktarılır (`BROKER_SERVERS=auto`, [SETUP §6](SETUP.md#6-aracı-kurum-sunucu-listesi)). Sembol son ekine dikkat
(`XAUUSDm`, `XAUUSDc`): EA grafiği hesaptaki gerçek adla açılır; düz bir ad (`XAUUSD`, varsayılan, takma ad hedefi) EA'nın bildirdiği
tek ekli sembole eşlenir (önizleme bunu gösterir). Hesap birden çok çeşit sunuyorsa `DEFAULT_SYMBOL` ve `SYMBOL_ALIASES`'i ayarla.

**Neden `dz-premium`?**
MT5 Wine altında çalışır ve 2 CPU / 4 GiB ister (tradegram'ın Komuta'da kullandığı paket). Aylık ~36 USD; disk
`Small` (10 GB; katalog kodu `storage-small`).

**Bot elle açtığım işlemleri kapatır mı?**
Hayır. EA yalnız kendi magic numaralı (varsayılan 770088, `EA_MAGIC`) pozisyon ve emirlerini görür ve yönetir.

**MT5 kapanırsa sıradaki emir ne olur?**
Gönderilemeyen emir 30 sn sonra (`CMD_TTL_S`) düşer, `order.error` (`expired`) yayılır. EA geri geldiğinde eski bir
emri uygulamaz (`expires_at`).

**EA iki kez aynı emri açar mı?**
Hayır: `cmd_id` listesi diskte tutulur, tekrar gelen id yeniden uygulanmaz; aynı magic ile ikinci EA kopyası başlamaz.
Testler kayıp yanıt ve kayıp ack durumlarını simülatörle doğrular.

**Köprü portu neden kapalı, nasıl açarım?**
Güvenli varsayılan. `examples/komuta-kopru-acik.yaml` köprüyü açar; bedeli Komuta girişinin kalkmasıdır ([BRIDGES.md](BRIDGES.md)).

**Birden fazla replika?**
Tek replika çalıştır: onay kimlikleri bellekte tutulur ve EA tektir.

**EA derlendi mi?**
MetaEditor onu konteynerin içinde başsız derler (`deploy/mt5/install-ea.sh`); geliştirme makinesinde MetaEditor bulunmadığından
ilk kurulumda logdaki `metaeditor: … Result: 0 errors` satırını kontrol et. TradegramEA'nın derlenmiş ve çalışmış aktarım/senkron/emir kodu esas alındı.

**Docker imajı nasıl build edilir?**
Taban, tradegram'ın Komuta'da çalışan imajıdır. Python çekirdeği gerçek uvicorn ile ve EA
simülatörüyle uçtan uca test edildi. Yerelde `docker compose up --build` ile build edilir.

**Veriler nerede?**
Komuta'da `/config` diski: Wine öneki + MT5 + `mt5-trader/mt5-trader.db` (komut kuyruğu, olay günlüğü, ayarlar).
Yerelde `DATA_DIR` (varsayılan `./data`).

**MT5'te neden boş bir XAUUSD H1 grafiği var, birikir mi?**
KomutaBridgeEA'nın bir grafiğe ihtiyacı var. Kayıtlı grafik düzenlerinin hiçbirinde EA yoksa `start-mt5.sh` açılışta
varsayılan sembolün (H1) bir varsayılan grafiğini açıp EA'yı ona bağlar. Önce `deploy/mt5/chart-tidy.py` çalışır: EA
kayıtlı bir grafikte varsa hiçbir şey eklemez ya da silmez; yoksa yalnız bu varsayılan grafiğin boş kopyalarını (EA yok,
gösterge yok, nesne yok, tek pencere) siler ve bir yeni grafik açılır. Senin kendi grafiklerine (başka sembol ya da
periyot, gösterge ya da çizim eklenmiş grafikler) dokunulmaz. Her açılışta her grafik dosyası için bir `[mt5] grafik:`
satırı günlüğe yazılır.

**File → Open an Account'u açtım, yalnızca aracı kurum listesi var. Nasıl girerim?**
O pencereyi kapatın ve **File → Login to Trade Account** kullanın: hesap numarası, şifre, sunucu (örneğin
`Exness-MT5Trial9`). "Open an Account" yeni hesap açar. Ya da hesabı panelde kaydedin ve **Hesaba otomatik gir** anahtarını
açın.

**Grafiklerim yeniden dağıtımdan sonra kalır mı? Neyi yedeklemeliyim?**
Güvenilir biçimde kalmaz. Komuta'da platform servisi durdururken bütün süreçlere aynı anda sinyal gönderiyor, MT5 grafik
düzenini kaydedemiyor. Dağıtımdan önce **File → Profiles → Save As…** ve **Template → Save Template…** kullan, kendi
kopyanı da sakla. Hesap girişi, pozisyonlar, emirler, EA, bot ve panel ayarları etkilenmez. Bkz.
[SETUP](SETUP.md).

**Diğerlerinin üstünde boş bir XAUUSD grafiği var. Kapatabilir miyim?**
Açık bırakın: bu KomutaBridgeEA'nın grafiğidir ve hesap bağlanana kadar boştur. Kapatılırsa EA durur ve bekçi yaklaşık
4 dakika sonra MT5'i yeniden başlatır. Diğer grafikleri isterseniz kapatabilirsiniz.

**Hesabı panelde kaydettim ama MT5 bağlanmadı. Yeniden başlatmam gerekir mi?**
Evet, MT5 hesabı yalnızca açılırken okur. Üst çubuktaki **MT5'i yeniden başlat** düğmesine basıp onaylayın. Hiçbir şey
kapanmaz: açık pozisyon ve emirler aracı kurumda kalır; EA yaklaşık 1-3 dakika bağlı olmaz.
