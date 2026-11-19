/* Komutlar ve olaylar: command queue states (queued / sent / acked / failed / dry) and the event journal. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;
  var filter = "";
  var data = null;
  var STATUS = { queued: ["", "Sırada"], sent: ["badge-accent", "Gönderildi"], acked: ["badge-success", "Onaylandı"],
    failed: ["badge-danger", "Başarısız"], dry: ["badge-outline", "Dry"] };

  function detail(c) {
    var p = c.payload || {};
    var bits = [p.symbol, p.direction, p.order, p.volume ? p.volume + " lot" : "", p.price ? "@" + p.price : "",
      p.ticket ? "#" + p.ticket : "", p.bot || "", p.magic ? "magic " + p.magic : ""].filter(Boolean).join(" ");
    return el("span", null, el("span", { class: "t-mono", text: bits || "—" }), c.message ? el("span", { class: "sub", text: c.message }) : null);
  }

  function render() {
    if (!data) return;
    ["queued", "sent", "acked", "failed"].forEach(function (k) { $("#n-" + k).textContent = String(data.counts[k] || 0); });
    var body = KUI.clear($("#cmd-body"));
    var rows = data.commands.filter(function (c) { return !filter || c.status === filter; });
    if (!rows.length) body.appendChild(MT5.emptyRow(5, "Komut yok", filter ? "Bu durumda komut yok." : "Kuyruk boş."));
    rows.forEach(function (c) {
      var st = STATUS[c.status] || ["", c.status];
      body.appendChild(el("tr", null,
        MT5.td("Zaman", el("span", { class: "num" }, MT5.clock(c.created_at), el("span", { class: "sub t-mono", text: "#" + c.cmd_id }))),
        MT5.td("Tür", el("span", { class: "t-strong", text: c.type })),
        MT5.td("Kaynak", el("span", { class: "t-mono muted", text: c.source || "—" })),
        MT5.td("Durum", el("span", { class: "badge " + st[0], title: c.raw_status, text: st[1] })),
        MT5.td("Ayrıntı", detail(c), "cell-wide")));
    });
    var list = KUI.clear($("#events"));
    if (!data.events.length) list.appendChild(MT5.emptyItem("Henüz olay yok."));
    data.events.slice(0, 60).forEach(function (e) {
      var d = e.data || {};
      var bad = e.type === "order.error" || e.type === "bot.killed" || (e.type === "ack" && d.ok === false);
      var text = [d.cmd_id ? "cmd " + d.cmd_id : "", d.symbol, d.ticket ? "#" + d.ticket : "", d.volume ? d.volume + " lot" : "",
        d.profit !== undefined ? "K/Z " + d.profit : "", d.message || d.reason || ""].filter(Boolean).join(" · ");
      list.appendChild(el("li", null, el("span", { class: "dot " + (bad ? "dot-danger" : "dot-accent") }),
        el("div", { class: "grow" }, el("div", { class: "msg t-strong", text: e.type }), el("div", { class: "mono", text: text || "—" })),
        el("span", { class: "meta", text: MT5.clock(e.ts) })));
    });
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
    KUI.poll(load, 4000, { onError: KUI.errorToast });
  });
})();
