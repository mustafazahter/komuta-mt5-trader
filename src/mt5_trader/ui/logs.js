/* Günlük: trading errors (order.error, kill-switch) + WARNING+ application log, both redacted server-side. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;

  function render(d) {
    MT5.patch("#errors", !d.errors.length ? [MT5.emptyItem("Hata yok.")] : d.errors.slice(0, 60).map(function (e) {
      return el("li", { "data-key": String(e.id) }, el("span", { class: "ev-icon is-bad" }, KUI.icon(e.type === "bot.killed" ? "shield" : "alert")),
        el("div", { class: "grow" }, el("div", { class: "msg t-strong", text: e.type }), el("div", { class: "msg", text: e.message || "—" })),
        el("span", { class: "meta", text: MT5.clock(e.ts) }));
    }));
    var seen = {};
    MT5.patch("#log", !d.log.length ? [MT5.emptyItem("Uyarı yok.")] : d.log.slice(0, 80).map(function (r) {
      var warn = r.level === "WARNING";
      var key = r.ts + "|" + r.logger + "|" + r.message;
      seen[key] = (seen[key] || 0) + 1;   // identical records stay distinct and stable
      return el("li", { "data-key": key + "|" + seen[key] },
        MT5.chip("level " + (warn ? "badge-outline" : "badge-danger"), "alert", r.level),
        el("div", { class: "grow" }, el("div", { class: "msg", text: r.message }), el("div", { class: "mono", text: r.logger })),
        el("span", { class: "meta", text: MT5.clock(r.ts) }));
    }));
  }

  var poller = null;
  function load() { return KUI.api("/logs").then(render); }

  document.addEventListener("DOMContentLoaded", function () {
    $("#refresh").addEventListener("click", function (e) { KUI.busy(e.currentTarget, poller ? poller.refresh() : load()); });
    poller = MT5.live(load, 6000);
  });
})();
