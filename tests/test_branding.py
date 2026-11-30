"""Logo + favicon: every panel page links the icon and the files exist and are served."""
import re
from pathlib import Path

from conftest import run
from test_ui import UI

UI_DIR = Path(__file__).resolve().parent.parent / "src" / "mt5_trader" / "ui"


def test_logo_files_exist_and_are_wellformed():
    svg = (UI_DIR / "logo.svg").read_text(encoding="utf-8")
    assert svg.startswith("<svg") and 'viewBox="0 0 64 64"' in svg and "<script" not in svg.lower()
    png = (UI_DIR / "logo.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) < 60_000
    assert png[25] == 2, "apple-touch icon must be opaque RGB (no alpha, no black corners on iOS)"


def test_every_page_links_the_icon_and_uses_the_logo_in_the_brand():
    pages = sorted(UI_DIR.glob("*.html"))
    assert len(pages) == 8
    for p in pages:
        html = p.read_text(encoding="utf-8")
        assert re.search(r'<link rel="icon" type="image/svg\+xml" href="/ui/brand/logo\.svg">', html), p.name
        assert 'rel="apple-touch-icon" href="/ui/brand/logo.png"' in html, p.name
        assert '<span class="brand-mark"><img src="/ui/brand/logo.svg"' in html, p.name


def test_topbar_shows_the_logo_on_phones():
    for p in sorted(UI_DIR.glob("*.html")):
        html = p.read_text(encoding="utf-8")
        assert '<img class="topbar-logo" src="/ui/brand/logo.svg" alt=""' in html, p.name
    css = (UI_DIR / "app.css").read_text(encoding="utf-8")
    assert ".topbar-logo { display: none;" in css and "@media (max-width: 860px) { .topbar-logo { display: block; } }" in css


def test_logo_is_public_without_a_cookie_and_nothing_else_is(tmp_path):
    async def go():
        ui = UI(tmp_path)                                        # not signed in
        for name, kind in (("logo.svg", "image/svg+xml"), ("logo.png", "image/png")):
            r = await ui.client.get(f"/ui/brand/{name}", follow_redirects=False)
            assert r.status_code == 200 and r.headers["content-type"].startswith(kind), name
            assert r.headers["x-content-type-options"] == "nosniff"
        for bad in ("secret.txt", "..%2fapp.css", "app.css", "logo.svg.bak"):
            r = await ui.client.get(f"/ui/brand/{bad}", follow_redirects=False)
            assert r.status_code in (303, 404), bad      # 303 = the signed-in catch-all, never a file
        assert (await ui.client.get("/ui/app.css", follow_redirects=False)).status_code in (301, 302, 303, 307, 401, 403)
        await ui.aclose()
    run(go())


def test_no_endless_animation_on_the_overview_cards():
    """The live-EA halo (infinite kui-pulse) made the 'Bağlı' card flicker while hovering the quick-action buttons."""
    css = (UI_DIR / "app.css").read_text(encoding="utf-8")
    assert not re.search(r"animation:[^;}]*infinite", css) and "kui-pulse 2" not in css


def _js_function(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    return src[start:src.index("\n  }\n", start)]


def test_refresh_highlights_are_paint_only():
    """Cards blinked for a frame in Chrome on every poll: the per-value refresh highlight (flash) and the new-row
    highlight (enter) animated opacity/transform, which promotes the node to a GPU layer and drops it again. They must
    stay paint-only (background colour), like the fix for the old endless EA-dot halo."""
    js = (UI_DIR / "app.js").read_text(encoding="utf-8")
    for name in ("flash", "enter"):
        body = _js_function(js, name)
        assert "backgroundColor" in body, name
        assert "opacity" not in body and "transform" not in body, name


def test_restart_report_is_patched_not_rebuilt():
    """The restart report card was cleared and rebuilt on every changed poll (blink + open <details> closed)."""
    js = (UI_DIR / "overview.js").read_text(encoding="utf-8")
    body = _js_function(js, "renderRestart")
    assert "MT5.patch(host, nodes)" in body and "KUI.clear(host)" not in body
    assert "addEventListener" not in body  # the patched dismiss button is handled by the delegated click handler
    assert 'a.name === "open" && o.nodeName === "DETAILS"' in (UI_DIR / "app.js").read_text(encoding="utf-8")


def test_setup_page_names_no_single_broker_setting():
    """The setup step is about any broker (BROKER_SERVERS), not Exness only."""
    js = (UI_DIR / "setup.js").read_text(encoding="utf-8")
    html = (UI_DIR / "kurulum.html").read_text(encoding="utf-8")
    assert "exness_servers" not in js and "EXNESS_SERVERS" not in html
    assert "step-broker" in js and 'id="step-broker"' in html and "broker_servers" in js


def test_broker_servers_setting_precedence(monkeypatch):
    from mt5_trader.ui_api import broker_servers_setting
    monkeypatch.delenv("BROKER_SERVERS", raising=False)
    monkeypatch.delenv("EXNESS_SERVERS", raising=False)
    assert broker_servers_setting() == "auto"
    monkeypatch.setenv("EXNESS_SERVERS", "1")
    assert broker_servers_setting() == "exness"
    monkeypatch.setenv("EXNESS_SERVERS", "0")
    assert broker_servers_setting() == "0"
    monkeypatch.setenv("BROKER_SERVERS", "xm")
    assert broker_servers_setting() == "xm"


def test_broker_servers_value_is_checked_against_the_list(tmp_path):
    from mt5_trader.ui_api import broker_servers_known
    for ok in ("auto", "0", "exness", "XM", "Pepperstone", "ICMarketsSC-MT5-6"):
        assert broker_servers_known(ok) is True, ok
    for bad in ("1", "yes", "nosuchbroker"):
        assert broker_servers_known(bad) is False, bad
    assert broker_servers_known("exness", (tmp_path / "none.json",)) is None              # list not readable here
