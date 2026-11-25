---
name: add-ui-page
description: Add a page to this stack's admin UI (/ui) with the shared komuta-ui design language, a protected /ui/api endpoint and a test. Use when the user wants a new screen, form or status view in the panel.
---

# Add a page to the admin UI

The infrastructure lives in `stack_ui` (vendored `stack_ui/`, next to `stack_kit/`); details are in `docs/UI.md` of the `komuta-stack-ui` repo.

1. Find this stack's page folder (`<static_dir>`; it can differ per stack):
   ```bash
   grep -rn "mount_ui(" --include='*.py' --exclude-dir=stack_kit --exclude-dir=stack_ui --exclude-dir=.venv .
   ```
   The path given with `static_dir=` is `<static_dir>` (usually an in-package path such as `Path(__file__).parent / "ui"`). If there is no `mount_ui` at all, add it to the core: `mount_ui(app, stack, static_dir=<path>)`. If the pages are routed within a single file by `#/route` (hash routing), add a new route instead of a new file.
   For a new file, copy the skeleton:
   ```bash
   cp stack_ui/assets/example/index.html <static_dir>/<page>.html
   ```
   Change what is inside `<main class="content">`; add the link to both `.nav` and `.bottombar`; use `<script src="<page>.js" defer>` instead of `<script src="example.js" defer>`.
2. **Do not write an inline `<script>` or `style="..."`**: CSP blocks them. For style use the `komuta-ui.css` classes (`.card`, `.btn`, `.field`, `.table`, `.badge`…), for code a separate `.js`. Add text with `KUI.el(...)`/`textContent`, do not use `innerHTML`.
3. Data endpoint (`APIRouter`; identity and CSRF are added by `mount_ui`):
   ```python
   from fastapi import APIRouter, Depends
   from stack_ui import UIUser, current_user

   router = APIRouter()

   @router.get("/<name>")
   async def list_items(user: UIUser = Depends(current_user)):
       return {"ok": True, "items": []}
   ```
   and add it to the `api_router=[...]` list of the existing `mount_ui(...)` call (`mount_ui` is called once per application; a second call raises an error). In the browser: `KUI.api("/<name>")`, for writes: `KUI.api("/<name>", {method: "POST", body: {...}})` (the CSRF header is automatic).
4. Money movement / an irreversible button: `KUI.confirm({title, body, danger: true})` and, on the server, an action from the fixed registry (`GET /ui/api/actions`, `POST /ui/api/actions/{id}` → preview + `confirm_id` → `POST /ui/api/actions/{id}/confirm`; in live mode send `typed` = `live_phrase`). Never call a tool directly or add a new write route for it (`docs/ADMIN-UI.md` §2a). Never return secret values (`SecretStore.describe` gives only `…son4`).
5. Test (`tests/test_ui_<name>.py`):
   ```python
   from fastapi.testclient import TestClient
   from stack_kit import BridgeConfig, Stack, create_app
   from stack_ui import UIConfig, mount_ui

   STATIC_DIR = "<static_dir>"   # the path from step 1

   def test_page_api():
       stack = Stack("test")
       app = create_app(stack, config=BridgeConfig(token="test-token-0123456789abcdef"), load_plugins=False)
       mount_ui(app, stack, static_dir=STATIC_DIR, api_router=router, config=UIConfig(auth="off", allow_insecure=True))
       with TestClient(app) as c:
           assert c.get("/ui/<page>.html").status_code == 200
           assert c.get("/ui/api/<name>").json()["ok"] is True
   ```
   ```bash
   python -m pytest -q tests
   ```
6. To look by hand, run in password mode (`UI_AUTH=password UI_PASSWORD=<8+ characters>`) and open `/ui/`; there must be no horizontal scroll at 375 px width.

Layout, verifying endpoints (calling them with `TestClient` instead of listing the FastAPI routes), the combined service: `docs/UI.md` §10–12 in the `komuta-stack-ui` repo.

Design rules: the accent is platinum/steel blue; no gold, brown, orange, beige, purple; no serif and no cards with a left rule; no external CDN/web font.
