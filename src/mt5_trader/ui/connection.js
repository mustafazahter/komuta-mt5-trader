/* Hesap ve bağlantı: trading mode (effective vs boot, override countdown, the mode.set control when the registry lists
   it), the MT5 account (masked login, demo/real), the EA link, the remote screen, auto-login and the step checklist.
   Data: GET /ui/api/connection (5 s, also feeds the header VNC button) + /overview (effective mode, via the shell). */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$, setText = MT5.setText;
  var last = null, effective = null, countdown = null, lastMode = null;

  function kv(label, value, cls) {
    return el("div", { "data-key": label }, el("dt", { text: label }), el("dd", { class: cls || null, text: value === null || value === undefined || value === "" ? "—" : String(value) }));
  }
  function kindChip(kind) {
    if (kind === "demo") return MT5.chip("badge-accent", "shield", "Demo hesap");
    if (kind === "real") return MT5.chip("badge-danger", "alert", "Gerçek hesap");
    return MT5.chip("badge-outline", "info", "Hesap türü bilinmiyor");
  }
  function modeLabel(v) { return KUI.t((MT5.MODES[v] || { label: v || "—" }).label); }
  function expiryTs(v) {
    if (!v) return null;
    if (typeof v === "number") return v;
    var ms = Date.parse(v);
    return isNaN(ms) ? null : ms / 1000;
  }

  function renderMode(c) {
    var m = c.mode || {};
    var shown = m.value || effective;
    var md = $("#mode-display");
    if (lastMode !== shown) {
      md.setAttribute("data-mode", shown);
      md.setAttribute("lang", shown === "locked" ? document.documentElement.lang : "en");
      md.textContent = modeLabel(shown);
      if (lastMode === null) MT5.reveal([md]); else MT5.swap(md);
      lastMode = shown;
    }
    setText("mode-title", MT5.k("mode.title." + shown, m.title));
    var lr = shown === "locked" ? MT5.lockReason({ mode: { value: "locked", account_lock: m.account_lock } }) : null;
    setText("mode-meaning", lr ? MT5.lockText(lr) : MT5.k("mode.meaning." + shown, m.meaning));
    var fix = $("#mode-lock-fix");
    if (fix) fix.hidden = lr !== "live_profile_missing";
    MT5.patch("#mode-chip", [m.override ? MT5.chip("badge-danger", "clock", "Seçilen mod (kayıtlı)") : MT5.chip("badge-outline", "lock", "Açılış modu"),
      m.restored ? MT5.chip("badge-accent", "refresh", "Yeniden başlatma sonrası geri yüklendi") : null,
      m.restore_pending ? MT5.chip("badge-danger", "clock", "Canlı, hesap denetimini bekliyor") : null]);
    var facts = [kv(KUI.t("Açılış modu (ortam)"), modeLabel(m.boot_value || shown))];
    if (m.override) {
      facts.push(el("div", { "data-key": "expires" }, el("dt", { text: "Açılış moduna dönüşe kalan" }),
        el("dd", { class: "num", id: "mode-left", text: m.override_expires_at ? "—" : KUI.t("süresiz") })));
    } else {
      facts.push(kv(KUI.t("Panelden değiştirilebilir"), KUI.t(m.can_change_in_panel ? "evet" : "hayır")));
    }
    if (m.restored && m.restored_at) facts.push(kv(KUI.t("Geri yüklendi"), MT5.clock(Date.parse(m.restored_at) / 1000)));
    MT5.patch("#mode-facts", facts);
    var note = $("#mode-restore-note");
    if (note) {
      note.hidden = !(m.restore_pending || m.restored);
      setText("mode-restore-text", m.restore_pending
        ? "Canlı mod, canlı hesap denetimini bekliyor: kayıtlı canlı seçim ilk EA senkronunda hesap doğrulanınca geri yüklenecek; o zamana dek açılış modu geçerli."
        : m.restored ? MT5.k(m.restored_note ? "mode.restored" : "", m.restored_note || "Yeniden başlatma sonrası geri yüklendi") : " ");
    }
    startCountdown(m.override ? expiryTs(m.override_expires_at) : null);
    renderModeControl(m);
  }
  function startCountdown(expiresAt) {
    if (countdown) { clearInterval(countdown); countdown = null; }
    if (!expiresAt) return;
    function tick() {
      var node = document.getElementById("mode-left");
      if (!node) return;
      var left = Number(expiresAt) - Date.now() / 1000;
      node.textContent = left > 0 ? MT5.duration(left) : KUI.t("süre doldu");
    }
    tick();
    countdown = setInterval(tick, 1000);
  }
  /* mode.set listed by the registry: a segmented dry | demo | live control (each target gated by mode_targets) that
     runs through the shared two-step dialog (live: typed phrase). Otherwise the read-only "how to change" list. */
  function renderModeControl(m) {
    var host = $("#mode-control");
    var a = window.MT5A && MT5A.get("mode.set");
    var how = el("details", { class: "conn-how", "data-key": "how" }, el("summary", { text: "Mod nasıl değiştirilir?" }),
      el("ol", { class: "howto" }, (m.how_to_change || []).map(function (s, i) { return el("li", { text: MT5.k("mode.how." + i, s) }); })),
      m.live_requires ? el("p", { class: "small muted", text: MT5.k("mode.live_requires", m.live_requires) }) : null);
    if (!a) { MT5.patch(host, [how]); return; }
    var p = MT5A.param(a, "mode") || { choices: ["dry", "demo", "live"] };
    var targets = a.mode_targets || {};
    var cur = m.value || effective;
    var seg = el("div", { class: "segmented mode-switch", role: "group", "aria-label": "Modu değiştir" });
    var blocked = [];
    (p.choices || []).forEach(function (v) {
      var tg = targets[v] || {};
      var b = el("button", { type: "button", lang: "en", "data-mode-choice": v, "aria-pressed": v === cur ? "true" : "false", text: modeLabel(v) });
      var off = v !== cur && (tg.available === false || !a.available);
      if (off) {
        var why = MT5.errorText({ code: tg.unavailable_code || a.unavailable_code, message: tg.unavailable_reason || a.unavailable_reason || "", status: 409 });
        b.setAttribute("aria-disabled", "true");
        b.title = why;
        blocked.push(MT5.fmt("{0}: {1}", modeLabel(v), why));
      }
      seg.appendChild(b);
    });
    var nodes = [el("span", { class: "label", text: "Modu değiştir" }), seg,
      el("p", { class: "hint", text: "İki adımlı onay. Canlıya geçiş ayrıca yazılı ifade ve ön koşullar ister. Seçilen mod kaydedilir ve yeniden başlatmadan sonra da geçerli kalır; hesap profilleri varsa MT5 hedef hesapla yeniden başlar. Açık pozisyonlara dokunulmaz." })];
    blocked.forEach(function (t) { nodes.push(el("p", { class: "small neg", text: t })); });
    nodes.push(how);
    MT5.patch(host, [el("div", { class: "stack-sm", "data-key": "control" }, nodes)]);
  }
  function onModeClick(e) {
    var b = e.target.closest("button[data-mode-choice]");
    if (!b) return;
    if (b.getAttribute("aria-pressed") === "true") return;
    if (b.getAttribute("aria-disabled") === "true") { KUI.toast(b.title, { kind: "info" }); return; }
    MT5A.run("mode.set", { mode: b.getAttribute("data-mode-choice") }, {
      after: function () { MT5.refreshShell().catch(function () {}); refresh(); } });
  }

  function renderAccount(c) {
    var a = c.account || {};
    MT5.patch("#acc-kind", [kindChip(a.kind)]);
    setText("acc-sub", a.connected ? "EA hesap bilgisini gönderiyor" : "Hesap bilgisi henüz gelmedi: uzak ekrandan MT5'e giriş yapın.");
    MT5.patch("#acc-kv", [
      kv(KUI.t("Hesap numarası"), a.login_masked, "num t-mono"),
      kv(KUI.t("Sunucu"), a.server),
      kv(KUI.t("Kaldıraç"), a.leverage ? "1:" + a.leverage : null, "num"),
      kv(KUI.t("Para birimi"), a.currency),
      kv(KUI.t("Profil"), profileName(a.profile))]);
  }
  function renderEa(c) {
    var e = c.ea || {};
    MT5.patch("#ea-chip", [e.connected ? MT5.chip("badge-success", "activity", "Bağlı") : MT5.chip("badge-danger", "alert", "Bağlı değil")]);
    MT5.patch("#ea-kv", [
      kv(KUI.t("Son senkron"), e.last_sync_seconds === null || e.last_sync_seconds === undefined ? KUI.t("hiç") : MT5.ago(e.last_sync_seconds)),
      kv(KUI.t("EA sürümü"), e.version)]);
  }
  function renderVnc(c) {
    var v = c.vnc || {};
    MT5.patch("#vnc-chip", [v.available ? MT5.chip("badge-success", "check", "Hazır")
      : v.reason === "disabled" ? MT5.chip("badge-outline", "lock", "Kapalı") : MT5.chip("badge-danger", "alert", "Ulaşılamıyor")]);
    setText("vnc-text", v.available ? "Düğme uzak ekranı yeni sekmede açar; noVNC VNC şifresini sorar. Bağlantı bileti 30 sn geçerli ve tek kullanımlıktır."
      : v.reason === "disabled" ? "Uzak ekran bu kurulumda panelden kapalı (VNC_PROXY_ENABLED=false). Hesaba otomatik giriş bilgileriyle girebilirsiniz."
        : "Uzak ekran sunucusu şu an yanıt vermiyor; MT5 konteyneri açılıyor olabilir. Birkaç saniye sonra yeniden deneyin.");
  }
  function renderAuto(c) {
    var a = c.autologin || {};
    MT5.patch("#auto-chip", [a.configured ? MT5.chip("badge-success", "check", "Ayarlı") : MT5.chip("badge-outline", "info", "Ayarlı değil"),
      a.source === "ui" ? MT5.chip("badge-accent", "user", "panelden") : a.source === "env" ? MT5.chip("", "sliders", "ortamdan") : null]);
    MT5.patch("#auto-kv", [kv(KUI.t("Hesap"), a.login_masked, "num t-mono"), kv(KUI.t("Sunucu"), a.server)]);
  }
  function renderSteps(c) {
    var steps = c.steps || [];
    MT5.patch("#steps", steps.map(function (s) {
      return el("li", { "data-ok": s.done ? "true" : "false", "data-key": s.id },
        el("span", { class: "tick" }, KUI.icon(s.done ? "check" : "clock")),
        el("div", null, el("span", { class: "t-strong", text: MT5.k("conn.step." + s.id, s.title) }),
          el("span", { class: "sub", text: MT5.k("conn.step." + s.id + ".hint", s.hint) })),
        MT5.chip(s.done ? "badge-success" : "badge-outline", s.done ? "check" : "clock", s.done ? "Tamam" : "Bekliyor"));
    }));
    var done = steps.filter(function (s) { return s.done; }).length;
    MT5.patch("#steps-progress", [MT5.chip(done === steps.length ? "badge-success" : "badge-outline", done === steps.length ? "check" : "list",
      MT5.fmt("{0} / {1} adım tamam", done, steps.length))]);
  }

  function profileName(p) { return KUI.t(p === "demo" ? "Demo hesap" : p === "live" ? "Canlı hesap" : "Bilinmiyor"); }
  /* account profiles (demo / live): which one is active, each one's state, and the live account-switch progress */
  var swTimer = null;
  function renderProfiles(c) {
    var ps = c.profiles;
    var host = $("#profiles");
    if (!host || !ps) return;
    $("#profiles-card").hidden = false;
    var cards = ["demo", "live"].map(function (name) {
      var p = ps[name] || {};
      var active = ps.active === name;
      return el("div", { class: "conn-profile" + (active ? " is-active" : ""), "data-key": name },
        el("div", { class: "conn-profile-head" }, el("strong", { text: profileName(name) }),
          active ? MT5.chip("badge-accent", "check", "ETKİN") : null,
          p.configured ? MT5.chip("badge-success", "check", "Tanımlı") : MT5.chip("badge-outline", "info", "Tanımlı değil"),
          p.source === "ui" ? MT5.chip("", "user", "panelden") : p.source === "env" ? MT5.chip("", "sliders", "ortamdan") : null),
        el("dl", { class: "kv-grid conn-kv" }, kv(KUI.t("Hesap numarası"), p.login_masked, "num t-mono"), kv(KUI.t("Sunucu"), p.server)));
    });
    var nodes = [autoSwitch(ps), el("div", { class: "conn-profiles", "data-key": "cards" }, cards)];
    if (!ps.configured_any) nodes.push(el("p", { class: "small muted", "data-key": "none", text: "Hesap profili tanımlı değil: tek hesap (MT5_LOGIN) ya da uzak ekrandan girilen hesap kullanılır. Profilleri Kurulum sihirbazından ekleyin." }));
    else nodes.push(el("p", { class: "small muted", "data-key": "hint", text: "Mod değişince MT5 hedef profille yeniden başlar (1-3 dk). Etkin profil, bağlı hesabın parmak iziyle eşleşir." }));
    nodes.push(el("div", { class: "row", "data-key": "edit-accounts" },
      el("button", { class: "btn btn-sm", type: "button", "data-edit-accounts": "" }, KUI.icon("wand"), "Hesapları düzenle")));
    var sw = ps.switching || { state: "idle" };
    if (sw.state && sw.state !== "idle") nodes.push(switchPanel(sw));
    MT5.patch(host, nodes);
    tickSwitch(sw);
  }
  /* "Hesaba otomatik gir": the same switch as in the wizard (PUT /wizard/MT5_AUTO_LOGIN) */
  function autoSwitch(ps) {
    var on = ps.auto_login !== false;
    var cb = el("input", { type: "checkbox", class: "switch", id: "conn-auto-login", role: "switch", "aria-describedby": "conn-auto-login-help" });
    cb.checked = on;
    cb.addEventListener("change", function () {
      var want = cb.checked;
      cb.disabled = true;
      KUI.api("/wizard/MT5_AUTO_LOGIN", { method: "PUT", body: { value: want } }).then(function () {
        KUI.toast(KUI.t(want ? "Otomatik giriş açıldı." : "Otomatik giriş kapatıldı."), { kind: "success" });
        return MT5.refreshConnection();
      }).catch(function (e) { cb.checked = !want; MT5.errorToast(e); }).then(function () { cb.disabled = false; });
    });
    return el("div", { class: "wiz-switch-card", "data-key": "auto-switch-" + (on ? "on" : "off") },
      el("div", { class: "wiz-switch-row" }, el("label", { for: "conn-auto-login", class: "wiz-switch-label", text: KUI.t("Hesaba otomatik gir") }), cb),
      el("p", { class: "hint", id: "conn-auto-login-help", "aria-live": "polite", text: KUI.t(on ? AUTO_ON : AUTO_OFF) }));
  }
  var AUTO_ON = "Açık: MT5 her açılışta seçili moda ait hesapla (demo ya da canlı) kendisi giriş yapar. Mod değişince MT5 hedef hesapla yeniden başlar (1-3 dk).";
  var AUTO_OFF = "Kapalı: MT5'e hiçbir giriş bilgisi yazılmaz. Hesaba uzak ekrandan siz girersiniz ve mod değişince hesap kendiliğinden değişmez. Canlı moda geçmeden önce canlı hesaba girmiş olmalısınız.";
  function switchPanel(sw) {
    var order = ["restarting", "waiting_for_account", "done"];
    var labels = { restarting: "MT5 yeniden başlatılıyor", waiting_for_account: "Hesap bekleniyor", done: "Etkin" };
    var failed = sw.state === "failed";
    var at = order.indexOf(sw.state);
    var steps = order.map(function (s, i) {
      var st = failed ? (i === 0 ? "fail" : "") : i < at ? "done" : i === at ? "now" : "";
      return el("li", { "data-state": st || "todo" }, KUI.icon(st === "done" ? "check" : st === "fail" ? "alert" : st === "now" ? "clock" : "info"),
        el("span", { text: failed && i === 0 ? "Başarısız" : labels[s] }));
    });
    return el("div", { class: "callout conn-switch" + (failed ? " callout-danger" : ""), role: "status", "aria-live": "polite", "data-key": "switch-" + sw.state },
      el("div", { class: "stack-sm grow" },
        el("strong", { text: MT5.fmt("Hesap değişimi: {0}", profileName(sw.target)) }),
        el("ol", { class: "conn-switch-steps" }, steps),
        el("span", { text: MT5.k(sw.note_key, sw.note || SWITCH_TEXT[sw.note_key] || "") }),
        !failed && currentMode === "locked" ? el("div", { class: "row" },   // locked: dry/demo cancel the switch and go there
          el("button", { class: "btn btn-sm", type: "button", "data-cancel-switch": "dry" }, KUI.icon("x"), "İptal et ve dry'ye geç"),
          el("button", { class: "btn btn-sm", type: "button", "data-cancel-switch": "demo" }, KUI.icon("x"), "İptal et ve demo'ya geç"))
          : !failed && CANCELLABLE[currentMode] ? el("div", { class: "row" }, el("button", { class: "btn btn-sm", type: "button", "data-cancel-switch": currentMode },
          KUI.icon("x"), "Bekleyen geçişi iptal et")) : null,
        sw.timeout_at && !failed ? el("span", { class: "small" }, KUI.t("Zaman aşımına kalan:"), " ", el("span", { class: "num", id: "switch-left", text: "—" })) : null));
  }
  var CANCELLABLE = { dry: 1, demo: 1, live: 1, locked: 1 }, currentMode = null;
  /* "cancel pending switch" = mode.set with the CURRENT mode (two steps, no phrase); the preview says cancel_pending */
  function onCancelSwitch(e) {
    var b = e.target.closest("[data-cancel-switch]");
    if (!b) return;
    MT5A.run("mode.set", { mode: b.getAttribute("data-cancel-switch") }, { title: KUI.t("Bekleyen hesap değişimi iptal edilsin mi?"),
      after: function () { MT5.refreshShell().catch(function () {}); refresh(); } });
  }
  var SWITCH_TEXT = { "switch.restarting": "MT5 hedef hesapla yeniden başlatılıyor.", "switch.waiting_for_account": "Hedef hesabın EA senkronu bekleniyor.",
    "switch.failed": "Hesap değişimi başarısız; mod değişmedi.", "switch.failed_demo": "Demo hesap süresinde bağlanmadı; demo modu gerçek hesapta işlem yapmaz." };
  function tickSwitch(sw) {
    if (swTimer) { clearInterval(swTimer); swTimer = null; }
    var end = sw && sw.timeout_at ? Date.parse(sw.timeout_at) : NaN;
    if (isNaN(end) || sw.state === "failed") return;
    function tick() {
      var n = document.getElementById("switch-left");
      if (!n) return;
      var left = (end - Date.now()) / 1000;
      n.textContent = left > 0 ? MT5.duration(left) : KUI.t("süre doldu");
    }
    tick();
    swTimer = setInterval(tick, 1000);
  }

  function render(c) {
    last = c;
    currentMode = (c.mode || {}).value || null;
    renderMode(c);
    renderAccount(c);
    renderEa(c);
    renderVnc(c);
    renderAuto(c);
    renderProfiles(c);
    renderSteps(c);
  }
  var poller = null;
  function refresh() { if (poller) poller.refresh(); }

  document.addEventListener("DOMContentLoaded", function () {
    MT5.ownConnection();
    MT5.onConnection(render);
    MT5.onOverview(function (o) { var e = o.mode && o.mode.effective; if (e !== effective) { effective = e; if (last) renderMode(last); } });
    MT5A.onRegistry(function () { if (last) renderModeControl(last.mode || {}); });
    MT5A.load().catch(function () {});
    $("#mode-control").addEventListener("click", onModeClick);
    $("#profiles").addEventListener("click", onCancelSwitch);
    $("#profiles").addEventListener("click", function (e) { if (e.target.closest("[data-edit-accounts]") && window.MT5Wizard) MT5Wizard.open(3); });
    $("#auto-edit").addEventListener("click", function () { if (window.MT5Wizard) MT5Wizard.open(3); });
    poller = MT5.live(function () { return Promise.all([MT5.refreshConnection(), MT5A.load()]); }, 5000);
  });
})();
