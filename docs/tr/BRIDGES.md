[English](../BRIDGES.md) · Türkçe

# Köprüler: MCP, başka stack'ler, n8n

> EN: The bridge (HTTP + MCP + hooks) listens on 8081 and is closed by default. To let Claude, ai-bot or
> n8n call tools, publish `examples/komuta-kopru-acik.yaml`: the bridge port becomes public and primary and
> Komuta sign-in is removed (it applies to the whole service and blocks machines). Trade-off below.

## İki dinleyici

```mermaid
flowchart LR
    EA[KomutaBridgeEA<br/>MT5 içinde] -- "POST /ea/sync<br/>X-EA-Token" --> L1[EA dinleyicisi<br/>127.0.0.1:8080]
    subgraph Konteyner
      L1 --> CORE[(mt5_trader çekirdeği<br/>SQLite)]
      L2[Köprü / MCP / hook<br/>HTTP_HOST:8081] --> CORE
      TG[Telegram botu] --> CORE
    end
    MCP[Claude / MCP istemcisi] -. "yalnız köprü açıksa" .-> L2
    AIB[ai-bot] -. "BRIDGE_MT5_URL" .-> L2
    N8N[n8n] -. "/bridge/call, /hook" .-> L2
    CORE -- "WEBHOOKS_OUT (imzalı)" --> N8N
```

`/ea/sync` yalnız sol dinleyicidedir; köprü portunda 404 döner. Köprü uçları (kit protokolü v1):
`GET /health` (açık), `GET /bridge/manifest`, `POST /bridge/call/{ad}`, `GET /bridge/events`, `POST /hook/{ad}`,
`POST /mcp` — hepsi `Authorization: Bearer <BRIDGE_TOKEN>`.

## Köprü kapısı (`BridgeGate`)

Kit'in çekirdeğinde `/bridge/*`, `/mcp` ve `/hook/*` yüzeylerini ayrı ayrı açıp kapatan bir kapı vardır. Kapalı yüzey,
kimlik denetiminden önce **404** döner (bilinmeyen rota ile aynı gövde).

- **mt5-trader varsayılanı: üçü de AÇIK** (`create_app(gates=None)`, geriye uyumlu). Köprü dinleyicisi zaten yalnız konteyner
  içinde (`HTTP_HOST=127.0.0.1`) olduğundan bu iç kullanım içindir; dışarı açan manifestte (`examples/komuta-kopru-acik.yaml`)
  kullanmadığınız yüzeyi kapatın.
- Başlangıç değeri sırası: env (`BRIDGE_ENABLED`, `MCP_ENABLED`, `HOOKS_ENABLED`) → kalıcı durum
  (`DATA_DIR/bridge-gate.json`, izin 600) → varsayılan (açık). Başka süreçteki değişiklik yeniden başlatmadan uygulanır.
- Kapı token'ı (`gate rotate`) `BRIDGE_TOKEN`'a ek olarak geçerlidir ve yalnız bir kez yazdırılır; dosyada özeti tutulur.

CLI (aynı `DATA_DIR` ile çalıştırın; imajda süreç `DATA_DIR=/config/mt5-trader` kullanır):

```bash
DATA_DIR=<veri-dizini> .venv/bin/python -m stack_kit gate status
DATA_DIR=<veri-dizini> .venv/bin/python -m stack_kit gate disable mcp      # bridge | mcp | hook | all
DATA_DIR=<veri-dizini> .venv/bin/python -m stack_kit gate enable all
python -m stack_kit gate rotate                 # yeni köprü token'ı (bir kez yazdırılır)
python -m stack_kit gate rotate hook-secret
python -m stack_kit gate revoke token           # token | hook-secret
```

