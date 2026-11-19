/* Botlar ve stratejiler: limits, usage meters, kill-switch state; stop only (start goes through Telegram). */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;
  var STATE = { running: ["badge-success", "Çalışıyor"], starting: ["badge-accent", "Başlatılıyor"], stopped: ["", "Durdu"],
    killed: ["badge-danger", "Kill-switch"], failed: ["badge-danger", "Başlatılamadı"] };

  function meter(label, pct, value) {
    var v = Math.max(0, Math.min(100, pct || 0));
    var node = el("div", { class: "meter", "data-level": v >= 80 ? "high" : "normal" },
      el("span", { class: "meter-label", text: label }), el("span", { class: "meter-value", text: value }),
      el("div", { class: "meter-track", role: "progressbar", "aria-label": label, "aria-valuemin": "0", "aria-valuemax": "100",
        "aria-valuenow": String(Math.round(v)) }, el("div", { class: "meter-fill" })));
    // CSP forbids style attributes in markup; CSSOM custom properties are allowed
    node.querySelector(".meter-fill").style.setProperty("--v", String(v / 100));
    return node;
  }

  function stopButton(u, closePositions) {
    var label = closePositions ? "Durdur + pozisyonları kapat" : "Durdur";
    var btn = el("button", { class: "btn btn-sm" + (closePositions ? " btn-danger" : ""), type: "button" },
      KUI.icon(closePositions ? "x" : "shield"), label);
    btn.disabled = u.state === "stopped" && !closePositions;
    btn.addEventListener("click", function () {
      var path = "/units/" + encodeURIComponent(u.name) + "/stop" + (closePositions ? "?close_positions=true" : "");
      KUI.busy(btn, MT5.action(path, { title: u.name + " durdurulsun mu?", confirmText: label }).then(load));
    });
    return btn;
  }

  function card(u) {
    var st = STATE[u.state] || ["", u.state];
    var lim = u.limits || {};
    var where = (u.symbols || []).join(", ") + " · " + (u.timeframe || "") + " · magic " + u.magic;
    var actions = el("div", { class: "unit-actions" }, stopButton(u, false));
    if (u.kind === "bot") actions.appendChild(stopButton(u, true));
    return el("article", { class: "card unit-card", "data-state": u.state },
      el("div", { class: "card-head" },
        el("div", { class: "unit-title" },
          el("span", { class: "eyebrow", text: u.kind === "bot" ? "EA botu" : "Python stratejisi" }),
          el("h2", { text: u.name }),
          el("div", { class: "unit-meta" }, el("span", { text: where }), u.kind === "bot" ? el("span", { text: u.chart_open ? "grafik açık" : "grafik yok" }) : null,
            u.errors ? el("span", { class: "neg", text: u.errors + " hata" }) : null)),
        el("span", { class: "badge " + st[0] }, st[1])),
      u.reason ? el("p", { class: "small " + (u.killed ? "neg" : "muted"), text: u.reason }) : null,
      el("div", { class: "unit-figures" },
        el("div", null, el("span", { text: "Pozisyon" }), el("strong", { text: String(u.positions) })),
        el("div", null, el("span", { text: "Açık K/Z" }), el("strong", { class: MT5.pnlClass(u.floating), text: MT5.signed(u.floating) })),
        el("div", null, el("span", { text: "Gerçekleşen" }), el("strong", { class: MT5.pnlClass(u.realized_today), text: MT5.signed(u.realized_today) }))),
      el("div", { class: "meters" },
        meter("Günlük zarar", u.usage.loss_pct, u.loss_limit ? MT5.money(Math.max(0, u.loss_today)) + " / " + MT5.money(u.loss_limit) + " (%" + lim.daily_loss_percent + ")" : "bakiye bilinmiyor"),
        meter("Açık pozisyon", u.usage.positions_pct, u.positions + " / " + lim.max_positions),
        meter("En büyük lot", u.usage.lot_pct, MT5.lot(u.max_volume) + " / " + MT5.lot(lim.max_lot))),
      actions);
  }

  function render(d) {
    var c = d.ceiling;
    $("#c-lot").textContent = String(c.max_lot);
    $("#c-lot-foot").textContent = "bot başına azami lot";
    $("#c-pos").textContent = String(c.max_positions);
    $("#c-pos-foot").textContent = "bot başına açık pozisyon";
    $("#c-loss").textContent = "%" + c.daily_loss_percent;
    $("#c-loss-foot").textContent = "bakiyenin; aşılırsa kill-switch";
    var errs = $("#unit-errors");
    errs.hidden = !d.errors.length;
    var el_ = KUI.clear($("#unit-error-list"));
    d.errors.forEach(function (e) { el_.appendChild(el("li", null, el("span", { class: "t-strong", text: e.bot || "?" }), el("span", { text: e.error }))); });

    var host = KUI.clear($("#units"));
    if (!d.units.length) {
      host.appendChild(el("div", { class: "card span-2" }, el("div", { class: "empty" }, KUI.icon("tool"),
        el("strong", { text: "Bot veya strateji yok" }),
        el("span", { class: "small", text: "experts/<ad>/bot.yaml veya strategies/*.py ekleyin (docs/BOTLAR.md)." }))));
      return;
    }
    d.units.forEach(function (u) { host.appendChild(card(u)); });
  }

  function load() { return KUI.api("/units").then(render); }

  document.addEventListener("DOMContentLoaded", function () { KUI.poll(load, 5000, { onError: KUI.errorToast }); });
})();
