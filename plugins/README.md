# plugins/ — geliştirici alanı

> EN: Every `*.py` here is imported at startup (files starting with `_` are skipped). Use `@tool`
> for bridge/MCP tools, `@command` for Telegram commands, `@hook` for incoming webhooks and
> `mt5_trader.risk.register_rule` for risk rules. Anything that moves money must be `confirm=True`.

Bu klasördeki her `*.py` dosyası açılışta yüklenir (`_` ile başlayanlar hariç). Bozuk bir plugin
uygulamayı çökertmez: hata log'a ve `GET /bridge/manifest` → `plugin_errors` alanına yazılır.

| Dosya | Ne gösterir |
|---|---|
| `ornek_arac.py` | Okuma aracı `mt5x.spread` — çekirdeğe `mt5_trader.get_trader()` ile erişim |
| `ornek_komut.py` | Telegram komutu `/spread` — bir aracı `ctx.run_tool` ile çağırma |

Kurallar:

- Araç adı `<önek>.<eylem>`, küçük harf; `mt5.` öneki çekirdeğe ayrılmıştır, kendi önekini kullan (`mt5x.`, `benim.`).
- Para hareketi / emir değiştiren her araç `confirm=True, scope="trade"`. Kendi aracından emir
  açacaksan çekirdeğin `trader.submit(...)` yolunu kullan; MODE korumaları ve risk kuralları orada.
- Risk kuralı: `from mt5_trader.risk import register_rule` → `@register_rule("ad")` (bkz. `.claude/skills/add-risk-rule`).
- Plugin'i dene:

```bash
.venv/bin/python -m pytest -q tests/test_plugins.py
```
