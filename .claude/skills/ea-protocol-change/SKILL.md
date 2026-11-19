---
name: ea-protocol-change
description: Change the EA <-> core sync protocol (POST /ea/sync) of mt5-trader safely: keep v1 compatible, update core, EA, simulator, docs and tests together, never expose /ea/sync. Use when adding a field, event or command to the EA contract.
---

# EA ↔ çekirdek protokolünü değiştir

Sözleşme: `docs/EA-PROTOKOLU.md`. Uygulayanlar: çekirdek `src/mt5_trader/core.py` (`handle_sync`,
`_handle_event`, `_build_response`), EA `mt5/KomutaBridgeEA.mq5` (`BuildRequest`, `HandleResponse`,
`ExecuteCommand`, `TryResolveDeal`), simülatör `tests/ea_sim.py`.

Değişmez kurallar:
- `/ea/sync` yalnız EA dinleyicisinde (`EA_HOST` loopback, `create_ea_app`). Köprü uygulamasına (`create_app`) **asla** ekleme; `tests/test_bridge.py::test_ea_sync_is_not_on_bridge_port` bunu denetler.
- `X-EA-Token` zorunlu, sabit zamanlı karşılaştırma.
- v1 uyumu: yalnız **isteğe bağlı** alan ekle; alan silme / anlam değiştirme yok. Bilinmeyen alanı iki taraf da yok sayar.
- Yeni **komut** türü: eski EA `unknown command type` ile ack ok=false döner (güvenli). Önce EA'yı yay, sonra çekirdeğin komutu üretmesine izin ver.
- Yeni **olay**: çekirdekte `_handle_event` içinde tekrar-engelleme anahtarı (`store.seen("<tür>:<benzersiz>")`) şart; EA başarısız senkrondan sonra olayları yeniden yollar.
- Komutlar idempotent: EA `cmd_id` listesini tutar ve tekrarını yeniden ack eder; `expires_at` geçmişse reddeder. Bu mantığa dokunma.
- Mod koruması (`ModeAllows`, `guard_trading`) gevşetilmez.

Adımlar:
1. Önce simülatörü ve testi yaz (`tests/test_protocol.py`), kırmızı gör:
   ```bash
   .venv/bin/python -m pytest -q tests/test_protocol.py
   ```
2. Çekirdeği değiştir, testi yeşile getir.
3. EA'yı aynı sözleşmeye göre değiştir (JSON üretimi `JsonStr/JsonNum/JsonInt`, okuma `doc.GetString/GetNumber/GetLong/GetBool`). Derleme bu makinede yapılamaz; konteyner logunda `metaeditor:` satırlarını kontrol et.
4. Hepsi:
   ```bash
   .venv/bin/python -m pytest -q
   ```
5. `docs/EA-PROTOKOLU.md` içindeki JSON örneklerini ve alan tablolarını güncelle.
