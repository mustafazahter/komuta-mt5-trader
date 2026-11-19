/* mt5-trader admin UI — shared helpers (window.MT5). Text always via textContent (KUI.el). */
(function () {
  "use strict";
  var el = KUI.el;

  var MODES = {
    dry: { label: "Dry", note: "Emirler kaydedilir, MT5'e gönderilmez. Güvenli deneme modu." },
    demo: { label: "Demo", note: "Yalnız DEMO hesapta işlem yapılır; gerçek hesapta her işlem reddedilir." },
    live: { label: "Live", note: "GERÇEK para. LIVE_ACK verildi; her işlem yine onay ister." },
    locked: { label: "Kilitli", note: "MODE=live ama LIVE_ACK yok ya da MODE geçersiz: işlem kapalı." }
  };

  function money(n, cur) {
    if (n === null || n === undefined || isNaN(n)) return "—";
    var s = Number(n).toLocaleString("tr-TR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return cur ? s + " " + cur : s;
  }
  function signed(n, cur) {
    if (n === null || n === undefined || isNaN(n)) return "—";
    return (n > 0 ? "+" : n < 0 ? "−" : "") + money(Math.abs(n), cur);
  }
  function pnlClass(n) { return n > 0 ? "pos" : n < 0 ? "neg" : ""; }
  function price(n) {
    if (n === null || n === undefined || isNaN(n) || n === 0) return "—";
    return Number(n).toLocaleString("tr-TR", { maximumFractionDigits: 5 });
  }
  function lot(n) { return n === null || n === undefined ? "—" : Number(n).toLocaleString("tr-TR", { maximumFractionDigits: 2 }); }
  function clock(ts) {
    if (!ts) return "—";
    var d = new Date(ts * 1000);
    return d.toLocaleTimeString("tr-TR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }
  function ago(sec) {
    if (sec === null || sec === undefined) return "hiç";
    if (sec < 1) return "az önce";
    if (sec < 60) return Math.round(sec) + " sn önce";
    return KUI.duration(sec) + " önce";
  }

  function owner(o) {
    o = o || { kind: "other", name: "?" };
    var icon = { manual: "user", bot: "tool", strategy: "activity", other: "info" }[o.kind] || "info";
    var title = { manual: "Elle / köprü (EA_MAGIC)", bot: "EA botu", strategy: "Python stratejisi", other: "Bilinmeyen magic" }[o.kind];
    return el("span", { class: "badge owner owner-" + o.kind, title: title }, KUI.icon(icon), o.name);
  }
  function sideCell(type) {
    var t = String(type || "");
    var buy = t.indexOf("buy") === 0;
    var label = { buy: "Alış", sell: "Satış", buy_limit: "Alış limit", sell_limit: "Satış limit",
      buy_stop: "Alış stop", sell_stop: "Satış stop" }[t] || t;
    return el("span", { class: buy ? "side-buy" : "side-sell" }, label);
  }
  function td(label, content, cls) {
    return el("td", { "data-label": label, class: cls || null }, content);
  }
  function emptyRow(cols, title, text, icon) {
    return el("tr", { class: "empty-row" }, el("td", { colspan: String(cols) },
      el("div", { class: "empty" }, KUI.icon(icon || "check"), el("strong", { text: title }), el("span", { class: "small", text: text }))));
  }
  function emptyItem(text) {
    return el("li", null, el("span", { class: "muted small", text: text }));
  }

  /* Two-step risk-reducing action: POST -> tool preview -> confirm modal -> POST with confirm_id. */
  function action(path, opts) {
    opts = opts || {};
    return KUI.api(path, { method: "POST", body: {} }).then(function (first) {
      if (!first.needs_confirmation) return first;
      var preview = typeof first.preview === "string" ? first.preview : JSON.stringify(first.preview);
      return KUI.confirm({ title: opts.title || "Onaylıyor musunuz?", body: preview + "\n\nÇekirdek korumaları (mod, hesap, kill-switch) yine uygulanır.",
        confirmText: opts.confirmText || "Onayla", cancelText: "Vazgeç", danger: true })
        .then(function (yes) {
          if (!yes) { KUI.toast("Vazgeçildi; hiçbir şey gönderilmedi."); return null; }
          return KUI.api(path, { method: "POST", body: { confirm_id: first.confirm_id } }).then(function (res) {
            var r = res.result || {};
            var status = r.status || (r.stopped && r.stopped.status) || (r.strategy ? "stopped" : "");
            var msg = status === "dry" ? "DRY: kaydedildi, MT5'e gönderilmedi." :
              status === "pending" ? "Gönderildi; EA yanıtı bekleniyor." :
              status === "done" ? "EA onayladı." : (opts.done || "Tamam.");
            KUI.toast(msg, { kind: "success" });
            return res;
          });
        });
    }).catch(function (err) { KUI.errorToast(err); return null; });
  }

  /* Topbar: mode pill + EA pill, refreshed with the overview. Pages can subscribe. */
  var listeners = [];
  var last = null;
  function applyShell(o) {
    var m = o.mode.effective;
    KUI.$all("[data-mode-pill]").forEach(function (p) {
      p.setAttribute("data-mode", m);
      p.textContent = (MODES[m] || { label: m }).label;
      p.title = "İşlem modu: " + (MODES[m] || { note: m }).note;
    });
    KUI.$all("[data-ea-pill]").forEach(function (p) {
      var dot = p.querySelector(".dot");
      dot.className = "dot " + (o.ea.online ? "dot-success dot-live" : "dot-danger");
      p.querySelector("span:last-child").textContent = o.ea.online ? "EA bağlı" : (o.ea.never_seen ? "EA yok" : "EA sessiz");
    });
  }
  function refreshShell() {
    return KUI.api("/overview").then(function (o) {
      last = o;
      applyShell(o);
      listeners.forEach(function (fn) { try { fn(o); } catch (e) { console.error(e); } });
      return o;
    });
  }
  function onOverview(fn) { listeners.push(fn); if (last) fn(last); }

  document.addEventListener("DOMContentLoaded", function () {
    KUI.loadMe().catch(function () {});
    var page = document.body.getAttribute("data-page");
    KUI.$all(".subnav a").forEach(function (a) {
      if (a.getAttribute("href") === "/ui/" + page) a.setAttribute("aria-current", "page");
    });
    if (page === "kurulum.html" || page === "gunluk.html") {
      KUI.$all('.bottombar a[data-group="settings"]').forEach(function (a) { a.setAttribute("aria-current", "page"); });
    }
    KUI.poll(refreshShell, 4000, { onError: function () {} });
  });

  window.MT5 = {
    MODES: MODES, money: money, signed: signed, pnlClass: pnlClass, price: price, lot: lot, clock: clock, ago: ago,
    owner: owner, sideCell: sideCell, td: td, emptyRow: emptyRow, emptyItem: emptyItem, action: action,
    onOverview: onOverview, refreshShell: refreshShell
  };
})();
