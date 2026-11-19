# strategies/ — Python stratejileri

> EN: Each `*.py` here is imported at startup. Register `async def on_bar(ctx, bars)` with `@strategy(...)`.
> Strategies are OFF until started from Telegram with a confirm button. Not investment advice.

Her `*.py` açılışta yüklenir (`_` ile başlayanlar hariç); bozuk dosya servisi çökertmez (`/botlar`'da hata görünür).
Stratejiler **kapalı** başlar: `/strateji ac <ad>` + onay düğmesi. API ve test: [docs/STRATEJI-YAZMA.md](../docs/STRATEJI-YAZMA.md).
Örnek: `ornek_ma_cross.py` (yatırım tavsiyesi değildir).
