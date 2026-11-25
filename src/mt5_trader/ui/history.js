/* Komutlar ve olaylar: command queue states (queued / sent / acked / failed / dry) and the event journal. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;
  var filter = "";
  var data = null;
  var STATUS = { queued: ["", "clock", "Sırada"], sent: ["badge-accent", "arrow-right", "Gönderildi"], acked: ["badge-success", "check", "Onaylandı"],
    failed: ["badge-danger", "alert", "Başarısız"], dry: ["badge-outline", "info", "Dry"] };

  function detail(c) {
    var p = c.payload || {};
    var bits = [p.symbol, p.direction, p.order, p.volume ? p.volume + " lot" : "", p.price ? "@" + p.price : "",
      p.ticket ? "#" + p.ticket : "", p.bot || "", p.magic ? "magic " + p.magic : ""].filter(Boolean).join(" ");
    return el("span", null, el("span", { class: "t-mono", text: bits || "—" }), c.message ? el("span", { class: "sub", text: c.message }) : null);
  }

  function render() {
    if (!data) return;
    ["queued", "sent", "acked", "failed"].forEach(function (k) { MT5.setText("n-" + k, String(data.counts[k] || 0)); });
    var rows = data.commands.filter(function (c) { return !filter || c.status === filter; });
    MT5.patch("#cmd-body", !rows.length
      ? [MT5.emptyRow(5, "Komut yok", filter ? "Bu durumda komut yok." : "Kuyruk boş.", "list")]
      : rows.map(function (c) {
        var st = STATUS[c.status] || ["", "info", c.status];
        return el("tr", { "data-key": String(c.cmd_id) },
          MT5.td("Zaman", el("span", { class: "num" }, MT5.clock(c.created_at), el("span", { class: "sub t-mono", text: "#" + c.cmd_id }))),
          MT5.td("Tür", el("span", { class: "t-strong", text: c.type })),
          MT5.td("Kaynak", el("span", { class: "t-mono muted trunc", text: c.source || "—", title: c.source || null })),
          MT5.td("Durum", MT5.chip(st[0], st[1], st[2], c.raw_status)),
          MT5.td("Ayrıntı", detail(c), "cell-wide"));
      }));
    MT5.patch("#events", !data.events.length ? [MT5.emptyItem("Henüz olay yok.", "clock")] : data.events.slice(0, 60).map(function (e) {
      var d = e.data || {};
      var bad = e.type === "order.error" || e.type === "bot.killed" || (e.type === "ack" && d.ok === false);
      var text = [d.cmd_id ? "cmd " + d.cmd_id : "", d.symbol, d.ticket ? "#" + d.ticket : "", d.volume ? d.volume + " lot" : "",
        d.profit !== undefined ? "K/Z " + d.profit : "", d.message || d.reason || ""].filter(Boolean).join(" · ");
      return el("li", { "data-key": String(e.id) }, el("span", { class: "ev-icon" + (bad ? " is-bad" : "") }, KUI.icon(bad ? "alert" : "activity")),
        el("div", { class: "grow" }, el("div", { class: "msg t-strong", text: e.type }), el("div", { class: "mono", text: text || "—" })),
        el("span", { class: "meta", text: MT5.clock(e.ts) }));
    }));
  }

  function load() { return KUI.api("/history?limit=60").then(function (d) { data = d; render(); }); }

  document.addEventListener("DOMContentLoaded", function () {
    KUI.$all("#filter button").forEach(function (b) {
      b.addEventListener("click", function () {
        filter = b.getAttribute("data-filter");
        KUI.$all("#filter button").forEach(function (x) { x.setAttribute("aria-pressed", x === b ? "true" : "false"); });
        render();
      });
    });
    MT5.live(load, 4000);
  });
})();
