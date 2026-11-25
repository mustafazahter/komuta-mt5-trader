[English](../CHANNELS.md) · Türkçe

# Telegram dışında bir kanal kullanmak

> mt5-trader yalnız Telegram kanalıyla gelir. Bu rehber, başka bir kanalın (WhatsApp, Slack, Teams, e-posta,
> web sohbeti, Signal, SMS ...) neyi sağlaması gerektiğini, kanal eklemenin üç yolunu ve her kanalda
> bozulmaması gereken güvenlik kurallarını anlatır. Yalnız kodda doğrulanan bilgiler yazıldı (sondaki
> "Ne doğrulandı" bölümüne bakın).

## Telegram bugün nasıl bağlı

- `mt5_trader.setup(stack, bot=None)`, `/al`, `/sat`, `/kapat` ... komutlarını stack'e kaydeder
  (`stack.commands`, `src/mt5_trader/commands.py`). Komut, bir bağlam nesnesi alan (`ctx.args`, `ctx.reply`,
  `ctx.run_tool`, `ctx.confirm`) ve yanıt metnini döndüren bir `async` fonksiyondur.
- Kanal, kit'in `TelegramBot` sınıfıdır (`stack_kit/telegram.py`): `ALLOWED_CHAT_IDS` denetler, `/ad argümanlar`
  metnini `stack.commands`'a yönlendirir ve `ctx.run_tool` = önizleme + **Onayla / İptal** düğmeleri + düğmeye
  yalnız komutu yazan kullanıcı basabilir (120 sn) işini yapar.
- Para hareketi yapan komutlar `ctx.run_tool("mt5.buy" | "mt5.close" ...)` çağırır. Araç `confirm=True`'dur;
  ilk çağrı yalnız önizleme ve tek kullanımlık bir `confirm_id` döndürür, araç ancak bu kimlikle yapılan ikinci
  çağrıda çalışır ([SECURITY.md](SECURITY.md)).
- `CONFIRM_TRADES=false` (çekirdek ayarı, varsayılan `true`) komutların onay istemini atlayıp aracı tek adımlı
  kısayolla çağırmasına yol açar. Bu ayar bu komutları çalıştıran **her** kanal için geçerlidir.

Yani asıl kapı Telegram değil, çekirdekteki `confirm=True` ve `confirm_id`'dir. Bir kanalın işi, **önizlemeyi
doğru kişiye göstermek ve onun açık yanıtını geri taşımaktır**.

## Bir kanalın sağlaması gerekenler

| İhtiyaç | mt5-trader için anlamı |
|---|---|
| Komut metnini almak | `/al lot 0.01` mesajını `name = "al"`, `args = ["lot", "0.01"]` yapıp `stack.commands["al"].func(ctx)` çağırmak. Bilinmeyen ad = kısa bir "bilinmeyen komut" yanıtı. |
| Bir bağlam nesnesi | Komutlar `ctx.args`, `ctx.reply(text)` ve `ctx.run_tool(name, args)` kullanır; `ctx.confirm(text)` eklentilerde kullanılır. Kit'in Telegram `CommandContext`'i aynı yüzeye sahiptir (`chat_id`, `user_id`, `text`, `command`, `args`, `arg_text`). |
| Yanıt göndermek | Düz metin, sağlayıcının boyut sınırına bölünmüş. Türkçe metin ve birkaç emoji (`✅ ⚠️ ❌`); onlara bağımlı olmayın. |
| Soran kişiye bağlı açık onay / iptal | `ctx.run_tool` (1) aracı çağırmalı, (2) `needs_confirmation` ise önizlemeyi **komutu gönderen kullanıcıya** göstermeli, (3) yanıtı **yalnız o kullanıcıdan, o konuşmada** kabul etmeli, (4) yalnız "evet" ise `confirm_id` ile aracı yeniden çağırmalı. Düğme şart değil: kullanıcının geri yazdığı tek kullanımlık kod (`EVET 123456`) aynı işi görür. |
| İzin listesi | Bota kimin yazabileceği. **Boş = kimse**, asla "herkes" değil. Telegram: `ALLOWED_CHAT_IDS`. |
| Gizli bilgiler | Sağlayıcı tokenları ortam değişkeninden / Secret'tan gelir (`stack_kit.secret(...)` değeri log maskelemesine kaydeder), depodaki bir dosyadan değil; yanıtta, logda veya hata metninde token, sohbet kimliği, telefon veya hesap numarası görünmez. |
| Kanalın kapsamadığı | Loopback EA dinleyicisi (`/ea/sync`), MODE koruması ve risk kuralları çekirdektedir. Bir kanal bunları değiştiremez ve değiştirmemelidir. |

