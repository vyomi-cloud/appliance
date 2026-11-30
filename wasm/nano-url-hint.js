/* (i) hint next to every live endpoint URL in the Nano consoles: the URL only works from the user's own computer while
 * `vyomi-tunnel` is running. Nano only (loaded by consoles/build.mjs nanoChrome, never on offline/headless/Mesh pages).
 *
 * A URL counts as "live" when it points at the local relay (http://127.0.0.1:8090 / localhost:8090, or the overridden
 * nano_local_ext) or the Cloudflare relay (https://relay.vyomi.cloud/<session>). Plain text only: URLs inside inputs,
 * textareas, <pre>/<code> (the Connect card's snippets) and the footer are left alone. */
(function () {
  if (window.__vyUrlHint) return; window.__vyUrlHint = 1;
  if (/[?&]embed=1/.test(location.search)) return;
  var TIP = "This URL only works from your own computer while vyomi-tunnel is running. Start it with `npx vyomi-tunnel`, then use this URL in your SDK, CLI or app.";
  var ls = function (k) { try { return localStorage.getItem(k); } catch (_) { return null; } };
  var esc = function (s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); };
  var hosts = ["http://127.0.0.1:8090", "http://localhost:8090", "https://relay.vyomi.cloud"];
  var ext = ls("nano_local_ext"); if (ext) hosts.push(ext.replace(/\/$/, ""));
  var RE = new RegExp("(?:" + hosts.map(esc).join("|") + ")/\\S*|(?:" + hosts.map(esc).join("|") + ")\\b");
  var SKIP = /^(INPUT|TEXTAREA|SCRIPT|STYLE|PRE|CODE|SELECT|OPTION|NOSCRIPT)$/;

  var st = document.createElement("style");
  st.textContent =
    ".vy-urlhint{position:relative;display:inline-flex;align-items:center;justify-content:center;width:15px;height:15px;margin-left:6px;vertical-align:-2px;border-radius:50%;border:1.5px solid currentColor;color:#6b7280;font:700 10px/1 system-ui,sans-serif;cursor:help;user-select:none;opacity:.85}" +
    ".vy-urlhint:hover,.vy-urlhint:focus{opacity:1;color:#2563eb;outline:none}" +
    ".vy-urlhint::after{content:attr(data-tip);position:absolute;left:50%;bottom:calc(100% + 8px);transform:translateX(-50%);width:max-content;max-width:280px;padding:8px 10px;border-radius:8px;background:#18181b;color:#fff;font:400 12px/1.45 system-ui,sans-serif;text-align:left;white-space:normal;box-shadow:0 6px 20px rgba(0,0,0,.28);opacity:0;visibility:hidden;pointer-events:none;transition:opacity .12s;z-index:100002}" +
    ".vy-urlhint:hover::after,.vy-urlhint:focus::after{opacity:1;visibility:visible}";
  (document.head || document.documentElement).appendChild(st);

  function ok(n) {
    for (var p = n.parentNode; p && p.nodeType === 1; p = p.parentNode) {
      if (SKIP.test(p.tagName) || p.id === "nano-foot" || p.id === "nano-logs" || p.id === "nano-foot-menu" || (p.classList && p.classList.contains("vy-urlhint"))) return false;
      if (p.isContentEditable) return false;
    }
    return true;
  }
  function hint() {
    var s = document.createElement("span");
    s.className = "vy-urlhint"; s.tabIndex = 0; s.setAttribute("role", "img");
    s.setAttribute("aria-label", TIP); s.setAttribute("data-tip", TIP); s.setAttribute("data-vy-urlhint", "1");
    s.textContent = "i";
    return s;
  }
  function scan(root) {
    if (!root || !root.nodeType) return;
    var w = document.createTreeWalker(root.nodeType === 3 ? root.parentNode || document.body : root, NodeFilter.SHOW_TEXT, null);
    var hits = [], n;
    while ((n = w.nextNode())) {
      if (!RE.test(n.nodeValue) || !ok(n)) continue;
      var nx = n.nextSibling;
      if (nx && nx.nodeType === 1 && nx.getAttribute && nx.getAttribute("data-vy-urlhint")) continue;   // already marked
      hits.push(n);
    }
    hits.forEach(function (t) { try { t.parentNode.insertBefore(hint(), t.nextSibling); } catch (_) {} });
  }
  var pending = null;
  function later() { if (pending) return; pending = setTimeout(function () { pending = null; scan(document.body); }, 250); }
  function go() { scan(document.body); new MutationObserver(later).observe(document.body, { childList: true, subtree: true, characterData: true }); }
  if (document.body) go(); else document.addEventListener("DOMContentLoaded", go);
})();
