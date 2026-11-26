/* Ayarlar: locked guards (read-only), bot ceilings, aliases, UI access; three safe editable preferences. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;
  var SOURCE = { ui: ["badge-accent", "panel", "user"], env: ["", "ortam", "sliders"], default: ["badge-outline", "varsayılan", "info"] };
  var LABEL = { DEFAULT_SYMBOL: "Varsayılan sembol", DEFAULT_LOT: "Varsayılan lot", SYMBOL_ALIASES: "Takma adlar" };

  var PH = { DEFAULT_SYMBOL: "örn. XAUUSD", DEFAULT_LOT: "örn. 0,10", SYMBOL_ALIASES: "örn. altin=XAUUSD,gold=XAUUSD" };

  function fmt(v) { return v === true ? "açık" : v === false ? "kapalı" : v === null || v === undefined || v === "" ? "—" : String(v); }

  function prefRow(p) {
    var id = "pref-" + p.name;
    var input = el("input", { class: "input", id: id, name: p.name, value: fmt(p.value) === "—" ? "" : String(p.value),
      inputmode: p.type === "float" ? "decimal" : null, autocomplete: "off", spellcheck: "false",
      placeholder: KUI.t(PH[p.name] || "Değer girin") });
    var err = el("span", { class: "error-text", "data-error-for": p.name, "aria-live": "polite" });
    var save = el("button", { class: "btn btn-primary", type: "submit" }, "Kaydet");
    var reset = el("button", { class: "btn btn-ghost", type: "button", title: "Ortam değerine dön" }, KUI.icon("refresh"), "Sıfırla");
    reset.disabled = p.source !== "ui";
    var src = SOURCE[p.source] || ["", p.source, "info"];
    var form = el("form", { class: "pref", novalidate: true, "data-key": p.name },
      el("div", { class: "pref-head" }, el("label", { for: id, text: p.name }), MT5.chip(src[0], src[2], src[1])),
      el("div", { class: "input-group" }, input, save),
      el("div", { class: "row-between" }, el("span", { class: "hint", text: KUI.t(LABEL[p.name] || "") + " · " + KUI.t(p.description) }), reset),
      err);
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var value = p.type === "float" ? Number(String(input.value).replace(",", ".")) : input.value;
      KUI.setErrors(form, {});
      KUI.busy(save, KUI.api("/prefs/" + p.name, { method: "PUT", body: { value: value } }).then(function (r) {
        KUI.toast(MT5.fmt("{0} kaydedildi.", p.name), { kind: "success" });
        reload();
        return r;
      }).catch(function (err2) { var m = {}; m[p.name] = MT5.errorText(err2); KUI.setErrors(form, m); }));
    });
    reset.addEventListener("click", function () {
      KUI.busy(reset, KUI.api("/prefs/" + p.name, { method: "DELETE" }).then(function () {
        KUI.toast(MT5.fmt("{0} ortam değerine döndü.", p.name)); reload();
      }).catch(MT5.errorToast));
    });
    return form;
  }

  function kvItem(name, value, note, locked) {
    var v = fmt(value);
    return el("li", { "data-key": name }, locked ? KUI.icon("lock", "muted") : null,
      el("div", { class: "grow" }, el("div", { class: "msg t-mono t-strong", text: name }), note ? el("div", { class: "small muted", text: note }) : null),
      el("span", { class: "value num", text: v, title: v.length > 24 ? v : null }));
  }

  function render(c) {
    MT5.patch("#prefs", c.prefs.map(prefRow));
    MT5.patch("#locked", c.locked.map(function (x) { return kvItem(x.name, x.value, x.note, true); }));
    MT5.patch("#bot-limits", c.bot_limits.map(function (x) { return kvItem(x.name, x.value, x.note, true); }));
    var keys = Object.keys(c.aliases || {});
    MT5.patch("#aliases", !keys.length ? [MT5.emptyItem("Takma ad yok.", "key")] : keys.map(function (k) { return kvItem(k.toLowerCase(), c.aliases[k]); }));
    MT5.patch("#ui-access", [
      kvItem("UI_AUTH", c.ui.auth, c.ui.auth === "komuta" ? "Komuta girişi + kimlik iletme" : c.ui.auth === "password" ? "parola + oturum çerezi" : ""),
      kvItem("UI_ALLOWED_HOSTS", (c.ui.allowed_hosts || []).join(", ") || "—", "kimlik jetonu aud kontrolü"),
      kvItem("UI_ALLOWED_EMAILS", c.ui.allowed_emails ? MT5.fmt("{0} adres", c.ui.allowed_emails) : "—", "boşsa Komuta'nın izin verdiği herkes")]);
    MT5.patch("#audit", !c.audit.length ? [MT5.emptyItem("Henüz değişiklik yok.", "clock")] : c.audit.map(function (a) {
      return el("li", { "data-key": String(a.ts) + a.name }, KUI.icon(a.action === "reset" ? "refresh" : "sliders", "muted"),
        el("div", { class: "grow" }, el("div", { class: "msg" }, el("span", { class: "t-mono t-strong", text: a.name }), " ",
          el("span", { class: "muted", text: fmt(a.old) + " → " + fmt(a.new) })), el("div", { class: "small muted", text: a.actor || "" })),
        el("span", { class: "meta", text: MT5.timeAgo(a.ts) }));
    }));
  }

  /* one-shot (no polling: a refresh must not fight with what the user is typing); reload after a save */
  var loader = null;
  function load() { return KUI.api("/config").then(render); }
  function reload() { if (loader) loader.refresh(); }

  document.addEventListener("DOMContentLoaded", function () { loader = MT5.live(load, 0, { once: true }); });
})();