Henüz kanaldan bağımsız olmayanlar (bilin):

- **Botun kendi başlattığı uyarılar** (kill-switch, bot/strateji hataları, stratejinin `notify`'ı) çekirdek tarafından
  yalnız Telegram botuna gönderilir: `setup()` her sohbet için `stack.telegram_bot.send(...)` çağırır
  (`allowed_chat_ids` içindekiler, `src/mt5_trader/__init__.py`). Telegram botu yoksa kimse almaz. Başka sistemler
  aynı olayları `GET /bridge/events` veya `WEBHOOKS_OUT_URL` ile okuyabilir ([BRIDGES.md](BRIDGES.md)); kuyruktaki
  emrin sonucu (`⏳ Komut kuyrukta`) sohbet mesajı olarak değil, olay olarak gelir.
- Yönetim arayüzü (`/ui`) ayrı bir yüzeydir, kanal değildir ([ADMIN-UI.md](ADMIN-UI.md)).

## Üç yol

| | Yol | Ne zaman | Ne yazarsınız |
|---|---|---|---|
| a | ai-bot'lu birleşik imaj ([COMBINED.md](COMBINED.md)) ve ai-bot'un kendi kanalları | WhatsApp / Teams / Slack / e-posta ve bir AI sohbeti istiyorsanız ve aşağıdaki durumu kabul ediyorsanız | yalnız ayar (ai-bot'un `*_ENABLED`, `*_ALLOWED_*`, secret'ları) |
| b | Kit / komut API'sine karşı küçük bir kanal eklentisi | tek bir kanal ve yalnız düz `/al` tarzı komutlar istiyorsanız, AI yok | `plugins/<ad>.py`, yaklaşık 100 satır; `add-channel` becerisi |
| c | Dış sistem için köprü / MCP yolu | n8n, başka bir stack, Claude/MCP veya bir betiğin kendi sohbeti/arayüzü var ve yalnız emir vermesi gerekiyor | bu depoda hiçbir şey; iki adımı çağıran taraf uygular |

### a yolu: ai-bot'lu birleşik imaj

ai-bot'un kanalları nasıl çalışır (`../ai-bot` okundu, kendi `docs/CHANNELS.md`'sine bakın):

- ai-bot'ta WhatsApp, Teams, Slack ve e-posta kanalları vardır. Her biri varsayılan kapalıdır, kendi izin listesi
  ayarı vardır (`WHATSAPP_ALLOWED_NUMBERS`, `TEAMS_ALLOWED_USERS`, `SLACK_ALLOWED_USERS`, `EMAIL_ALLOWED_SENDERS`;
  boş = kimse) ve sağlayıcı imzasını doğrular.
