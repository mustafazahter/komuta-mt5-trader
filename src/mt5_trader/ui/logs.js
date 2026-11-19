/* Günlük: trading errors (order.error, kill-switch) + WARNING+ application log, both redacted server-side. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;

  function render(d) {
    var errs = KUI.clear($("#errors"));
    if (!d.errors.length) errs.appendChild(MT5.emptyItem("Hata yok."));
    d.errors.slice(0, 60).forEach(function (e) {
      errs.appendChild(el("li", null, KUI.icon(e.type === "bot.killed" ? "shield" : "alert", "neg"),
        el("div", { class: "grow" }, el("div", { class: "msg t-strong", text: e.type }), el("div", { class: "msg", text: e.message || "—" })),
        el("span", { class: "meta", text: MT5.clock(e.ts) })));
    });
    var log = KUI.clear($("#log"));
    if (!d.log.length) log.appendChild(MT5.emptyItem("Uyarı yok."));
    d.log.slice(0, 80).forEach(function (r) {
      log.appendChild(el("li", null, el("span", { class: "badge " + (r.level === "WARNING" ? "badge-outline" : "badge-danger"), text: r.level }),
        el("div", { class: "grow" }, el("div", { class: "msg", text: r.message }), el("div", { class: "mono", text: r.logger })),
        el("span", { class: "meta", text: MT5.clock(r.ts) })));
    });
  }

  function load() { return KUI.api("/logs").then(render); }

  document.addEventListener("DOMContentLoaded", function () {
    $("#refresh").addEventListener("click", function (e) { KUI.busy(e.currentTarget, load().catch(KUI.errorToast)); });
    KUI.poll(load, 6000, { onError: KUI.errorToast });
  });
})();
