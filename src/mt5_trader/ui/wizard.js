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
    { id: "mt5", label: "MT5 hesapları" },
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
    pwSkipped = false; pwSaved = false;           // a new wizard run starts fresh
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
    return { language: "Dil seçin", access: "Panel erişimi", telegram: "Telegram botu (isteğe bağlı)", mt5: "MT5 hesapları (isteğe bağlı)", summary: "Özet" }[id];
  }
  function stepDone(id) {
    if (id === "language") { var f = fieldOf("UI_LANGUAGE"); return !!f && f.source !== "default"; }
    if (id === "access") return true;
    if (id === "telegram") return !!(fieldOf("TELEGRAM_BOT_TOKEN") || {}).filled;
    if (id === "mt5") return profileComplete("DEMO") || profileComplete("LIVE") ||
      ["MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"].every(function (n) { return (fieldOf(n) || {}).filled; });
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
        spellcheck: "false", inputmode: /^MT5_(\w+_)?LOGIN$/.test(name) ? "numeric" : f.kind === "number" ? "decimal" : null,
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
      if (f.filled && (secret || f.kind === "list" || /^MT5_(\w+_)?LOGIN$/.test(name) || envLocked)) {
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
    if (/^MT5_(\w+_)?LOGIN$/.test(f.name)) return f.filled ? t("değişmedi — yenisini yazın") : "12345678";
    if (f.name === "MT5_LIVE_SERVER") return "Exness-MT5Real8";
    if (/^MT5_(\w+_)?SERVER$/.test(f.name)) return "Exness-MT5Trial9";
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
      if (a.password_set && a.password_source !== "env") items.push(["key", "Parolayı unutursanız giriş sayfasındaki 'Parolamı unuttum' bağlantısı servis günlüğüne tek kullanımlık bir kod yazar."]);
      items.push(["shield", "Giriş koruması bu panelde kapatılamaz: para hareketi yapan işlemler her zaman oturum + iki adımlı onay ister."]);
      var nodes = [lead("Panele kimin girebileceği ve isteğe bağlı panel şifresi."),
        el("ul", { class: "wiz-list" }, items.map(function (x) { return el("li", null, KUI.icon(x[0], x[0] === "check" ? "pos" : "muted"), el("span", { text: x[1] })); })),
        passwordBlock(a)];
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
        lead("MT5 hesabına girmenin iki yolu var. Birincisi: aşağıdaki anahtar açıkken hesabı bir kez yazarsınız, MT5 her açılışta kendisi girer. İkincisi: anahtarı kapatıp hesaba uzak ekrandan kendiniz girersiniz. En fazla iki hesap yazılır: demo ve canlı; ikisi de isteğe bağlı."),
        el("div", { class: "wiz-vnc-box" }, vnc,
          el("p", { class: "small muted", text: "Yeni sekmede noVNC açılır ve VNC şifresini sorar. Uzak ekran kapalıysa düğme pasiftir; nedeni üzerine gelince görünür." })),
        note(MT5.loginTip),
        note("Üstte açılan boş görünen XAUUSD grafiği EA'nın grafiğidir, kapatmayın: kapanırsa EA durur ve bekçi MT5'i yaklaşık 4 dakika sonra yeniden başlatır."),
        mt5Block());
    },

    summary: function () {
      var lang = fieldOf("UI_LANGUAGE");
      var tok = fieldOf("TELEGRAM_BOT_TOKEN") || {}, ids = fieldOf("ALLOWED_CHAT_IDS") || {};
      var profs = [["DEMO", "Demo hesap"], ["LIVE", "Canlı hesap"]].filter(function (x) { return profileFields(x[0]).length; });
      var autoOn = autoLoginOn();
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
        autoOn ? row(mt5Filled === 3 ? true : mt5Filled ? "partial" : false, t("MT5 otomatik giriş"),
          mt5Filled === 3 ? t("Hesap numarası, sunucu ve şifre kayıtlı (servis yeniden başlatılınca geçerli)") : mt5Filled ? t("Üç bilgiden biri eksik") : t("Uzak ekrandan giriş yapılabilir"))
          : row(true, t("MT5 otomatik giriş"), t("Kapalı: hesaba uzak ekrandan girilir")),
        profs.map(function (x) {
          var fs = profileFieldsActive(x[0]), n = fs.filter(function (f) { return f.filled; }).length;
          return row(n === fs.length ? true : n ? "partial" : false, t(x[1]), n === fs.length ? t("Tanımlı") : n ? t("Üç bilgiden biri eksik") : t("İsteğe bağlı; atlandı"));
        }));
      var notes = (state.notes || []).filter(function (n) { return n.key !== "note.password_optional" && n.key !== "note.unprotected_read_only"; }).map(function (n) {
        return note(n, n.key === "note.allowlist_empty" || n.key === "note.mt5_autologin_incomplete" ? "danger" : null);
      });
      return el("div", { class: "stack" },
        lead("Kurulumun özeti. Atlanan adımlar daha sonra bu sihirbazdan ya da Hesap ve bağlantı sayfasından tamamlanabilir."),
        list, notes);
    }
  };
  // ------------------------------------------------------------------ optional panel password (kit: POST /auth/password)
  /* The password only ever goes to the kit's CSRF-protected POST /ui/api/auth/password ({new}, plus {current} when a
     stored password exists); the inputs are cleared after every submit and nothing keeps it. */
  var pwSkipped = false, pwSaved = false;
  function passwordBlock(a) {
    var host = el("div", { class: "wiz-pw" });
    function render(open) {
      if (state && state.auth) a = state.auth;    // fresh after a save
      KUI.clear(host);
      var parts = [el("h3", { class: "wiz-sub", text: "Panel şifresi" })];
      var usable = a.mode === "auto" || a.mode === "password";
      if (a.mode === "komuta") {
        parts.push(note("Şifreyle giriş ortam ayarıyla kapalı (UI_AUTH=komuta): panele yalnız Komuta kimliğiyle girilir. Açmak için servis ortamında UI_AUTH=auto yapın; bu ayar bilerek panelden değiştirilemez."));
      } else if (a.password_source === "env") {
        parts.push(note("Panel şifresi UI_PASSWORD ortam değişkeninden geliyor; panelden değiştirilemez, ortam değişkeninden değiştirin."));
      } else if (usable) {
        if (pwSaved) {
          parts.push(el("div", { class: "callout callout-success", role: "status" }, KUI.icon("check"),
            el("span", { text: "Panel şifresi kaydedildi. Diğer tüm oturumlar kapatıldı; bu oturum açık kalır." })));
        }
        parts.push(el("p", { class: "small muted", text: "Şifre, Komuta girişi olmadan doğrudan erişim sağlar (ör. kendi sunucunuzda). Kurulum ve 'şifremi unuttum' kodları servis günlüğüne yazılır." }));
        if (readOnly()) {
          parts.push(el("p", { class: "small", text: a.password_set ? "Panel şifresi ayarlı." : "Panel şifresi ayarlı değil." }));
        } else if (a.password_set) {
          parts.push(el("div", { class: "row" }, MT5.chip("badge-success", "lock", "Panel şifresi ayarlı")));
          if (open) parts.push(pwForm(true, function () { render(false); }));
          else {
            var change = el("button", { class: "btn btn-sm", type: "button" }, KUI.icon("key"), "Şifreyi değiştir");
            change.addEventListener("click", function () { render(true); focusPw(); });
            parts.push(el("div", { class: "row" }, change));
          }
        } else if (open) {
          parts.push(pwForm(false, function () { render(false); }));
        } else {
          var setBtn = el("button", { class: "btn btn-primary btn-sm", type: "button" }, KUI.icon("key"), "Şifre belirle");
          var skip = el("button", { class: "btn btn-ghost btn-sm", type: "button" }, "Şimdilik atla");
          setBtn.addEventListener("click", function () { pwSkipped = false; render(true); focusPw(); });
          skip.addEventListener("click", function () { pwSkipped = true; render(false); });
          parts.push(el("p", { class: "t-strong", text: "Panel şifresi koymak ister misiniz? (isteğe bağlı)" }));
          parts.push(el("div", { class: "row" }, setBtn, skip));
          if (pwSkipped) parts.push(el("p", { class: "small muted", text: "Atlandı. İsterseniz daha sonra Kurulum sihirbazından (Hesap ve bağlantı sayfası) belirleyebilirsiniz." }));
        }
      }
      parts.forEach(function (n) { host.appendChild(n); });
    }
    function focusPw() { var i = host.querySelector("input"); if (i) i.focus(); }
    render(false);
    return host;
  }
  function pwInput(name, label, auto) {
    var id = "wiz-pw-" + name;
    var input = el("input", { class: "input", id: id, name: name, type: "password", autocomplete: auto, spellcheck: "false",
      placeholder: t(name === "current" ? "Mevcut şifrenizi yazın" : name === "repeat" ? "Yeni şifreyi tekrar yazın" : "Yeni şifrenizi yazın"),
      "aria-describedby": id + "-err" });
    var err = el("span", { class: "error-text", id: id + "-err", "aria-live": "polite" });
    return { input: input, err: err, node: el("div", { class: "field" }, el("label", { for: id, text: label }), input, err) };
  }
  function pwForm(withCurrent, done) {
    var cur = withCurrent ? pwInput("current", "Mevcut şifre", "current-password") : null;
    var nw = pwInput("new", "Yeni şifre", "new-password");
    var rep = pwInput("repeat", "Yeni şifre (tekrar)", "new-password");
    var general = el("p", { class: "error-text", role: "alert" });
    var save = el("button", { class: "btn btn-primary", type: "submit" }, KUI.icon("check"), withCurrent ? "Şifreyi değiştir" : "Şifreyi kaydet");
    var cancel = el("button", { class: "btn btn-ghost", type: "button" }, "Vazgeç");
    cancel.addEventListener("click", done);
    var form = el("form", { class: "stack-sm wiz-pw-form", novalidate: true }, cur ? cur.node : null, nw.node, rep.node,
      el("p", { class: "hint", text: "Uzun ve tahmin edilmesi zor bir şifre seçin; zayıf şifreyi sunucu nedeniyle birlikte reddeder." }),
      general, el("div", { class: "row" }, save, cancel));
    function clearAll() { [cur, nw, rep].forEach(function (x) { if (x) { x.input.value = ""; } }); }
    function errors(map) {
      [cur, nw, rep].forEach(function (x) { if (x) { x.err.textContent = ""; x.input.removeAttribute("aria-invalid"); } });
      general.textContent = "";
      Object.keys(map).forEach(function (kk) {
        var x = { current: cur, "new": nw, repeat: rep }[kk];
        if (x) { x.err.textContent = map[kk]; x.input.setAttribute("aria-invalid", "true"); } else general.textContent = map[kk];
      });
    }
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var body = { "new": nw.input.value };
      if (cur) body.current = cur.input.value;
      if (!body["new"]) { errors({ "new": t("Önce bir değer girin.") }); nw.input.focus(); return; }
      if (body["new"] !== rep.input.value) { errors({ repeat: t("Şifreler eşleşmiyor.") }); rep.input.value = ""; rep.input.focus(); return; }
      errors({});
      var req = KUI.api("/auth/password", { method: "POST", body: body });
      body = null;
      clearAll();                          // the password never stays in the page
      KUI.busy(save, req.then(function () {
        pwSaved = true;
        return MT5.wizardState(true).then(function (w) { state = w; }, function () {}).then(function () {
          if (state && state.auth) { state.auth.password_set = true; }
          done();
        });
      }).catch(function (err) {
        var msg = MT5.errorText(err);
        if (err && err.code === "weak_password") { errors({ "new": msg }); nw.input.focus(); }
        else if (err && err.code === "invalid_password") { errors({ current: msg }); if (cur) cur.input.focus(); }
        else errors({ general: msg });
      }));
    });
    return form;
  }

  /* GET /wizard can_edit:false (unprotected / unidentified session): every write would be 403 "unprotected" */
  function readOnly() { return !!state && state.can_edit === false; }
  function readOnlyNote() {
    return el("div", { class: "callout callout-danger wiz-ro-note", role: "alert" }, KUI.icon("lock"),
      el("strong", { text: "Bu panel korumasız çalışıyor; güvenlik için kurulum ayarları yalnızca korumalı oturumda değiştirilebilir." }));
  }
  // ------------------------------------------------------------------ MT5 account profiles (wizard group mt5_accounts)
  function profileFields(kind) {
    return (state.fields || []).filter(function (f) { return f.group === "mt5_accounts" && f.name.indexOf("MT5_" + kind + "_") === 0; });
  }
  /* auto-login off: only the account number and server matter (live-account binding); the password is never used */
  function autoLoginOn() { var f = fieldOf("MT5_AUTO_LOGIN"); return !f || f.value !== false; }
  function profileFieldsActive(kind) {
    var on = autoLoginOn();
    return profileFields(kind).filter(function (f) { return on || !/_PASSWORD$/.test(f.name); });
  }
  function profileComplete(kind) {
    var fs = profileFieldsActive(kind);
    return fs.length > 0 && fs.every(function (f) { return f.filled; });
  }
  function anyProfileField() {
    return (state.fields || []).some(function (f) { return f.group === "mt5_accounts" && /^MT5_(DEMO|LIVE)_/.test(f.name) && f.filled; });
  }
  /* an expandable block (details/summary): title + status chip in the header, fields inside. Open state survives re-renders. */
  var accOpen = {};
  function accordion(id, title, chip, nodes, openByDefault) {
    var det = el("details", { class: "wiz-acc", "data-acc": id },
      el("summary", null, el("span", { class: "wiz-acc-title", text: title }), chip),
      el("div", { class: "wiz-acc-body stack" }, nodes));
    det.open = Object.prototype.hasOwnProperty.call(accOpen, id) ? accOpen[id] : !!openByDefault;
    det.addEventListener("toggle", function () { accOpen[id] = det.open; });
    return det;
  }
  var AUTO_ON = "Açık: MT5 her açılışta seçili moda ait hesapla (demo ya da canlı) kendisi giriş yapar. Mod değişince MT5 hedef hesapla yeniden başlar (1-3 dk).";
  var AUTO_OFF = "Kapalı: MT5'e hiçbir giriş bilgisi yazılmaz. Hesaba uzak ekrandan siz girersiniz ve mod değişince hesap kendiliğinden değişmez. Canlı moda geçmeden önce canlı hesaba girmiş olmalısınız. Aşağıya yalnız hesap numarası ve sunucuyu yazın (canlı modun doğru hesaba bağlanması için); şifre gerekmez.";
  /* "Hesaba otomatik gir" switch (wizard field MT5_AUTO_LOGIN); onChange re-renders whatever shows the accounts */
  function autoLoginSwitch(onChange) {
    var f = fieldOf("MT5_AUTO_LOGIN");
    if (!f) return null;
    var on = autoLoginOn();
    var locked = readOnly() || f.can_edit === false;
    var cb = el("input", { type: "checkbox", class: "switch", id: "wiz-auto-login", role: "switch", "aria-describedby": "wiz-auto-login-help" });
    cb.checked = on;
    cb.disabled = locked;
    var help = el("p", { class: "hint", id: "wiz-auto-login-help", "aria-live": "polite", text: t(on ? AUTO_ON : AUTO_OFF) });
    cb.addEventListener("change", function () {
      var want = cb.checked;
      cb.disabled = true;
      KUI.api("/wizard/MT5_AUTO_LOGIN", { method: "PUT", body: { value: want } }).then(function (r) {
        putField(r.field);
        return MT5.wizardState(true).then(function (w) { state = w; }, function () {});
      }).then(function () {
        KUI.toast(t(want ? "Otomatik giriş açıldı." : "Otomatik giriş kapatıldı."), { kind: "success" });
        if (onChange) onChange();
      }).catch(function (e) {
        cb.checked = !want;
        cb.disabled = locked;
        MT5.errorToast(e);
      });
    });
    return el("div", { class: "wiz-switch-card" },
      el("div", { class: "wiz-switch-row" },
        el("label", { for: "wiz-auto-login", class: "wiz-switch-label", text: MT5.k(f.label_key, f.label) }), cb),
      help);
  }
  function profilesSection() {
    var hasSchema = (state.fields || []).some(function (f) { return f.group === "mt5_accounts" && /^MT5_(DEMO|LIVE)_/.test(f.name); });
    if (!hasSchema) return null;
    function card(kind, title, hint) {
      var fs = profileFieldsActive(kind);
      var filled = fs.filter(function (f) { return f.filled; }).length;
      var chip = filled === fs.length ? MT5.chip("badge-success", "check", "Tanımlı") : filled ? MT5.chip("badge-danger", "alert", "Eksik") : MT5.chip("badge-outline", "info", "Tanımlı değil");
      return accordion(kind, title, chip,
        [el("p", { class: "small muted", text: hint })].concat(fs.map(function (f) { return fieldCard(f.name, { quietRestart: true }); })),
        filled > 0 && filled < fs.length);
    }
    var notes = (state.notes || []).filter(function (n) { return n.key === "note.mt5_profile_incomplete"; });
    var first = profileFields("DEMO")[0] || profileFields("LIVE")[0];
    return el("div", { class: "stack" },
      first && first.restart_reason ? note(first.restart_reason) : null,
      notes.map(function (n) { return note(n, n.key === "note.mt5_profile_incomplete" ? "danger" : null); }),
      el("div", { class: "wiz-accs" },
        card("DEMO", t("Demo hesap"), t("Demo moduna geçince kullanılacak hesap. İsteğe bağlı. Sunucu adını MT5'te göründüğü gibi aynen yazın.")),
        card("LIVE", t("Canlı hesap"), t("Canlı moda geçince kullanılacak GERÇEK hesap. İsteğe bağlı. Canlı mod yalnız bu hesap bağlıyken açılır."))));
  }
  /* the single-account auto-login (MT5_LOGIN …): advanced, only with auto-login on and while no profile is set */
  function legacySection() {
    if (!autoLoginOn()) return null;
    if (anyProfileField() && !["MT5_LOGIN", "MT5_SERVER", "MT5_PASSWORD"].some(function (n) { return (fieldOf(n) || {}).filled; })) return null;
    if (!fieldOf("MT5_LOGIN")) return null;
    var filled = ["MT5_LOGIN", "MT5_SERVER", "MT5_PASSWORD"].filter(function (n) { return (fieldOf(n) || {}).filled; }).length;
    var chip = filled === 3 ? MT5.chip("badge-success", "check", "Tanımlı") : filled ? MT5.chip("badge-danger", "alert", "Eksik") : MT5.chip("badge-outline", "info", "Tanımlı değil");
    return accordion("legacy", t("Tek hesap (gelişmiş)"), chip, [
      el("p", { class: "small muted", text: t("Demo ve canlı ayrımı istemiyorsanız tek bir hesap yazın; MT5 her açılışta buna girer. Demo ya da canlı hesap girdiyseniz burası kullanılmaz.") }),
      restartNote(),
      fieldCard("MT5_LOGIN", { quietRestart: true }), fieldCard("MT5_SERVER", { quietRestart: true }), fieldCard("MT5_PASSWORD", { quietRestart: true })], filled > 0 && filled < 3);
  }
  /* switch + accordions as one block that re-renders itself when the switch changes */
  function mt5Block() {
    var host = el("div", { class: "stack", "data-key": "mt5-block" });
    function refresh() { if (host.parentNode) host.parentNode.replaceChild(mt5Block(), host); }
    [autoLoginSwitch(refresh), profilesSection(), legacySection(), autoLoginOn() ? incompleteNote() : null].forEach(function (n) { if (n) host.appendChild(n); });
    return host;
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
