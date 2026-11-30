/* Genel bakış: mode, account, EA link, bridge, kill-switch, today's P/L, open positions, last events. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$, setText = MT5.setText;
  var lastMode = null;

  function renderOverview(o) {
    var m = o.mode.effective;
    var md = $("#mode-display");
    if (lastMode !== m) {
      md.setAttribute("data-mode", m);
      md.setAttribute("lang", m === "locked" ? document.documentElement.lang : "en");
      md.textContent = KUI.t((MT5.MODES[m] || { label: m }).label);
      if (lastMode === null) MT5.reveal([md]); else MT5.swap(md);
      lastMode = m;
    }
    setText("mode-note", m === "locked" ? MT5.lockText(MT5.lockReason(o)) : (MT5.MODES[m] || { note: "" }).note);
    var tags = [MT5.chip("badge-outline", "lock", o.mode.confirm_trades ? "Onay zorunlu" : "Telegram onayı kapalı (ortam)")];
    if (o.mode.configured !== m) tags.push(MT5.chip("badge-danger", "alert", "MODE=" + o.mode.configured));
    var lr = m === "locked" ? MT5.lockReason(o) : null;
    if (m === "locked") tags.push(MT5.chip("badge-danger", "lock", lr === "live_account_mismatch" ? "Kilitli: hesap canlı profiliyle eşleşmiyor"
      : lr === "live_profile_missing" ? "Kilitli: canlı hesap profili eksik" : "Kilitli: işlem kapalı"));
    if (lr === "live_profile_missing") tags.push(el("button", { class: "btn btn-sm btn-primary", type: "button", "data-open-wizard": "3" }, KUI.icon("key"), "Canlı hesap profilini ayarla"));
    if (o.mode.restored) tags.push(MT5.chip("badge-accent", "refresh", "Yeniden başlatma sonrası geri yüklendi"));
    if (o.mode.restore_pending) tags.push(MT5.chip("badge-danger", "clock", "Canlı, hesap denetimini bekliyor"));
    if (o.mode.override && !o.mode.override_expires_at) tags.push(MT5.chip("badge-outline", "clock", "süresiz"));
    MT5.patch("#mode-tags", tags);

    var a = o.account, cur = a.currency || "";
    MT5.patch("#equity", a.known ? [el("span", { class: "eq-amount", text: MT5.money(a.equity) }), el("span", { class: "cur", text: cur })]
      : [el("span", { class: "eq-amount", text: "—" })]);
    setText("balance", MT5.money(a.balance, cur));
    setText("margin-free", MT5.money(a.margin_free, cur));
    setText("margin", MT5.money(a.margin, cur));
    setText("leverage", a.leverage ? "1:" + a.leverage : "—");
    var tm = a.trade_mode;
    MT5.patch("#account-type-slot", [tm === "demo" ? MT5.chip("badge-accent", "shield", "Demo hesap")
      : tm === "real" ? MT5.chip("badge-danger", "alert", "Gerçek hesap")
      : tm ? MT5.chip("badge-danger", "alert", tm) : MT5.chip("", "info", "Hesap bilinmiyor")]);
    setText("account-line", a.known ? [a.server, a.login ? MT5.fmt("hesap {0}", a.login) : ""].filter(Boolean).join(" · ") :
      "EA henüz hesap bilgisi göndermedi.");

    renderRestart(o.restart_report, cur);

    // EA
    var ea = o.ea;
    MT5.patch("#st-ea", [el("span", { class: "dot " + (ea.online ? "dot-success dot-live" : "dot-danger"), "aria-hidden": "true" }),
      el("span", { text: ea.online ? "Bağlı" : ea.never_seen ? "Bekleniyor" : "Sessiz" })]);
    $("#st-ea").className = "stat-value stat-status " + (ea.online ? "pos" : "neg");
    setText("st-ea-foot", ea.never_seen ? "EA hiç senkron olmadı" : MT5.fmt("son senkron {0}", MT5.ago(ea.last_sync_age_s)) + (ea.version ? " · " + ea.version : ""));
    $("#ea-silent").hidden = !ea.silent;
    setText("ea-silent-text", MT5.fmt("Son senkron {0} (sınır {1} sn).", MT5.ago(ea.last_sync_age_s), ea.offline_after_s));

    // P/L
    var p = o.pnl_today;
    setText("st-pnl", MT5.signed(p.total), MT5.pnlClass(p.total));
    setText("st-pnl-foot", MT5.fmt("gerçekleşen {0} · açık {1}", MT5.signed(p.realized), MT5.signed(p.floating)) + (cur ? " " + cur : ""));

    // kill-switch
    var k = o.kill_switch;
    setText("st-kill", k.triggered ? "Tetiklendi" : "Hazır", k.triggered ? "neg" : "");
    setText("st-kill-foot", MT5.fmt("{0} birim çalışıyor", o.counts.units_running));
    $("#kill-alert").hidden = !k.triggered;
    setText("kill-text", k.units.map(function (u) { return u.name + ": " + KUI.t(u.reason); }).join(" · ") || " ");

    // bridge
    var b = o.bridge;
    var local = b.host === "127.0.0.1" || b.host === "localhost" || b.host === "::1";
    setText("st-bridge", local ? "Yalnız yerel" : "Dışarı açık");
    setText("st-bridge-foot", b.host + ":" + b.port + " · " + MT5.fmt("{0} araç", b.tools) + " · " + KUI.t(b.telegram ? "Telegram açık" : "Telegram kapalı") +
      (b.token_from_env ? "" : " · " + KUI.t("token geçici")));
  }

  // ------------------------------------------------------------------ restart report (once per boot, until dismissed)
  var RR_KEY = "mt5ui.restart-report.dismissed", lastPositions = [], rrKey = null, rrAt = null;
  function rrDismissed(at) { try { return localStorage.getItem(RR_KEY) === String(at); } catch (e) { return false; } }
  function resultNode(v, cur) {
    var r = v > 0 ? ["pos", "▲", "kâr"] : v < 0 ? ["neg", "▼", "zarar"] : ["", "■", "başa baş"];
    return el("span", { class: "pnl rr-pnl " + r[0] }, el("span", { class: "side-mark", "aria-hidden": "true", text: r[1] }),
      MT5.signed(v, cur), el("span", { class: "rr-word", text: " (" + KUI.t(r[2]) + ")" }));
  }
  var UNIT_STATE = { running: ["badge-success", "activity", "Çalışıyor"], starting: ["badge-accent", "clock", "Başlatılıyor"],
    stopped: ["", "info", "Durdu"], killed: ["badge-danger", "shield", "Kill-switch"], failed: ["badge-danger", "alert", "Başlatılamadı"] };
  function renderRestart(r, cur) {
    var host = $("#restart-report");
    if (!r || rrDismissed(r.at)) { host.hidden = true; rrKey = null; return; }
    var pc = MT5A.get("position.close");
    var key = JSON.stringify(r) + "|" + KUI.lang() + "|" + (pc ? pc.available : "-");
    if (key === rrKey && !host.hidden) return;      // same report: keep open <details> and focus
    rrKey = key;
    var shown = host.hidden;
    host.hidden = false;
    rrAt = r.at;  // the dismiss button is patched in place, so its click is handled by onRestartClick with the current report
    var dismiss = el("button", { class: "btn btn-ghost btn-sm", type: "button", "aria-label": "Raporu kapat", "data-rr-dismiss": "" }, KUI.icon("x"), "Kapat");
    var mode = r.mode || {};
    var nodes = [el("div", { class: "card-head" },
      el("div", null, el("span", { class: "eyebrow", text: MT5.fmt("Yeniden başlatma raporu · {0}", MT5.clock(r.at)) }),
        el("h2", { id: "rr-h", text: r.quiet ? "Sistem geri geldi; kapalıyken bir şey olmadı" : "Sistem yeniden başladı" })),
      dismiss),
      el("div", { class: "row" }, MT5.chip("badge-outline", "sliders", MT5.fmt("Mod: {0}", KUI.t((MT5.MODES[mode.value] || { label: mode.value || "—" }).label))),
        mode.restored ? MT5.chip("badge-accent", "refresh", "geri yüklendi") : null,
        mode.restore_pending ? MT5.chip("badge-danger", "clock", "canlı geri yükleme bekliyor") : null)];
    if (r.high_priority) {
      nodes.push(el("div", { class: "callout callout-danger", role: "alert" }, KUI.icon("alert"),
        el("div", null, el("strong", { text: "YÜKSEK ÖNCELİK." }), " ",
          el("span", { text: "En az bir birim sınırını aşmış durumda ve pozisyonları açık. Aşağıdan kontrol edip elle kapatın; hiçbir şey otomatik kapatılmaz." }))));
    }
    var units = r.units || [];
    if (units.length) {
      nodes.push(el("ul", { class: "rr-units" }, units.map(function (u) {
        var st = UNIT_STATE[u.state] || ["", "info", u.state];
        var close = null;
        if (u.stopped_over_limit) {
          close = el("button", { class: "btn btn-sm btn-danger", type: "button", "data-rr-close": u.name }, KUI.icon("x"), "Pozisyonları kapat");
          MT5A.gate(close, MT5A.get("position.close"));
        }
        return el("li", { "data-key": u.name },
          el("div", { class: "rr-unit-head" }, el("strong", { class: "t-mono", text: u.name }), MT5.chip(st[0], st[1], st[2]),
            u.stopped_over_limit ? MT5.chip("badge-danger", "alert", "Durduruldu ama sınır aşıldı") : u.breach ? MT5.chip("badge-danger", "alert", "Sınır aşıldı") : null,
            u.kill_cleanup_pending ? MT5.chip("badge-outline", "clock", "kill-switch kapatması sürüyor") : null),
          el("div", { class: "rr-unit-figs" }, el("span", { class: "small muted", text: MT5.fmt("{0} pozisyon", u.positions) }), resultNode(u.floating, cur)),
          u.breach ? el("span", { class: "small neg", text: KUI.t(u.breach) }) : null,
          close);
      })));
    }
    var cw = r.closed_while_down || {};
    if (cw.items && cw.items.length) {
      nodes.push(el("details", { class: "rr-more" },
        el("summary", null, el("span", { text: MT5.fmt("Kapalıyken kapanan pozisyonlar ({0})", cw.items.length) }), " · ", resultNode(cw.total || 0, cur)),
        el("ul", { class: "rr-list" }, cw.items.map(function (c) {
          return el("li", null, el("span", { class: "t-mono", text: "#" + c.ticket }),
            el("span", { class: "grow", text: [c.symbol, c.volume ? MT5.lot(c.volume) + " lot" : "", c.reason, c.unit].filter(Boolean).join(" · ") }),
            resultNode(c.result || 0, cur));
        }))));
    }
    var cmds = r.commands_not_executed || [];
    if (cmds.length) {
      nodes.push(el("details", { class: "rr-more" },
        el("summary", { text: MT5.fmt("Uygulanmayan komutlar ({0})", cmds.length) }),
        el("p", { class: "small muted", text: "Geç uygulanmadı: süresi doldu ya da sonucu bilinmiyor. Gerekirse pozisyonları kontrol edip yeniden verin." }),
        el("ul", { class: "rr-list" }, cmds.map(function (c) {
          return el("li", null, el("span", { class: "t-strong", text: c.type }),
            el("span", { class: "grow small muted", text: [c.unit, MT5.fmt("{0} önce", MT5.duration(c.age_s || 0))].filter(Boolean).join(" · ") }),
            MT5.chip(c.status === "expired" ? "badge-outline" : "badge-danger", c.status === "expired" ? "clock" : "alert",
              c.status === "expired" ? "süresi doldu" : "sonucu bilinmiyor"));
        }))));
    }
    if (r.text) {
      nodes.push(el("details", { class: "rr-more" }, el("summary", { text: "Bildirim metni" }),
        el("pre", { class: "act-preview", text: MT5A.previewText(r.text) })));
    }
    // patch in place (no clear + rebuild): the card never blinks and open <details> stay open
    MT5.patch(host, nodes);
    host.classList.toggle("is-high", !!r.high_priority);
    host.classList.toggle("is-quiet", !!r.quiet);
    if (shown) MT5.enter(host);
  }
  function onRestartClick(e) {
    if (e.target.closest("[data-rr-dismiss]")) {
      try { localStorage.setItem(RR_KEY, String(rrAt)); } catch (err) { /* storage blocked: hidden for this page only */ }
      $("#restart-report").hidden = true;
      return;
    }
    var b = e.target.closest("[data-rr-close]");
    if (!b) return;
    if (b.getAttribute("aria-disabled") === "true") { KUI.toast(b.title || KUI.t("Bu işlem şu an yapılamaz."), { kind: "info" }); return; }
    var name = b.getAttribute("data-rr-close");
    MT5A.closeUnit(name, lastPositions.filter(function (p) { return p.owner && p.owner.name === name && p.owner.kind !== "manual"; }),
      { after: function () { if (poller) poller.refresh(); } });
  }

  function renderPositions(t) {
    lastPositions = t.positions || [];
    var cur = t.currency;
    setText("pos-sub", MT5.fmt("{0} pozisyon · {1} bekleyen emir", t.positions.length, t.orders.length));
    if (!t.positions.length) {
      MT5.patch("#pos-body", [MT5.emptyRow(5, "Açık pozisyon yok", "Yeni emir için Hızlı işlemler ya da Pozisyonlar sayfası.")]);
      return;
    }
    MT5.patch("#pos-body", t.positions.slice(0, 8).map(function (p) {
      return el("tr", { "data-key": String(p.ticket) },
        MT5.td("Sembol", el("span", { class: "t-strong trunc", text: p.symbol, title: p.symbol })),
        MT5.td("Yön", MT5.sideCell(p.type)),
        MT5.td("Lot", MT5.lot(p.volume), "t-right num"),
        MT5.td("K/Z", el("span", { class: "pnl " + MT5.pnlClass(p.profit), text: MT5.signed(p.profit, cur) }), "t-right"),
        MT5.td("Sahip", MT5.owner(p.owner)));
    }));
  }

  var EVT = { "order.opened": ["check", "Açıldı"], "order.closed": ["x", "Kapandı"], "order.error": ["alert", "Hata"],
    "pending.filled": ["check", "Bekleyen doldu"], "bot.killed": ["shield", "Kill-switch"], ack: ["arrow-right", "EA onayı"], dry: ["info", "Dry kayıt"] };

  function renderEvents(h) {
    var evs = h.events.slice(0, 7);
    if (!evs.length) { MT5.patch("#events", [MT5.emptyItem("Henüz olay yok.", "clock")]); return; }
    MT5.patch("#events", evs.map(function (e) {
      var meta = EVT[e.type] || ["activity", e.type];
      var d = e.data || {};
      var bad = e.type === "order.error" || e.type === "bot.killed";
      var detail = [d.symbol, d.type, d.volume ? d.volume + " lot" : "", KUI.t(d.message || d.reason || "")].filter(Boolean).join(" · ");
      return el("li", { "data-key": String(e.id) }, el("span", { class: "ev-icon" + (bad ? " is-bad" : "") }, KUI.icon(meta[0])),
        el("div", { class: "grow" }, el("div", { class: "msg", text: meta[1] }), el("div", { class: "mono", text: detail || e.type })),
        el("span", { class: "meta", text: MT5.clock(e.ts) }));
    }));
  }

  // quick actions: buy / sell (order ticket in the shared dialog), live price (read only), close all
  var poller = null;
  function gateQuick() {
    var map = { buy: "order.buy", sell: "order.sell", price: "market.price", closeall: "positions.close_all" };
    KUI.$all("[data-quick]").forEach(function (b) { MT5A.gate(b, MT5A.get(map[b.getAttribute("data-quick")])); });
    $("#quick").removeAttribute("aria-busy");
  }
  function onQuick(e) {
    var b = e.target.closest("[data-quick]");
    if (!b) return;
    if (b.getAttribute("aria-disabled") === "true") { KUI.toast(b.title || KUI.t("Bu işlem şu an yapılamaz."), { kind: "info" }); return; }
    var what = b.getAttribute("data-quick");
    var refresh = function () { if (poller) poller.refresh(); };
    if (what === "buy" || what === "sell") { MT5A.orderDialog(what, { after: refresh }); return; }
    if (what === "closeall") { MT5A.run("positions.close_all", {}, { title: KUI.t("Tüm pozisyonlar kapatılsın mı?"), after: refresh }); return; }
    KUI.busy(b, KUI.api("/actions/market.price", { method: "POST", body: { params: {} } }).then(function (r) {
      var q = r.result || {};
      setText("quick-out", MT5.fmt("{0} · alış {1} · satış {2} · spread {3}", q.symbol || "", MT5.price(q.ask), MT5.price(q.bid), MT5.num(q.spread, 5)));
    }).catch(function (err) { setText("quick-out", MT5.errorText(err)); }));
  }

  document.addEventListener("DOMContentLoaded", function () {
    $("#quick").addEventListener("click", onQuick);
    $("#restart-report").addEventListener("click", onRestartClick);
    MT5A.onRegistry(gateQuick);
    MT5.ownShell();   // this page polls /overview itself: one request, one error state
    MT5.onOverview(renderOverview);
    poller = MT5.live(function () {
      return Promise.all([MT5.refreshShell(), KUI.api("/trading").then(renderPositions), KUI.api("/history?limit=10").then(renderEvents),
        MT5A.load().catch(function () { /* the quick actions stay disabled; the page still works */ })]);
    }, 4000);
  });
})();
