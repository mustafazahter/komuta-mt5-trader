/* mt5-trader admin UI — panel actions (window.MT5A): everything the Telegram bot can do, through the server's fixed
   action registry (GET /ui/api/actions) and ONE shared two-step confirm dialog.

   - forms are built from the registry's params schema (type, required, min/max, choices come from the server;
     no limit is duplicated here);
   - step 1: POST /actions/{id} {params} -> the core tool's own preview + a single-use 60 s confirm_id
     (read actions return {result} at once and change nothing);
   - step 2: the dialog shows the preview, the parameters, a countdown ring and, in live mode for money actions,
     the exact phrase to type (the confirm button unlocks only on a match; the server still decides);
     POST /actions/{id}/confirm {confirm_id, typed?, params} runs it exactly once;
   - every error code maps to a clear message (MT5.errorText); 504 outcome_unknown says "do not retry blindly,
     check positions"; data is refreshed after any outcome (opts.after) and a toast reports the result.
   Accessible modal: <dialog> + focus trap + ESC, bottom sheet on phones, double-submit protection. */
(function () {
  "use strict";
  var el = KUI.el, t = KUI.t;

  // ------------------------------------------------------------------ registry
  var registry = null, regPromise = null, regAt = 0, regListeners = [];
  function load(force) {
    if (!force && regPromise && Date.now() - regAt < 8000) return regPromise;
    regAt = Date.now();
    regPromise = KUI.api("/actions").then(function (r) {
      registry = r;
      regListeners.forEach(function (fn) { try { fn(r); } catch (e) { console.error(e); } });
      return r;
    }, function (e) { regPromise = null; throw e; });
    return regPromise;
  }
  function get(id) {
    if (!registry) return null;
    for (var i = 0; i < registry.actions.length; i++) if (registry.actions[i].id === id) return registry.actions[i];
    return null;
  }
  function has(id) { return !!get(id); }
  function onRegistry(fn) { regListeners.push(fn); if (registry) fn(registry); }
  function label(a) { return a ? MT5.k(a.label_key, a.label) : ""; }
  function param(a, name) {
    var ps = (a && a.params) || [];
    for (var i = 0; i < ps.length; i++) if (ps[i].name === name) return ps[i];
    return null;
  }
  /* unavailable action: why (code-mapped message, else the server reason in the active language) */
  function reason(a) {
    if (!a) return t("Bu işlem sunucuda yok.");
    if (a.available) return "";
    return MT5.errorText({ code: a.unavailable_code, message: a.unavailable_reason || "", status: 409 });
  }
  /* a button that runs an action: aria-disabled (still focusable) + the reason as tooltip when unavailable */
  function gate(btn, a) {
    var off = !a || !a.available;
    btn.setAttribute("aria-disabled", off ? "true" : "false");
    btn.title = off ? reason(a) : "";
    return off;
  }

  var CHOICES = { auto: "Otomatik", market: "Piyasa", limit: "Limit", stop: "Stop", dry: "Dry", demo: "Demo", live: "Live" };

  // ------------------------------------------------------------------ schema-driven fields
  var uid = 0;
  function nextId(p) { uid += 1; return "act-" + p + "-" + uid; }
  function parseNum(v, isInt) {
    var s = String(v).trim().replace(/\s/g, "");
    if (/^-?\d+,\d+$/.test(s)) s = s.replace(",", ".");
    var n = Number(s);
    if (!isFinite(n) || s === "") return v;          // let the server answer with its own message
    if (isInt && Math.floor(n) !== n) return v;
    return n;
  }
  function rangeHint(p) {
    if (p.min === null && p.max === null) return "";
    if (p.max !== null && p.max >= 1000000) return "";     // prices: the server's typo guard (±50 % of market) explains itself
    if (p.min !== null && p.max !== null) return MT5.num(p.min, 5) + " – " + MT5.num(p.max, 5);
    return p.min !== null ? "≥ " + MT5.num(p.min, 5) : "≤ " + MT5.num(p.max, 5);
  }
  /* the grey example inside an empty box (placeholder): a typical value or what an empty box means. Turkish source text,
     translated like every other string (the English dictionary also turns the decimal comma into a point). */
  var PLACEHOLDERS = {
    symbol: "örn. XAUUSD", volume: "örn. 0,10", price: "Piyasa fiyatı", sl: "İsteğe bağlı", tp: "İsteğe bağlı",
    risk_percent: "örn. 1", ticket: "örn. 123456789", percent: "100", buffer_points: "0"
  };
  function placeholderFor(p) {
    if (PLACEHOLDERS[p.name]) {
      if (p.name === "sl" && p.required) return t("Zorunlu");
      if (p.name === "price" && /Giriş/.test(p.label || "")) return t("Piyasa fiyatı");
      return t(PLACEHOLDERS[p.name]);
    }
    return t(p.required ? "Zorunlu" : "İsteğe bağlı");
  }
  /* field(p, value, extraHint) -> {node, input, name, get(), set(v), error(msg)} */
  function field(p, value, extraHint) {
    var id = nextId(p.name), input, node;
    var err = el("span", { class: "error-text", id: id + "-err", "aria-live": "polite" });
    var hintText = [extraHint ? t(extraHint) : "", rangeHint(p)].filter(Boolean).join(" · ");
    var hint = hintText ? el("span", { class: "hint", id: id + "-hint", text: hintText }) : null;
    if (p.type === "bool") {
      input = el("input", { type: "checkbox", class: "switch", id: id, name: p.name });
      input.checked = value === undefined ? !!p.default : !!value;
      node = el("div", { class: "field act-field act-bool" }, el("div", { class: "row" }, input, el("label", { for: id, text: p.label })), hint, err);
    } else if (p.type === "choice") {
      input = el("select", { class: "select", id: id, name: p.name });
      if (!p.required) input.appendChild(el("option", { value: "", text: p.default ? "" : "—" }));
      (p.choices || []).forEach(function (c) { input.appendChild(el("option", { value: String(c), text: CHOICES[c] || String(c) })); });
      var v0 = value !== undefined && value !== null ? value : p.default;
      if (v0 !== undefined && v0 !== null) input.value = String(v0);
      if (!p.required && p.default && input.firstChild && input.firstChild.value === "") input.removeChild(input.firstChild);
      node = el("div", { class: "field act-field" }, el("label", { for: id, text: p.label }), input, hint, err);
    } else {
      var numeric = p.type === "int" || p.type === "float";
      input = el("input", { class: "input", id: id, name: p.name, type: "text", autocomplete: "off", spellcheck: "false",
        inputmode: p.type === "int" ? "numeric" : p.type === "float" ? "decimal" : null,
        autocapitalize: p.name === "symbol" ? "characters" : null, required: p.required ? true : null,
        placeholder: placeholderFor(p) });
      if (value !== undefined && value !== null && value !== "") input.value = numeric ? String(value) : String(value);
      node = el("div", { class: "field act-field" }, el("label", { for: id }, p.label, p.required ? el("span", { class: "req", "aria-hidden": "true", text: " *" }) : null), input, hint, err);
    }
    if (hint) input.setAttribute("aria-describedby", id + "-hint " + id + "-err");
    else input.setAttribute("aria-describedby", id + "-err");
    return {
      node: node, input: input, name: p.name, param: p,
      get: function () {
        if (p.type === "bool") return input.checked;
        var v = input.value;
        if (v === "" || v === null) return undefined;
        if (p.type === "int" || p.type === "float") return parseNum(v, p.type === "int");
        return String(v).trim();
      },
      set: function (v) { if (p.type === "bool") input.checked = !!v; else input.value = v === undefined || v === null ? "" : String(v); },
      error: function (msg) {
        err.textContent = msg || "";
        if (msg) input.setAttribute("aria-invalid", "true"); else input.removeAttribute("aria-invalid");
      }
    };
  }
  /* an error from step 1 lands on the field it names ("Lot: …" -> the volume field), else in the general slot */
  function placeError(fields, general, err) {
    fields.forEach(function (f) { f.error(""); });
    var text = MT5.errorText(err);
    var raw = String((err && err.message) || "");
    var m = /^([^:]{1,40}):/.exec(raw);
    var hit = null;
    if (m) {
      fields.forEach(function (f) {
        if (hit) return;
        var lbl = f.param.label;
        if (lbl === m[1] || m[1].toUpperCase() === f.name.toUpperCase()) hit = f;
      });
    }
    if (!hit && /^(SL|TP|PRICE)\s/.test(raw)) {
      var nm = raw.split(" ")[0].toLowerCase();
      fields.forEach(function (f) { if (!hit && f.name === nm) hit = f; });
    }
    if (hit) { hit.error(text); general.textContent = ""; hit.input.focus(); }
    else { general.textContent = text; }
  }

  // ------------------------------------------------------------------ the dialog shell
  function svg(tag, attrs) {
    var n = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.keys(attrs || {}).forEach(function (a) { n.setAttribute(a, attrs[a]); });
    return n;
  }
  function focusables(root) {
    return KUI.$all("button, [href], input, select, textarea, [tabindex]:not([tabindex='-1'])", root).filter(function (n) {
      return !n.disabled && n.offsetParent !== null;
    });
  }
  function dialogShell(titleText, eyebrow) {
    var titleId = nextId("title"), bodyId = nextId("body");
    var x = el("button", { class: "btn btn-ghost btn-icon act-x", type: "button", "aria-label": "Kapat" }, KUI.icon("x"));
    var title = el("h2", { id: titleId, text: titleText });
    var eye = el("span", { class: "eyebrow act-eyebrow", text: eyebrow || "" });
    var badges = el("div", { class: "row act-badges" });
    var body = el("div", { class: "act-body", id: bodyId });
    var foot = el("div", { class: "act-foot" });
    var node = el("dialog", { class: "modal act-modal", "aria-labelledby": titleId, "aria-describedby": bodyId },
      el("div", { class: "act-head" }, el("div", { class: "act-title" }, eye, title, badges), x), body, foot);
    var d = { node: node, body: body, foot: foot, title: title, eyebrow: eye, badges: badges, locked: false, onclose: null, closed: false };
    d.close = function () {
      if (d.closed) return;
      d.closed = true;
      if (node.open) node.close();
      node.remove();
      document.documentElement.classList.remove("act-open");
      if (d.returnFocus && d.returnFocus.focus && document.contains(d.returnFocus)) d.returnFocus.focus();
      if (d.onclose) d.onclose();
    };
    x.addEventListener("click", function () { if (!d.locked) d.close(); });
    node.addEventListener("cancel", function (e) { e.preventDefault(); if (!d.locked) d.close(); });
    node.addEventListener("click", function (e) { if (e.target === node && !d.locked) d.close(); });
    node.addEventListener("keydown", function (e) {     // keep Tab inside the dialog
      if (e.key !== "Tab") return;
      var f = focusables(node);
      if (!f.length) return;
      var first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    });
    d.open = function () {
      d.returnFocus = document.activeElement;
      document.body.appendChild(node);
      document.documentElement.classList.add("act-open");
      if (typeof node.showModal === "function") node.showModal(); else node.setAttribute("open", "");
    };
    d.setBody = function (nodes) { KUI.clear(body); [].concat(nodes).forEach(function (n) { if (n) body.appendChild(n); }); body.scrollTop = 0; };
    d.setFoot = function (nodes) { KUI.clear(foot); [].concat(nodes).forEach(function (n) { if (n) foot.appendChild(n); }); };
    d.setBadges = function (nodes) { KUI.clear(badges); [].concat(nodes).forEach(function (n) { if (n) badges.appendChild(n); }); };
    d.focusFirst = function (sel) {
      var n = sel ? node.querySelector(sel) : null;
      if (!n) n = focusables(body)[0] || focusables(foot)[0];
      if (n) n.focus();
    };
    return d;
  }
  function loadingBody() {
    return el("div", { class: "act-loading", "aria-hidden": "true" },
      el("span", { class: "skeleton sk sk-l" }), el("span", { class: "skeleton sk sk-m" }), el("span", { class: "skeleton sk sk-l sk-thin" }),
      el("span", { class: "skeleton sk sk-input" }));
  }
  function modeBadges(pv, risk, id) {
    var out = [];
    if (id === "mode.set") out.push(MT5.chip("badge-danger", "alert", "MOD DEĞİŞİKLİĞİ"));
    else if (risk === "money") out.push(MT5.chip("badge-danger", "alert", "PARA · emir/risk açar"));
    else if (risk === "low") out.push(MT5.chip("badge-outline", "shield", "Riski azaltır"));
    else if (risk === "read") out.push(MT5.chip("badge-outline", "info", "Yalnız okur"));
    var m = pv && pv.mode;
    if (m === "live") out.push(MT5.chip("badge-danger", "alert", "CANLI · gerçek para"));
    else if (m === "demo") out.push(MT5.chip("badge-accent", "shield", "DEMO"));
    else if (m === "dry") out.push(MT5.chip("badge-outline", "info", "DRY · MT5'e gönderilmez"));
    else if (m === "locked") out.push(MT5.chip("badge-danger", "lock", "Kilitli"));
    return out;
  }
  /* the core's preview text is "Türkçe / English" pairs per line: in English keep the English half */
  function previewText(text) {
    text = String(text || "");
    if (!MT5.en()) return text;
    var rules = window.MT5_PREVIEW_RULES || [];
    return text.split("\n").map(function (line) {
      rules.forEach(function (r) { line = line.replace(new RegExp(r[0], "g"), r[1]); });
      // generic: "Türkçe / English" -> "English" (the Turkish half runs from a delimiter up to " / ")
      return line.replace(/(^|: |· |— |\()([^:·—()\/]*?) \/ /g, "$1");
    }).join("\n");
  }
  /* mode.set: units to stop and the REAL-account warning are rendered as their own blocks, so their preview lines go */
  function modeChangeText(pv) {
    var mc = pv && pv.mode_change;
    var text = String((pv && pv.text) || "");
    if (!mc) return text;
    var warn = mc.real_account_warning || "", pend = mc.pending_orders_warning || "";
    var drop = ["Durdurulacak birimler"];
    if (mc.account_switch) drop = drop.concat(["HESAP DEĞİŞİMİ", "Ayrılan hesap", "⚠️ Açık pozisyon/emir onayı", "Canlı mod ancak canlı hesap"]);
    if (mc.account_note) drop = drop.concat(["Hesap profili yok", "MT5 yeniden başlatılamıyor", "MT5 hâlâ diğer hesaba girebilir"]);
    return text.split("\n").filter(function (line) {
      for (var i = 0; i < drop.length; i++) if (line.indexOf(drop[i]) === 0) return false;
      return !(warn && line === warn) && !(pend && line === pend);
    }).join("\n");
  }
  function modeChangeParts(pv) {
    var mc = pv && pv.mode_change, out = [];
    if (!mc) return out;
    var units = mc.units_to_stop || [];
    if (units.length) {
      out.push(el("div", { class: "act-units" },
        el("strong", { class: "label", text: "Durdurulacak birimler" }),
        el("ul", { class: "act-unit-list" }, units.map(function (n) {
          var obj = n && typeof n === "object", cnt = obj ? Number(n.pending_orders) || 0 : 0;
          return el("li", { class: "t-mono" }, KUI.icon("shield", "muted"), el("span", { text: String(obj ? n.name : n) }),
            cnt ? el("span", { class: "badge badge-outline", text: cnt + " " + t("bekleyen emir") }) : null);
        })),
        el("span", { class: "hint", text: "Pozisyonları kapanmaz; yeniden başlatma onay ister." })));
    }
    if (mc.account_switch) {
      var sw = mc.account_switch, op = sw.open_positions || {};
      out.push(el("div", { class: "act-switch-block" },
        el("strong", { class: "label" }, KUI.icon("refresh"), " ", t("Hesap değişimi")),
        el("p", { class: "act-switch-route" }, el("span", { class: "badge badge-outline", text: profileLabel(sw.from) }), " → ",
          el("span", { class: "badge badge-accent", text: profileLabel(sw.to) })),
        el("span", { class: "hint", text: "MT5 yeniden başlar; önce birimler durdurulur. Yaklaşık 1-3 dakika bağlantı olmaz." }),
        sw.timeout_min ? el("span", { class: "hint", text: MT5.fmt("Hesap {0} dk içinde bağlanmazsa geçiş iptal edilir.", MT5.num(sw.timeout_min, 1)) }) : null,
        op.known === false ? el("span", { class: "small", text: "Ayrılan hesaptaki pozisyonlar bilinmiyor (EA bağlı değil ya da hesap türü bilinmiyor)." })
          : op.count || op.orders ? el("span", { class: "small", text: MT5.fmt("Ayrılan hesapta {0} açık pozisyon, {1} bekleyen emir.", op.count || 0, op.orders || 0) }) : null));
    }
    if (mc.account_note) {
      var warnNote = !!mc.cancel_pending;     // cancelling a pending switch: MT5 may still log into the other account
      out.push(el("div", { class: "callout" + (warnNote ? " callout-danger" : ""), role: warnNote ? "alert" : null }, KUI.icon(warnNote ? "alert" : "info"),
        el("span", { text: MT5.k(mc.account_note, ACCOUNT_NOTES[mc.account_note] || mc.account_note) })));
    }
    if (mc.pending_orders_warning) {
      out.push(el("div", { class: "callout callout-danger", role: "alert" }, KUI.icon("alert"), el("span", { text: MT5.bi(mc.pending_orders_warning) })));
    }
    if (mc.real_account_warning) {
      out.push(el("div", { class: "callout callout-danger", role: "alert" }, KUI.icon("alert"), el("span", { text: MT5.bi(mc.real_account_warning) })));
    }
    return out;
  }
  var ACCOUNT_NOTES = {
    "profile.no_profile": "Hedef mod için hesap profili tanımlı değil: hesap olduğu gibi kalır.",
    "profile.same_account": "Bağlı hesap zaten bu profil: MT5 yeniden başlatılmaz.",
    "profile.restart_unavailable": "MT5 yeniden başlatılamıyor (imaj dışında): hesap olduğu gibi kalır.",
    "profile.dry_keeps_account": "dry modu hesabı değiştirmez.",
    "profile.auto_login_off": "Otomatik giriş kapalı: hesap olduğu gibi kalır (hesabı uzak ekrandan kendiniz değiştirin).",
    "switch.cancel": "Bekleyen hesap değişimi iptal edilir: mod aynı kalır, kayıtlı seçim geri alınır. MT5 hâlâ diğer hesaba girebilir; hesap koruması, hesap moda uyana kadar işlemi kapalı tutar."
  };
  function profileLabel(p) { return t(p === "demo" ? "Demo hesap" : p === "live" ? "Canlı hesap" : "Bilinmeyen hesap"); }
  /* mode.set account switch with open positions on the account being left: a mandatory acknowledgement that is part of
     the PREVIEW params (bound into the confirm hash), so ticking it re-requests the preview with ack_open_positions */
  function ackBlock(sw, acked, onChange) {
    var op = sw.open_positions || {}, id = nextId("ack");
    var box = el("input", { type: "checkbox", class: "act-ack-box", id: id });
    box.checked = !!acked;
    box.addEventListener("change", function () { box.disabled = true; onChange(box.checked); });
    var names = (op.units || []).map(function (u) { return u && typeof u === "object" ? u.name : String(u); }).filter(Boolean);
    return el("div", { class: "callout callout-danger act-ack" + (acked ? " is-acked" : "") }, KUI.icon("alert"),
      el("div", { class: "grow stack-sm" },
        el("span", { class: "badge badge-danger act-ack-req", text: "ZORUNLU" }),
        el("label", { for: id, class: "act-ack-label" }, box,
          el("span", { text: "Ayrıldığım hesaptaki pozisyonlar ve bekleyen emirler brokerda açık kalır ve bu sistem tarafından yönetilmez." })),
        el("span", { class: "small", text: (op.known === false ? t("Pozisyonlar bilinmiyor") : MT5.fmt("{0} açık pozisyon, {1} bekleyen emir", op.count || 0, op.orders || 0))
          + (op.account_kind === "unknown" ? " · " + t("hesap türü bilinmiyor") : "") + (names.length ? " · " + names.join(", ") : "") }),
        el("span", { class: "hint", text: acked ? "Onay önizlemeye eklendi." : "İşaretleyince önizleme onayla yeniden alınır; ardından Onayla açılır." })));
  }
  function paramValue(a, name, v) {
    var p = param(a, name);
    if (typeof v === "boolean") return t(v ? "evet" : "hayır");
    if (name === "ticket") return "#" + v;
    if (p && p.type === "choice" && CHOICES[v]) return t(CHOICES[v]);
    if (typeof v === "number") return MT5.num(v, 5);
    return String(v);
  }
  function paramList(a, params) {
    var keys = Object.keys(params || {});
    if (!keys.length) return null;
    return el("dl", { class: "act-params" }, keys.map(function (kk) {
      var p = param(a, kk);
      return el("div", null, el("dt", { text: p ? p.label : kk }), el("dd", { class: "num", text: paramValue(a, kk, params[kk]) }));
    }));
  }
  function ring(total) {
    var C = 2 * Math.PI * 17;
    var fg = svg("circle", { class: "ring-fg", cx: "20", cy: "20", r: "17", "stroke-dasharray": C.toFixed(2), "stroke-dashoffset": "0" });
    var numNode = el("span", { class: "ring-num", text: String(total) });
    var node = el("div", { class: "act-ring", role: "timer", "aria-live": "off" },
      (function () { var s = svg("svg", { viewBox: "0 0 40 40", "aria-hidden": "true" }); s.appendChild(svg("circle", { class: "ring-bg", cx: "20", cy: "20", r: "17" })); s.appendChild(fg); return s; })(),
      numNode);
    return {
      node: node,
      set: function (left) {
        var sec = Math.max(0, Math.ceil(left));
        fg.setAttribute("stroke-dashoffset", (C * (1 - Math.max(0, left) / total)).toFixed(2));
        if (numNode.textContent !== String(sec)) numNode.textContent = String(sec);
        node.setAttribute("aria-label", MT5.fmt("Onay için {0} sn kaldı", sec));
        node.classList.toggle("is-low", sec <= 10);
      }
    };
  }
  function norm(s) { return String(s || "").split(/\s+/).filter(Boolean).join(" ").toUpperCase(); }
  function resultText(r) {
    r = r || {};
    var st = r.status || (r.stopped && r.stopped.status) || (r.results ? "multi" : "");
    if (st === "dry") return "DRY: kaydedildi, MT5'e gönderilmedi.";
    if (st === "pending") return "Gönderildi; EA yanıtı bekleniyor.";
    if (st === "done") return "EA onayladı.";
    if (st === "multi") return "Komutlar gönderildi.";
    if (r.pending && r.account_switch) {
      var sw = r.account_switch, mins = sw.timeout_at && sw.since ? Math.round((Date.parse(sw.timeout_at) - Date.parse(sw.since)) / 60000) : null;
      return MT5.fmt("Canlı mod, canlı hesap bağlanınca uygulanacak; {0} dk içinde bağlanmazsa otomatik iptal edilir. İlerlemeyi Hesap ve bağlantı sayfasında izleyin.", mins === null || isNaN(mins) ? "—" : mins);
    }
    if (r.boot_value !== undefined && r.value) return MT5.fmt("Mod artık {0}.", KUI.t((MT5.MODES[r.value] || { label: r.value }).label));
    if (r.state === "running") return "Başlatıldı.";
    if (r.state === "stopped") return "Durduruldu.";
    return "Tamam.";
  }

  // ------------------------------------------------------------------ one flow = one dialog
  /* flow(spec): spec = {title?, choices: [{id, label?, fields?: [names] | null (all), fixed?: {}, values?: {}, hints?: {}}],
     build?: (ctx) -> {node, values(), fields[], id()}  (custom form, e.g. the order ticket),
     direct?: params (skip the form: go straight to the preview), after?: fn, onResult?: fn(result, body)} */
  function flow(spec) {
    var choice = spec.choices ? spec.choices[0] : null;
    var actionId = choice ? choice.id : null;
    var a0 = actionId ? get(actionId) : null;
    var d = dialogShell(spec.title || label(a0) || actionId, spec.eyebrow || "");
    var pending = null, params = null, timer = null, sent = false, finished = false, formView = null, ackChanged = null;
    var resolveP, promise = new Promise(function (r) { resolveP = r; });
    function after() { if (spec.after) { try { spec.after(); } catch (e) { console.error(e); } } }
    function stopTimer() { if (timer) { clearInterval(timer); timer = null; } }
    function finish(value) { if (finished) return; finished = true; stopTimer(); d.locked = false; d.close(); resolveP(value); }
    d.onclose = function () {
      stopTimer();
      if (!finished) {
        finished = true;
        if (pending && !sent) KUI.toast(t("Vazgeçildi; hiçbir şey gönderilmedi."));
        resolveP(null);
      }
    };

    // ---- form stage
    function showForm() {
      d.setBadges(modeBadges(registry ? { mode: registry.mode } : null, (get(actionId) || {}).risk));
      var general = el("p", { class: "error-text act-general", role: "alert" });
      var view;
      if (spec.build) {
        view = spec.build({ setAction: function (id) { actionId = id; d.title.textContent = spec.title || label(get(id)); } });
      } else {
        view = schemaForm(spec.choices, function (id) {
          actionId = id;
          var a = get(id);
          d.setBadges(modeBadges(registry ? { mode: registry.mode } : null, a && a.risk));
        });
      }
      formView = view;
      var formId = nextId("form");
      var submit = el("button", { class: "btn btn-primary", type: "submit", form: formId }, "Önizle", KUI.icon("arrow-right"));
      var cancel = el("button", { class: "btn", type: "button", text: "Vazgeç" });
      cancel.addEventListener("click", function () { d.close(); });
      var form = el("form", { class: "act-form", novalidate: true, id: formId }, view.node, general);
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var a = get(actionId);
        if (a && !a.available) { general.textContent = reason(a); return; }
        if (view.validate && !view.validate(general)) return;
        KUI.busy(submit, doPreview(view.values(), { fields: view.fields, general: general }));
      });
      d.setBody(form);
      d.setFoot([el("span", { class: "grow" }), cancel, submit]);
      var gated = get(actionId);
      if (gated && !gated.available) general.textContent = reason(gated);
    }

    // ---- step 1: preview (or read result)
    function doPreview(values, formCtx) {
      var id = actionId;
      if (!formCtx) { d.setBody(loadingBody()); d.setFoot([]); }
      return KUI.api("/actions/" + encodeURIComponent(id), { method: "POST", body: { params: values } }).then(function (res) {
        if (!res.needs_confirmation) {
          if (spec.onResult) { spec.onResult(res.result, d, values); }
          else finish(res);
          return;
        }
        params = values;
        pending = res;
        sent = false;
        showConfirm(id);
      }).catch(function (err) {
        if (formCtx) { placeError(formCtx.fields || [], formCtx.general, err); return; }
        showError(err, id, false);
      });
    }

    // ---- step 2: confirm
    function showConfirm(id) {
      var a = get(id) || { id: id, params: [] };
      var pv = pending.preview || {};
      d.title.textContent = spec.title && !spec.build && spec.choices.length === 1 ? spec.title : (pv.title ? MT5.k(a.label_key, pv.title) : label(a));
      d.setBadges(modeBadges(pv, pv.risk || a.risk, id));
      var total = Number(pending.expires_in) || 60;
      var expiresAt = Date.now() + total * 1000;
      var rg = ring(total);
      var general = el("p", { class: "error-text act-general", role: "alert" });
      var ok = el("button", { class: "btn " + ((pv.risk || a.risk) === "money" ? "btn-danger" : "btn-primary"), type: "button" },
        KUI.icon("check"), "Onayla");
      var cancel = el("button", { class: "btn", type: "button", text: "Vazgeç" });
      cancel.addEventListener("click", function () { d.close(); });
      var parts = [
        el("p", { class: "small muted", text: id === "terminal.restart"
          ? "Önizleme: MT5 henüz yeniden başlatılmadı. Onaylarsanız aşağıdakiler yarıda kalır; pozisyonlar kapanmaz."
          : "Önizleme: hiçbir şey gönderilmedi. Onaylarsanız çekirdek aynı korumalardan (mod, hesap, limitler, kill-switch) geçirerek bir kez çalıştırır." }),
        el("pre", { class: "act-preview", text: previewText(modeChangeText(pv)) }),
        paramList(a, pv.params || params)
      ].concat(modeChangeParts(pv));
      var ackGate = false;
      var swc = pv.mode_change && pv.mode_change.account_switch;
      if (ackChanged) {
        parts.unshift(el("div", { class: "callout callout-success", role: "status" }, KUI.icon("check"),
          el("span", { text: ackChanged === "added" ? "Onay eklendi: yeni önizleme alındı, onay süresi yeniden başladı." : "Onay kaldırıldı: yeni önizleme alındı." })));
        ackChanged = null;
      }
      if (swc && swc.open_positions && swc.open_positions.ack_required) {
        var acked = !!(params && params.ack_open_positions === true);
        ackGate = !acked;
        parts.push(ackBlock(swc, acked, function (checked) {
          var np = {};
          Object.keys(params || {}).forEach(function (kk) { np[kk] = params[kk]; });
          if (checked) np.ack_open_positions = true; else delete np.ack_open_positions;
          ackChanged = checked ? "added" : "removed";
          stopTimer();
          pending = null;           // the old confirm id is simply left to expire; nothing was sent
          doPreview(np, null);
        }));
      }
      var phraseInput = null;
      if (pending.live_phrase_required) {
        var phraseId = nextId("phrase");
        phraseInput = el("input", { class: "input act-phrase-input", id: phraseId, autocomplete: "off", spellcheck: "false",
          autocapitalize: "characters", placeholder: pending.live_phrase || "", "aria-describedby": phraseId + "-hint" });
        parts.push(el("div", { class: "callout callout-danger act-phrase" }, KUI.icon("alert"),
          el("div", { class: "grow stack-sm" },
            el("strong", { text: "CANLI MOD: gerçek para." }),
            el("label", { for: phraseId, text: "Onaylamak için şu ifadeyi aynen yazın:" }),
            el("code", { class: "act-phrase-text", text: pending.live_phrase || "" }),
            phraseInput,
            el("span", { class: "hint", id: phraseId + "-hint", text: "Büyük/küçük harf ve fazla boşluk önemsiz; son kararı sunucu verir." }))));
        ok.disabled = true;
        phraseInput.addEventListener("input", function () {
          var match = norm(phraseInput.value) === norm(pending.live_phrase);
          ok.disabled = !match || ackGate;
          phraseInput.setAttribute("aria-invalid", phraseInput.value && !match ? "true" : "false");
        });
        phraseInput.addEventListener("keydown", function (e) { if (e.key === "Enter" && !ok.disabled) { e.preventDefault(); ok.click(); } });
      }
      if (ackGate) { ok.disabled = true; ok.title = t("Önce zorunlu onay kutusunu işaretleyin."); }
      parts.push(general);
      d.setBody(parts);
      var back = null;
      if (formView) {
        back = el("button", { class: "btn btn-ghost", type: "button" }, "Geri");
        back.addEventListener("click", function () { stopTimer(); pending = null; d.setBody([]); reopenForm(); });
      }
      d.setFoot([rg.node, el("span", { class: "grow" }), back, cancel, ok]);
      rg.set(total);
      stopTimer();
      timer = setInterval(function () {
        var left = (expiresAt - Date.now()) / 1000;
        rg.set(left);
        if (left <= 0) { stopTimer(); expired(id); }
      }, MT5.reduced() ? 1000 : 250);
      ok.addEventListener("click", function () {
        if (sent || ok.disabled) return;          // double-submit protection
        sent = true;
        ok.disabled = true;
        cancel.disabled = true;
        if (back) back.disabled = true;
        d.locked = true;
        var body = { confirm_id: pending.confirm_id, params: params || {} };
        if (phraseInput) body.typed = phraseInput.value;
        ok.setAttribute("aria-busy", "true");
        KUI.api("/actions/" + encodeURIComponent(id) + "/confirm", { method: "POST", body: body }).then(function (res) {
          d.locked = false;
          KUI.toast(MT5.fmt("{0}: {1}", label(a) || id, t(resultText(res.result))), { kind: "success" });
          MT5.announce(t(resultText(res.result)));
          finish(res);
          load(true).catch(function () {});
          after();
        }).catch(function (err) {
          d.locked = false;
          ok.removeAttribute("aria-busy");
          showError(err, id, true);
          load(true).catch(function () {});
          after();
        });
      });
      d.focusFirst(phraseInput ? ".act-phrase-input" : null);
      if (!phraseInput) ok.focus();
    }
    function reopenForm() { showForm(); if (formView && params) restore(formView, params); d.focusFirst(); }
    function restore(view, values) { (view.fields || []).forEach(function (f) { if (values[f.name] !== undefined) f.set(values[f.name]); }); }

    function expired(id) {
      pending = null;
      var again = el("button", { class: "btn btn-primary", type: "button" }, KUI.icon("refresh"), "Yeniden önizle");
      again.addEventListener("click", function () { KUI.busy(again, doPreview(params, null)); });
      var close = el("button", { class: "btn", type: "button", text: "Kapat" });
      close.addEventListener("click", function () { d.close(); });
      d.setBody([el("div", { class: "callout" }, KUI.icon("clock"), el("div", null,
        el("strong", { text: "Onay süresi doldu." }), " ", el("span", { text: "Hiçbir şey gönderilmedi. Değerler güncel mi bakıp yeniden önizleyebilirsiniz." })))]);
      d.setFoot([el("span", { class: "grow" }), close, again]);
      again.focus();
    }

    function showError(err, id, afterConfirm) {
      stopTimer();
      pending = null;
      var unknown = !!(err && err.body && err.body.error && err.body.error.outcome_unknown);
      var close = el("button", { class: "btn", type: "button", text: "Kapat" });
      close.addEventListener("click", function () { d.close(); });
      var body;
      if (unknown) {
        body = el("div", { class: "callout callout-danger" }, KUI.icon("alert"), el("div", { class: "stack-sm" },
          el("strong", { text: "Sonuç bilinmiyor." }),
          el("span", { text: "EA zamanında yanıt vermedi: emir uygulanmış da olabilir, uygulanmamış da." }),
          el("span", { text: "Körlemesine yeniden denemeyin. Önce açık pozisyonları ve bekleyen emirleri kontrol edin." })));
        var go = el("a", { class: "btn btn-primary", href: "/ui/islemler.html" }, "Pozisyonları kontrol et", KUI.icon("arrow-right"));
        d.setBody(body);
        d.setFoot([el("span", { class: "grow" }), close, go]);
        go.focus();
        return;
      }
      var msg = MT5.errorText(err);
      body = el("div", { class: "callout callout-danger", role: "alert" }, KUI.icon("alert"), el("div", { class: "stack-sm" },
        el("strong", { text: afterConfirm ? "İşlem yapılmadı." : "Önizleme yapılamadı." }), el("span", { text: msg })));
      var nodes = [close];
      if (params !== null || !afterConfirm) {
        var again = el("button", { class: "btn btn-primary", type: "button" }, KUI.icon("refresh"), "Yeniden önizle");
        again.addEventListener("click", function () { KUI.busy(again, doPreview(params || spec.direct || {}, null)); });
        nodes.push(again);
      }
      if (formView) {
        var edit = el("button", { class: "btn btn-ghost", type: "button" }, "Değerleri düzenle");
        edit.addEventListener("click", reopenForm);
        nodes.unshift(edit);
      }
      d.setBody(body);
      d.setFoot([el("span", { class: "grow" })].concat(nodes));
      close.focus();
    }

    d.open();
    if (spec.prepared) {
      params = spec.prepared.values;
      pending = spec.prepared.res;
      showConfirm(actionId);
    } else if (spec.direct !== undefined) {
      params = spec.direct;
      d.setBadges(modeBadges(registry ? { mode: registry.mode } : null, (get(actionId) || {}).risk));
      doPreview(spec.direct, null);
    } else {
      showForm();
      d.focusFirst();
    }
    return promise;
  }

  /* form for one or more registry actions (a segmented control switches between them) */
  function schemaForm(choices, onSwitch) {
    var host = el("div", { class: "stack act-fields" });
    var current = null;
    var view = { node: null, fields: [], values: null };
    function render(ch) {
      current = ch;
      var a = get(ch.id);
      KUI.clear(host);
      view.fields = [];
      if (!a) { host.appendChild(el("p", { class: "error-text", text: "Bu işlem sunucuda yok." })); return; }
      var names = ch.fields || a.params.map(function (p) { return p.name; });
      names.forEach(function (n) {
        if (ch.fixed && ch.fixed[n] !== undefined) return;
        var p = param(a, n);
        if (!p) return;
        var f = field(p, ch.values ? ch.values[n] : undefined, ch.hints ? ch.hints[n] : null);
        view.fields.push(f);
        host.appendChild(f.node);
      });
      if (!a.available) host.appendChild(el("div", { class: "callout callout-danger" }, KUI.icon("alert"), el("span", { text: reason(a) })));
      if (onSwitch) onSwitch(ch.id);
    }
    var top = [];
    if (choices.length > 1) {
      var seg = el("div", { class: "segmented act-switch", role: "group", "aria-label": "İşlem" });
      choices.forEach(function (ch, i) {
        var b = el("button", { type: "button", "aria-pressed": i === 0 ? "true" : "false", text: ch.label || label(get(ch.id)) });
        b.addEventListener("click", function () {
          KUI.$all("button", seg).forEach(function (x) { x.setAttribute("aria-pressed", x === b ? "true" : "false"); });
          render(ch);
          var f = view.fields[0];
          if (f) f.input.focus();
        });
        seg.appendChild(b);
      });
      top.push(seg);
    }
    view.node = el("div", { class: "stack" }, top, host);
    view.values = function () {
      var out = {};
      Object.keys(current.fixed || {}).forEach(function (kk) { out[kk] = current.fixed[kk]; });
      view.fields.forEach(function (f) { var v = f.get(); if (v !== undefined) out[f.name] = v; });
      return out;
    };
    render(choices[0]);
    return view;
  }

  // ------------------------------------------------------------------ order ticket (buy / sell), schema driven
  /* orderTicket(opts) -> {node, values(), fields, validate(general), side()}. opts.setAction(id) is called when the
     side changes (in a dialog); opts.inline renders the submit row itself. */
  function orderTicket(opts) {
    opts = opts || {};
    var side = opts.side === "sell" ? "sell" : "buy";
    var a = get("order.buy") || get("order.sell");
    if (!a) return { node: el("p", { class: "error-text", text: "Emir işlemi sunucuda yok." }), values: function () { return {}; }, fields: [] };
    var sizing = "volume";
    var fSymbol = field(param(a, "symbol") || { name: "symbol", type: "str", label: "Sembol" }, opts.symbol, "boş = varsayılan sembol");
    var fVol = field(param(a, "volume"), opts.volume, "lot");
    var fRisk = field(param(a, "risk_percent"), undefined, "bakiyenin %'si; SL zorunlu");
    var fType = field(param(a, "order_type"));
    var fPrice = field(param(a, "price"), undefined, "fiyatla limit/stop (otomatik)");
    var fSl = field(param(a, "sl"), undefined, "SL burada isteğe bağlı; stratejiler ve köprü çağıranlar SL vermeli");
    var fTp = field(param(a, "tp"));
    fRisk.node.hidden = true;

    var sideSeg = el("div", { class: "segmented order-side", role: "group", "aria-label": "Yön" });
    var bBuy = el("button", { type: "button", class: "side-btn side-btn-buy", "aria-pressed": side === "buy" ? "true" : "false" },
      el("span", { class: "side-mark", "aria-hidden": "true", text: "▲" }), "Alış");
    var bSell = el("button", { type: "button", class: "side-btn side-btn-sell", "aria-pressed": side === "sell" ? "true" : "false" },
      el("span", { class: "side-mark", "aria-hidden": "true", text: "▼" }), "Satış");
    sideSeg.appendChild(bBuy); sideSeg.appendChild(bSell);
    function setSide(s) {
      side = s;
      bBuy.setAttribute("aria-pressed", s === "buy" ? "true" : "false");
      bSell.setAttribute("aria-pressed", s === "sell" ? "true" : "false");
      root.setAttribute("data-side", s);
      if (opts.setAction) opts.setAction(s === "buy" ? "order.buy" : "order.sell");
      if (submitBtn) submitLabel();
    }
    bBuy.addEventListener("click", function () { setSide("buy"); });
    bSell.addEventListener("click", function () { setSide("sell"); });

    var sizeSeg = el("div", { class: "segmented order-size", role: "group", "aria-label": "Büyüklük" });
    var bLot = el("button", { type: "button", "aria-pressed": "true", text: "Lot" });
    var bPct = el("button", { type: "button", "aria-pressed": "false", text: "Risk %" });
    sizeSeg.appendChild(bLot); sizeSeg.appendChild(bPct);
    function setSizing(s) {
      sizing = s;
      bLot.setAttribute("aria-pressed", s === "volume" ? "true" : "false");
      bPct.setAttribute("aria-pressed", s === "risk" ? "true" : "false");
      fVol.node.hidden = s !== "volume";
      fRisk.node.hidden = s !== "risk";
    }
    bLot.addEventListener("click", function () { setSizing("volume"); fVol.input.focus(); });
    bPct.addEventListener("click", function () { setSizing("risk"); fRisk.input.focus(); });

    // live quote (read action market.price: changes nothing)
    var quote = el("p", { class: "small muted order-quote", "aria-live": "polite" });
    var qBtn = el("button", { class: "btn btn-sm", type: "button" }, KUI.icon("refresh"), "Fiyat");
    qBtn.title = t("Anlık fiyatı oku (hiçbir şey göndermez)");
    qBtn.addEventListener("click", function () {
      var pa = get("market.price");
      if (!pa || !pa.available) { quote.textContent = reason(pa); return; }
      var sym = fSymbol.get();
      KUI.busy(qBtn, KUI.api("/actions/market.price", { method: "POST", body: { params: sym ? { symbol: sym } : {} } }).then(function (r) {
        var q = r.result || {};
        quote.textContent = MT5.fmt("{0} · alış {1} · satış {2} · spread {3}", q.symbol || sym || "", MT5.price(q.ask), MT5.price(q.bid), MT5.num(q.spread, 5));
        if (!fSymbol.get() && q.symbol) fSymbol.input.placeholder = q.symbol;
      }).catch(function (err) { quote.textContent = MT5.errorText(err); }));
    });

    var submitBtn = null;
    function submitLabel() {
      KUI.clear(submitBtn);
      submitBtn.appendChild(document.createTextNode(t(side === "buy" ? "Alış emrini önizle" : "Satış emrini önizle")));
      submitBtn.appendChild(KUI.icon("arrow-right"));
    }
    var symRow = el("div", { class: "order-sym" }, fSymbol.node, qBtn);
    var root = el("div", { class: "order-ticket stack", "data-side": side },
      sideSeg,
      symRow, quote,
      el("div", { class: "order-grid" },
        el("div", { class: "field act-field" }, el("span", { class: "label", text: "Büyüklük" }), sizeSeg),
        fVol.node, fRisk.node, fType.node, fPrice.node, fSl.node, fTp.node));
    var avail = el("div", { class: "order-avail" });
    root.appendChild(avail);
    function refreshAvail() {
      var cur = get(side === "buy" ? "order.buy" : "order.sell");
      KUI.clear(avail);
      if (cur && !cur.available) avail.appendChild(el("div", { class: "callout callout-danger" }, KUI.icon("alert"), el("span", { text: reason(cur) })));
      if (submitBtn) gate(submitBtn, cur);
    }
    if (opts.inline) {
      submitBtn = el("button", { class: "btn btn-primary order-submit", type: "submit" });
      submitLabel();
      root.appendChild(el("div", { class: "order-foot" },
        el("p", { class: "hint", text: "İki adım: önce önizleme, sonra onay. Önizleme hiçbir şey göndermez." }), submitBtn));
    }
    onRegistry(refreshAvail);
    var fields = [fSymbol, fVol, fRisk, fType, fPrice, fSl, fTp];
    return {
      node: root, fields: fields,
      side: function () { return side; },
      values: function () {
        var out = {};
        [fSymbol, fType, fPrice, fSl, fTp].forEach(function (f) { var v = f.get(); if (v !== undefined) out[f.name] = v; });
        var sz = sizing === "volume" ? fVol.get() : fRisk.get();
        if (sz !== undefined) out[sizing === "volume" ? "volume" : "risk_percent"] = sz;
        return out;
      },
      validate: function (general) {
        fields.forEach(function (f) { f.error(""); });
        general.textContent = "";
        if (sizing === "risk" && fRisk.get() !== undefined && fSl.get() === undefined) {
          fSl.error(t("Riskten lot hesabı için SL gerekli.")); fSl.input.focus(); return false;
        }
        return true;
      }
    };
  }

  /* inline order ticket on a page: submit -> preview -> the shared confirm dialog */
  function mountOrderTicket(host, opts) {
    opts = opts || {};
    var view = orderTicket({ inline: true, side: opts.side });
    var general = el("p", { class: "error-text act-general", role: "alert" });
    var form = el("form", { class: "act-form", novalidate: true }, view.node, general);
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var id = view.side() === "buy" ? "order.buy" : "order.sell";
      var a = get(id);
      if (!a || !a.available) { general.textContent = reason(a); return; }
      if (!view.validate(general)) return;
      var btn = form.querySelector(".order-submit");
      var values = view.values();
      // step 1 inline (errors land on the fields), step 2 in the shared dialog
      KUI.busy(btn, KUI.api("/actions/" + id, { method: "POST", body: { params: values } }).then(function (res) {
        general.textContent = "";
        view.fields.forEach(function (f) { f.error(""); });
        return confirmPrepared(id, values, res, opts);
      }).catch(function (err) { placeError(view.fields, general, err); }));
    });
    KUI.clear(host);
    host.appendChild(form);
    return view;
  }

  /* open the dialog directly at the confirm stage with an already issued preview (used by the inline ticket) */
  function confirmPrepared(id, values, res, opts) {
    opts = opts || {};
    return flow({ title: opts.title, choices: [{ id: id }], after: opts.after, prepared: { values: values, res: res } });
  }

  // ------------------------------------------------------------------ public
  /* run(id, params, opts): straight to the preview + confirm dialog */
  function run(id, params, opts) {
    opts = opts || {};
    return load().then(function () {
      return flow({ title: opts.title, choices: [{ id: id }], direct: params || {}, after: opts.after, onResult: opts.onResult });
    }, function (err) { MT5.errorToast(err); return null; });
  }
  /* form(spec): dialog with a schema form first (see flow) */
  function form(spec) {
    return load().then(function () { return flow(spec); }, function (err) { MT5.errorToast(err); return null; });
  }
  /* closeUnit(name, positions, opts): close a stopped-over-limit unit's positions by hand, never automatically.
     One position -> straight to the position.close confirm; several -> a short list, one confirm per ticket
     (positions.close_symbol is not used: it would also close other owners' positions on that symbol). */
  function closeUnit(name, positions, opts) {
    opts = opts || {};
    positions = positions || [];
    return load().then(function () {
      if (!positions.length) { KUI.toast(MT5.fmt("{0}: açık pozisyon bulunamadı (liste yenileniyor).", name), { kind: "info" }); if (opts.after) opts.after(); return null; }
      if (positions.length === 1) {
        var p = positions[0];
        return run("position.close", { ticket: p.ticket, percent: 100 }, { title: MT5.fmt("#{0} kapatılsın mı?", p.ticket), after: opts.after });
      }
      var d = dialogShell(MT5.fmt("{0}: pozisyonları kapat", name), t("Durduruldu ama sınır aşıldı"));
      d.setBody([el("p", { class: "small muted", text: "Her pozisyon ayrı ayrı önizlenir ve onaylanır. Hiçbir şey otomatik kapatılmaz." }),
        el("ul", { class: "act-close-list" }, positions.map(function (p) {
          var b = el("button", { class: "btn btn-sm", type: "button" }, KUI.icon("x"), "Kapat");
          b.addEventListener("click", function () {
            d.close();
            run("position.close", { ticket: p.ticket, percent: 100 }, { title: MT5.fmt("#{0} kapatılsın mı?", p.ticket), after: opts.after });
          });
          return el("li", null, el("span", { class: "t-mono", text: "#" + p.ticket }), el("span", { class: "grow", text: p.symbol + " · " + MT5.lot(p.volume) + " lot" }),
            el("span", { class: "pnl " + MT5.pnlClass(p.profit), text: MT5.signed(p.profit) }), b);
        }))]);
      var close = el("button", { class: "btn", type: "button", text: "Kapat" });
      close.addEventListener("click", function () { d.close(); });
      d.setFoot([el("span", { class: "grow" }), close]);
      d.open();
      d.focusFirst();
      return null;
    }, function (err) { MT5.errorToast(err); return null; });
  }

  /* order ticket in a dialog (overview quick actions) */
  function orderDialog(side, opts) {
    opts = opts || {};
    return load().then(function () {
      return flow({ title: t("Yeni emir"), eyebrow: t("Alış / satış"), choices: [{ id: side === "sell" ? "order.sell" : "order.buy" }],
        after: opts.after, build: function (ctx) { return orderTicket({ side: side, setAction: ctx.setAction }); } });
    }, function (err) { MT5.errorToast(err); return null; });
  }

  window.MT5A = { load: load, get: get, has: has, onRegistry: onRegistry, label: label, param: param, reason: reason, gate: gate,
    field: field, run: run, form: form, orderDialog: orderDialog, closeUnit: closeUnit, mountOrderTicket: mountOrderTicket, previewText: previewText };
})();