`status`, `disable` ve `enable all` bu repoda geçici bir `DATA_DIR` ile çalıştırıldı; konteyner içinde
`docker exec ... env DATA_DIR=/config/mt5-trader /opt/mt5-trader/bin/python -m stack_kit gate status` ile doğrulayın.
**Panelden token (sahibin kararı, 2026-12-01):** `mount_ui(bridge_panel=True)`. **Hesap ve bağlantı → Yapay zekâ ajanı (MCP)** kartında giriş yapmış panel kullanıcısı MCP yüzeyini açıp kapatır, köprü + MCP token'ını üretir, yeniler ya da iptal eder (bir kez gösterilir; `DATA_DIR/bridge-gate.json` içinde yalnız özeti tutulur) ve Claude Code ile diğer istemciler için hazır hızlı bağlantı prompt'unu kopyalar (`/ui/api/bridge`, `/ui/api/bridge/quickstart`). Ortam değişkeni düzenlemek ya da yeniden başlatmak gerekmez. Panel token'ı, ortamdaki `BRIDGE_TOKEN` ile tam olarak aynı yetkiye sahiptir: MCP'de para hareket ettiren araçlar her zaman iki adımlı, köprünün tek adım kısayolu kapalı kalır, otomasyon SL ister, lot / risk tavanları uygulanır ve onunla mod asla değiştirilemez. Ortamda `BRIDGE_TOKEN` tanımlıysa onun yanında çalışmaya devam eder.

## Ödünleşim: köprüyü dışarı açmak

| | Varsayılan `komuta.yaml` | `examples/komuta-kopru-acik.yaml` |
|---|---|---|
| Dışarı açık port | 3000 (noVNC) | **yalnız 8081 köprü (birincil)** — uzak ekran yayınlanmaz |
| Komuta girişi (`access.signIn`) | açık | **yok** |
| Köprü koruması | dışarıdan erişilemez | `BRIDGE_TOKEN` (Bearer, sabit zamanlı, hız sınırlı) |
| Uzak ekran | Komuta girişi + VNC şifresi | **yok** (port yayınlanmaz) |
| HTTP tek adım onay (`confirmed:true`) | para araçlarında kapalı (kit varsayılanı; `BRIDGE_ALLOW_ONESTEP_CONFIRM=1` açar) | **kapalı**, her durumda (`BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true`) |
| Dışarıdan erişilen yüzeyler | yok | `/health` (açık), `/bridge/*`, `/mcp`, `/hook/*` (token/HMAC), `/ui` (Komuta kimliği yoksa kapalı) — kullanılmayanı kapıyla kapatın |

Neden `signIn` kalkıyor: Komuta oturum zorunluluğu tarayıcı oturumu ister, makineleri (ai-bot, n8n, MCP istemcisi) de
engeller ve `access` yalnız **servis geneline** uygulanır, port bazında değil. Neden uzak ekran kapalı: Komuta girişi
olmadan noVNC'yi yalnız klasik VNC şifresi korurdu ve o şifrenin **yalnız ilk 8 karakteri** geçerlidir — internete açık
bir MT5 ekranı için zayıf. Para hareketi yine her zaman önizleme + tek kullanımlık onay ister; MODE korumaları aynen geçerli.

### Akış

1. Varsayılan `komuta.yaml` ile kur (Komuta girişi + VNC açık).
2. Uzak ekrandan MT5 hesabına gir, EA'nın bağlandığını gör (`/mod`). Oturum ve ayarlar `/config` diskinde kalır.
3. `examples/komuta-kopru-acik.yaml`'ı **aynı Stack adıyla** revizyon olarak uygula (disk korunur): köprü açılır, uzak ekran kapanır.
4. VNC'ye yeniden ihtiyaç olursa (hesap değiştirme, MT5 yeniden giriş) varsayılan `komuta.yaml`'a dön, işin bitince tekrar köprüye geç.

## Claude / MCP istemcisi

Köprü açıkken (veya yerelde `http://127.0.0.1:8081/mcp`) MCP Streamable HTTP sunucusu:

