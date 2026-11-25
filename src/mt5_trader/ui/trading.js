/* Pozisyonlar ve emirler: live tables + the order ticket. Every write goes through the action registry and the shared
   two-step confirm dialog (MT5A): open (order.buy/sell), close / partial close, SL/TP, breakeven, cancel, close a
   symbol, close all. Rows are keyed by ticket: a refresh updates values in place (focus on a button survives); the
   handlers read the latest row data by ticket, so a patched row never acts on stale values. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;
  var poller = null, positions = {}, orders = {}, symbols = [];

  function sltp(sl, tp) {
    return el("span", { class: "num" }, MT5.price(sl), el("span", { class: "sub", text: MT5.price(tp) }));
  }
  function load() { return Promise.all([KUI.api("/trading"), MT5A.load()]).then(function (r) { render(r[0]); }); }
  function after() { if (poller) poller.refresh(); }

  function rowButton(icon, text, aria, kind, ticket) {
    return el("button", { class: "btn btn-sm" + (kind ? " " + kind : ""), type: "button", "aria-label": aria, "data-ticket": String(ticket) }, KUI.icon(icon), text);
  }
  function gateAll() {
    MT5A.gate($("#close-all"), MT5A.get("positions.close_all"));
    MT5A.gate($("#close-symbol"), MT5A.get("positions.close_symbol"));
    if (!Object.keys(positions).length) {
      ["#close-all", "#close-symbol"].forEach(function (s) { $(s).setAttribute("aria-disabled", "true"); $(s).title = KUI.t("Açık pozisyon yok."); });
    }
  }

  function render(t) {
    var cur = t.currency;
    $("#dry-note").hidden = t.mode !== "dry";
    $("#offline-note").hidden = t.ea_online || t.mode === "dry";
    positions = {}; orders = {};
    t.positions.forEach(function (p) { positions[p.ticket] = p; });
    t.orders.forEach(function (o) { orders[o.ticket] = o; });
    symbols = t.positions.map(function (p) { return p.symbol; }).filter(function (s, i, a) { return a.indexOf(s) === i; });
    gateAll();

    var closeA = MT5A.get("position.close"), modA = MT5A.get("position.modify"), cancelA = MT5A.get("order.cancel");
    var total = t.positions.reduce(function (s, p) { return s + (p.profit || 0); }, 0);
    MT5.setText("pos-sub", MT5.fmt("{0} açık pozisyon", t.positions.length));
    MT5.setText("pos-total", t.positions.length ? MT5.signed(total, cur) : " ", MT5.pnlClass(total));
    MT5.patch("#pos-body", !t.positions.length
      ? [MT5.emptyRow(10, "Açık pozisyon yok", "Yeni emri yukarıdaki formdan verin: önizleme, sonra onay.", "activity")]
      : t.positions.map(function (p) {
        var close = rowButton("x", "Kapat", MT5.fmt("#{0} pozisyonunu kapat", p.ticket), "", p.ticket);
        var edit = rowButton("sliders", "Düzenle", MT5.fmt("#{0}: kısmi kapat, SL/TP, başa baş", p.ticket), "btn-ghost", p.ticket);
        MT5A.gate(close, closeA);
        MT5A.gate(edit, modA || closeA);
        return el("tr", { "data-key": String(p.ticket) },
          MT5.td("Ticket", el("span", { class: "t-mono muted", text: "#" + p.ticket })),
          MT5.td("Sembol", el("span", { class: "t-strong trunc", text: p.symbol, title: p.symbol })),
          MT5.td("Yön", MT5.sideCell(p.type)),
          MT5.td("Lot", MT5.lot(p.volume), "t-right num"),
          MT5.td("Giriş", MT5.price(p.price_open), "t-right num"),
          MT5.td("Güncel", MT5.price(p.price_current), "t-right num"),
          MT5.td("SL / TP", sltp(p.sl, p.tp), "t-right"),
          MT5.td("K/Z", el("span", { class: "pnl " + MT5.pnlClass(p.profit), text: MT5.signed(p.profit) }), "t-right cell-pnl"),
          MT5.td("Sahip", MT5.owner(p.owner)),
          MT5.td(null, el("div", { class: "row-actions" }, close, edit), "t-right cell-action"));
      }));

    MT5.setText("ord-sub", MT5.fmt("{0} bekleyen emir", t.orders.length));
    MT5.patch("#ord-body", !t.orders.length
      ? [MT5.emptyRow(8, "Bekleyen emir yok", "Limit ve stop emirleri burada görünür.", "clock")]
      : t.orders.map(function (o) {
        var btn = el("button", { class: "btn btn-sm", type: "button", "aria-label": MT5.fmt("#{0} emrini iptal et", o.ticket), "data-cancel": String(o.ticket) },
          KUI.icon("trash"), "İptal et");
        MT5A.gate(btn, cancelA);
        return el("tr", { "data-key": String(o.ticket) },
          MT5.td("Ticket", el("span", { class: "t-mono muted", text: "#" + o.ticket })),
          MT5.td("Sembol", el("span", { class: "t-strong trunc", text: o.symbol, title: o.symbol })),
          MT5.td("Tür", MT5.sideCell(o.type)),
          MT5.td("Lot", MT5.lot(o.volume), "t-right num"),
          MT5.td("Fiyat", MT5.price(o.price), "t-right num"),
          MT5.td("SL / TP", sltp(o.sl, o.tp), "t-right"),
          MT5.td("Sahip", MT5.owner(o.owner)),
          MT5.td(null, btn, "t-right cell-action"));
      }));
  }

  /* one delegated listener per table: survives keyed patches, reads the newest row data */
  function blocked(btn) {
    if (btn.getAttribute("aria-disabled") === "true") { KUI.toast(btn.title || KUI.t("Bu işlem şu an yapılamaz."), { kind: "info" }); return true; }
    return false;
  }
  function onPositions(e) {
    var btn = e.target.closest("button[data-ticket]");
    if (!btn || blocked(btn)) return;
    var p = positions[btn.getAttribute("data-ticket")];
    if (!p) return;
    var tk = p.ticket;
    if (btn.classList.contains("btn-ghost")) {
      MT5A.form({ title: MT5.fmt("#{0} · {1}", tk, p.symbol), eyebrow: KUI.t("Pozisyon işlemleri"), after: after, choices: [
        { id: "position.modify", label: KUI.t("SL / TP"), fixed: { ticket: tk }, fields: ["sl", "tp"],
          values: { sl: p.sl || undefined, tp: p.tp || undefined }, hints: { sl: "0 = kaldır", tp: "0 = kaldır" } },
        { id: "position.close", label: KUI.t("Kısmi kapat"), fixed: { ticket: tk }, fields: ["percent"], values: { percent: 50 } },
        { id: "position.breakeven", label: KUI.t("Başa baş"), fixed: { ticket: tk }, fields: ["buffer_points"] }] });
      return;
    }
    MT5A.run("position.close", { ticket: tk, percent: 100 }, { title: MT5.fmt("#{0} kapatılsın mı?", tk), after: after });
  }
  function onOrders(e) {
    var btn = e.target.closest("button[data-cancel]");
    if (!btn || blocked(btn)) return;
    var tk = Number(btn.getAttribute("data-cancel"));
    MT5A.run("order.cancel", { ticket: tk }, { title: MT5.fmt("#{0} iptal edilsin mi?", tk), after: after });
  }

  document.addEventListener("DOMContentLoaded", function () {
    $("#pos-body").addEventListener("click", onPositions);
    $("#ord-body").addEventListener("click", onOrders);
    $("#close-all").addEventListener("click", function (e) {
      if (blocked(e.currentTarget)) return;
      MT5A.run("positions.close_all", {}, { title: KUI.t("Tüm pozisyonlar kapatılsın mı?"), after: after });
    });
    $("#close-symbol").addEventListener("click", function (e) {
      if (blocked(e.currentTarget)) return;
      MT5A.form({ after: after, choices: [{ id: "positions.close_symbol", values: { symbol: symbols[0], percent: 100 },
        hints: { symbol: symbols.length ? MT5.fmt("açık: {0}", symbols.join(", ")) : "" } }] });
    });
    MT5A.load().then(function () {
      MT5A.mountOrderTicket($("#order-ticket"), { after: after });
      $("#order-ticket").removeAttribute("aria-busy");
    }).catch(function (err) {
      KUI.clear($("#order-ticket")).appendChild(el("div", { class: "callout callout-danger" }, KUI.icon("alert"), el("span", { text: MT5.errorText(err) })));
    });
    poller = MT5.live(load, 3000);
  });
})();
