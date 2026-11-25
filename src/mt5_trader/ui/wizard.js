/* mt5-trader admin UI — first-run setup wizard (window.MT5Wizard), like km-ai's.
   Opens by itself on the overview while GET /ui/api/wizard says done:false (unless "Sonra" was chosen in this tab
   session), and from the "Kurulum sihirbazı" menu item / the connection page ([data-open-wizard], or /ui/?wizard=1).
   Steps: 1 language, 2 panel access, 3 Telegram (optional), 4 MT5 account (optional), 5 summary -> POST /wizard/complete.
   Each field saves on its own (PUT /wizard/{name}); values from the environment show as filled with a masked preview
   and an "override" action; secrets are write-only: the input is cleared after a save and never kept in JS. */
(function () {
  "use strict";
  var el = KUI.el, t = KUI.t;
  var STEPS = [
    { id: "language", label: "Dil" },
    { id: "access", label: "Panel erişimi" },
    { id: "telegram", label: "Telegram" },
    { id: "mt5", label: "MT5 hesabı" },
    { id: "summary", label: "Özet" }
  ];
  var LATER_KEY = "mt5ui.wizard.later", RESUME_KEY = "mt5ui.wizard.resume";
  var d = null, state = null, step = 0, skipped = {}, overriding = {};

  function ss(key, value) {
    try { if (value === undefined) return sessionStorage.getItem(key); if (value === null) sessionStorage.removeItem(key); else sessionStorage.setItem(key, value); }
    catch (e) { return null; }
    return null;
  }
  function fieldOf(name) {
    var fs = (state && state.fields) || [];
    for (var i = 0; i < fs.length; i++) if (fs[i].name === name) return fs[i];
    return null;
  }
  function putField(f) {
    var fs = state.fields;
    for (var i = 0; i < fs.length; i++) if (fs[i].name === f.name) fs[i] = f;
  }

  // ------------------------------------------------------------------ shell
  function build() {
    var titleId = "wiz-title";
    var x = el("button", { class: "btn btn-ghost btn-sm wiz-later", type: "button", title: "Sihirbazı kapat; daha sonra menüden açabilirsiniz" }, "Sonra", KUI.icon("x"));
    var stepper = el("ol", { class: "wiz-steps", "aria-label": "Adımlar" });
    STEPS.forEach(function (s, i) {
      var b = el("button", { type: "button", class: "wiz-step", "data-step": String(i), "aria-label": MT5.fmt("Adım {0}: {1}", i + 1, t(s.label)) },
        el("span", { class: "wiz-step-no", "aria-hidden": "true", text: String(i + 1) }), el("span", { class: "wiz-step-label", text: s.label }));
      b.addEventListener("click", function () { go(i); });
      stepper.appendChild(el("li", null, b));
    });
    var node = el("dialog", { class: "modal wiz-modal", "aria-labelledby": titleId },
      el("div", { class: "wiz-head" },
        el("div", { class: "wiz-brand" }, el("span", { class: "eyebrow", text: "Kurulum sihirbazı" }), el("h2", { id: titleId, class: "wiz-title", text: " " })),
        x),
      stepper,
      el("div", { class: "wiz-body", tabindex: "-1" }),
      el("div", { class: "wiz-foot" }));
    x.addEventListener("click", function () { ss(LATER_KEY, "1"); close(); });
    node.addEventListener("cancel", function (e) { e.preventDefault(); ss(LATER_KEY, "1"); close(); });
    node.addEventListener("keydown", function (e) {
      if (e.key !== "Tab") return;
      var f = KUI.$all("button, [href], input, select, textarea", node).filter(function (n) { return !n.disabled && n.offsetParent !== null; });
      if (!f.length) return;
      if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
    });
    return node;
  }
  function body() { return d.querySelector(".wiz-body"); }
  function foot() { return d.querySelector(".wiz-foot"); }
  function close() {
    if (!d) return;
    if (d.open) d.close();
    d.remove();
    d = null;
    document.documentElement.classList.remove("act-open");
    var u = new URL(location.href);
    if (u.searchParams.has("wizard")) { u.searchParams.delete("wizard"); history.replaceState(null, "", u.pathname + u.search + u.hash); }
  }
  function skeleton() {
    return el("div", { class: "stack", "aria-hidden": "true" },
      el("span", { class: "skeleton sk sk-l" }), el("span", { class: "skeleton sk sk-m sk-thin" }),
      el("span", { class: "skeleton sk sk-input" }), el("span", { class: "skeleton sk sk-input" }));
  }

  function open(at) {
    if (d) { go(at || 0); return; }
    d = build();
    document.body.appendChild(d);
    document.documentElement.classList.add("act-open");
    if (typeof d.showModal === "function") d.showModal(); else d.setAttribute("open", "");
    KUI.clear(body()).appendChild(skeleton());
    d.querySelector(".wiz-title").textContent = t(STEPS[at || 0].label);
    MT5.wizardState(true).then(function (w) {
      state = w;
      if (!d) return;
      go(typeof at === "number" ? at : 0);
    }).catch(function (err) {
      if (!d) return;
      KUI.clear(body()).appendChild(el("div", { class: "callout callout-danger", role: "alert" }, KUI.icon("alert"),
        el("div", null, el("strong", { text: "Sihirbaz yüklenemedi." }), " ", el("span", { text: MT5.errorText(err) }))));
    });
  }

  function go(i) {
    if (!d || !state) return;
    step = Math.max(0, Math.min(STEPS.length - 1, i));
    var s = STEPS[step];
    d.querySelector(".wiz-title").textContent = t(stepTitle(s.id));
    KUI.$all(".wiz-step", d).forEach(function (b, n) {
      b.removeAttribute("aria-current");
      b.classList.toggle("is-done", n < step || (n !== step && stepDone(STEPS[n].id)));
      if (n === step) b.setAttribute("aria-current", "step");
    });
    var b = body();
    KUI.clear(b);
    if (readOnly()) b.appendChild(readOnlyNote());
    b.appendChild(RENDER[s.id]());
    if (s.id === "summary") {          // notes and bot status may have changed since the wizard opened
      MT5.wizardState(true).then(function (w) {
        state = w;
        if (d && STEPS[step].id === "summary") { KUI.clear(b); if (readOnly()) b.appendChild(readOnlyNote()); b.appendChild(RENDER.summary()); }
      }).catch(function () {});
    }
    renderFoot();
    b.scrollTop = 0;
    if (!MT5.reduced()) MT5.enter(b.firstChild);
    var first = b.querySelector("button, input, select, a");
    (first || b).focus();
  }
  function stepTitle(id) {
    return { language: "Dil seçin", access: "Panel erişimi", telegram: "Telegram botu (isteğe bağlı)", mt5: "MT5 hesabı (isteğe bağlı)", summary: "Özet" }[id];
  }
  function stepDone(id) {
    if (id === "language") { var f = fieldOf("UI_LANGUAGE"); return !!f && f.source !== "default"; }
    if (id === "access") return true;
    if (id === "telegram") return !!(fieldOf("TELEGRAM_BOT_TOKEN") || {}).filled;
    if (id === "mt5") return ["MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"].every(function (n) { return (fieldOf(n) || {}).filled; });
    return !!state.done;
  }
  function renderFoot() {
    var f = foot();
    KUI.clear(f);
    var back = el("button", { class: "btn btn-ghost", type: "button" }, "Geri");
    back.disabled = step === 0;
    back.addEventListener("click", function () { go(step - 1); });
    f.appendChild(back);
    f.appendChild(el("span", { class: "grow" }));
    if (step < STEPS.length - 1) {
      if (step > 1) {
        var skip = el("button", { class: "btn btn-ghost", type: "button" }, "Bu adımı atla");
        skip.addEventListener("click", function () { skipped[STEPS[step].id] = true; go(step + 1); });
        f.appendChild(skip);
      }
      var next = el("button", { class: "btn btn-primary", type: "button" }, "İleri", KUI.icon("arrow-right"));
      next.addEventListener("click", function () { delete skipped[STEPS[step].id]; go(step + 1); });
      f.appendChild(next);
    } else if (readOnly()) {
      var shut = el("button", { class: "btn", type: "button" }, "Kapat");
      shut.addEventListener("click", function () { ss(LATER_KEY, "1"); close(); });
      f.appendChild(shut);
    } else {
      var done = el("button", { class: "btn btn-primary", type: "button" }, KUI.icon("check"), "Kurulumu tamamla");
      done.addEventListener("click", function () {
        KUI.busy(done, KUI.api("/wizard/complete", { method: "POST", body: {} }).then(function (w) {
          state = w;
          ss(LATER_KEY, null);
          close();
          KUI.toast(t("Kurulum tamamlandı. Sihirbazı istediğiniz zaman menüden yeniden açabilirsiniz."), { kind: "success" });
          MT5.wizardState(true).catch(function () {});
        }).catch(MT5.errorToast));
      });
      f.appendChild(done);
    }
  }

  // ------------------------------------------------------------------ building blocks
  function lead(text) { return el("p", { class: "wiz-lead", text: text }); }
  function note(n, kind) {
    return el("div", { class: "callout" + (kind === "danger" ? " callout-danger" : "") }, KUI.icon(kind === "danger" ? "alert" : "info"),
      el("span", { text: typeof n === "string" ? t(n) : MT5.k(n) }));
  }
  function sourceChip(f) {
    if (f.source === "ui") return MT5.chip("badge-accent", "user", "panelde kayıtlı");
    if (f.source === "env") return MT5.chip("", "sliders", "ortamdan");
    return MT5.chip("badge-outline", "info", f.filled ? "varsayılan" : "boş");
  }
  function previewOf(f) {
    if (!f.filled) return "";
    if (f.name === "ALLOWED_CHAT_IDS") return MT5.fmt("{0} kimlik: {1}", f.count || 0, f.preview || "");
    if (f.preview) return f.preview;
    if (f.value !== undefined && f.value !== null && f.kind !== "secret") return String(f.value);
    return "…";
  }

  /* one wizard field (from the API schema). opts.test: show "Test et" (token). Re-rendered in place after a save. */
  function fieldCard(name, opts) {
    opts = opts || {};
    var host = el("div", { class: "wiz-field", "data-field": name });
    function render(applied) {
      var f = fieldOf(name);
      KUI.clear(host);
      if (!f) return;
      var id = "wiz-" + name;
      var secret = f.kind === "secret";
      var locked = readOnly() || f.can_edit === false;      // unprotected session: show, never write
      var envLocked = !locked && f.source === "env" && f.filled && !overriding[name];
      var input = el("input", { class: "input", id: id, name: name, type: secret ? "password" : "text", autocomplete: secret ? "new-password" : "off",
        spellcheck: "false", inputmode: name === "MT5_LOGIN" ? "numeric" : f.kind === "number" ? "decimal" : null,
        placeholder: placeholder(f), "aria-describedby": id + "-help " + id + "-err" });
      if (!secret && f.value !== undefined && f.value !== null && f.source === "ui") input.value = String(f.value);
      var err = el("span", { class: "error-text", id: id + "-err", "aria-live": "polite" });
      var save = el("button", { class: "btn btn-primary", type: "submit" }, "Kaydet");
      var actions = locked ? [] : [save];
      var testOut = null;
      if (locked) { input.disabled = true; host.classList.add("wiz-readonly"); }
      if (opts.test && !locked) {
        var test = el("button", { class: "btn", type: "button" }, KUI.icon("message"), "Test et");
        testOut = el("p", { class: "small wiz-test", "aria-live": "polite" });
        test.addEventListener("click", function () {
          var typed = input.value.trim();
          KUI.busy(test, KUI.api("/wizard/test-bot", { method: "POST", body: typed ? { token: typed } : {} }).then(function (r) {
            testOut.className = "small wiz-test pos";
            testOut.textContent = r.username ? MT5.fmt("Bağlantı tamam: @{0}", r.username) : t("Bağlantı tamam.");
            if (r.saved) MT5.wizardState(true).then(function (w) { state = w; }).catch(function () {});
          }).catch(function (e2) { testOut.className = "small wiz-test neg"; testOut.textContent = MT5.errorText(e2); }));
        });
        actions.push(test);
      }
      var form = el("form", { class: "wiz-form", novalidate: true },
        el("div", { class: "input-group wiz-input" }, input, actions));
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var raw = input.value;
        if (!raw.trim()) { err.textContent = t("Önce bir değer girin."); input.setAttribute("aria-invalid", "true"); return; }
        var value = f.kind === "number" ? Number(String(raw).replace(",", ".")) : raw;
        err.textContent = "";
        KUI.busy(save, KUI.api("/wizard/" + encodeURIComponent(name), { method: "PUT", body: { value: value } }).then(function (r) {
          input.value = "";                     // a secret never stays in the page after a save
          raw = null; value = null;
          putField(r.field);
          delete overriding[name];
          render(r.applied);
          KUI.toast(MT5.fmt("{0} kaydedildi.", MT5.k(f.label_key, f.label)), { kind: "success" });
          if (opts.onSaved) opts.onSaved(r);
        }).catch(function (e2) {
          input.value = secret ? "" : input.value;
          err.textContent = MT5.errorText(e2);
          input.setAttribute("aria-invalid", "true");
          input.focus();
        }));
      });
      var head = el("div", { class: "wiz-field-head" },
        el("label", { for: id, text: MT5.k(f.label_key, f.label) }), sourceChip(f));
      var parts = [head, el("p", { class: "hint", id: id + "-help", text: MT5.k(f.help_key, f.help) })];
      var pv = previewOf(f);
      if (f.filled && (secret || f.kind === "list" || name === "MT5_LOGIN" || envLocked)) {
        parts.push(el("p", { class: "wiz-preview" }, KUI.icon("lock", "muted"),
          el("span", { class: "muted", text: f.source === "env" ? "Ortam değişkeninden:" : "Kayıtlı:" }), " ", el("span", { class: "t-mono", text: pv })));
      }
      if (envLocked) {
        var ov = el("button", { class: "btn btn-sm", type: "button" }, KUI.icon("sliders"), "Panelde geçersiz kıl");
        ov.title = t("Panelde kaydedilen değer ortam değişkeninin üstüne yazar; Sıfırla ile ortam değerine dönülür.");
        ov.addEventListener("click", function () { overriding[name] = true; render(); var i2 = host.querySelector("input"); if (i2) i2.focus(); });
        parts.push(el("div", { class: "row" }, ov));
      } else {
        parts.push(form);
      }
      if (f.source === "ui" && !locked) {
        var reset = el("button", { class: "btn btn-ghost btn-sm", type: "button" }, KUI.icon("refresh"), f.env_set ? "Ortam değerine dön" : "Kaldır");
        reset.addEventListener("click", function () {
          KUI.busy(reset, KUI.api("/wizard/" + encodeURIComponent(name), { method: "DELETE" }).then(function (r) {
            putField(r.field);
            render(r.applied);
            KUI.toast(MT5.fmt("{0} sıfırlandı.", MT5.k(f.label_key, f.label)));
          }).catch(MT5.errorToast));
        });
        parts.push(el("div", { class: "row" }, reset));
      }
      parts.push(err);
      if (testOut) parts.push(testOut);
      if (applied && applied.notes && applied.notes.length) {
        parts.push(el("ul", { class: "wiz-applied" }, applied.notes.map(function (n) { return el("li", null, KUI.icon("check", "pos"), el("span", { text: MT5.k(n) })); })));
      }
      if (f.restart_required && f.restart_reason && !opts.quietRestart) parts.push(note(f.restart_reason));
      parts.forEach(function (p) { host.appendChild(p); });
    }
    render();
    return host;
  }
  function placeholder(f) {
    if (f.kind === "secret") return f.filled ? t("değişmedi — yenisini yazın") : (f.name === "TELEGRAM_BOT_TOKEN" ? "123456789:ABC…" : "••••••••");
    if (f.name === "ALLOWED_CHAT_IDS") return "123456789, -1001234567890";
    if (f.name === "MT5_LOGIN") return f.filled ? t("değişmedi — yenisini yazın") : "12345678";
    if (f.name === "MT5_SERVER") return "Exness-MT5Trial9";
    return "";
  }

  // ------------------------------------------------------------------ steps
  var RENDER = {
    language: function () {
      var cur = KUI.lang();
      function choice(code, name, sub) {
        var b = el("button", { class: "wiz-lang", type: "button", lang: code, "aria-pressed": cur === code ? "true" : "false" },
          el("span", { class: "wiz-lang-code", "aria-hidden": "true", text: code.toUpperCase() }),
          el("span", { class: "wiz-lang-text" }, el("strong", { text: name }), el("span", { class: "small muted", text: sub })),
          cur === code ? KUI.icon("check") : null);
        // the language names stay in their own language (not translated)
        b.querySelector("strong").textContent = name;
        b.querySelector(".small").textContent = sub;
        b.addEventListener("click", function () {
          if (code === KUI.lang()) {
            KUI.busy(b, KUI.api("/wizard/UI_LANGUAGE", { method: "PUT", body: { value: code } }).then(function (r) {
              putField(r.field); go(1);
            }).catch(function () { go(1); }));
            return;
          }
          ss(RESUME_KEY, "1");
          KUI.busy(b, MT5.setLanguage(code));
        });
        return b;
      }
      return el("div", { class: "stack" },
        lead("Panel dili. Seçim bu tarayıcıda ve sunucuda saklanır; başka bir tarayıcı da aynı dille açılır. Üst çubuktaki TR | EN düğmesiyle her an değiştirebilirsiniz."),
        el("div", { class: "wiz-langs" }, choice("tr", "Türkçe", "Arayüz Türkçe"), choice("en", "English", "Interface in English")));
    },

    access: function () {
      var a = state.auth || {};
      var items = [];
      if (a.signed_in_with === "komuta") items.push(["check", "Komuta kimliğiyle giriş yaptınız. Komuta girişi iletildiği sürece panel parolası sorulmaz."]);
      else if (a.signed_in_with === "password") items.push(["check", "Panel parolasıyla giriş yaptınız."]);
      if (a.mode === "auto") items.push(["info", "Giriş yöntemi: otomatik. Komuta kimliği iletilirse onunla, iletilmezse panel parolasıyla girilir."]);
      else if (a.mode === "komuta") items.push(["info", "Giriş yöntemi: yalnız Komuta kimliği (UI_AUTH=komuta)."]);
      else if (a.mode === "password") items.push(["info", "Giriş yöntemi: yalnız panel parolası (UI_AUTH=password)."]);
      if (a.password_source === "env") items.push(["lock", "Parola UI_PASSWORD ortam değişkeninden geliyor; değiştirmek için ortam değişkenini değiştirin."]);
      else if (a.password_set) items.push(["key", "Parolayı unutursanız giriş sayfasındaki 'Parolamı unuttum' bağlantısı servis günlüğüne tek kullanımlık bir kod yazar."]);
      items.push(["shield", "Giriş koruması bu panelde kapatılamaz: para hareketi yapan işlemler her zaman oturum + iki adımlı onay ister."]);
      var nodes = [lead("Panele kimin girebileceği. Burada yeni bir şey ayarlamanız gerekmez; durum yalnız bilgi içindir."),
        el("ul", { class: "wiz-list" }, items.map(function (x) { return el("li", null, KUI.icon(x[0], x[0] === "check" ? "pos" : "muted"), el("span", { text: x[1] })); }))];
      if (a.setup_required) {
        nodes.push(el("div", { class: "callout" }, KUI.icon("key"), el("div", { class: "stack-sm" },
          el("strong", { text: "Panel parolası henüz belirlenmedi." }),
          el("span", { text: "Servis günlüğündeki 'Kurulum kodu / setup code' satırında tek kullanımlık bir kod var. Kurulum sayfasında bu kodla bir parola belirleyin." }),
          el("a", { class: "btn btn-sm", href: "/ui/setup" }, "Kurulum sayfasını aç", KUI.icon("arrow-right")))));
      }
      (state.notes || []).forEach(function (n) { if (n.key === "note.password_optional") nodes.push(note(n)); });
      return el("div", { class: "stack" }, nodes);
    },

    telegram: function () {
      var b = state.bot || {};
      var chips = [b.configured ? MT5.chip("badge-success", "check", "Token var") : MT5.chip("badge-outline", "info", "Token yok"),
        b.running ? MT5.chip("badge-success", "activity", "Bot çalışıyor") : MT5.chip("badge-outline", "clock", "Bot çalışmıyor"),
        MT5.chip("badge-outline", "user", MT5.fmt("{0} izinli sohbet", b.allowed_chats || 0))];
      if (b.username) chips.push(MT5.chip("badge-accent", "message", "@" + b.username));
      var nodes = [lead("Telegram botu isteğe bağlıdır: MT5, uzak ekran ve bu panel onsuz da tam çalışır. Bot, paneldeki işlemlerin aynısını sohbetten onay düğmesiyle yapar."),
        el("div", { class: "row" }, chips),
        fieldCard("TELEGRAM_BOT_TOKEN", { test: true, onSaved: refreshBot }),
        fieldCard("ALLOWED_CHAT_IDS", { onSaved: refreshBot }),
        el("p", { class: "small muted", text: "Sohbet kimliğinizi öğrenmek için bota /id yazın. Listede olmayan sohbet yalnız /id ve /start yanıtı alır; liste boşken bot hiçbir işlem komutu çalıştırmaz." })];
      if (b.live_apply === false) nodes.push(note("Bu serviste Telegram botu başka bir modüle ait: değişiklikler servis yeniden başlatılınca geçerli olur."));
      else nodes.push(note("Token ve sohbet listesi kaydedilince bot hemen yeniden başlatılır; servis yeniden başlatma gerekmez."));
      return el("div", { class: "stack" }, nodes);
    },

    mt5: function () {
      var vnc = el("button", { class: "btn btn-primary btn-lg wiz-vnc", type: "button", "data-vnc": "", "aria-disabled": "true" },
        icon("monitor"), "VNC ile bağlan (uzak ekran)");
      MT5.refreshConnection().catch(function () {});
      return el("div", { class: "stack" },
        lead("MT5 hesabına iki yoldan girilir. Önerilen: uzak ekranda MT5'i açıp Dosya → İşlem Hesabına Giriş ile girin; oturum diskte kalır. Ya da aşağıya otomatik giriş bilgilerini yazın."),
        el("div", { class: "wiz-vnc-box" }, vnc,
          el("p", { class: "small muted", text: "Yeni sekmede noVNC açılır ve VNC şifresini sorar. Uzak ekran kapalıysa düğme pasiftir; nedeni üzerine gelince görünür." })),
        el("h3", { class: "wiz-sub", text: "Otomatik giriş (isteğe bağlı)" }),
        restartNote(),
        fieldCard("MT5_LOGIN", { quietRestart: true }), fieldCard("MT5_SERVER", { quietRestart: true }), fieldCard("MT5_PASSWORD", { quietRestart: true }),
        incompleteNote());
    },

    summary: function () {
      var lang = fieldOf("UI_LANGUAGE");
      var tok = fieldOf("TELEGRAM_BOT_TOKEN") || {}, ids = fieldOf("ALLOWED_CHAT_IDS") || {};
      var mt5 = ["MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"].map(fieldOf).filter(Boolean);
      var mt5Filled = mt5.filter(function (f) { return f.filled; }).length;
      function row(ok, title, text) {
        var state2 = ok === true ? ["badge-success", "check", "Ayarlı"] : ok === "partial" ? ["badge-danger", "alert", "Eksik"] : ["badge-outline", "info", "Atlandı"];
        return el("li", null, el("div", { class: "grow" }, el("strong", { text: title }), el("span", { class: "small muted", text: text })), MT5.chip(state2[0], state2[1], state2[2]));
      }
      var langName = (lang && lang.value === "en") || KUI.lang() === "en" ? "English" : "Türkçe";
      var list = el("ul", { class: "wiz-summary" },
        row(true, t("Dil"), langName),
        row(true, t("Panel erişimi"), t(state.auth && state.auth.signed_in_with === "komuta" ? "Komuta kimliği" : "Panel parolası")),
        row(tok.filled && ids.filled ? true : tok.filled ? "partial" : false, t("Telegram botu"),
          tok.filled ? MT5.fmt("token {0} · {1} izinli sohbet", tok.preview || "…", ids.count || 0) : t("İsteğe bağlı; atlandı")),
        row(mt5Filled === 3 ? true : mt5Filled ? "partial" : false, t("MT5 otomatik giriş"),
          mt5Filled === 3 ? t("Hesap numarası, sunucu ve şifre kayıtlı (servis yeniden başlatılınca geçerli)") : mt5Filled ? t("Üç bilgiden biri eksik") : t("Uzak ekrandan giriş yapılabilir")));
      var notes = (state.notes || []).filter(function (n) { return n.key !== "note.password_optional" && n.key !== "note.unprotected_read_only"; }).map(function (n) {
        return note(n, n.key === "note.allowlist_empty" || n.key === "note.mt5_autologin_incomplete" ? "danger" : null);
      });
      return el("div", { class: "stack" },
        lead("Kurulumun özeti. Atlanan adımlar daha sonra bu sihirbazdan ya da Hesap ve bağlantı sayfasından tamamlanabilir."),
        list, notes);
    }
  };
  /* GET /wizard can_edit:false (unprotected / unidentified session): every write would be 403 "unprotected" */
  function readOnly() { return !!state && state.can_edit === false; }
  function readOnlyNote() {
    return el("div", { class: "callout callout-danger wiz-ro-note", role: "alert" }, KUI.icon("lock"),
      el("strong", { text: "Bu panel korumasız çalışıyor; güvenlik için kurulum ayarları yalnızca korumalı oturumda değiştirilebilir." }));
  }
  function restartNote() {
    var f = fieldOf("MT5_LOGIN");
    return f && f.restart_reason ? note(f.restart_reason) : null;
  }
  function incompleteNote() {
    var n = (state.notes || []).filter(function (x) { return x.key === "note.mt5_autologin_incomplete"; })[0];
    return n ? note(n, "danger") : null;
  }
  function refreshBot() {
    MT5.wizardState(true).then(function (w) { state = w; if (d && STEPS[step].id === "telegram") { /* keep focus: update chips only */ var b = body().querySelector(".row"); if (b) { var fresh = RENDER.telegram().querySelector(".row"); b.parentNode.replaceChild(fresh, b); } } }).catch(function () {});
  }
  function icon(name) {
    var s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("class", "icon");
    s.setAttribute("aria-hidden", "true");
    var u = document.createElementNS("http://www.w3.org/2000/svg", "use");
    u.setAttribute("href", KUI.iconHref(name, "/ui/icons.svg"));
    s.appendChild(u);
    return s;
  }

  // ------------------------------------------------------------------ auto open
  document.addEventListener("DOMContentLoaded", function () {
    var url = new URL(location.href);
    var resume = ss(RESUME_KEY) === "1";
    if (resume) ss(RESUME_KEY, null);
    if (url.searchParams.get("wizard") === "1" || resume) { open(resume ? 1 : 0); return; }
    if (document.body.getAttribute("data-page") !== "index.html" || ss(LATER_KEY) === "1") return;
    MT5.wizardState().then(function (w) { if (w && w.done === false && !d) open(0); }).catch(function () {});
  });

  window.MT5Wizard = { open: open, close: close };
})();
