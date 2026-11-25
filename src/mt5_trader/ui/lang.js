/* mt5-trader admin UI — language boot. Loaded synchronously BEFORE komuta-ui.js (which reads "kui-lang" once).
   First visit (nothing stored): take the browser language (Turkish -> tr, anything else -> en) and remember that it
   was an automatic choice, so app.js may switch once to the language saved on the server (GET /wizard). */
(function () {
  "use strict";
  try {
    var v = localStorage.getItem("kui-lang");
    if (v === "tr" || v === "en") return;
    var nav = (navigator.languages && navigator.languages[0]) || navigator.language || "tr";
    localStorage.setItem("kui-lang", /^tr\b/i.test(nav) ? "tr" : "en");
    localStorage.setItem("mt5ui.lang.auto", "1");
  } catch (e) { /* storage blocked: the kit falls back to Turkish for this page load */ }
})();
