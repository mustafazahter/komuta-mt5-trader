/* Pozisyonlar ve emirler: live tables; close / cancel / close-all are two-step, risk-reducing actions. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;
  var state = null;

  function sltp(sl, tp) {
    return el("span", { class: "num" }, MT5.price(sl), el("span", { class: "sub", text: MT5.price(tp) }));
  }

  function render(t) {
    state = t;
    var cur = t.currency;
    $("#dry-note").hidden = t.mode !== "dry";
    $("#offline-note").hidden = t.ea_online || t.mode === "dry";
    $("#close-all").disabled = !t.positions.length;

    var body = KUI.clear($("#pos-body"));
    var total = t.positions.reduce(function (s, p) { return s + (p.profit || 0); }, 0);
    $("#pos-sub").textContent = t.positions.length + " açık pozisyon";
    var tot = $("#pos-total");
    tot.textContent = t.positions.length ? MT5.signed(total, cur) : "";
    tot.className = "pnl num " + MT5.pnlClass(total);
    if (!t.positions.length) body.appendChild(MT5.emptyRow(10, "Açık pozisyon yok", "Emir açma bu panelde yok; Telegram'dan /al veya /sat."));
    t.positions.forEach(function (p) {
      var btn = el("button", { class: "btn btn-sm", type: "button", "aria-label": "#" + p.ticket + " pozisyonunu kapat" }, KUI.icon("x"), "Kapat");
      btn.addEventListener("click", function () {
        KUI.busy(btn, MT5.action("/positions/" + p.ticket + "/close", { title: "#" + p.ticket + " kapatılsın mı?", confirmText: "Kapat" })
          .then(load));
      });
      body.appendChild(el("tr", null,
        MT5.td("Ticket", el("span", { class: "t-mono muted", text: "#" + p.ticket })),
        MT5.td("Sembol", el("span", { class: "t-strong", text: p.symbol })),
        MT5.td("Yön", MT5.sideCell(p.type)),
        MT5.td("Lot", MT5.lot(p.volume), "t-right num"),
        MT5.td("Giriş", MT5.price(p.price_open), "t-right num"),
        MT5.td("Güncel", MT5.price(p.price_current), "t-right num"),
        MT5.td("SL / TP", sltp(p.sl, p.tp), "t-right"),
        MT5.td("K/Z", el("span", { class: "pnl " + MT5.pnlClass(p.profit), text: MT5.signed(p.profit) }), "t-right"),
        MT5.td("Sahip", MT5.owner(p.owner)),
        MT5.td(null, btn, "t-right cell-action")));
    });

    var ob = KUI.clear($("#ord-body"));
    $("#ord-sub").textContent = t.orders.length + " bekleyen emir";
    if (!t.orders.length) ob.appendChild(MT5.emptyRow(8, "Bekleyen emir yok", "Limit ve stop emirleri burada görünür."));
    t.orders.forEach(function (o) {
      var btn = el("button", { class: "btn btn-sm", type: "button", "aria-label": "#" + o.ticket + " emrini iptal et" }, KUI.icon("trash"), "İptal et");
      btn.addEventListener("click", function () {
        KUI.busy(btn, MT5.action("/orders/" + o.ticket + "/cancel", { title: "#" + o.ticket + " iptal edilsin mi?", confirmText: "İptal et" })
          .then(load));
      });
      ob.appendChild(el("tr", null,
        MT5.td("Ticket", el("span", { class: "t-mono muted", text: "#" + o.ticket })),
        MT5.td("Sembol", el("span", { class: "t-strong", text: o.symbol })),
        MT5.td("Tür", MT5.sideCell(o.type)),
        MT5.td("Lot", MT5.lot(o.volume), "t-right num"),
        MT5.td("Fiyat", MT5.price(o.price), "t-right num"),
        MT5.td("SL / TP", sltp(o.sl, o.tp), "t-right"),
        MT5.td("Sahip", MT5.owner(o.owner)),
        MT5.td(null, btn, "t-right cell-action")));
    });
  }

  function load() { return KUI.api("/trading").then(render); }

  document.addEventListener("DOMContentLoaded", function () {
    $("#close-all").addEventListener("click", function (e) {
      var btn = e.currentTarget;
      KUI.busy(btn, MT5.action("/positions/close-all", { title: "Tüm pozisyonlar kapatılsın mı?", confirmText: "Tümünü kapat" }).then(load));
    });
    KUI.poll(load, 3000, { onError: KUI.errorToast });
  });
})();
