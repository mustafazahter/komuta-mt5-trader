/* komuta-ui.js — tiny helpers for komuta-stack admin pages. No dependencies, no build.
   Load in <head> with `defer` NOT set for the theme to apply before paint:
     <script src="/ui/_kit/komuta-ui.js"></script>
   Everything lives on window.KUI. Text is always inserted with textContent (never innerHTML). */
(function () {
  "use strict";

  var root = document.documentElement;
  var THEME_KEY = "kui-theme";
  var ICONS = "/ui/_kit/icons.svg";

  // ------------------------------------------------------------- theme (before first paint)
  function storedTheme() {
    try { return localStorage.getItem(THEME_KEY); } catch (e) { return null; }
  }
  function applyTheme(theme) {
    if (theme === "light" || theme === "dark") root.setAttribute("data-theme", theme);
    else root.removeAttribute("data-theme");
  }
  function currentTheme() {
    var t = root.getAttribute("data-theme");
    if (t) return t;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  function setTheme(theme) {
    applyTheme(theme);
    try { localStorage.setItem(THEME_KEY, theme); } catch (e) { /* private mode */ }
    syncThemeButtons();
  }
  applyTheme(storedTheme());

  // ------------------------------------------------------------- DOM helpers
  /** el("div", {class: "card", onclick: fn}, "text", childNode) */
  function el(tag, attrs) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k.slice(0, 2) === "on" && typeof v === "function") node.addEventListener(k.slice(2), v);
        else if (k === "text") node.textContent = v;
        else node.setAttribute(k, v === true ? "" : String(v));
      });
    }
    for (var i = 2; i < arguments.length; i++) append(node, arguments[i]);
    return node;
  }
  function append(node, child) {
    if (child === null || child === undefined || child === false) return;
    if (Array.isArray(child)) { child.forEach(function (c) { append(node, c); }); return; }
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  function icon(name, cls) {
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon" + (cls ? " " + cls : ""));
    svg.setAttribute("aria-hidden", "true");
    var use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", ICONS + "#" + name);
    svg.appendChild(use);
    return svg;
  }
  function $(sel, scope) { return (scope || document).querySelector(sel); }
  function $all(sel, scope) { return Array.prototype.slice.call((scope || document).querySelectorAll(sel)); }
  function clear(node) { while (node && node.firstChild) node.removeChild(node.firstChild); return node; }

  // ------------------------------------------------------------- API
  function cookie(name) {
    var parts = document.cookie ? document.cookie.split("; ") : [];
    for (var i = 0; i < parts.length; i++) {
      var idx = parts[i].indexOf("=");
      if (parts[i].slice(0, idx) === name) return decodeURIComponent(parts[i].slice(idx + 1));
    }
    return "";
  }

  function ApiError(status, code, message, body) {
    this.name = "ApiError"; this.status = status; this.code = code; this.message = message; this.body = body;
  }
  ApiError.prototype = Object.create(Error.prototype);

  /** api("/status") or api("/settings/X", {method: "PUT", body: {value: 1}}) — path is under /ui/api. */
  function api(path, opts) {
    opts = opts || {};
    var method = (opts.method || "GET").toUpperCase();
    var headers = { "Accept": "application/json" };
    var body;
    if (opts.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(opts.body); }
    if (method !== "GET" && method !== "HEAD") headers["X-CSRF-Token"] = cookie("skui_csrf");
    var url = path.charAt(0) === "/" && path.indexOf("/ui/") !== 0 ? "/ui/api" + path : path;
    return fetch(url, { method: method, headers: headers, body: body, credentials: "same-origin", cache: "no-store" })
      .then(function (res) {
        return res.text().then(function (text) {
          var data = null;
          try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
          if (res.status === 401 && data && data.error && data.error.code === "ui_login_required") {
            window.location.assign("/ui/login");
          }
          if (res.status === 401 && data && data.error && data.error.code === "ui_setup_required") {
            window.location.assign("/ui/setup");
          }
          if (!res.ok || (data && data.ok === false)) {
            var err = (data && data.error) || {};
            throw new ApiError(res.status, err.code || "http_" + res.status, err.message || res.statusText || "Request failed", data);
          }
          return data;
        });
      });
  }

  // ------------------------------------------------------------- toast
  function toastHost() {
    var host = $(".toasts");
    if (!host) {
      host = el("div", { class: "toasts", role: "region", "aria-label": "Bildirimler", "aria-live": "polite" });
      document.body.appendChild(host);
    }
    return host;
  }
  /** toast("Kaydedildi", {kind: "success"|"danger"|"info", timeout: 4000}) */
  function toast(message, opts) {
    opts = opts || {};
    var kind = opts.kind || "info";
    var name = kind === "success" ? "check" : kind === "danger" ? "alert" : "info";
    var node = el("div", { class: "toast toast-" + kind, role: kind === "danger" ? "alert" : "status" },
      icon(name), el("div", { class: "toast-msg", text: message }),
      el("button", { class: "toast-close", type: "button", "aria-label": "Kapat", onclick: function () { dismiss(); } }, icon("x")));
    var timer;
    function dismiss() {
      clearTimeout(timer);
      node.setAttribute("data-leaving", "");
      setTimeout(function () { node.remove(); }, 260);
    }
    toastHost().appendChild(node);
    var timeout = opts.timeout === undefined ? (kind === "danger" ? 7000 : 4000) : opts.timeout;
    if (timeout > 0) timer = setTimeout(dismiss, timeout);
    return dismiss;
  }
  function errorToast(err) {
    toast((err && err.message) || "Bir hata oluştu / Something went wrong", { kind: "danger" });
  }

  // ------------------------------------------------------------- confirm modal
  /** confirm({title, body, confirmText, cancelText, danger}) -> Promise<boolean> */
  function confirmDialog(opts) {
    opts = opts || {};
    return new Promise(function (resolve) {
      var titleId = "kui-modal-" + Math.random().toString(36).slice(2);
      var ok = el("button", { class: "btn " + (opts.danger ? "btn-danger" : "btn-primary"), type: "button", value: "ok",
        text: opts.confirmText || "Onayla / Confirm" });
      var cancel = el("button", { class: "btn", type: "button", value: "cancel", text: opts.cancelText || "Vazgeç / Cancel" });
      var dialog = el("dialog", { class: "modal", "aria-labelledby": titleId },
        el("div", { class: "modal-body" },
          el("h2", { id: titleId, text: opts.title || "Emin misiniz? / Are you sure?" }),
          opts.body ? el("p", { text: opts.body }) : null),
        el("div", { class: "modal-foot" }, cancel, ok));
      var done = false;
      function finish(value) {
        if (done) return;
        done = true;
        if (dialog.open) dialog.close();
        dialog.remove();
        resolve(value);
      }
      ok.addEventListener("click", function () { finish(true); });
      cancel.addEventListener("click", function () { finish(false); });
      dialog.addEventListener("cancel", function (e) { e.preventDefault(); finish(false); });
      dialog.addEventListener("click", function (e) { if (e.target === dialog) finish(false); });
      document.body.appendChild(dialog);
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
      (opts.danger ? cancel : ok).focus();
    });
  }

  // ------------------------------------------------------------- forms
  /** formData(form): {name: value}; inputs with data-type="number"|"bool" are converted; empty optional fields skipped */
  function formData(form) {
    var out = {};
    $all("input, select, textarea", form).forEach(function (f) {
      if (!f.name || f.disabled) return;
      var type = f.getAttribute("data-type");
      if (f.type === "checkbox") { out[f.name] = f.checked; return; }
      if (f.type === "radio") { if (f.checked) out[f.name] = f.value; return; }
      var v = f.value;
      if (v === "" && !f.required) return;
      out[f.name] = type === "number" ? Number(v) : type === "bool" ? v === "true" : v;
    });
    return out;
  }
  /** setErrors(form, {field: "message"}) — shows messages in [data-error-for=field] and sets aria-invalid */
  function setErrors(form, errors) {
    errors = errors || {};
    $all("[aria-invalid]", form).forEach(function (f) { f.removeAttribute("aria-invalid"); });
    $all("[data-error-for]", form).forEach(function (n) { n.textContent = ""; });
    Object.keys(errors).forEach(function (name) {
      var field = form.querySelector('[name="' + name.replace(/"/g, "") + '"]');
      var slot = form.querySelector('[data-error-for="' + name.replace(/"/g, "") + '"]');
      if (field) field.setAttribute("aria-invalid", "true");
      if (slot) slot.textContent = errors[name];
    });
  }
  /** busy(button, promise) — spinner + disabled while the promise runs; returns the promise */
  function busy(button, promise) {
    if (!button) return promise;
    button.setAttribute("aria-busy", "true");
    button.disabled = true;
    return Promise.resolve(promise).finally(function () {
      button.removeAttribute("aria-busy");
      button.disabled = false;
    });
  }

  // ------------------------------------------------------------- polling
  /** poll(fn, 5000) — calls fn now and every interval while the tab is visible; returns stop() */
  function poll(fn, interval, opts) {
    opts = opts || {};
    var timer = null, stopped = false, running = false;
    function tick() {
      if (stopped) return;
      if (document.hidden) { schedule(); return; }
      if (running) { schedule(); return; }
      running = true;
      Promise.resolve().then(fn).catch(function (e) { if (opts.onError) opts.onError(e); })
        .finally(function () { running = false; schedule(); });
    }
    function schedule() { if (!stopped) timer = setTimeout(tick, interval); }
    function onVisible() { if (!document.hidden && !stopped) { clearTimeout(timer); tick(); } }
    document.addEventListener("visibilitychange", onVisible);
    if (opts.immediate === false) schedule(); else tick();
    return function stop() { stopped = true; clearTimeout(timer); document.removeEventListener("visibilitychange", onVisible); };
  }

  // ------------------------------------------------------------- formatting
  function number(n, digits) {
    if (n === null || n === undefined || isNaN(n)) return "—";
    return Number(n).toLocaleString(document.documentElement.lang || undefined, { maximumFractionDigits: digits === undefined ? 2 : digits });
  }
  function duration(seconds) {
    seconds = Math.max(0, Math.floor(seconds || 0));
    var d = Math.floor(seconds / 86400), h = Math.floor(seconds % 86400 / 3600), m = Math.floor(seconds % 3600 / 60);
    if (d) return d + "g " + h + "s";
    if (h) return h + "s " + m + "dk";
    if (m) return m + "dk";
    return seconds + "sn";
  }
  function timeAgo(ts) {
    var diff = Date.now() / 1000 - Number(ts);
    if (!isFinite(diff)) return "—";
    if (diff < 60) return "az önce";
    if (diff < 3600) return Math.floor(diff / 60) + " dk önce";
    if (diff < 86400) return Math.floor(diff / 3600) + " sa önce";
    return new Date(ts * 1000).toLocaleDateString();
  }

  // ------------------------------------------------------------- shell wiring
  function syncThemeButtons() {
    var dark = currentTheme() === "dark";
    $all("[data-theme-toggle]").forEach(function (b) {
      b.setAttribute("aria-pressed", dark ? "true" : "false");
      b.setAttribute("aria-label", dark ? "Açık temaya geç / Light theme" : "Koyu temaya geç / Dark theme");
      var use = b.querySelector("use");
      if (use) use.setAttribute("href", ICONS + (dark ? "#sun" : "#moon"));
    });
  }
  /** Marks the current menu item: by path, and on hash-routed pages also by location.hash.
      Rules on the current path: links whose #route matches the hash (exactly or as a prefix
      segment, "#/bots" matches "#/bots/42") win; otherwise links without a hash; otherwise, when
      there is no hash at all, the first hash link (the default route). */
  function markNav() {
    var here = location.pathname.replace(/index\.html$/, "");
    var hash = location.hash && location.hash !== "#" ? location.hash : "";
    var links = $all(".nav a, .bottombar a").map(function (a) {
      var url = new URL(a.getAttribute("href"), location.href);
      return { a: a, path: url.pathname.replace(/index\.html$/, ""), hash: url.hash && url.hash !== "#" ? url.hash : "" };
    });
    var onPath = links.filter(function (l) { return l.path === here; });
    function matches(l) { return !!hash && !!l.hash && (hash === l.hash || hash.indexOf(l.hash + "/") === 0); }
    var active = onPath.filter(matches);
    if (!active.length) active = onPath.filter(function (l) { return !l.hash; });
    if (!active.length && !hash) {
      var first = onPath.filter(function (l) { return l.hash; })[0];
      if (first) active = onPath.filter(function (l) { return l.hash === first.hash; });
    }
    links.forEach(function (l) {
      if (active.indexOf(l) >= 0) l.a.setAttribute("aria-current", "page");
      else l.a.removeAttribute("aria-current");
    });
  }
  function wireLogout() {
    $all("[data-logout]").forEach(function (b) {
      b.addEventListener("click", function () {
        api("/ui/logout", { method: "POST" }).then(function () { location.assign("/ui/login"); }).catch(errorToast);
      });
    });
  }
  var mePromise = null;
  function me() {
    if (!mePromise) mePromise = api("/me");
    return mePromise;
  }

  /** Persistent red banner while the panel's protection is switched off, with one-click re-enable. */
  function protectionBanner(info) {
    var existing = $(".protection-banner");
    if (info.protection !== false) { if (existing) existing.remove(); return; }
    if (existing) return;
    var button = el("button", { class: "btn btn-sm", type: "button", text: "Korumayı aç / Turn protection on" });
    button.addEventListener("click", function () {
      busy(button, api("/auth/protection", { method: "POST", body: { enabled: true } })
        .then(function () { location.reload(); }).catch(errorToast));
    });
    document.body.insertBefore(el("div", { class: "protection-banner", role: "alert" }, icon("alert"),
      el("span", { text: "Koruma kapalı: bu paneli linki bilen herkes açabilir. / Protection is off: anyone with the link can open this panel." }),
      button), document.body.firstChild);
  }

  /** Fills [data-user], [data-title], [data-stack] from /ui/api/me; hides [data-logout] unless password mode. */
  function loadMe() {
    return me().then(function (me) {
      $all("[data-title]").forEach(function (n) { n.textContent = me.title; });
      $all("[data-stack-version]").forEach(function (n) { n.textContent = "v" + me.stack.version; });
      $all("[data-user]").forEach(function (n) { n.textContent = me.user.email || me.user.id; });
      $all("[data-logout]").forEach(function (n) { n.hidden = me.user.method !== "password"; });
      protectionBanner(me);
      if (me.title) document.title = document.title.replace("{title}", me.title);
      return me;
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    syncThemeButtons();
    $all("[data-theme-toggle]").forEach(function (b) {
      b.addEventListener("click", function () { setTheme(currentTheme() === "dark" ? "light" : "dark"); });
    });
    markNav();
    window.addEventListener("hashchange", markNav);
    wireLogout();
    // every signed-in page shows the protection-off banner, even pages that never call loadMe()
    if (!document.body.hasAttribute("data-kui-public")) me().then(protectionBanner).catch(function () {});
  });

  window.KUI = {
    api: api, ApiError: ApiError, cookie: cookie,
    toast: toast, errorToast: errorToast, confirm: confirmDialog,
    formData: formData, setErrors: setErrors, busy: busy, poll: poll,
    el: el, icon: icon, $: $, $all: $all, clear: clear,
    number: number, duration: duration, timeAgo: timeAgo,
    setTheme: setTheme, theme: currentTheme, loadMe: loadMe, me: me, markNav: markNav,
    protectionBanner: protectionBanner
  };
})();
