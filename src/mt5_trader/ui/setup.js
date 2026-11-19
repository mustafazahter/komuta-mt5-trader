/* Kurulum rehberi: live checklist (Telegram, MT5 account, EA build, Exness) + secret status (…last4 only). */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;
  var SOURCE = { ui: "panel", env: "ortam", generated: "otomatik üretildi", none: "yok" };
  var NOTES = { TELEGRAM_BOT_TOKEN: "BotFather token'ı", BRIDGE_TOKEN: "köprü / MCP Bearer anahtarı", EA_TOKEN: "EA ↔ çekirdek (yalnız konteyner içi)",
    HOOK_SECRET: "gelen webhook HMAC anahtarı", PASSWORD: "uzak ekran (noVNC) şifresi" };

  function item(ok, text, hint) {
    var state = ok === null ? "unknown" : ok ? "true" : "false";
    return el("li", { "data-ok": state },
      el("span", { class: "tick" }, KUI.icon(ok === null ? "info" : ok ? "check" : "x")),
      el("div", null, el("span", { text: text }), hint ? el("span", { class: "sub", text: hint }) : null));
  }

  function step(id, items) {
    var node = $("#" + id);
    var list = KUI.clear(node.querySelector("[data-list]"));
    items.forEach(function (i) { list.appendChild(item(i[0], i[1], i[2])); });
    var known = items.filter(function (i) { return i[0] !== null; });
    var note = !known.length;  // nothing measurable: an informational step
    var done = note || known.every(function (i) { return i[0]; });
    var badge = node.querySelector("[data-status]");
    badge.className = "badge " + (note ? "badge-accent" : done ? "badge-success" : "badge-outline");
    badge.textContent = note ? "Bilgi" : done ? "Tamam" : "Bekliyor";
    return !!done;
  }

  function render(s) {
    var t = s.telegram, m = s.mt5, b = s.ea_build;
    var done = 0;
    done += step("step-telegram", [
      [t.token_set, "Bot token'ı tanımlı", t.token_set ? "değer gösterilmez" : "TELEGRAM_BOT_TOKEN boş"],
      [t.running, "Bot çalışıyor", t.running ? null : "token verip servisi yeniden başlatın"],
      [t.allowed_chats > 0, "İzinli sohbet: " + t.allowed_chats, "ALLOWED_CHAT_IDS (botta /id)"]
    ]);
    done += step("step-mt5", [
      [m.ea_online, "EA çekirdeğe bağlı", m.ea_version ? "sürüm " + m.ea_version : "MT5 açık ve EA grafikte olmalı"],
      [m.account_known, "Hesap bilgisi geldi", m.server || null],
      [m.account_known ? m.trade_mode === "demo" || s.mode !== "demo" : null,
        "Hesap türü " + (m.trade_mode || "?") + " / mod " + s.mode, s.mode === "demo" ? "demo modda DEMO hesap şart" : null],
      [m.terminal_trade_allowed === undefined || m.terminal_trade_allowed === null ? null : !!m.terminal_trade_allowed,
        "Algo Trading (AutoTrading) açık", "MQL5 bunu programatik açamaz"]
    ]);
    done += step("step-ea", [
      [b.mt5_installed || null, "MetaTrader 5 kurulu", b.mt5_installed ? null : "konteyner dışında okunamaz"],
      [b.source_copied || null, "KomutaBridgeEA.mq5 kopyalandı", null],
      [b.log_found ? b.compile_ok : null, "Derleme sonucu", b.result || "log bulunamadı: konteyner günlüğünde [komuta-ea] satırlarına bakın"],
      [b.compiled ? b.fresh : null, ".ex5 güncel", null],
      [m.ea_online, "EA grafikte çalışıyor (senkron var)", null]
    ]);
    done += step("step-exness", [
      [m.exness_servers ? true : null, "EXNESS_SERVERS=" + (m.exness_servers ? "1" : "0"), m.exness_servers ? "sunucu listesi içe aktarılır" : "Exness değilse sorun değil"],
      [null, "Varsayılan sembol: " + m.default_symbol, "Exness'te genelde son ekli (XAUUSDm)"]
    ]);
    var prog = $("#setup-progress");
    prog.textContent = done + " / 4 adım tamam";
    prog.className = "badge " + (done === 4 ? "badge-success" : "badge-outline");

    var list = KUI.clear($("#secrets"));
    s.secrets.forEach(function (x) {
      list.appendChild(el("li", null, KUI.icon(x.set ? "lock" : "key", x.set ? "muted" : "neg"),
        el("div", { class: "grow" }, el("div", { class: "msg t-mono t-strong", text: x.name }), el("div", { class: "small muted", text: NOTES[x.name] || "" })),
        el("span", { class: "badge " + (x.set ? "" : "badge-danger") }, x.set ? (x.preview || "tanımlı") : "tanımsız"),
        el("span", { class: "meta hide-mobile", text: SOURCE[x.source] || x.source })));
    });
  }

  function load() { return KUI.api("/setup").then(render); }

  document.addEventListener("DOMContentLoaded", function () { KUI.poll(load, 5000, { onError: KUI.errorToast }); });
})();
