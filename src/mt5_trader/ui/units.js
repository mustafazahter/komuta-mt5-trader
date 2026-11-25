/* Botlar ve stratejiler: limits, usage meters, kill-switch state; start (bot.start with symbol/timeframe,
   strategy.start) and stop (bot.stop [+ close positions], strategy.stop) through the action registry and the shared
   two-step confirm dialog. Cards are keyed by unit name: a refresh updates figures and meters in place; the buttons
   are handled by one delegated listener that reads the newest unit data. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;
  var poller = null;
  var STATE = { running: ["badge-success", "activity", "Çalışıyor"], starting: ["badge-accent", "clock", "Başlatılıyor"],
    stopped: ["", "info", "Durdu"], killed: ["badge-danger", "shield", "Kill-switch"], failed: ["badge-danger", "alert", "Başlatılamadı"] };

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

  var units = {};
  function unitButton(u, kind, text, icon, cls) {
    var b = el("button", { class: "btn btn-sm" + (cls ? " " + cls : ""), type: "button", "data-unit": u.kind + ":" + u.name, "data-do": kind }, KUI.icon(icon), text);
    var id = { start: u.kind === "bot" ? "bot.start" : "strategy.start", stop: u.kind === "bot" ? "bot.stop" : "strategy.stop",
      stopclose: "bot.stop" }[kind];
    MT5A.gate(b, MT5A.get(id));
    if (kind === "stop" && u.state === "stopped") { b.setAttribute("aria-disabled", "true"); b.title = KUI.t("Zaten durdu."); }
    return b;
  }
  function actionsFor(u) {
    var running = u.state === "running" || u.state === "starting";
    var nodes = [];
    if (!running) nodes.push(unitButton(u, "start", "Başlat", "arrow-right", "btn-primary"));
    nodes.push(unitButton(u, "stop", "Durdur", "shield"));
    if (u.kind === "bot") nodes.push(unitButton(u, "stopclose", "Durdur + pozisyonları kapat", "x", "btn-danger"));
    return el("div", { class: "unit-actions" }, nodes);
  }
  function onClick(e) {
    var b = e.target.closest("button[data-unit]");
    if (!b) return;
    if (b.getAttribute("aria-disabled") === "true") { KUI.toast(b.title || KUI.t("Bu işlem şu an yapılamaz."), { kind: "info" }); return; }
    var u = units[b.getAttribute("data-unit")];
    if (!u) return;
    var what = b.getAttribute("data-do");
    if (what === "closepos") {
      MT5A.closeUnit(u.name, positionsByOwner[u.name] || [], { after: function () { if (poller) poller.refresh(); } });
      return;
    }
    var refresh = function () { if (poller) poller.refresh(); };
    if (what === "start" && u.kind === "bot") {
      MT5A.form({ title: MT5.fmt("{0} başlatılsın mı?", u.name), eyebrow: KUI.t("EA botu"), after: refresh,
        choices: [{ id: "bot.start", fixed: { name: u.name }, fields: ["symbol", "timeframe"],
          hints: { symbol: MT5.fmt("bot.yaml: {0}", (u.symbols || []).join(", ") || "—"), timeframe: MT5.fmt("bot.yaml: {0}", u.timeframe || "—") } }] });
    } else if (what === "start") {
      MT5A.run("strategy.start", { name: u.name }, { title: MT5.fmt("{0} başlatılsın mı?", u.name), after: refresh });
    } else if (u.kind === "bot") {
      MT5A.run("bot.stop", { name: u.name, close_positions: what === "stopclose" }, { title: MT5.fmt("{0} durdurulsun mu?", u.name), after: refresh });
    } else {
      MT5A.run("strategy.stop", { name: u.name }, { title: MT5.fmt("{0} durdurulsun mu?", u.name), after: refresh });
    }
  }

  function figure(label, value, cls) {
    return el("div", null, el("span", { text: label }), el("strong", { class: cls || null, text: value }));
  }

  /* stopped but still over its limit (e.g. after a restart): a clear danger block with the reason and a manual close
     through the confirm dialog (MT5A.closeUnit, one confirm per ticket); never anything automatic */
  function overLimit(u) {
    if (!u.breach && !u.stopped_over_limit) return null;
    var nodes = [MT5.chip("badge-danger", "alert", u.stopped_over_limit ? "Durduruldu ama sınır aşıldı" : "Sınır aşıldı"),
      el("span", { class: "small", text: KUI.t(u.breach || "") })];
    if (u.stopped_over_limit && u.positions > 0) {
      var b = el("button", { class: "btn btn-sm btn-danger", type: "button", "data-unit": u.kind + ":" + u.name, "data-do": "closepos" },
        KUI.icon("x"), "Pozisyonları kapat");
      MT5A.gate(b, MT5A.get("position.close"));
      nodes.push(b);
    }
    return el("div", { class: "callout callout-danger unit-over", role: "alert" }, el("div", { class: "stack-sm grow" }, nodes));
  }

  function card(u) {
    var st = STATE[u.state] || ["", "info", u.state];
    var lim = u.limits || {};
    var where = (u.symbols || []).join(", ") + " · " + (u.timeframe || "") + " · magic " + u.magic;
    var actions = actionsFor(u);
    return el("article", { class: "card unit-card", "data-state": u.state, "data-key": u.kind + ":" + u.name },
      el("div", { class: "card-head" },
        el("div", { class: "unit-title" },
          el("span", { class: "eyebrow", text: u.kind === "bot" ? "EA botu" : "Python stratejisi" }),
          el("h2", { text: u.name }),
          el("div", { class: "unit-meta" }, el("span", { text: where }), u.kind === "bot" ? el("span", { text: u.chart_open ? "grafik açık" : "grafik yok" }) : null,
            u.errors ? el("span", { class: "neg", text: MT5.fmt("{0} hata", u.errors) }) : null)),
        MT5.chip(st[0], st[1], st[2])),
      u.reason ? el("p", { class: "small " + (u.killed ? "neg" : "muted"), text: u.reason }) : null,
      overLimit(u),
      el("div", { class: "unit-figures" },
        figure("Pozisyon", String(u.positions)),
        figure("Açık K/Z", MT5.signed(u.floating), MT5.pnlClass(u.floating)),
        figure("Gerçekleşen", MT5.signed(u.realized_today), MT5.pnlClass(u.realized_today))),
      el("div", { class: "meters" },
        meter("Günlük zarar", u.usage.loss_pct, u.loss_limit ? MT5.money(Math.max(0, u.loss_today)) + " / " + MT5.money(u.loss_limit) + " (" + MT5.fmt("%{0}", MT5.num(lim.daily_loss_percent)) + ")" : KUI.t("bakiye bilinmiyor")),
        meter("Açık pozisyon", u.usage.positions_pct, u.positions + " / " + lim.max_positions),
        meter("En büyük lot", u.usage.lot_pct, MT5.lot(u.max_volume) + " / " + MT5.lot(lim.max_lot))),
      actions);
  }

  function render(d) {
    var c = d.ceiling;
    MT5.setText("c-lot", String(c.max_lot));
    MT5.setText("c-lot-foot", "bot başına azami lot");
    MT5.setText("c-pos", String(c.max_positions));
    MT5.setText("c-pos-foot", "bot başına açık pozisyon");
    MT5.setText("c-loss", MT5.fmt("%{0}", MT5.num(c.daily_loss_percent)));
    MT5.setText("c-loss-foot", "bakiyenin; aşılırsa kill-switch");
    $("#unit-errors").hidden = !d.errors.length;
    MT5.patch("#unit-error-list", d.errors.map(function (e) {
      return el("li", null, el("span", { class: "t-strong", text: e.bot || "?" }), el("span", { text: e.error }));
    }));

    units = {};
    d.units.forEach(function (u) { units[u.kind + ":" + u.name] = u; });
    var bs = MT5A.get("bot.start");
    var noteText = bs && !bs.available && d.units.some(function (u) { return u.kind === "bot"; }) ? MT5A.reason(bs) : "";
    $("#start-note").hidden = !noteText;
    MT5.setText("start-note-text", noteText || " ");
    if (!d.units.length) {
      MT5.patch("#units", [el("div", { class: "card span-2" }, el("div", { class: "empty" }, KUI.icon("tool"),
        el("strong", { text: "Bot veya strateji yok" }),
        el("span", { class: "small", text: "experts/<ad>/bot.yaml veya strategies/*.py ekleyin (docs/BOTS.md)." })))]);
      return;
    }
    MT5.patch("#units", d.units.map(card));
  }

  var positionsByOwner = {};
  function load() {
    return Promise.all([KUI.api("/units"), MT5A.load(), KUI.api("/trading").catch(function () { return null; })]).then(function (r) {
      positionsByOwner = {};
      ((r[2] && r[2].positions) || []).forEach(function (p) {
        var o = p.owner || {};
        if (o.kind === "bot" || o.kind === "strategy") (positionsByOwner[o.name] = positionsByOwner[o.name] || []).push(p);
      });
      render(r[0]);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    $("#units").addEventListener("click", onClick);
    poller = MT5.live(load, 5000);
  });
})();
