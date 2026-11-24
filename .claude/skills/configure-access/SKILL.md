---
name: configure-access
description: Manage who can reach this stack — admin panel sign-in (Komuta identity or password, first-time setup code, password change, sign out everywhere, protection switch) and the bridge gate (/bridge, /mcp, /hook on/off, tokens shown once). Use when the user asks to secure, open, close or reset access.
---

# Erişimi yönet

Tehdit modeli: servis internete açık, linki bilen herkes adrese ulaşabilir. Panel (`/ui`) ve makine yolları (`/bridge/*`, `/mcp`, `/hook/*`) kendi korumalarına dayanır.

## Panel girişi (`stack_ui`)

| Durum | Ne yapılır |
|---|---|
| Komuta'da yayın | `UI_AUTH=komuta` (veya kodda `mount_ui(default_auth="komuta")`), Komuta konsolunda giriş + kimlik iletme açık, `/health`, `/bridge/`, `/mcp`, `/hook/` girişsiz; `UI_ALLOWED_HOSTS=<public host>` |
| Parola, ilk kurulum | `UI_AUTH=password` (veya `default_auth="password"`) ve `UI_PASSWORD` yok → `/ui/setup`. **Kurulum kodu** servisin başlangıç günlüğünde: Komuta konsolu → servis → **Loglar** → `Kurulum kodu`. Kod tek kullanımlık, yeniden başlatınca değişir; istenirse `UI_SETUP_CODE` ile verilir. Parola ≥ 10 karakter, scrypt ile `DATA_DIR/ui-auth.json`'a (600) yazılır. |
| Parola env'den | `UI_PASSWORD` verilirse kurulum atlanır; parola yalnız env'den değişir. |
| Parola değiştir / herkesi çıkar | Panel → Erişim → "Parolayı değiştir" (mevcut + yeni) veya "Tüm oturumları kapat". API: `POST /ui/api/auth/password`, `POST /ui/api/auth/sessions/revoke`. |
| Parolayı unuttum | Giriş sayfasındaki **Parolamı unuttum** bağlantısı (`/ui/reset`) servis günlüğüne tek kullanımlık, 15 dakika geçerli bir **sıfırlama kodu** yazar (günlükte `sıfırlama` diye arayın). Kodu ve yeni parolayı girin; kaydedince tüm eski oturumlar kapanır. `UI_PASSWORD` ortamdan geliyorsa sıfırlama yoktur, parola orada değişir. |
| Korumayı kapat (önerilmez) | Panel → Erişim → parola + `KORUMAYI KAPAT`. Kapalıyken her sayfada kırmızı bant; tek tıkla açılır. Sıkı kurulum: `UI_FORCE_PROTECTION=1` (kapatma reddedilir). |

## Köprü kapısı (`stack_kit`)

```bash
python -m stack_kit gate status
python -m stack_kit gate disable mcp       # bridge | mcp | hook | all ; kapalı = 404
python -m stack_kit gate enable bridge
python -m stack_kit gate rotate            # yeni köprü token'ı, YALNIZ BİR KEZ yazdırılır
python -m stack_kit gate rotate hook-secret
```

Panelden: Erişim → Köprü kapısı (açınca token yoksa otomatik üretilir ve bir kez gösterilir). Env `BRIDGE_TOKEN` / `HOOK_SECRET` kapı değerleriyle birlikte geçerlidir. Başlangıç değerleri: `BRIDGE_ENABLED`, `MCP_ENABLED`, `HOOKS_ENABLED`.

Doğrulama:

```bash
python -m pytest -q tests
```

Asla: token, parola veya kurulum kodunu commit'leme, sohbete/issue'ya yapıştırma; korumayı "geçici" diye kapalı bırakma.
