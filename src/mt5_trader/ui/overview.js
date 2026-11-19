/* Genel bakış: mode, account, EA link, bridge, kill-switch, today's P/L, open positions, last events. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;

  function setText(id, text, cls) {
    var n = $("#" + id);
    if (!n) return;
    n.textContent = text;
    if (cls !== undefined) n.className = n.className.replace(/\b(pos|neg)\b/g, "").trim() + (cls ? " " + cls : "");
  }

  function renderOverview(o) {
    var m = o.mode.effective;
    var md = $("#mode-display");
    md.setAttribute("data-mode", m);
    md.textContent = (MT5.MODES[m] || { label: m }).label;
    setText("mode-note", (MT5.MODES[m] || { note: "" }).note);
    var tags = KUI.clear($("#mode-tags"));
    tags.appendChild(el("span", { class: "badge badge-outline" }, KUI.icon("lock"), o.mode.confirm_trades ? "Onay zorunlu" : "Onay kapalı (ortam)"));
    if (o.mode.configured !== m) tags.appendChild(el("span", { class: "badge badge-danger" }, "MODE=" + o.mode.configured));

    var a = o.account, cur = a.currency || "";
    var eq = KUI.clear($("#equity"));
    if (a.known) { eq.appendChild(document.createTextNode(MT5.money(a.equity))); eq.appendChild(el("span", { class: "cur", text: cur })); }
    else eq.textContent = "—";
    setText("balance", MT5.money(a.balance, cur));
    setText("margin-free", MT5.money(a.margin_free, cur));
    setText("margin", MT5.money(a.margin, cur));
    setText("leverage", a.leverage ? "1:" + a.leverage : "—");
    var at = $("#account-type");
    var tm = a.trade_mode;
    at.className = "badge " + (tm === "demo" ? "badge-accent" : tm ? "badge-danger" : "");
    at.textContent = tm === "demo" ? "Demo hesap" : tm === "real" ? "Gerçek hesap" : tm ? tm : "Hesap bilinmiyor";
    setText("account-line", a.known ? [a.server, a.login ? "hesap " + a.login : ""].filter(Boolean).join(" · ") :
      "EA henüz hesap bilgisi göndermedi.");

    // EA
    var ea = o.ea;
    setText("st-ea", ea.online ? "Bağlı" : ea.never_seen ? "Bekleniyor" : "Sessiz", ea.online ? "pos" : "neg");
    setText("st-ea-foot", ea.never_seen ? "EA hiç senkron olmadı" : "son senkron " + MT5.ago(ea.last_sync_age_s) + (ea.version ? " · " + ea.version : ""));
    $("#ea-silent").hidden = !ea.silent;
    setText("ea-silent-text", "Son senkron " + MT5.ago(ea.last_sync_age_s) + " (sınır " + ea.offline_after_s + " sn).");

    // P/L
    var p = o.pnl_today;
    setText("st-pnl", MT5.signed(p.total), MT5.pnlClass(p.total));
    setText("st-pnl-foot", "gerçekleşen " + MT5.signed(p.realized) + " · açık " + MT5.signed(p.floating) + (cur ? " " + cur : ""));

    // kill-switch
    var k = o.kill_switch;
    setText("st-kill", k.triggered ? "Tetiklendi" : "Hazır", k.triggered ? "neg" : "");
    setText("st-kill-foot", o.counts.units_running + " birim çalışıyor");
    $("#kill-alert").hidden = !k.triggered;
    setText("kill-text", k.units.map(function (u) { return u.name + ": " + u.reason; }).join(" · "));

    // bridge
    var b = o.bridge;
    var local = b.host === "127.0.0.1" || b.host === "localhost" || b.host === "::1";
    setText("st-bridge", local ? "Yalnız yerel" : "Dışarı açık");
    setText("st-bridge-foot", b.host + ":" + b.port + " · " + b.tools + " araç · Telegram " + (b.telegram ? "açık" : "kapalı") +
      (b.token_from_env ? "" : " · token geçici"));
  }

  function renderPositions(t) {
    var body = KUI.clear($("#pos-body"));
    var cur = t.currency;
    $("#pos-sub").textContent = t.positions.length + " pozisyon · " + t.orders.length + " bekleyen emir";
    if (!t.positions.length) { body.appendChild(MT5.emptyRow(5, "Açık pozisyon yok", "Yeni emir Telegram'dan /al veya /sat ile verilir.")); return; }
    t.positions.slice(0, 8).forEach(function (p) {
      body.appendChild(el("tr", null,
        MT5.td("Sembol", el("span", { class: "t-strong", text: p.symbol })),
        MT5.td("Yön", MT5.sideCell(p.type)),
        MT5.td("Lot", MT5.lot(p.volume), "t-right num"),
        MT5.td("K/Z", el("span", { class: "pnl " + MT5.pnlClass(p.profit), text: MT5.signed(p.profit, cur) }), "t-right"),
        MT5.td("Sahip", MT5.owner(p.owner))));
    });
  }

  var EVT = { "order.opened": ["check", "Açıldı"], "order.closed": ["x", "Kapandı"], "order.error": ["alert", "Hata"],
    "pending.filled": ["check", "Bekleyen doldu"], "bot.killed": ["shield", "Kill-switch"], ack: ["arrow-right", "EA onayı"], dry: ["info", "Dry kayıt"] };

  function renderEvents(h) {
    var list = KUI.clear($("#events"));
    var evs = h.events.slice(0, 7);
    if (!evs.length) { list.appendChild(MT5.emptyItem("Henüz olay yok.")); return; }
    evs.forEach(function (e) {
      var meta = EVT[e.type] || ["activity", e.type];
      var d = e.data || {};
      var detail = [d.symbol, d.type, d.volume ? d.volume + " lot" : "", d.message || d.reason || ""].filter(Boolean).join(" · ");
      list.appendChild(el("li", null, KUI.icon(meta[0], e.type === "order.error" || e.type === "bot.killed" ? "neg" : "muted"),
        el("div", { class: "grow" }, el("div", { class: "msg", text: meta[1] }), el("div", { class: "mono", text: detail || e.type })),
        el("span", { class: "meta", text: MT5.clock(e.ts) })));
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    MT5.onOverview(renderOverview);
    KUI.poll(function () {
      return Promise.all([KUI.api("/trading").then(renderPositions), KUI.api("/history?limit=10").then(renderEvents)]);
    }, 4000, { onError: KUI.errorToast });
  });
})();
