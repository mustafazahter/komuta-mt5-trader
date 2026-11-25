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
      md.textContent = (MT5.MODES[m] || { label: m }).label;
      if (lastMode === null) MT5.reveal([md]); else MT5.swap(md);
      lastMode = m;
    }
    setText("mode-note", (MT5.MODES[m] || { note: "" }).note);
    var tags = [MT5.chip("badge-outline", "lock", o.mode.confirm_trades ? "Onay zorunlu" : "Telegram onayı kapalı (ortam)")];
    if (o.mode.configured !== m) tags.push(MT5.chip("badge-danger", "alert", "MODE=" + o.mode.configured));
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

  function renderPositions(t) {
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
    MT5A.onRegistry(gateQuick);
    MT5.ownShell();   // this page polls /overview itself: one request, one error state
    MT5.onOverview(renderOverview);
    poller = MT5.live(function () {
      return Promise.all([MT5.refreshShell(), KUI.api("/trading").then(renderPositions), KUI.api("/history?limit=10").then(renderEvents),
        MT5A.load().catch(function () { /* the quick actions stay disabled; the page still works */ })]);
    }, 4000);
  });
})();
