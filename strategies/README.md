# strategies/ — Python strategies

Every `*.py` here is loaded at startup (files starting with `_` are skipped); a broken file does not crash the
service (the error shows in `/botlar`). Register `async def on_bar(ctx, bars)` with `@strategy(...)`.
Strategies start **off**: `/strateji ac <name>` + a confirm button. API and test: [docs/WRITE-A-STRATEGY.md](../docs/WRITE-A-STRATEGY.md).
Example: `ornek_ma_cross.py` (not investment advice).
