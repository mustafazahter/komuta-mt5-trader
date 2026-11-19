---
name: add-ui-page
description: Add a page to this stack's admin UI (/ui) with the shared komuta-ui design language, a protected /ui/api endpoint and a test. Use when the user wants a new screen, form or status view in the panel.
---

# Yönetim arayüzüne sayfa ekle

Altyapı `stack_kit.ui`'dedir (vendor edilmiş `stack_kit/`); ayrıntı kit reposunda `docs/UI.md`.

1. Sayfa dosyaları stack'in `mount_ui(..., static_dir=...)` klasöründe durur (yoksa `ui/` açıp `static_dir="ui"` verin). Başlangıç için iskeleti kopyalayın:
   ```bash
   cp stack_kit/ui_assets/example/index.html ui/<sayfa>.html
   ```
   `<main class="content">` içini değiştirin; bağlantıyı hem `.nav` hem `.bottombar` içine ekleyin; `<script src="example.js" defer>` yerine `<script src="<sayfa>.js" defer>`.
2. **Satır içi `<script>` ve `style="..."` yazmayın**: CSP engeller. Stil için `komuta-ui.css` sınıfları (`.card`, `.btn`, `.field`, `.table`, `.badge`…), kod için ayrı `.js`. Metni `KUI.el(...)`/`textContent` ile ekleyin, `innerHTML` kullanmayın.
3. Veri ucu (`APIRouter`; kimlik ve CSRF `mount_ui` tarafından eklenir):
   ```python
   from fastapi import APIRouter, Depends
   from stack_kit.ui import UIUser, current_user

   router = APIRouter()

   @router.get("/<ad>")
   async def list_items(user: UIUser = Depends(current_user)):
       return {"ok": True, "items": []}
   ```
   ve `mount_ui(app, stack, ..., api_router=[..., router])`. Tarayıcıda: `KUI.api("/<ad>")`, yazma: `KUI.api("/<ad>", {method: "POST", body: {...}})` (CSRF başlığı otomatik).
4. Para hareketi / geri alınamaz düğme: `KUI.confirm({title, body, danger: true})` ve sunucuda `confirm=True` araç (`stack.call` → `needs_confirmation` → `confirm_id`). Gizli değerleri asla geri döndürmeyin (`SecretStore.describe` yalnız `…son4` verir).
5. Test (`tests/test_ui_<ad>.py`):
   ```python
   from fastapi.testclient import TestClient
   from stack_kit import BridgeConfig, Stack, create_app
   from stack_kit.ui import UIConfig, mount_ui

   def test_page_api():
       stack = Stack("test")
       app = create_app(stack, config=BridgeConfig(token="test-token-0123456789abcdef"), load_plugins=False)
       mount_ui(app, stack, static_dir="ui", api_router=router, config=UIConfig(auth="off", allow_insecure=True))
       with TestClient(app) as c:
           assert c.get("/ui/<sayfa>.html").status_code == 200
           assert c.get("/ui/api/<ad>").json()["ok"] is True
   ```
   ```bash
   python -m pytest -q tests
   ```
6. Elle bakmak için parola moduyla çalıştırın (`UI_AUTH=password UI_PASSWORD=<8+ karakter>`), `/ui/` açın; 375 px genişlikte yatay kaydırma olmamalı.

Tasarım kuralları: vurgu platin/çelik mavisi; altın, kahve, turuncu, bej, mor yok; serif ve soldan çizgili kart yok; dış CDN/yazı tipi yok.