```bash
curl -s -X POST http://127.0.0.1:8081/mcp \
  -H "Authorization: Bearer $BRIDGE_TOKEN" -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

Araçlar `mt5_buy`, `mt5_close`, `mt5_positions` … adlarıyla görünür. `confirm=True` araçlarda ilk `tools/call`
"CONFIRMATION REQUIRED - the tool was NOT executed" + `_confirm_id` döner; ikinci çağrı aynı argümanlar + `_confirm_id`.
İstemci ekleme tarifi: `.claude/skills/add-mcp-client`.

## ai-bot (ayrı stack)

1. mt5-trader'ı `examples/komuta-kopru-acik.yaml` ile yayınla (Stack ve servis adı `mt5-trader`).
2. ai-bot'u `examples/komuta-ai-bot-ile-kopru.yaml` (ya da ai-bot reposundaki eşdeğeri) ile yayınla:
   `BRIDGE_MT5_URL` → `valueFrom.service {stack: mt5-trader, name: mt5-trader, property: url}`,
   `BRIDGE_MT5_TOKEN` → mt5-trader'ın `bridge-token` değeri (prompt Secret). Kit iki parçayı birleştirir.
3. **Hedef servis `network.public: true` olmalı**; değilse plan `SERVICE_REFERENCE_NOT_PUBLIC` verir. `property: url`
   birincil portu gösterir; bu yüzden açık köprü manifestinde köprü birincildir.

ai-bot'un AI'sı `mt5.buy`'ı çağırdığında `needs_confirmation` gelir; ai-bot önizlemeyi Telegram'da düğmeyle gösterir.
Tek servis (köprüsüz, `BRIDGE_MT5_URL=local`): [COMBINED.md](COMBINED.md).

## n8n

- **Olayları almak** (köprü açılmadan): `examples/komuta-n8n-ile.yaml` → `WEBHOOKS_OUT_URL` (n8n webhook adresi) +
  `WEBHOOKS_OUT_SECRET`. Başlıklar: `X-Stack-Event`, `X-Stack-Timestamp`,
  `X-Stack-Signature: sha256=<hmac(secret, timestamp + "." + gövde)>`. 5 deneme, üstel geri çekilme.
- **Araç çağırmak**: köprü açık olmalı. HTTP Request düğümü: `POST https://<servis>/bridge/call/mt5.buy`, başlık
  `Authorization: Bearer <BRIDGE_TOKEN>`, gövde `{"args": {...}, "idempotency_key": "<olay kimliği>"}` →
  `needs_confirmation` + `confirm_id`; onaydan sonra `{"args": {...aynısı}, "confirm_id": "cf_…", "idempotency_key": "<aynı>"}`.
  n8n yeniden denese bile çift emir açılmaz (aşağıda). Akış: 1. düğüm çağırır, 2. düğüm yanıttaki `confirm_id` ile aynı
  gövdeyi tekrar gönderir. `"confirmed": true` tek adım kısayolu para araçlarında **kapalıdır** (kit varsayılanı); yalnız
  bilinçli bir otomasyon için `BRIDGE_ALLOW_ONESTEP_CONFIRM=1` açar — risk: token'ı bilen her çağıran ya da hatalı/yinelenen
  bir alarm önizlemesiz emir açar. Dışa açık manifestlerde `BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP=true` kısayolu her durumda kapatır.
- **Gelen webhook** (ör. TradingView): plugin'de `@hook("tv", body_secret_field="secret")` (beceri: `add-hook`); işlem
  açacaksa aracı yine `confirm` akışıyla çağır.

## Otomatik emirlerde stop-loss: `BRIDGE_REQUIRE_SL`

HTTP köprüsü, MCP, bir eklenti ya da AI bot üzerinden çağrılan `mt5.buy` / `mt5.sell` `sl` taşımalı (varsayılan
`BRIDGE_REQUIRE_SL=true`), piyasa ve bekleyen emirler için aynı; yoksa çağrı daha önizleme adımında
`{"ok": false, "error": {"code": "sl_required", ...}}` döner ve hiçbir şey kuyruğa girmez. `sl: 0` ile `mt5.modify`
(SL'yi kaldırmak) da aynı şekilde reddedilir; taşımak serbesttir. SL giriş / güncel fiyata
`SL_MAX_DISTANCE_PERCENT` (varsayılan 20) içinde olmalı, yoksa `sl_invalid` (en küçük stop mesafesi aracı kurumun
denetimidir). nan / inf her çağıran için reddedilir (`invalid_args`). Telegram komutları ve panel eylemleri bir kişinin
kendi emirleridir, muaftır. Kendi sistemini bağlayıp SL'siz emir istiyorsan `BRIDGE_REQUIRE_SL=false` ver (yalnız ortam
değişkeni; sorumluluk sende). Python stratejilerinin kendi anahtarı var: `BOT_REQUIRE_SL`
([WRITE-A-STRATEGY](WRITE-A-STRATEGY.md)).