- `/` veya `!` ile başlayan (Slack'te `!` kullanın) ve ortak stack'teki bir komutu adlandıran mesaj o komutu
  çalıştırır; yani `/al`, `/sat`, `/pozisyonlar` kullanılabilir. ai-bot'un `ChannelCommandContext.run_tool`
  fonksiyonu araç önizlemesini gösterir ve tek kullanımlık kod ister: **aynı gönderen** onay süresi içinde
  (varsayılan 120 sn) `EVET <6 hane>` yazmalıdır; yanlış kod, `HAYIR`, başka metin veya zaman aşımı "hayır"dır,
  tek deneme hakkı vardır.
- 4000 karakterden uzun önizleme reddedilir (hiçbir şey çalışmaz).
- E-postada onaylayan yoktur (`From` sahtelenebilir): ai-bot orada salt okunur olmayan her komutu reddeder. mt5
  komutları `readonly=True` olmadan kayıtlıdır, bu yüzden e-postada hiçbiri çalışmaz.

Bu yolun bu depodaki durumu, dürüstçe:

- Birleşik imaj henüz **derlenmedi** ([COMBINED.md](COMBINED.md)).
- **Webhook kanallarının (WhatsApp, Teams, Slack) birleşik imajda bugün gelen adresi yoktur.** ai-bot bunları kendi
  `ai_bot.main.build_app` fonksiyonunda `ai.channels.mount(app)` ile sunar. Birleşik serviste uygulamayı
  `mt5_trader.main.build_app` kurar ve bunu çağırmaz (`stack.app_ai_bot.channels`, `ai_bot.setup` tarafından
  oluşturulur ama hiç bağlanmaz). Ulaşılabilir kılmak için `src/mt5_trader/main.py` içinde küçük bir değişiklik
  gerekir (`stack.app_ai_bot` varsa router'ı bağlamak ve `/channels/*` yolunu Komuta girişinden muaf tutmak). Bu
  değişiklik burada yapılmadı; dolayısıyla o zamana dek a yolu **yalnız Telegram**'dır. Bu, koddan okundu, çalıştırılmadı.
- ai-bot'un kanal kurulum sayfası kendi panelindedir ve birleşik imaj onu da bağlamaz; ortam değişkenlerini kullanın.
- Uyarılar (kill-switch ...) yine yalnız Telegram'a gider (yukarıya bakın).

### b yolu: kanal eklentisi (`add-channel` becerisi)

`plugins/` içindeki bir eklenti dosyası, `setup()`'tan sonra kit tarafından açılışta yüklenir; dolayısıyla
`get_stack().commands` zaten tüm mt5-trader komutlarını içerir. Eklenti bir kanal nesnesi kurar, alma döngüsünü
`get_stack().background(...)` ile başlatır, `get_stack().on_shutdown(...)` ile durdurur. Kanalın yalnız dört parçası olur:

1. bir ortam değişkeninden okunan **izin listesi** (yeni bir değişken, ör. `SLACKISH_ALLOWED_USERS`), boş = kimse;
2. `/ad argümanlar` metnini `stack.commands[ad].func(ctx)` çağrısına çeviren ve `ToolError`'u (`redact`'tan
   geçirerek) yanıta çeviren bir **dağıtıcı**;
3. `reply`, `confirm`, `run_tool` ve `args` içeren bir **bağlam** sınıfı;
4. bir **onay** adımı: sahibe bağlı, tek deneme, zaman aşımı = hayır.

Gelen taşıma: yoklama (polling) veya dışa doğru bağlantı eklentiden olduğu gibi çalışır. Eklenti `@hook("<ad>")`
(`/hook/<ad>`) ekleyebilir, ama kit bunu yalnız `HOOK_SECRET` (`X-Signature` HMAC) veya köprü tokenıyla doğrular;
kendi şemasıyla imzalayan bir sağlayıcı (Slack, WhatsApp ...) onu doğrudan çağıramaz (n8n gibi bir aktarıcı çağırabilir);
uygulamada sağlayıcı imzalı bir yol `src/mt5_trader/main.py` içinde değişiklik ister, burada yapılmadı.

`tests/test_channel_guidance.py` bu iskeleti bellek içi bir `MemoryChannel` olarak içerir ve gerçek komutlara ve EA
simülatörüne karşı çalıştırır; beceri onu kopyalar. Gerçek bir kanal `send`'i ve `handle` çağrısını değiştirir,
gerisini korur. Adım adım: [`.claude/skills/add-channel/SKILL.md`](../../.claude/skills/add-channel/SKILL.md).

### c yolu: dış sistem için köprü / MCP

Çağıran taraf bir sohbet komutuyla değil, köprüyle konuşur (`POST /bridge/call/<araç>` veya `POST /mcp`). Köprü
varsayılan olarak dışarıya kapalıdır; açmak için [BRIDGES.md](BRIDGES.md). İki adımlı akışın kuralları, bu depoda
`MODE=dry` ile çalıştırıldığı gibi:

1. `mt5.buy`'ı `{"args": {...}}` ile çağırın: yanıt `needs_confirmation: true`, bir `preview` ve bir `confirm_id`
   (120 sn) olur. Hiçbir şey çalışmadı.
2. Önizlemeyi dış sistemde bir insana gösterin. Yalnız açık "evet"ten sonra **aynı args** ve `"confirm_id"` ile
   yeniden çağırın.
3. `confirm_id` bir kez geçer; onunla ikinci çağrı `confirm_unknown` döndürür. `confirm_id` olmadan
   `{"confirmed": true}` para araçlarında reddedilir (yine `needs_confirmation`), `BRIDGE_ALLOW_ONESTEP_CONFIRM=1`
   açılmadıkça; açmayın.
4. Yeniden denemenin ikinci emir açmaması için `idempotency_key` ekleyin ([BRIDGES.md](BRIDGES.md)).

Önemli: kit `confirm_id`'yi araca ve argümanlara bağlar, **bir kişiye değil**. `BRIDGE_TOKEN`'a ve kimliğe sahip
olan herkes çalıştırabilir. Önizlemeyi doğru insanın önünde tutmak ve otomasyonun kendi önizlemesini onaylamasına
izin vermemek çağıran tarafın işidir. n8n: "çağır" ve "onayla" düğümlerini aralarında bir insan adımı olmadan
zincirlemeyin. MCP: istemcinin önizlemeyi göstermesi beklenir ([SECURITY.md](SECURITY.md)).

## Her kanalda geçerli kurallar

1. **`confirm=True` asla atlanmaz.** Para hareketi yapan komut aracı iki adımlı akışla çağırır. Bir kanaldan
   `stack.call(..., confirmed=True)` çağırmayın; "hızlı" veya "sessiz" mod eklemeyin.
2. **Onay, soran kullanıcıya ve konuşmaya bağlıdır.** Başkasından gelen yanıt yok sayılır ve istek beklemede kalır.
   Yanlış veya geç yanıt reddir (yeniden deneme değil). Zaman aşımı reddir.
3. **`confirm_id` tek kullanımlıktır** (çekirdek kuralı, `ConfirmStore`; başarısız deneme bile kimliği yakar). Kanal
   onu saklamamalı, "yeniden onayla" sunmamalıdır.
4. **Önizleme tam gösterilir ya da işlem reddedilir.** Sağlayıcının sınırına sığmıyorsa sormayın.
5. **MODE koruması çekirdekte kalır.** Demo, DEMO hesap ister; live, `LIVE_ACK=I-ACCEPT-THE-RISK` ister; dry hiçbir
   şey göndermez. Yeni bir kanal modu değiştiremez (yalnız yerleşik Telegram `/mod <mod>` ve panel `mode.set` değiştirir; `/mod <mod>`
   Telegram dışı her bağlamı reddeder) veya `CONFIRM_TRADES`'i kapatamaz.
6. **Para araçlarına ulaşılmadan önce izin listesi boş değildir.** Boş = kimse konuşamaz; "liste yok"u asla "herkese
   izin" saymayın. Sağlayıcının imzaladığı sabit gönderen kimliğiyle eşleştirin (görünen ad değil, kimlik doğrulama
   sonucu olmayan e-posta `From` gibi sahtelenebilir bir başlık değil). Gönderen kanıtlanamıyorsa kanal salt okunurdur.
