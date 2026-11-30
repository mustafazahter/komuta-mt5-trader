/* Kurulum rehberi: live checklist (Telegram, MT5 account, EA build, Exness) + secret status (…last4 only). */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;
  var SOURCE = { ui: "panel", env: "ortam", generated: "otomatik üretildi", none: "yok" };
  var NOTES = { TELEGRAM_BOT_TOKEN: "BotFather token'ı", BRIDGE_TOKEN: "köprü / MCP Bearer anahtarı", EA_TOKEN: "EA ↔ çekirdek (yalnız konteyner içi)",
    HOOK_SECRET: "gelen webhook HMAC anahtarı", PASSWORD: "uzak ekran (noVNC) şifresi" };

  function item(ok, text, hint, i) {
    var state = ok === null ? "unknown" : ok ? "true" : "false";
    return el("li", { "data-ok": state, "data-key": String(i) },
      el("span", { class: "tick" }, KUI.icon(ok === null ? "info" : ok ? "check" : "x")),
      el("div", null, el("span", { text: text }), hint ? el("span", { class: "sub", text: hint }) : null));
  }

  function step(id, items) {
    var node = $("#" + id);
    MT5.patch(node.querySelector("[data-list]"), items.map(function (x, i) { return item(x[0], x[1], x[2], i); }));
    var known = items.filter(function (i) { return i[0] !== null; });
    var note = !known.length;  // nothing measurable: an informational step
    var done = note || known.every(function (i) { return i[0]; });
    MT5.patch(node.querySelector("[data-status]"), [note ? MT5.chip("badge-accent", "info", "Bilgi")
      : done ? MT5.chip("badge-success", "check", "Tamam") : MT5.chip("badge-outline", "clock", "Bekliyor")]);
    return !!done;
  }

  function render(s) {
    var t = s.telegram, m = s.mt5, b = s.ea_build;
    var done = 0;
    done += step("step-telegram", [
      [t.token_set, "Bot token'ı tanımlı", t.token_set ? "değer gösterilmez" : "TELEGRAM_BOT_TOKEN boş"],
      [t.running, "Bot çalışıyor", t.running ? null : "token girilince bot hemen başlar (Kurulum sihirbazı)"],
      [t.allowed_chats > 0, MT5.fmt("İzinli sohbet: {0}", t.allowed_chats), "ALLOWED_CHAT_IDS (botta /id)"]
    ]);
    done += step("step-mt5", [
      [m.ea_online, "EA çekirdeğe bağlı", m.ea_version ? MT5.fmt("sürüm {0}", m.ea_version) : "MT5 açık ve EA grafikte olmalı"],
      [m.account_known, "Hesap bilgisi geldi", m.server || null],
      [m.account_known ? m.trade_mode === "demo" || s.mode !== "demo" : null,
        MT5.fmt("Hesap türü {0} · mod {1}", m.trade_mode || "?", s.mode), s.mode === "demo" ? "demo modda DEMO hesap şart" : null],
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
    var bs = String(m.broker_servers || "auto"), bsOff = /^(0|off|no|false|none)$/i.test(bs),
      bsAuto = bs.toLowerCase() === "auto", bsBad = m.broker_servers_known === false;
    done += step("step-broker", [
      [bsBad ? false : (bsOff ? null : true), "BROKER_SERVERS=" + bs,
        bsBad ? "tanınmadı: auto, 0 ya da listedeki bir kurum adı (exness, xm, …) yazın"
          : bsOff ? "kapalı: kurumu MT5'te Dosya > Hesap Aç ile ara"
          : bsAuto ? (m.server ? "giriş sunucusundan kurum bulunursa listesi içe aktarılır" : "yalnız VNC'den gireceksen kurum adını yaz (ör. exness)")
          : "bu kurumun sunucu listesi içe aktarılır"],
      [m.server ? true : null, MT5.fmt("Giriş sunucusu: {0}", m.server || "henüz yok"), m.server ? null : "hesaba girince görünür"],
      [null, MT5.fmt("Varsayılan sembol: {0}", m.default_symbol), "kuruma göre son ek alabilir (ör. XAUUSDm)"]
    ]);
    MT5.patch("#setup-progress", [MT5.chip(done === 4 ? "badge-success" : "badge-outline", done === 4 ? "check" : "list", MT5.fmt("{0} / {1} adım tamam", done, 4))]);

    MT5.patch("#secrets", s.secrets.map(function (x) {
      return el("li", { "data-key": x.name }, KUI.icon(x.set ? "lock" : "key", x.set ? "muted" : "neg"),
        el("div", { class: "grow" }, el("div", { class: "msg t-mono t-strong", text: x.name }), el("div", { class: "small muted", text: NOTES[x.name] || "" })),
        x.set ? MT5.chip("", "lock", x.preview || "tanımlı") : MT5.chip("badge-danger", "alert", "tanımsız"),
        el("span", { class: "meta hide-mobile", text: SOURCE[x.source] || x.source }));
    }));
  }

  function load() { return KUI.api("/setup").then(render); }

  document.addEventListener("DOMContentLoaded", function () { MT5.live(load, 5000); });
})();
