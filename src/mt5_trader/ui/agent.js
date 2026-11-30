/* Yapay zekâ ajanı (MCP): connect Claude or any MCP client from the panel, no env editing.
   The bridge + MCP token is minted / rotated / revoked here (shown ONCE, the server keeps only its digest), the MCP
   surface can be switched on/off, and the kit's quick-connect card gives a ready prompt for Claude Code & co.
   Data: GET/POST /ui/api/bridge and GET /ui/api/bridge/quickstart (stack_ui, mount_ui bridge_panel=True).
   Every money-moving MCP tool stays two-step (preview + _confirm_id) whoever holds the token. */
(function () {
  "use strict";
  var el = KUI.el, $ = KUI.$;
  var qc = null;

  function chip(text, kind) { return el("span", { class: "badge" + (kind ? " badge-" + kind : ""), text: KUI.t(text) }); }

  function change(body) {
    return KUI.api("/bridge", { method: "POST", body: body }).then(function (r) {
      if (r.token) {
        KUI.showOnce(r.token, {
          title: KUI.t("Yeni MCP / köprü token'ı"),
          label: KUI.t("Token"),
          note: KUI.t("Bunu yapay zekâ ajanınıza (MCP istemcisi) verin; eski panel token'ı artık geçersiz. Bu değer bir daha gösterilmez.")
        });
        document.dispatchEvent(new CustomEvent("kui:fresh-token"));  // quick-connect: one "copy with token"
      }
      return r;
    });
  }

  function render(g) {
    var root = $("#agent-body");
    if (!root) return;
    root.removeAttribute("aria-busy");
    var mcpOn = !!(g.surfaces && g.surfaces.mcp);
    var tokenSet = !!(g.panel_token && g.panel_token.set);

    var sw = el("input", { class: "switch", type: "checkbox", role: "switch", id: "agent-mcp", "aria-describedby": "agent-mcp-d" });
    sw.checked = mcpOn;
    sw.addEventListener("change", function () {
      sw.disabled = true;
      change({ action: "set", surface: "mcp", enabled: sw.checked }).then(function () {
        KUI.toast(KUI.t(sw.checked ? "MCP açıldı." : "MCP kapatıldı; /mcp artık 404 döner."), { kind: "success" });
      }).then(load).catch(function (e) { sw.checked = !sw.checked; KUI.errorToast(e); }).finally(function () { sw.disabled = false; });
    });

    var rotate = el("button", { class: "btn btn-primary btn-sm", type: "button" }, KUI.icon("key"), KUI.t(tokenSet ? "Token'ı yenile" : "Token üret"));
    rotate.addEventListener("click", function () {
      var go = function () { KUI.busy(rotate, change({ action: "rotate_token" }).then(load).catch(KUI.errorToast)); };
      if (!tokenSet) return go();
      KUI.confirm({ title: KUI.t("Token yenilensin mi?"), body: KUI.t("Eski panel token'ını kullanan her ajan ve istemci bağlantısını kaybeder."),
        confirmText: KUI.t("Token'ı yenile"), cancelText: KUI.t("Vazgeç"), danger: true }).then(function (ok) { if (ok) go(); });
    });
    var revoke = null;
    if (tokenSet) {
      revoke = el("button", { class: "btn btn-ghost btn-sm", type: "button" }, KUI.icon("trash"), KUI.t("Token'ı iptal et"));
      revoke.addEventListener("click", function () {
        KUI.confirm({ title: KUI.t("Panel token'ı iptal edilsin mi?"), body: KUI.t("Bu token'la gelen MCP ve köprü istekleri 401 alır."),
          confirmText: KUI.t("Token'ı iptal et"), cancelText: KUI.t("Vazgeç"), danger: true })
          .then(function (ok) { if (ok) KUI.busy(revoke, change({ action: "revoke_token" }).then(load).catch(KUI.errorToast)); });
      });
    }

    var states = el("div", { class: "cluster" },
      mcpOn ? chip("MCP açık", "success") : chip("MCP kapalı", "outline"),
      tokenSet ? chip(KUI.t("Panel token'ı var") + (g.panel_token.created_at ? " · " + KUI.timeAgo(g.panel_token.created_at) : ""), "success")
               : chip("Panel token'ı yok", "outline"),
      g.env_token ? chip("Ortam: BRIDGE_TOKEN", "accent") : null);

    KUI.clear(root).appendChild(el("div", { class: "stack" },
      el("div", { class: "row-between" },
        el("div", { class: "stack-sm grow" },
          el("label", { for: "agent-mcp", class: "row" }, el("strong", { text: KUI.t("MCP uç noktası") }), el("code", { text: location.origin + "/mcp" })),
          el("span", { class: "small muted", id: "agent-mcp-d", text: KUI.t("Kapalıyken /mcp 404 döner; ajan araçları göremez.") })),
        sw),
      states,
      el("div", { class: "cluster" }, rotate, revoke),
      g.generated_token ? el("div", { class: "callout" }, KUI.icon("info"),
        el("span", { text: KUI.t("Servis açılışta geçici bir token üretip log'a yazdı; panelden token üretince o geçersiz olur.") })) : null));

    if (!qc) qc = KUI.quickConnect && KUI.quickConnect($("#agent-qc"), { enabled: mcpOn });
    else qc.setEnabled(mcpOn);
  }

  function load() {
    return KUI.api("/bridge").then(render).catch(function (e) {
      var root = $("#agent-body");
      if (!root) return;
      root.removeAttribute("aria-busy");
      KUI.clear(root).appendChild(el("p", { class: "small muted",
        text: e && e.status === 404 ? KUI.t("Bu panelde MCP yönetimi kapalı.") : (e && e.message) || KUI.t("Yüklenemedi") }));
    });
  }

  document.addEventListener("DOMContentLoaded", function () { if ($("#agent-card")) load(); });
})();