## Otomasyonda çift emir önleme: `idempotency_key`

n8n, TradingView webhook'u veya bir betik aynı isteği **iki kez** gönderebilir (zaman aşımında yeniden deneme, ağ kopması,
yinelenen alarm). İşlem araçlarına (`mt5.buy`, `mt5.sell`, `mt5.close`, `mt5.close_all`, `mt5.modify`, `mt5.cancel`,
`mt5.breakeven`) üst düzey `idempotency_key` (1–200 karakter, ör. alarm/olay kimliği) ver: aynı anahtar + aynı araç +
aynı argümanlar **10 dakika** içinde tekrar gelirse emir yeniden açılmaz.

```bash
# n8n / betik: önizleme (needs_confirmation) ...
curl -s -X POST https://<servis>/bridge/call/mt5.buy -H "Authorization: Bearer $BRIDGE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"args":{"symbol":"XAUUSD","volume":0.01,"sl":1990},"idempotency_key":"tv-alarm-20261119-0915"}'
# ... sonra onay: aynı argümanlar + confirm_id + AYNI anahtar
curl -s -X POST https://<servis>/bridge/call/mt5.buy -H "Authorization: Bearer $BRIDGE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"args":{"symbol":"XAUUSD","volume":0.01,"sl":1990},"confirm_id":"cf_…","idempotency_key":"tv-alarm-20261119-0915"}'
```

| Yanıt | Anlam | Ne yap |
|---|---|---|
| `{"ok":true, …}` | emir işlendi | — |
| `… "idempotent_replay": true` | aynı istek daha önce işlendi; **önceki** sonuç döndü, yeni emir yok | yeniden deneme güvenli |
| `409 in_progress` (`outcome_unknown: true`) | aynı anahtarlı istek hâlâ sürüyor | bekle, sonra aynı anahtarla tekrar sor |
| `409 idempotency_conflict` | anahtar başka argümanla kullanılmış | her farklı emir için yeni anahtar |
| `504 timeout` (`outcome_unknown: true`) | sonuç bilinmiyor; emir açılmış olabilir | **körlemesine yeni anahtarla deneme**; aynı anahtarla tekrar ya da `mt5.positions` / `GET /bridge/events` |

Başka bir stack'ten: `await Bridges.from_env().call("mt5.buy", args, confirm_id=…, idempotency_key="…")`. Okuma
araçlarında anahtar yok sayılır. Gelen webhook'u (TradingView) işleyen plugin'de alarm kimliğini anahtar yap
(`stack.call("mt5.buy", args, ..., idempotency_key=alarm_id)`). Not: EA tarafında da aynı `cmd_id` iki kez uygulanmaz;
`idempotency_key` bunun bir üst katmanı, yinelenen **istek**lere karşıdır.

## Doğrulanan çağrılar (yerel, gerçek uvicorn + EA simülatörü)

```bash
curl -s 127.0.0.1:8081/health
curl -s 127.0.0.1:8081/bridge/manifest -H "Authorization: Bearer $BRIDGE_TOKEN"
curl -s -X POST 127.0.0.1:8081/bridge/call/mt5.buy -H "Authorization: Bearer $BRIDGE_TOKEN" \
  -H 'Content-Type: application/json' -d '{"args":{"volume":0.02,"sl":1990}}'      # -> needs_confirmation
curl -s -X POST 127.0.0.1:8081/ea/sync -o /dev/null -w '%{http_code}\n'               # -> 404
```
