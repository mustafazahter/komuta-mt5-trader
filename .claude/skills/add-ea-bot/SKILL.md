---
name: add-ea-bot
description: Host an MT5 Expert Advisor as a mt5-trader bot (experts/<name>/bot.yaml + EA file), started from Telegram with confirmation, limits and kill-switch, plus a simulator test. Use when the user wants to run their own or a bought EA under the stack.
---

# EA botu ekle

Rehber: `docs/EA-EKLEME.md`. Koruma: `docs/BOTLAR.md`.

1. Klasör: `experts/<ad>/` (`<ad>`: a-z 0-9 _ -). `experts/ornek/bot.yaml`'ı kopyala:
   ```bash
   mkdir -p experts/benim-botum && cp experts/ornek/bot.yaml experts/benim-botum/bot.yaml
   ```
   Düzenle: `name`, `ea_file` (bu klasördeki `.ex5`/`.mq5`), `symbol`, `timeframe`, `magic` (benzersiz; EA'nın magic
   girdisiyle aynı: `inputs` içine yaz), isteğe bağlı `limits` (yalnız daha düşük). `enabled: false` satırını sil.
   EA dosyasını klasöre koy. Lisanslı `.ex5`'i public repoya koyma: kalıcı diske `/config/mt5-trader/experts/<ad>/` yükle.
2. Tanım geçerli mi:
   ```bash
   .venv/bin/python -c "from pathlib import Path; from mt5_trader.algo import load_bots; print(load_bots([Path('experts')]))"
   ```
   Hata varsa ikinci listede görünür.
3. Test (simülatörle; `docs/EA-EKLEME.md` §6'daki örneği `tests/test_<ad>.py` olarak kaydet):
   ```bash
   .venv/bin/python -m pytest -q
   ```
4. Yayından sonra Telegram: `/botbaslat <ad>` → önizleme + Onayla. İlk botta `docs/EA-EKLEME.md` → "İlk kurulum kontrolü"
   (şablon biçimi ve `ChartApplyTemplate` canlı MT5'te doğrulanmadı).

Asla: sınırları/kill-switch'i kapatma, onaysız başlatma yolu ekleme, köprü EA'nın magic'ini (`EA_MAGIC`) kullanma.
