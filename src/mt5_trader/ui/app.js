/* mt5-trader admin UI — shared helpers (window.MT5). Text always via textContent (KUI.el).
   Also the page's motion and data lifecycle:
   - MT5.live(fn, ms)  polling that pauses on a hidden tab, refreshes at once when the tab is visible again,
                       stops on navigation (pagehide) and shows a retry state if the first load fails;
   - MT5.patch(host, nodes)  keyed DOM patch: rows and cards survive a refresh (focus, hover, no flicker),
                       only values that really changed get a short highlight;
   - MT5.setText(node, text)  same for single values;
   - motion: refresh highlights are PAINT-ONLY (background tint, no GPU layer churn = no card blink in Chrome); only the
     one-time first reveal and the rare mode swap use transform/opacity; all off under prefers-reduced-motion;
   - language: MT5.fmt / MT5.bi / MT5.k (TR source, EN dictionary in i18n-en.js), locale-aware numbers and dates;
   - shell: TR|EN switch, the header "VNC aç" button (POST /vnc/ticket), the light /connection poll. */
(function () {
  "use strict";
  var el = KUI.el;

  var MODES = {
    dry: { label: "Dry", note: "Emirler kaydedilir, MT5'e gönderilmez. Güvenli deneme modu." },
    demo: { label: "Demo", note: "Yalnız DEMO hesapta işlem yapılır; gerçek hesapta her işlem reddedilir." },
    live: { label: "Live", note: "GERÇEK para. LIVE_ACK verildi; her işlem yine onay ister." },
    locked: { label: "Kilitli", note: "MODE=live ama LIVE_ACK yok ya da MODE geçersiz: işlem kapalı." }
  };

  // ------------------------------------------------------------------ language helpers
  function en() { return KUI.lang() === "en"; }
  function loc() { return KUI.locale(); }
  /* fmt("son senkron {0}", x): the template is translated (dictionary key = Turkish template), then filled */
  function fmt(template) {
    var args = arguments;
    return String(KUI.t(template)).replace(/\{(\d)\}/g, function (m, i) {
      var v = args[Number(i) + 1];
      return v === undefined || v === null ? "" : String(v);
    });
  }
  /* server texts written as "Türkçe / English": the half for the active language (a "Label: …" prefix is kept) */
  function bi(msg) {
    msg = String(msg === undefined || msg === null ? "" : msg);
    var i = msg.indexOf(" / ");
    if (i < 0) return KUI.t(msg);
    var trPart = msg.slice(0, i), enPart = msg.slice(i + 3);
    if (!en()) return trPart;
    var m = /^([^:]{1,40}):\s/.exec(trPart);
    if (m && enPart.indexOf(":") < 0) enPart = KUI.t(m[1]) + ": " + enPart;
    return enPart;
  }
  /* {key, text} from the API (wizard, connection): English through the key dictionary, else the Turkish text */
  function k(key, text) {
    if (key && typeof key === "object") { text = key.text; key = key.key; }
    var dict = window.MT5_I18N_KEYS_EN || {};
    if (en() && key && dict[key] !== undefined) return dict[key];
    return KUI.t(text === undefined || text === null ? (key || "") : String(text));
  }

  // ------------------------------------------------------------------ formatting (active locale)
  function money(n, cur) {
    if (n === null || n === undefined || isNaN(n)) return "—";
    var s = Number(n).toLocaleString(loc(), { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return cur ? s + " " + cur : s;
  }
  function signed(n, cur) {
    if (n === null || n === undefined || isNaN(n)) return "—";
    return (n > 0 ? "+" : n < 0 ? "−" : "") + money(Math.abs(n), cur);
  }
  function pnlClass(n) { return n > 0 ? "pos" : n < 0 ? "neg" : ""; }
  function price(n) {
    if (n === null || n === undefined || isNaN(n) || n === 0) return "—";
    return Number(n).toLocaleString(loc(), { maximumFractionDigits: 5 });
  }
  function lot(n) { return n === null || n === undefined ? "—" : Number(n).toLocaleString(loc(), { maximumFractionDigits: 2 }); }
  function num(n, digits) { return n === null || n === undefined || isNaN(n) ? "—" : Number(n).toLocaleString(loc(), { maximumFractionDigits: digits === undefined ? 2 : digits }); }
  function clock(ts) {
    if (!ts) return "—";
    var d = new Date(ts * 1000);
    return d.toLocaleTimeString(loc(), { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }
  function duration(seconds) {
    seconds = Math.max(0, Math.floor(seconds || 0));
    var d = Math.floor(seconds / 86400), h = Math.floor(seconds % 86400 / 3600), m = Math.floor(seconds % 3600 / 60), s = seconds % 60;
    var u = en() ? ["d", "h", "m", "s"] : ["g", "sa", "dk", "sn"];
    if (d) return d + u[0] + " " + h + u[1];
    if (h) return h + u[1] + " " + m + u[2];
    if (m) return m + u[2] + (m < 10 && s ? " " + s + u[3] : "");
    return s + u[3];
  }
  function ago(sec) {
    if (sec === null || sec === undefined) return KUI.t("hiç");
    if (sec < 1) return KUI.t("az önce");
    return fmt("{0} önce", duration(sec));
  }
  function timeAgo(ts) {
    var diff = Date.now() / 1000 - Number(ts);
    if (!isFinite(diff)) return "—";
    if (diff < 60) return KUI.t("az önce");
    if (diff < 86400) return ago(diff);
    return new Date(ts * 1000).toLocaleDateString(loc());
  }

  // ------------------------------------------------------------------ motion
  var reduceMQ = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  var EASE = "cubic-bezier(0.16, 1, 0.3, 1)";
  function reduced() { return !!(reduceMQ && reduceMQ.matches); }
  function canAnimate(node) { return !!(node && node.animate) && !reduced() && !document.hidden; }
  function play(node, frames, opts) {
    if (!canAnimate(node)) return null;
    try { return node.animate(frames, opts); } catch (e) { return null; }
  }
  /* A value changed: a short tint that fades back (background only).
     PAINT-ONLY on purpose: an opacity/transform animation on a small node inside a card makes Chrome promote it to its
     own GPU layer and drop it again when the animation ends; with several of these on every poll the whole card
     blinks out for a frame (the same bug as the old endless EA-dot halo). Background colour never creates a layer.
     One keyframe = the browser animates from the tint back to the element's own background. */
  function tint() {
    var c = getComputedStyle(document.documentElement).getPropertyValue("--accent-soft").trim();
    return c || "rgba(31, 79, 216, 0.14)";
  }
  function flash(node) {
    play(node, [{ backgroundColor: tint() }], { duration: 700, easing: "ease-out" });
  }
  /* first data replaces a skeleton: a calm fade/rise, staggered for siblings, once per page load */
  function reveal(nodes) {
    nodes = Array.prototype.slice.call(nodes || []);
    nodes.slice(0, 8).forEach(function (n, i) {
      play(n, [{ opacity: 0.35, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }],
        { duration: 280, delay: i * 40, easing: EASE, fill: "backwards" });
    });
  }
  /* a row/card that appeared on a refresh (a new position, a new event): the same paint-only tint as flash() */
  function enter(node) {
    play(node, [{ backgroundColor: tint() }], { duration: 900, easing: "ease-out" });
  }
  /* mode pill / mode display switched to another mode */
  function swap(node) {
    play(node, [{ opacity: 0.5, transform: "scale(0.94)" }, { opacity: 1, transform: "none" }], { duration: 240, easing: EASE });
  }
  function toNumber(text) {
    var s = String(text || "").replace(/−/g, "-").replace(/[^\d,.\-]/g, "");
    s = en() ? s.replace(/,/g, "") : s.replace(/\./g, "").replace(",", ".");
    var n = parseFloat(s);
    return isNaN(n) ? null : n;
  }
  function direction(before, after) {
    var a = toNumber(before), b = toNumber(after);
    return a === null || b === null || a === b ? 0 : b > a ? 1 : -1;
  }

  /* setText(node, text, cls): no DOM write when nothing changed (no flash, no aria-live chatter).
     cls: "pos" | "neg" | "" to colour a value; undefined leaves the classes alone. */
  function setText(node, text, cls) {
    if (typeof node === "string") node = document.getElementById(node);
    if (!node) return;
    text = String(KUI.t(String(text)));
    if (cls !== undefined) {
      node.classList.remove("pos", "neg");
      if (cls) node.classList.add(cls);
    }
    var filled = node.hasAttribute("data-filled");
    if (filled && node.textContent === text) return;
    var before = node.textContent;
    node.textContent = text;
    node.setAttribute("data-filled", "");
    if (filled) flash(node, direction(before, text)); else reveal([node]);
  }

  // ------------------------------------------------------------------ keyed DOM patch
  var FLASH = ".num, .pnl, .stat-value, .meter-value, .badge, strong, dd, .value, .t-strong";
  var queue = [];
  function queueFlash(node, dir) {
    if (!node || node.nodeType !== 1) return;
    var target = node.closest(FLASH) || node;
    for (var i = 0; i < queue.length; i++) if (queue[i][0] === target) return;
    queue.push([target, dir]);
  }
  function syncAttrs(o, n, fx) {
    Array.prototype.slice.call(o.attributes).forEach(function (a) {
      if (a.name === "open" && o.nodeName === "DETAILS") return;   // the user opened it: a refresh keeps it open
      if (a.name !== "style" && !n.hasAttribute(a.name)) o.removeAttribute(a.name);
    });
    Array.prototype.forEach.call(n.attributes, function (a) {
      if (a.name === "style" || o.getAttribute(a.name) === a.value) return;
      if (fx && a.name === "class" && o.classList.contains("badge")) queueFlash(o, 0);
      o.setAttribute(a.name, a.value);
      if (a.name === "value" && o.nodeName === "INPUT" && o !== document.activeElement) o.value = a.value;
    });
    // inline custom properties (meter fill): CSSOM only, the CSP forbids style attributes
    if (n.style && o.style && (n.style.length || o.style.length)) {
      var i, p;
      for (i = o.style.length - 1; i >= 0; i--) { p = o.style[i]; if (!n.style.getPropertyValue(p)) o.style.removeProperty(p); }
      for (i = 0; i < n.style.length; i++) {
        p = n.style[i];
        if (o.style.getPropertyValue(p) !== n.style.getPropertyValue(p)) o.style.setProperty(p, n.style.getPropertyValue(p));
      }
    }
  }
  function morph(o, n, fx) {
    if (o.getAttribute("aria-busy") === "true") return;   // a button mid-action keeps its busy state
    syncAttrs(o, n, fx);
    var a = o.firstChild, b = n.firstChild;
    while (b) {
      var next = b.nextSibling;
      if (!a) { o.appendChild(b); if (fx) queueFlash(o, 0); }
      else if (a.nodeType === 3 && b.nodeType === 3) {
        if (a.nodeValue !== b.nodeValue) {
          var before = a.nodeValue;
          a.nodeValue = b.nodeValue;
          if (fx) queueFlash(o, direction(before, b.nodeValue));
        }
        a = a.nextSibling;
      } else if (a.nodeType === 1 && b.nodeType === 1 && a.nodeName === b.nodeName) {
        morph(a, b, fx);
        a = a.nextSibling;
      } else {
        var after = a.nextSibling;
        o.replaceChild(b, a);
        if (fx) queueFlash(o, 0);
        a = after;
      }
      b = next;
    }
    while (a) { var gone = a; a = a.nextSibling; o.removeChild(gone); }
  }
  /* patch(host, nodes): nodes with data-key are matched by key, others by position + tag + class.
     Skeleton/placeholder children are dropped on the first fill, which is revealed with a stagger. */
  function patch(host, nodes) {
    if (typeof host === "string") host = KUI.$(host);
    if (!host) return;
    nodes = (nodes || []).filter(Boolean);
    var first = !host.hasAttribute("data-filled");
    var old = Array.prototype.slice.call(host.children);
    var byKey = {};
    old.forEach(function (c) { var k = c.getAttribute("data-key"); if (k !== null) byKey[k] = c; });
    var used = [], entering = [], prev = null;
    nodes.forEach(function (n, i) {
      var k = n.getAttribute("data-key"), live = null;
      if (k !== null) {
        if (byKey[k] && used.indexOf(byKey[k]) < 0) live = byKey[k];
      } else {
        var c = old[i];
        if (c && c.getAttribute("data-key") === null && used.indexOf(c) < 0 && c.nodeName === n.nodeName &&
            c.getAttribute("class") === n.getAttribute("class")) live = c;
      }
      if (live) { morph(live, n, !first); used.push(live); }
      else { live = n; entering.push(n); }
      var at = prev ? prev.nextElementSibling : host.firstElementChild;
      if (at !== live) host.insertBefore(live, at);
      prev = live;
    });
    old.forEach(function (c) { if (used.indexOf(c) < 0 && c.parentNode === host) host.removeChild(c); });
    // whitespace text left from the HTML skeleton markup
    Array.prototype.slice.call(host.childNodes).forEach(function (t) { if (t.nodeType === 3 && !t.nodeValue.trim()) host.removeChild(t); });
    host.removeAttribute("aria-busy");
    host.setAttribute("data-filled", "");
    var q = queue; queue = [];
    if (first) { reveal(nodes); return; }
    q.forEach(function (x) { flash(x[0], x[1]); });
    if (entering.length < nodes.length || old.length) entering.forEach(function (n) { if (n.hasAttribute("data-key")) enter(n); });
  }

  // ------------------------------------------------------------------ building blocks
  function owner(o) {
    o = o || { kind: "other", name: "?" };
    var icon = { manual: "user", bot: "tool", strategy: "activity", other: "info" }[o.kind] || "info";
    var title = { manual: "Elle / köprü (EA_MAGIC)", bot: "EA botu", strategy: "Python stratejisi", other: "Bilinmeyen magic" }[o.kind];
    return el("span", { class: "badge owner owner-" + o.kind, title: title }, KUI.icon(icon), el("span", { class: "trunc", text: o.name, title: o.name }));
  }
  function sideCell(type) {
    var t = String(type || "");
    var buy = t.indexOf("buy") === 0;
    var label = { buy: "Alış", sell: "Satış", buy_limit: "Alış limit", sell_limit: "Satış limit",
      buy_stop: "Alış stop", sell_stop: "Satış stop" }[t] || t;
    return el("span", { class: buy ? "side-buy" : "side-sell" }, el("span", { class: "side-mark", "aria-hidden": "true", text: buy ? "▲" : "▼" }), label);
  }
  function td(label, content, cls) {
    return el("td", { "data-label": label, class: cls || null }, content);
  }
  function emptyRow(cols, title, text, icon) {
    return el("tr", { class: "empty-row" }, el("td", { colspan: String(cols) },
      el("div", { class: "empty" }, KUI.icon(icon || "check"), el("strong", { text: title }), el("span", { class: "small", text: text }))));
  }
  function emptyItem(text, icon) {
    return el("li", { class: "empty-item" }, KUI.icon(icon || "check", "muted"), el("span", { class: "muted small", text: text }));
  }
  /* status chip: icon + text, never colour alone */
  function chip(kind, icon, text, title) {
    return el("span", { class: "badge" + (kind ? " " + kind : ""), title: title || null }, icon ? KUI.icon(icon) : null, el("span", { text: text }));
  }

  // ------------------------------------------------------------------ live status (polite, one line)
  function announce(text) {
    var n = document.getElementById("mt5-live");
    if (!n) {
      n = el("p", { id: "mt5-live", class: "visually-hidden", role: "status", "aria-live": "polite" });
      document.body.appendChild(n);
    }
    text = KUI.t(text);
    if (n.textContent !== text) n.textContent = text;
  }

  // ------------------------------------------------------------------ first-load error state
  function loadError(err, retry) {
    var main = KUI.$("#main");
    if (!main) return;
    main.classList.add("is-stalled");
    var box = KUI.$(".load-error", main);
    var msg = errorText(err);
    if (box) { setText(KUI.$(".load-error-msg", box), msg); return; }
    var btn = el("button", { class: "btn btn-sm", type: "button" }, KUI.icon("refresh"), "Tekrar dene");
    btn.addEventListener("click", function () { KUI.busy(btn, retry()); });
    box = el("div", { class: "callout callout-danger load-error", role: "alert" }, KUI.icon("alert"),
      el("div", { class: "grow" }, el("strong", { text: "Veriler yüklenemedi." }), " ", el("span", { class: "load-error-msg", text: msg })), btn);
    var head = KUI.$(".page-head", main);
    if (head && head.nextSibling) main.insertBefore(box, head.nextSibling); else main.appendChild(box);
    enter(box);
  }
  function loadOk() {
    var main = KUI.$("#main");
    if (!main) return;
    main.classList.remove("is-stalled");
    main.removeAttribute("aria-busy");
    var box = KUI.$(".load-error", main);
    if (box) box.remove();
  }

  /* live(fn, ms, opts): poll fn every ms while the tab is visible.
     - hidden tab: no timer at all; visible again: refresh at once;
     - pagehide (navigation): stopped; bfcache restore (pageshow.persisted): restarted;
     - first load fails: retry state; later failures: one toast per outage, the last data stays.
     opts.once: run once (no polling), same error handling. Returns { refresh, stop }. */
  function live(fn, ms, opts) {
    opts = opts || {};
    var timer = null, stopped = false, running = false, loaded = false, failing = false;
    function schedule() {
      clearTimeout(timer); timer = null;
      if (!stopped && !opts.once && !document.hidden) timer = setTimeout(tick, ms);
    }
    function tick() {
      clearTimeout(timer); timer = null;
      if (stopped || running) return Promise.resolve();
      if (document.hidden && loaded) return Promise.resolve();
      running = true;
      return Promise.resolve().then(fn).then(function () {
        var wasFailing = failing;
        failing = false;
        if (opts.quiet) { loaded = true; return; }
        if (!loaded) { loaded = true; loadOk(); }
        if (wasFailing) { loadOk(); announce("Bağlantı geri geldi; veriler güncel."); }
      }, function (err) {
        if (opts.quiet || (err && err.status === 401)) return;   // quiet: the top bar; 401: the kit redirects to login
        if (!loaded) loadError(err, tick);
        else if (!failing) { errorToast(err); announce("Bağlantı sorunu; son bilinen veriler gösteriliyor."); }
        failing = true;
      }).then(function () { running = false; schedule(); });
    }
    function onVisibility() { if (document.hidden) { clearTimeout(timer); timer = null; } else if (!opts.once) tick(); }
    function stop() { stopped = true; clearTimeout(timer); timer = null; }
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", stop);
    window.addEventListener("pageshow", function (e) { if (e.persisted) { stopped = false; tick(); } });
    tick();
    return { refresh: tick, stop: stop };
  }

  // ------------------------------------------------------------------ error codes -> clear messages (TR source, EN via dictionary)
  /* Server codes come from actions_api.py / setup_api.py / the core tools. Codes whose server message carries the useful
     detail (field ranges, risk rules, missing symbol...) show that message (its active-language half). */
  var ERRORS = {
    rate_limited: "Çok fazla istek: bir dakika bekleyip yeniden deneyin.",
    too_many_pending: "Açık onay sayısı sınırda: bekleyen onayları bitirin ya da 60 sn bekleyin.",
    confirm_unknown: "Bu onay artık geçerli değil (kullanıldı ya da bilinmiyor); hiçbir şey yapılmadı. Yeniden önizleyin.",
    confirm_expired: "Onay süresi doldu; hiçbir şey yapılmadı. Yeniden önizleyin.",
    confirm_mismatch: "Onay başka bir işlem ya da başka değerler için verilmiş; hiçbir şey yapılmadı.",
    phrase_required: "Canlı mod: onay ifadesini yazmanız gerekiyor; hiçbir şey yapılmadı.",
    phrase_mismatch: "Yazılan ifade eşleşmedi; işlem yapılmadı.",
    mode_changed: "İşlem modu önizlemeden sonra değişti; hiçbir şey yapılmadı. Yeniden önizleyin.",
    ea_offline: "EA bağlı değil: MT5 açık mı, KomutaBridgeEA grafikte mi? İşlem gönderilemez.",
    not_demo_account: "Demo moddasınız ama bağlı hesap GERÇEK: işlem reddedildi.",
    live_not_acknowledged: "MODE=live ama LIVE_ACK verilmemiş: işlemler kilitli.",
    mode_invalid: "MODE değeri geçersiz: işlemler kilitli.",
    mode_dry: "DRY modunda EA botları başlatılamaz (emirler yalnız kaydedilir).",
    unknown_action: "Bu işlem sunucuda yok (sürüm farkı olabilir); sayfayı yenileyin.",
    not_confirmable: "Bu işlem onay gerektirmez.",
    bad_request: "İstek geçersiz.",
    csrf_failed: "Oturum doğrulaması başarısız; sayfayı yenileyin.",
    payload_too_large: "İstek çok büyük.",
    telegram_unreachable: "Telegram'a ulaşılamadı (ağ ya da zaman aşımı). Biraz sonra yeniden deneyin.",
    telegram_rejected: "Telegram bu token'ı reddetti; BotFather'dan yeniden kopyalayın.",
    telegram_error: "Telegram beklenmeyen bir yanıt verdi; biraz sonra yeniden deneyin.",
    missing: "Önce bir bot token'ı girin.",
    not_found_vnc: "Uzak ekran bu kurulumda kapalı.",
    invalid_password: "Mevcut şifre yanlış.",
    open_positions_ack_required: "Ayrılan hesapta açık pozisyon/bekleyen emir var: hesap değişince bu sistem onları yönetmez. Onay kutusunu işaretleyip yeniden önizleyin.",
    terminal_restart_unavailable: "MT5 terminali buradan yeniden başlatılamıyor (imajın içinde değil): yeniden başlatma ve hesap değiştiren mod geçişi yapılamaz.",
    profile_switch_failed: "Hesap değişimi başarısız; mod değişmedi.",
    sl_invalid: "Otomasyonun SL'si fiyattan çok uzak (SL_MAX_DISTANCE_PERCENT); emir reddedildi. Panel emirlerinde bu sınır yoktur.",
    live_profile_missing: "Canlı hesap profili eksik: canlı mod bir hesaba bağlanamaz. Kurulum sihirbazında (MT5 hesapları) canlı hesabı tanımlayın.",
    account_unknown: "Hesap numarası/sunucusu (ya da hesap türü) bilinmiyor: canlı mod bir hesaba bağlanamaz. EA bağlantısını ve MT5 girişini kontrol edin.",
    live_account_mismatch: "Canlı mod başka bir MT5 hesabına bağlı: hesap canlı profiliyle eşleşene kadar işlem kapalı.",
    account_switch_pending: "Hesap değişimi sürüyor: bitmesini bekleyin ya da iptal etmek için mevcut modu seçin.",
    sl_required: "Bu kaynak (strateji ya da köprü) için SL zorunlu; emir reddedildi. Panel emirlerinde SL isteğe bağlıdır.",
    mode_persist_failed: "Mod seçimi kaydedilemedi (disk); güvenlik için mod değişmedi.",
    password_managed_by_env: "Panel şifresi UI_PASSWORD ortam değişkeninden geliyor; panelden değiştirilemez.",
    ui_identity_required: "Koruma kapalıyken şifre değiştirilemez; korumalı bir oturumla girin.",
    no_quote: "Güncel fiyat alınamadı; fiyat/SL/TP kontrol edilemediği için işlem reddedildi (EA bağlı mı, sembol doğru mu?)",
    unprotected: "Bu panel korumasız çalışıyor; güvenlik için kurulum ayarları yalnızca korumalı oturumda değiştirilebilir."
  };
  var DETAIL_CODES = { invalid_params: 1, invalid_value: 1, kill_switch: 1, unavailable: 1, not_found: 1, invalid_args: 1,
    no_price: 1, invalid_price: 1, already_running: 1, too_many_bots: 1, invalid_bot: 1, mode_unchanged: 1,
    live_cooldown: 1, live_hourly_cap: 1, protection_off: 1, invalid_mode: 1, channel_not_allowed: 1, weak_password: 1 };
  function errorText(err) {
    if (!err) return KUI.t("Bir hata oluştu.");
    var code = err.code, msg = err.message;
    if (err.body && err.body.error && err.body.error.outcome_unknown) {
      return KUI.t("Sonuç bilinmiyor: EA zamanında yanıt vermedi. Körlemesine yeniden denemeyin; önce pozisyonları ve bekleyen emirleri kontrol edin.");
    }
    if (ERRORS[code] && !DETAIL_CODES[code]) return KUI.t(ERRORS[code]);
    if (/sonlu bir sayı olmalı|must be (a )?finite/.test(String(msg || ""))) return KUI.t("Fiyat, SL, TP ve lot sonlu bir sayı olmalı (nan / inf olmaz).");
    if (err.status === undefined || err instanceof TypeError) return KUI.t("Sunucuya ulaşılamadı.");
    if (msg && !/^HTTP \d+$/.test(msg) && !/^http_\d+$/.test(msg)) return bi(msg);
    return fmt("İşlem yapılamadı (HTTP {0}).", err.status);
  }
  function errorToast(err) { KUI.toast(errorText(err), { kind: "danger" }); }

  // ------------------------------------------------------------------ top bar: mode pill + EA pill
  var listeners = [];
  var last = null;
  var shellOwned = false;
  /* effective "locked": env-live boot whose account does not match the live profile (LIVE_ACK given), or live without
     LIVE_ACK / an invalid MODE. Never shown as a normal mode word. */
  /* reason from the API (mode.account_lock: live_account_mismatch | live_profile_missing), else LIVE_ACK / MODE */
  function lockReason(o) {
    var md = (o && o.mode) || {};
    if (md.effective !== "locked" && md.value !== "locked") return null;
    return md.account_lock || "ack";
  }
  var LOCK_TEXT = {
    live_account_mismatch: "Canlı kilitli: MT5 canlı hesaptan başka bir hesap bildiriyor. Hesap eşleşene kadar işlem kapalı; dry ya da demo'ya geçebilirsiniz.",
    live_profile_missing: "Canlı kilitli: canlı hesap profili eksik. Kurulum sihirbazında (MT5 hesapları) canlı hesabı tanımlayın ya da dry / demo'ya geçin.",
    ack: "Kilitli: MODE=live ama LIVE_ACK yok ya da MODE geçersiz; işlem kapalı. Dry ya da demo'ya geçebilirsiniz."
  };
  function lockText(reason) {
    return reason === "ack" || !LOCK_TEXT[reason] ? KUI.t(LOCK_TEXT.ack) : k("lock." + reason, LOCK_TEXT[reason]);
  }
  function applyShell(o) {
    var m = o.mode.effective;
    KUI.$all("[data-mode-pill]").forEach(function (p) {
      var prev = p.getAttribute("data-mode");
      p.title = m === "locked" ? lockText(lockReason(o)) : fmt("İşlem modu: {0}", KUI.t((MODES[m] || { note: m }).note));
      if (prev === m && p.hasAttribute("data-filled")) return;
      p.setAttribute("data-mode", m);
      p.setAttribute("lang", m === "locked" ? document.documentElement.lang : "en");   // "LIVE", never "LİVE" under tr
      p.textContent = KUI.t((MODES[m] || { label: m }).label);
      if (p.hasAttribute("data-filled")) swap(p); else reveal([p]);
      p.setAttribute("data-filled", "");
    });
    KUI.$all("[data-ea-pill]").forEach(function (p) {
      var dot = p.querySelector(".dot");
      var cls = "dot " + (o.ea.online ? "dot-success dot-live" : "dot-danger");
      if (dot.className !== cls) dot.className = cls;
      setText(p.querySelector("span:last-child"), o.ea.online ? "EA bağlı" : (o.ea.never_seen ? "EA yok" : "EA sessiz"));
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
  /* a page that already polls /overview itself (Overview) calls this so the shell does not poll twice */
  function ownShell() { shellOwned = true; }

  // ------------------------------------------------------------------ config banner: compact, "Tekrar gösterme" hides it for good
  var BANNER_KEY = "mt5ui.hide.config-banner";
  function bannerDismissed() { try { return localStorage.getItem(BANNER_KEY) === "1"; } catch (e) { return false; } }
  function tameBanner(b) {
    if (!b || b.hasAttribute("data-tamed")) return;
    if (bannerDismissed()) { b.remove(); return; }
    b.setAttribute("data-tamed", "");
    var text = b.querySelector("span");
    if (text) {
      text.classList.add("config-banner-text");
      text.textContent = bi(text.textContent);
      text.title = text.textContent;
      text.addEventListener("click", function () { b.classList.toggle("is-open"); });
    }
    var never = el("button", { class: "config-banner-close", type: "button", title: "Bu uyarı bir daha gösterilmez" }, "Tekrar gösterme");
    never.addEventListener("click", function () {
      try { localStorage.setItem(BANNER_KEY, "1"); } catch (e) { /* storage unavailable: hide for this page only */ }
      b.remove();
    });
    b.appendChild(never);
  }
  function watchBanner() {
    function scan() { KUI.$all(".config-banner").forEach(tameBanner); }
    scan();
    if (!window.MutationObserver) return;
    var hostObserver = new MutationObserver(scan);
    function watchHost(host) { hostObserver.observe(host, { childList: true }); scan(); }
    var host = KUI.$(".kui-banners");
    if (host) { watchHost(host); return; }
    var bodyObserver = new MutationObserver(function () {
      var h = KUI.$(".kui-banners");
      if (h) { bodyObserver.disconnect(); watchHost(h); }
    });
    bodyObserver.observe(document.body, { childList: true });
  }

  // ------------------------------------------------------------------ language switch (header) + server preference
  /* TR | EN segmented control in the top bar. The choice is stored in this browser (kui-lang, try/catch in the kit)
     AND on the server (PUT /wizard/UI_LANGUAGE) so a new browser opens in the same language. The kit translates the
     page once at load, so switching reloads the page. */
  function setLanguage(next) {
    if (next !== "tr" && next !== "en") return Promise.resolve();
    try { localStorage.removeItem("mt5ui.lang.auto"); } catch (e) { /* storage blocked */ }
    var go = function () { KUI.setLang(next); };
    var fallback = setTimeout(go, 1500);
    return KUI.api("/wizard/UI_LANGUAGE", { method: "PUT", body: { value: next } }).catch(function () { /* the browser still switches */ })
      .then(function () { clearTimeout(fallback); go(); });
  }
  /* the kit labels the theme button "Türkçe / English": keep the active-language half (after the kit's own handler) */
  function themeLabels() {
    KUI.$all("[data-theme-toggle]").forEach(function (b) {
      var l = b.getAttribute("aria-label");
      if (l && l.indexOf(" / ") > 0) b.setAttribute("aria-label", bi(l));
    });
  }
  function wireLanguage() {
    themeLabels();
    KUI.$all("[data-theme-toggle]").forEach(function (b) { b.addEventListener("click", function () { setTimeout(themeLabels, 0); }); });
    KUI.$all("[data-lang-switch]").forEach(function (group) {
      var buttons = KUI.$all("button[data-lang]", group);
      buttons.forEach(function (b, i) {
        b.setAttribute("aria-pressed", b.getAttribute("data-lang") === KUI.lang() ? "true" : "false");
        b.addEventListener("click", function () {
          if (b.getAttribute("data-lang") !== KUI.lang()) KUI.busy(b, setLanguage(b.getAttribute("data-lang")));
        });
        b.addEventListener("keydown", function (e) {
          if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
          e.preventDefault();
          var next = buttons[(i + (e.key === "ArrowRight" ? 1 : buttons.length - 1)) % buttons.length];
          if (next.offsetParent !== null) next.focus();
        });
      });
    });
  }
  /* GET /wizard once per page: wizard.js and the language sync share it */
  var wizardPromise = null;
  function wizardState(force) {
    if (!wizardPromise || force) wizardPromise = KUI.api("/wizard");
    return wizardPromise;
  }
  /* first visit: lang.js guessed from the browser; a language saved on the server (source "ui") wins once */
  function syncServerLanguage(w) {
    var auto = false;
    try { auto = localStorage.getItem("mt5ui.lang.auto") === "1"; } catch (e) { auto = false; }
    if (!auto || !w) return;
    var f = (w.fields || []).filter(function (x) { return x.name === "UI_LANGUAGE"; })[0];
    if (!f || f.source !== "ui") return;
    try { localStorage.removeItem("mt5ui.lang.auto"); } catch (e) { /* storage blocked */ }
    if ((w.language === "tr" || w.language === "en") && w.language !== KUI.lang()) KUI.setLang(w.language);
  }

  // ------------------------------------------------------------------ remote screen (VNC) button + /connection
  /* Header "VNC aç": POST /vnc/ticket -> open the returned url in a new tab. The tab is opened synchronously in the
     click (popup blockers allow that), detached from this page (opener = null) and pointed at the ticket url when it
     arrives. Disabled (aria-disabled, still focusable, reason in the tooltip and a toast) while connection.vnc is not
     available. /connection is polled lightly (15 s, paused on a hidden tab); the connection page feeds it itself. */
  var connListeners = [], lastConn = null, connOwned = false;
  /* shown wherever the remote screen is opened: "Open an Account" (new account) is the wrong menu for a login */
  var LOGIN_TIP = "MT5'te hesaba girmek için File → Login to Trade Account menüsünü kullanın (hesap numarası, şifre, sunucu). “Open an Account” yeni hesap açar, var olan hesaba girmez.";
  function vncReason(v) {
    if (!v) return "Uzak ekran durumu yükleniyor…";
    if (v.available) return "Uzak ekranı yeni sekmede aç (VNC şifresi sorulur).";
    if (v.reason === "disabled") return "Uzak ekran bu kurulumda kapalı (VNC_PROXY_ENABLED=false). MT5 hesabı için otomatik girişi kullanın.";
    return "Uzak ekrana şu an ulaşılamıyor (VNC sunucusu yanıt vermiyor).";
  }
  function applyVnc(c) {
    var v = c && c.vnc;
    KUI.$all("[data-vnc]").forEach(function (b) {
      var on = !!(v && v.available);
      b.setAttribute("aria-disabled", on ? "false" : "true");
      b.title = KUI.t(vncReason(v));
    });
  }
  function refreshConnection() {
    return KUI.api("/connection").then(function (c) {
      lastConn = c;
      applyVnc(c);
      connListeners.forEach(function (fn) { try { fn(c); } catch (e) { console.error(e); } });
      return c;
    });
  }
  function onConnection(fn) { connListeners.push(fn); if (lastConn) fn(lastConn); }
  function ownConnection() { connOwned = true; }
  function openVnc(btn) {
    if (btn && btn.getAttribute("aria-disabled") === "true") {
      KUI.toast(btn.title || KUI.t(vncReason(lastConn && lastConn.vnc)), { kind: "info" });
      return Promise.resolve();
    }
    var win = null;
    try { win = window.open("", "_blank"); } catch (e) { win = null; }
    if (win) { try { win.opener = null; } catch (e) { /* cross-origin later: fine */ } }
    var p = KUI.api("/vnc/ticket", { method: "POST", body: {} }).then(function (r) {
      var url = new URL(r.url, location.href).href;
      if (win && !win.closed) win.location.replace(url);
      else if (!window.open(url, "_blank", "noopener")) {
        KUI.toast(KUI.t("Açılır pencere engellendi: bu site için açılır pencerelere izin verip yeniden deneyin."), { kind: "danger" });
        return;
      }
      KUI.toast(KUI.t("Uzak ekran yeni sekmede açılıyor; VNC şifresini girin."), { kind: "success" });
      KUI.toast(KUI.t(LOGIN_TIP), { kind: "info", timeout: 15000 });
    }).catch(function (err) {
      if (win) { try { win.close(); } catch (e) { /* already closed */ } }
      if (err && err.status === 404) { KUI.toast(KUI.t(ERRORS.not_found_vnc), { kind: "danger" }); refreshConnection().catch(function () {}); }
      else errorToast(err);
    });
    return btn ? KUI.busy(btn, p) : p;
  }

  /* Header "MT5'i yeniden başlat": the registry action terminal.restart (two steps). The confirm dialog lists what a
     restart interrupts (EA offline 1-3 min, units stopped, open positions stay at the broker, unsaved charts). */
  function restartMt5(btn) {
    if (!window.MT5A) return Promise.resolve();
    var p = window.MT5A.run("terminal.restart", {}, { title: KUI.t("MT5 yeniden başlatılsın mı?") }).then(function (res) {
      if (res && res.ok) {
        KUI.toast(KUI.t("MT5 yeniden başlatılıyor: EA yaklaşık 1-3 dakika bağlı olmaz. Hesap bilgileri açılışta okunur."), { kind: "success", timeout: 9000 });
        setTimeout(function () { refreshConnection().catch(function () {}); }, 4000);
      }
    });
    return btn ? KUI.busy(btn, p) : p;
  }

  // ------------------------------------------------------------------ page-to-page navigation
  /* Cross-document view transitions are pure CSS (app.css @view-transition). When one is running the page's
     own entrance animation is skipped (html.vt) so the content moves once, not twice. */
  window.addEventListener("pagereveal", function (e) {
    if (e.viewTransition) {
      document.documentElement.classList.add("vt");
      e.viewTransition.finished.then(function () { document.documentElement.classList.remove("vt"); }, function () {});
      // an aborted transition (fast navigation) rejects these too: handled, not an uncaught console error
      if (e.viewTransition.ready) e.viewTransition.ready.catch(function () {});
      if (e.viewTransition.updateCallbackDone) e.viewTransition.updateCallbackDone.catch(function () {});
    }
  });

  /* Prefetch a menu target on hover / focus / touch: same origin, once per URL, not on Save-Data or 2G. */
  var prefetched = {};
  function slowLink() {
    var c = navigator.connection;
    return !!(c && (c.saveData || /(^|-)2g$/.test(c.effectiveType || "")));
  }
  function prefetch(e) {
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (!a || a.target || a.hasAttribute("download") || slowLink()) return;
    var url;
    try { url = new URL(a.getAttribute("href"), location.href); } catch (err) { return; }
    if (url.origin !== location.origin || url.pathname.indexOf("/ui/") !== 0 || url.pathname.indexOf("/ui/api/") === 0) return;
    if (url.pathname === location.pathname || prefetched[url.pathname]) return;
    prefetched[url.pathname] = true;
    document.head.appendChild(el("link", { rel: "prefetch", href: url.pathname, as: "document" }));
  }

  /* The sidebar keeps its scroll position across pages (short nav today, but it grows). */
  var SIDEBAR_KEY = "mt5ui.sidebar.scroll";
  function keepSidebarScroll() {
    var sb = KUI.$(".sidebar");
    if (!sb) return;
    try { var y = Number(sessionStorage.getItem(SIDEBAR_KEY) || 0); if (y) sb.scrollTop = y; } catch (e) { /* no storage */ }
    window.addEventListener("pagehide", function () {
      try { sessionStorage.setItem(SIDEBAR_KEY, String(sb.scrollTop)); } catch (e) { /* no storage */ }
    });
  }

  document.addEventListener("click", function (e) {
    var t = e.target && e.target.closest ? e.target : null;
    if (!t) return;
    var vnc = t.closest("[data-vnc]");
    if (vnc) { e.preventDefault(); openVnc(vnc); return; }
    var rst = t.closest("[data-restart-mt5]");
    if (rst) { e.preventDefault(); restartMt5(rst); return; }
    var wiz = t.closest("[data-open-wizard]");
    if (wiz && window.MT5Wizard) { e.preventDefault(); window.MT5Wizard.open(Number(wiz.getAttribute("data-open-wizard")) || 0); }
  });

  document.addEventListener("DOMContentLoaded", function () {
    keepSidebarScroll();
    wireLanguage();
    applyVnc(null);
    wizardState().then(syncServerLanguage, function () { /* 401: the kit redirects; others: the wizard stays closed */ });
    ["pointerover", "focusin", "touchstart"].forEach(function (type) {
      KUI.$all(".nav, .bottombar, .subnav").forEach(function (nav) { nav.addEventListener(type, prefetch, { passive: true }); });
    });
    watchBanner();
    KUI.loadMe().catch(function () {});
    var page = document.body.getAttribute("data-page");
    KUI.$all(".subnav a").forEach(function (a) {
      if (a.getAttribute("href") === "/ui/" + page) a.setAttribute("aria-current", "page");
    });
    if (page === "kurulum.html" || page === "gunluk.html") {
      KUI.$all('.bottombar a[data-group="settings"]').forEach(function (a) { a.setAttribute("aria-current", "page"); });
    }
    // page scripts run their DOMContentLoaded handlers after this one; let them claim the shell first
    setTimeout(function () {
      if (!shellOwned) live(refreshShell, 4000, { quiet: true });
      if (!connOwned) live(refreshConnection, 15000, { quiet: true });
    }, 0);
  });

  window.MT5 = {
    MODES: MODES, money: money, signed: signed, pnlClass: pnlClass, price: price, lot: lot, num: num, clock: clock, ago: ago,
    duration: duration, timeAgo: timeAgo, en: en, fmt: fmt, bi: bi, k: k, errorText: errorText, errorToast: errorToast, loginTip: LOGIN_TIP,
    owner: owner, sideCell: sideCell, td: td, emptyRow: emptyRow, emptyItem: emptyItem, chip: chip, announce: announce,
    onOverview: onOverview, refreshShell: refreshShell, ownShell: ownShell,
    lockReason: lockReason, lockText: lockText, lastOverview: function () { return last; },
    onConnection: onConnection, refreshConnection: refreshConnection, ownConnection: ownConnection, openVnc: openVnc,
    wizardState: wizardState, setLanguage: setLanguage,
    live: live, patch: patch, setText: setText, reveal: reveal, swap: swap, flash: flash, enter: enter, reduced: reduced
  };
})();
