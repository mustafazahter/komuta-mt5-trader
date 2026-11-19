---
name: add-order-type
description: Add a new order kind or option to mt5-trader end to end (parser, core planning, EA command field, simulator, tests, docs) without breaking EA protocol v1. Use when the user wants e.g. stop-limit orders, order expiry or trailing parameters.
---

# Yeni emir türü / seçeneği ekle

Bir emir türü dört yerde yaşar; hepsini birlikte değiştir ve sırayla test et:

| Katman | Dosya | Ne |
|---|---|---|
| Dilbilgisi | `src/mt5_trader/parser.py` | `/al … <yeni anahtar kelime>` → `OpenRequest` alanı |
| Planlama | `src/mt5_trader/core.py` → `plan_open()` | doğrulama, `payload` alanı, önizleme metni (`describe_open`) |
| Araç | `src/mt5_trader/tools.py` → `mt5.buy` / `mt5.sell` | yeni parametre (tip ipucu = JSON şeması); `buy_preview`/`sell_preview` imzasına da ekle |
| EA | `mt5/KomutaBridgeEA.mq5` → `ExecOpen()` | komuttaki yeni alanı oku ve uygula |
| Simülatör | `tests/ea_sim.py` → `execute()` | EA davranışını taklit et |

Kurallar (protokol v1, `docs/EA-PROTOKOLU.md`):
- Yeni alan **isteğe bağlı** olmalı; yoksa EA eski davranışı sürdürür. Var olan alanın anlamını değiştirme, alan silme.
- `order` için yeni değer (ör. `"stop_limit"`) eklersen eski EA bunu `invalid order type` ile **reddeder** (güvenli). Önce EA'yı güncelle, sonra çekirdeği.
- `confirm=True` ve MODE korumaları dokunulmaz kalır.

Adımlar:
1. Parser + testi (`tests/test_parser.py`):
   ```bash
   .venv/bin/python -m pytest -q tests/test_parser.py
   ```
2. Çekirdek + simülatör + uçtan uca test (`tests/test_protocol.py` kalıbı: `await e.call("mt5.buy", {...})`, sonra `e.sim.orders` / `e.sim.positions` kontrolü):
   ```bash
   .venv/bin/python -m pytest -q tests/test_protocol.py
   ```
3. EA'yı düzenle. Bu makinede derlenemez: `tests/test_repo.py::test_ea_source_covers_protocol` yalnız kaba denetim yapar. Gerçek derleme konteynerde `install-ea.sh` ile olur; logda `metaeditor: … Result: 0 errors` satırını ara.
4. Tüm testler:
   ```bash
   .venv/bin/python -m pytest -q
   ```
5. `docs/EA-PROTOKOLU.md` (alan tablosu) ve `docs/KOMUTLAR.md` güncelle.
