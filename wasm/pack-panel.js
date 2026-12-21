/* Security-pack panel: start / stop, state, session countdown, and the Cloud Shell paste command.
 * Needs wasm/pack-link.js (window.VyomiPack) loaded first. Mounting is done by the page that wants it:
 *   <script src="pack-link.js"></script><script src="pack-panel.js"></script>
 * then VyomiPackPanel.mount(document.getElementById("slot"))  (or it appends a floating card to <body> when no element is given).
 * Wording rule: the only claim is "guardrails are enforced on all traffic from this workload". */
(function () {
  "use strict";
  if (window.VyomiPackPanel) return;
  var LABEL = { idle: "Not running", creating: "Creating session", waiting_runner: "Waiting for your runner", live: "Runner connected", ending: "Stopping", ended: "Session ended", error: "Problem" };

  function el(tag, attrs, text) { var e = document.createElement(tag); for (var k in (attrs || {})) e.setAttribute(k, attrs[k]); if (text != null) e.textContent = text; return e; }
  function fmt(ms) { if (ms < 0) ms = 0; var s = Math.floor(ms / 1000), h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return (h ? h + "h " : "") + m + "m " + (s % 60) + "s"; }

  function mount(host) {
    var P = window.VyomiPack; if (!P) throw new Error("pack-link.js must be loaded before pack-panel.js");
    var root = el("div", { "class": "vyomi-pack-panel", "data-testid": "pack-panel", style: "font:13px system-ui,sans-serif;border:1px solid #8884;border-radius:8px;padding:12px;max-width:420px" });
    var title = el("div", { style: "font-weight:600;margin-bottom:6px" }, "Security pack session");
    var kind = el("select", { "aria-label": "Runner" });
    kind.appendChild(el("option", { value: "actions" }, "GitHub Actions runner"));
    kind.appendChild(el("option", { value: "cloudshell" }, "Google Cloud Shell (no network lockdown)"));
    var startB = el("button", { type: "button", "data-testid": "pack-start" }, "Start");
    var stopB = el("button", { type: "button", "data-testid": "pack-stop" }, "Stop");
    var st = el("div", { "data-testid": "pack-state", "aria-live": "polite", style: "margin:8px 0" });
    var left = el("div", { "data-testid": "pack-countdown", style: "opacity:.8" });
    var cmdBox = el("pre", { "data-testid": "pack-command", style: "white-space:pre-wrap;word-break:break-all;background:#8881;padding:6px;border-radius:4px;display:none" });
    var note = el("div", { style: "opacity:.7;margin-top:6px" }, "Guardrails are enforced on all traffic from this workload. Keep this tab open while the session runs.");
    [title, kind, document.createTextNode(" "), startB, document.createTextNode(" "), stopB, st, left, cmdBox, note].forEach(function (n) { root.appendChild(n); });

    var exp = null, timer = null;
    function render(s) {
      st.textContent = LABEL[s.state] || s.state;
      if (s.state === "error" && s.error) st.textContent += ": " + s.error;
      if (s.state === "live" || s.state === "waiting_runner") exp = s.expires_at ? Date.parse(s.expires_at) : null; else exp = null;
      var busy = s.state === "creating" || s.state === "waiting_runner" || s.state === "live" || s.state === "ending";
      startB.disabled = busy; stopB.disabled = !busy; kind.disabled = busy;
      var showCmd = !!s.code && s.state === "waiting_runner";
      cmdBox.style.display = showCmd ? "block" : "none"; cmdBox.textContent = showCmd ? s.code : "";
      tick();
    }
    function tick() { left.textContent = exp ? "Time left: " + fmt(exp - Date.now()) : ""; }
    startB.onclick = function () { P.start({ runner_kind: kind.value }).catch(function () {}); };
    stopB.onclick = function () { P.stop(); };
    P.onchange(render); render(P.status());
    timer = setInterval(tick, 1000);

    (host || document.body).appendChild(root);
    return { el: root, destroy: function () { clearInterval(timer); root.remove(); } };
  }
  window.VyomiPackPanel = { mount: mount };
})();
