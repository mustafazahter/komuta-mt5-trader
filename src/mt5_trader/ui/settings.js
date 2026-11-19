/* Ayarlar: locked guards (read-only), bot ceilings, aliases, UI access; three safe editable preferences. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;
  var SOURCE = { ui: ["badge-accent", "panel"], env: ["", "ortam"], default: ["badge-outline", "varsayılan"] };
  var LABEL = { DEFAULT_SYMBOL: "Varsayılan sembol", DEFAULT_LOT: "Varsayılan lot", SYMBOL_ALIASES: "Takma adlar" };

  function fmt(v) { return v === true ? "açık" : v === false ? "kapalı" : v === null || v === undefined || v === "" ? "—" : String(v); }

  function prefRow(p) {
    var id = "pref-" + p.name;
    var input = el("input", { class: "input", id: id, name: p.name, value: fmt(p.value) === "—" ? "" : String(p.value),
      inputmode: p.type === "float" ? "decimal" : null, autocomplete: "off", spellcheck: "false" });
    var err = el("span", { class: "error-text", "data-error-for": p.name });
    var save = el("button", { class: "btn btn-primary", type: "submit" }, "Kaydet");
    var reset = el("button", { class: "btn btn-ghost", type: "button", title: "Ortam değerine dön" }, KUI.icon("refresh"), "Sıfırla");
    reset.disabled = p.source !== "ui";
    var src = SOURCE[p.source] || ["", p.source];
    var form = el("form", { class: "pref", novalidate: true },
      el("div", { class: "pref-head" }, el("label", { for: id, text: p.name }), el("span", { class: "badge " + src[0], text: src[1] })),
      el("div", { class: "input-group" }, input, save),
      el("div", { class: "row-between" }, el("span", { class: "hint", text: (LABEL[p.name] || "") + " · " + p.description }), reset),
      err);
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var value = p.type === "float" ? Number(String(input.value).replace(",", ".")) : input.value;
      KUI.setErrors(form, {});
      KUI.busy(save, KUI.api("/prefs/" + p.name, { method: "PUT", body: { value: value } }).then(function (r) {
        KUI.toast(p.name + " kaydedildi.", { kind: "success" });
        load();
        return r;
      }).catch(function (err2) { var m = {}; m[p.name] = err2.message; KUI.setErrors(form, m); }));
    });
    reset.addEventListener("click", function () {
      KUI.busy(reset, KUI.api("/prefs/" + p.name, { method: "DELETE" }).then(function () {
        KUI.toast(p.name + " ortam değerine döndü."); load();
      }).catch(KUI.errorToast));
    });
    return form;
  }

  function kvItem(name, value, note, locked) {
    return el("li", null, locked ? KUI.icon("lock", "muted") : null,
      el("div", { class: "grow" }, el("div", { class: "msg t-mono t-strong", text: name }), note ? el("div", { class: "small muted", text: note }) : null),
      el("span", { class: "value num", text: fmt(value) }));
  }

  function render(c) {
    var prefs = KUI.clear($("#prefs"));
    c.prefs.forEach(function (p) { prefs.appendChild(prefRow(p)); });
    var locked = KUI.clear($("#locked"));
    c.locked.forEach(function (x) { locked.appendChild(kvItem(x.name, x.value, x.note, true)); });
    var bl = KUI.clear($("#bot-limits"));
    c.bot_limits.forEach(function (x) { bl.appendChild(kvItem(x.name, x.value, x.note, true)); });
    var al = KUI.clear($("#aliases"));
    var keys = Object.keys(c.aliases || {});
    if (!keys.length) al.appendChild(MT5.emptyItem("Takma ad yok."));
    keys.forEach(function (k) { al.appendChild(kvItem(k.toLowerCase(), c.aliases[k])); });
    var ua = KUI.clear($("#ui-access"));
    ua.appendChild(kvItem("UI_AUTH", c.ui.auth, c.ui.auth === "komuta" ? "Komuta girişi + kimlik iletme" : c.ui.auth === "password" ? "parola + oturum çerezi" : ""));
    ua.appendChild(kvItem("UI_ALLOWED_HOSTS", (c.ui.allowed_hosts || []).join(", ") || "—", "kimlik jetonu aud kontrolü"));
    ua.appendChild(kvItem("UI_ALLOWED_EMAILS", c.ui.allowed_emails ? c.ui.allowed_emails + " adres" : "—", "boşsa Komuta'nın izin verdiği herkes"));
    var au = KUI.clear($("#audit"));
    if (!c.audit.length) au.appendChild(MT5.emptyItem("Henüz değişiklik yok."));
    c.audit.forEach(function (a) {
      au.appendChild(el("li", null, KUI.icon(a.action === "reset" ? "refresh" : "sliders", "muted"),
        el("div", { class: "grow" }, el("div", { class: "msg" }, el("span", { class: "t-mono t-strong", text: a.name }), " ",
          el("span", { class: "muted", text: fmt(a.old) + " → " + fmt(a.new) })), el("div", { class: "small muted", text: a.actor || "" })),
        el("span", { class: "meta", text: KUI.timeAgo(a.ts) })));
    });
  }

  function load() { return KUI.api("/config").then(render).catch(KUI.errorToast); }

  document.addEventListener("DOMContentLoaded", load);
})();
