[English](../COMBINED.md) · Türkçe

# Birleşik servis: mt5-trader + ai-bot tek konteynerde

> EN: Run ai-bot inside the mt5-trader process (one image, one Telegram bot, no network bridge):
> `deploy/combined/Dockerfile` installs the ai-bot package and `plugins/ai_bot_local.py` calls
> `ai_bot.setup(stack, bot)`. ai-bot reaches the mt5 tools with `BRIDGE_MT5_URL=local`. Build it with the commands in [Build](#build).

## Ayrı servis mi, birleşik mi?

| | Ayrı iki stack (köprü) | Birleşik tek servis |
|---|---|---|
| Manifest | mt5-trader `examples/komuta-kopru-acik.yaml` + ai-bot `examples/komuta-ai-bot-ile-kopru.yaml` | mt5-trader `komuta.yaml`, `build.dockerfile: deploy/combined/Dockerfile` + ai-bot ortam değişkenleri |
| Maliyet | dz-premium (~36) + dz-dev (~9) USD/ay | yalnız dz-premium (~36) USD/ay |
| Telegram botu | iki ayrı bot (iki token) | tek bot: `/al`, `/sat` … ve AI sohbeti aynı yerde |
| mt5 köprüsü dışarı açık mı | **evet** (ai-bot ağdan bağlanır; Komuta girişi kalkar) | **hayır** (`BRIDGE_MT5_URL=local`, ağ yok) |
| Bağımsız güncelleme / ölçek | var | yok (tek imaj, tek replika) |
| Hata yalıtımı | biri çökerse diğeri çalışır | aynı süreç |
| Onay kuralı | aynı: para hareketi Telegram'da düğme | aynı |

Kısaca: tek kişilik kullanımda birleşik daha ucuz ve köprüyü dışarı açmaz; ayrı servis bağımsız yayın ve yalıtım verir.

## Nasıl çalışır

1. `deploy/combined/Dockerfile` kök Dockerfile'ın aynısıdır, ek olarak ai-bot paketini aynı Python ortamına kurar ve
   `AI_BOT_ENABLED=true`, `BRIDGE_MT5_URL=local` ayarlar (kök ile farkı `tests/test_repo.py` denetler).
2. Çekirdek açılırken `mt5_trader.setup(stack)` Telegram botunu oluşturur ve `stack.telegram_bot`'a koyar.
3. `plugins/ai_bot_local.py` (kabuk) `AI_BOT_ENABLED=true` ve `ai_bot` kuruluysa `ai_bot.setup(stack, stack.telegram_bot)`
   çağırır. Sözleşme bu imzadır; ai-bot araçları, komutları ve sohbet işleyicisi aynı stack'e/bota kaydolur.
4. ai-bot `Bridges.from_env()` ile `BRIDGE_MT5_URL=local` köprüsünü görür: `mt5.*` araçları aynı süreçten çağrılır,
   onay kuralları aynıdır (AI `mt5.buy` derse kullanıcı düğmeyle onaylar).

## Build

ai-bot kaynağı `ARG AI_BOT_SRC` ile verilir (yerel klasör ya da git adresi):

```bash
# A) yerel klasör (derleme bağlamının içinde olmalı)
cp -R ../ai-bot vendor/ai-bot
docker build -f deploy/combined/Dockerfile -t mt5-ai .

# B) git adresi
docker build -f deploy/combined/Dockerfile \
  --build-arg AI_BOT_SRC=https://github.com/<kullanici>/km-ai.git --build-arg AI_BOT_REF=main -t mt5-ai .
```

`vendor/ai-bot/` git dışındadır (`.gitignore`). Komuta'da: `komuta.yaml` → `build.dockerfile: deploy/combined/Dockerfile`;
yerel klasör seçeneği için `vendor/ai-bot`'u fork'una commit'lemen gerekir (Komuta yalnız repodakini görür).

Ek ortam değişkenleri/Secret'lar (ai-bot'un kendi belgesine bak): en az `LLM_API_KEY` (prompt Secret), `LLM_BASE_URL`,
`LLM_MODEL`. Telegram token ve izinli sohbetler mt5-trader'ınkiyle ortaktır.

## Bilmekte fayda var

- **Yönetim paneli (`/ui`) bağımsız mt5-trader servisinde çalışır.** Arayüz bağımsız servisin giriş noktasında
  (`mt5_trader.main.build_app` → `mount_admin_ui`) bağlanır; birleşik serviste `setup(stack, bot)` araçları,
  komutları ve EA dinleyicisini kaydeder. Panel için bağımsız mt5-trader servisini çalıştırın
  (bkz. [ADMIN-UI.md](ADMIN-UI.md)). Birleşik imaj `stack_ui/`'yi yalnız paket kurulumu için kopyalar.

- **Build kontrolü:** birleşik imajı [Build](#build) bölümündeki komutlarla build edip dağıtmadan önce kontrol et.
- Kabuğun sözleşmesi test edildi: `tests/test_repo.py::test_ai_bot_local_shell` sahte bir `ai_bot` modülüyle
  `setup(stack, bot)`'un doğru argümanlarla, yalnız `AI_BOT_ENABLED=true` iken çağrıldığını doğrular.
- İki paket aynı `stack_kit` sürümünü kullanmalı; Dockerfile ai-bot kurulduktan sonra mt5-trader'ın kit kopyasını yeniden yerleştirir.