7. **Gizli bilgi yankılanmaz.** Token, sohbet kimliği ve hesap numarası yanıtta, logda veya hata metninde yer almaz;
   giden metni `redact`'tan geçirin, tokenları `register_secret` / `secret()` ile kaydedin.
8. **Gelen veriyi sertleştirin.** Gövdeyi ayrıştırmadan önce sağlayıcı imzasını doğrulayın, mesaj kimliğiyle tekrarı
   eleyin, hızı ve girdi uzunluğunu sınırlayın, düzenlemeleri yok sayın (düzenleme bir komutu yeniden çalıştırmamalı).
9. **Dokunmayın:** `stack_kit/`, `stack_ui/`, EA dinleyicisi (`/ea/sync` loopback'te kalır) veya risk sınırları.

## Kontrol listesi

- [ ] Yol seçildi (a, b veya c) ve yukarıdaki durum notları okundu.
- [ ] Sağlayıcı secret'ları ortam değişkeni / Secret; `.env.example` ve depoda değer yok.
- [ ] İzin listesi değişkeni var, varsayılanı boş ve boş liste kimseye yanıt vermiyor.
- [ ] Gönderen kimliği sağlayıcının imzaladığı kimlik; imzasız webhook ayrıştırmadan önce reddediliyor.
- [ ] `/mod` çalışıyor ve MODE ile EA durumunu gösteriyor; ilk çalıştırmada MODE `demo` veya `dry`.
- [ ] Para komutu tam önizlemeyi gösteriyor ve yanıttan önce hiçbir şey yapmıyor.
- [ ] Başka kullanıcının yanıtı, yanlış kod, iptal ve zaman aşımı hiçbir şey çalıştırmıyor.
- [ ] Doğru yanıt bir kez çalıştırıyor; tekrarı hiçbir şey yapmıyor.
- [ ] `CONFIRM_TRADES` hâlâ `true`.
- [ ] Uyarılar: Telegram kapalıysa kill-switch mesajlarını kimin alacağı kararlaştırıldı (olaylar/webhook).
- [ ] Dokümanlar: yeni kanal için `docs/CHANNELS.md` (+ `docs/tr/CHANNELS.md`) içinde bir satır.

## Doğrulama tarifi

Yalnız bu depoda var olan komutlar.

1. Rehber testi (iskelet, gerçek komutlara, onay akışına ve MODE korumasına karşı, EA simülatörüyle):

   ```bash
   .venv/bin/python -m pytest -q tests/test_channel_guidance.py
   ```

   Şunları doğrular: komut çekirdeğe ulaşır; para komutu çalışmak yerine bekler; başka kullanıcı, izinli olmayan
   kullanıcı, yanlış kod, iptal ve zaman aşımı hiçbir şey yapmaz; sahibin onayı bir kez çalıştırır; ikinci onay
   hiçbir şey yapmaz ve tüketilmiş `confirm_id` `confirm_unknown` döndürür; `dry` modda onaylanan emir yine de
   gönderilmez.

2. Tüm takım: `.venv/bin/python -m pytest -q`.

3. Gerçek kanalınızla canlı dry çalıştırma. Çekirdeği MT5 olmadan ve simüle bir EA'yı iki terminalde başlatın:

   ```bash
   MODE=dry EA_TOKEN=<8+ karakter> BRIDGE_TOKEN=<8+ karakter> DATA_DIR=/tmp/mt5-ch .venv/bin/python -m mt5_trader.main
   .venv/bin/python tests/ea_sim.py --url http://127.0.0.1:8080/ea/sync --token <EA_TOKEN>
   ```

   Yeni kanaldan (izinli bir hesap): `/mod` gönderin (beklenen `Mod: 🧪 DRY ...`), sonra `/al lot 0.01` (beklenen:
   önizleme ve istem, henüz emir yok), yanlış hesaptan yanıt verin (beklenen: hiçbir şey), sonra doğru hesaptan
   yanıtlayın (beklenen `🧪 DRY: kaydedildi, MT5'e gönderilmedi`), sonra aynı yanıtı yeniden gönderin (beklenen:
   hiçbir şey).

4. Köprü tarafı (c yolu, aynı çalışan çekirdek):

   ```bash
   curl -s -X POST http://127.0.0.1:8081/bridge/call/mt5.buy -H "Authorization: Bearer <BRIDGE_TOKEN>" \
     -H 'Content-Type: application/json' -d '{"args":{"volume":0.01}}'
   ```

   Beklenen: `"needs_confirmation":true`, bir `preview` ve bir `confirm_id`; çağrıyı aynı args ve bu `confirm_id` ile
   yineleyin (dry modda bir kez tamam, ikinci kez `confirm_unknown`).

## Ne doğrulandı

- **Testle** (`tests/test_channel_guidance.py`, b yolu iskeleti gerçek mt5-trader komutlarına ve EA simülatörüne
  karşı): komut dağıtımı, bekleyen onay, sahibe bağlama, izin listesi (boş = kimse dahil), yanlış kod / iptal /
  zaman aşımı, tek çalıştırma, tüketilmiş `confirm_id`'nin tekrarı, dry modda MODE koruması.
- **Elle çalıştırmayla** (çekirdek `MODE=dry`, EA simülatörüyle): köprünün iki adımlı akışı, `confirm_id`'nin ikinci
  kullanımı ve `{"confirmed": true}`'nun reddi.
- **Yalnız kodu okuyarak:** ai-bot'un kanalları ve onay kodu (`../ai-bot`), birleşik imajın bağlantısı ve webhook
  kanallarının orada bağlanmadığı boşluk, yalnız Telegram'a giden uyarı yolu. Bunların hiçbiri uçtan uca çalıştırılmadı.
