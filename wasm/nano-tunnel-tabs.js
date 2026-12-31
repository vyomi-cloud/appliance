/* nano-tunnel-tabs.js — the footer's Logs pane gets two tabs, Local tunnel and Cloudflare, each with its own
 * live status; the relay's real log shows on whichever tab is carrying the connection. */
(function () {
  var foot = document.getElementById('nano-foot'), pane = document.getElementById('nano-logs'), pre = document.getElementById('nano-foot-log');
  if (!foot || !pane || !pre || document.getElementById('nano-tt')) return;
  var st = document.createElement('style');
  st.textContent = '#nano-tt{display:flex;gap:6px;padding:8px 10px 0;background:#0a0c24;border-bottom:1px solid #2a2f55}' +
    '#nano-tt button{display:inline-flex;align-items:center;gap:7px;background:#0f1233;border:1px solid #2a2f55;border-bottom:0;border-radius:8px 8px 0 0;color:#8b8ba7;padding:7px 14px;cursor:pointer;font:12.5px system-ui,-apple-system,sans-serif;margin-bottom:-1px}' +
    '#nano-tt button:hover{color:#e4e4e7;background:#14184a}#nano-tt button.on{color:#fff;background:#05071a;border-color:#4d8cf3}' +
    '#nano-tt i{width:8px;height:8px;border-radius:50%;background:#71717a;flex:none}' +
    '#nano-tt button.up i{background:#34d399;box-shadow:0 0 6px #34d39988}' +
    '#nano-tt small{color:#71717a;font-size:11.5px}#nano-tt button.up small{color:#6ee7b7}' +
    '#nano-td{padding:8px 14px;font:12px system-ui,-apple-system,sans-serif;color:#a1a1aa;border-bottom:1px solid #1a1f44;display:flex;flex-wrap:wrap;gap:4px 22px}' +
    '#nano-td b{color:#e4e4e7;font-weight:600}#nano-td .bad{color:#f87171}#nano-td .good{color:#34d399}' +
    '#nano-idle{flex:1;padding:14px;font:12.5px system-ui,-apple-system,sans-serif;color:#71717a;line-height:1.6}#nano-idle code{color:#cdd8e6;background:#12163a;padding:1px 5px;border-radius:4px}';
  document.head.appendChild(st);
  var tabs = document.createElement('div'); tabs.id = 'nano-tt';
  tabs.innerHTML = '<button data-k="local" class="on"><i></i>Local tunnel <small>checking…</small></button><button data-k="cloud"><i></i>Cloudflare <small>checking…</small></button>';
  var det = document.createElement('div'); det.id = 'nano-td';
  var idle = document.createElement('div'); idle.id = 'nano-idle'; idle.style.display = 'none';
  var h = pane.querySelector('.h'); pane.insertBefore(tabs, pre); pane.insertBefore(det, pre); pane.insertBefore(idle, pre);
  if (h) h.textContent = 'Relay endpoint — runs in a shared worker, stays connected across views.';
  var cur = 'local', info = { local: null, cloud: null }, health = null;
  // ── Google Cloud Shell: one-time connection, shown as a third tab. Only for a Google sign-in with the portal feature on, and only where the VM host
  // (vm/nano-vm-host.js, window.NanoVM.cloudshell) is loaded. The host owns the session; this tab shows its status and drives connect / disconnect.
  var csBtn = null, csChip = null, csPanel = document.createElement('div'), csKey = '';
  csPanel.id = 'nano-cs'; csPanel.style.display = 'none';
  pane.insertBefore(csPanel, pre);
  var cst = document.createElement('style');
  cst.textContent = '#nano-cs{flex:1;overflow:auto;padding:12px 16px;font:13px system-ui,-apple-system,sans-serif;color:#cdd8e6;line-height:1.55}' +
    '#nano-cs b{color:#fff}#nano-cs .sub{color:#8b8ba7;font-size:12px;margin:6px 0}' +
    '#nano-cs button,#nano-cs a.btn{display:inline-block;background:#171b3d;color:#7cc4ff;border:1px solid #2a2f55;border-radius:6px;padding:5px 12px;cursor:pointer;font:12.5px system-ui,-apple-system,sans-serif;text-decoration:none;margin:2px 6px 2px 0}' +
    '#nano-cs button:hover,#nano-cs a.btn:hover{background:#1f2550;color:#fff}#nano-cs button.pri{background:#2563eb;border-color:#2563eb;color:#fff}' +
    '#nano-cs .cmdbox{position:relative;margin:6px 0 10px}' +
    '#nano-cs pre{margin:0;padding:10px 78px 10px 12px;background:#0a0c24;border:1px solid #2a2f55;border-radius:6px;color:#cdd8e6;font:12px ui-monospace,Menlo,monospace;white-space:pre-wrap;word-break:break-all}' +
    '#nano-cs .cmdbox button.cp{position:absolute;top:50%;right:8px;transform:translateY(-50%);margin:0;padding:3px 10px;font-size:12px}' +
    '#nano-cs .info{position:relative;display:inline-flex;align-items:center;justify-content:center;width:15px;height:15px;margin-left:4px;border:1px solid #6b7280;border-radius:50%;color:#9ca3af;font:italic 600 10px Georgia,serif;cursor:help;vertical-align:middle;outline:none}' +
    '#nano-cs .info:hover,#nano-cs .info:focus{color:#fff;border-color:#7cc4ff}' +
    '#nano-cs .info::after{content:attr(data-tip);display:none;position:absolute;left:-8px;top:calc(100% + 6px);width:520px;max-width:min(520px,calc(100vw - 440px));min-width:260px;padding:8px 10px;background:#12163a;border:1px solid #2a2f55;border-radius:6px;color:#cdd8e6;font:normal 12px/1.45 system-ui,-apple-system,sans-serif;z-index:5;white-space:normal}' +
    '#nano-cs .info:hover::after,#nano-cs .info:focus::after{display:block}' +
    '#nano-cs .ok{color:#34d399}#nano-cs .warn{color:#fbbf24}' +
    '#nano-cs-chip{display:none;align-items:center;gap:6px;background:none!important;border:0!important;color:#cdd8e6!important;padding:0 4px!important}#nano-cs-chip i{width:8px;height:8px;border-radius:50%;background:#71717a}#nano-cs-chip.up i{background:#34d399;box-shadow:0 0 6px #34d39988}#nano-cs-chip.wait i{background:#fbbf24}';
  document.head.appendChild(cst);
  // ── Connect through the user's own gcloud, via the local Vyomi tunnel (bin/cloudshell-gcloud.mjs): detect gcloud, install it, sign in, run the agent in
  // Cloud Shell with `gcloud cloud-shell ssh`. No paste. Needs the tunnel (health feature "cloudshell-gcloud"); otherwise the paste route below is used.
  var gc = { status: null, job: null, jobs: {}, manual: false, me: '', busy: '' };
  var tunBase = function () { try { return (localStorage.getItem('nano_local_ext') || 'http://127.0.0.1:8090').replace(/\/$/, ''); } catch (_) { return 'http://127.0.0.1:8090'; } };
  function tunOk() { return !!(health && (health.features || []).indexOf('cloudshell-gcloud') >= 0); }
  function tunCall(method, path, body) {
    return fetch(tunBase() + path, { method: method, cache: 'no-store', headers: body ? { 'content-type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined })
      .then(function (r) { return r.json(); }).catch(function () { return { ok: false, error: 'tunnel_unreachable' }; });
  }
  function gcPoll() {
    if (!tunOk()) { gc.status = null; return; }
    tunCall('GET', '/cloudshell/gcloud/status').then(function (d) { if (d && d.ok) { gc.status = d; (d.jobs || []).forEach(function (j) { gc.jobs[j.kind] = j; }); gcAuto(); } });
    Object.keys(gc.jobs).forEach(function (k) {
      var j = gc.jobs[k]; if (j && j.state === 'running') tunCall('GET', '/cloudshell/gcloud/job?id=' + encodeURIComponent(j.id)).then(function (d) { if (d && d.ok) gc.jobs[k] = d.job; });
    });
  }
  // Connect by itself on load when everything is ready (gcloud installed, signed in as the Vyomi account), like the Cloudflare link.
  // Off after the user presses Cancel/Disconnect (this browser session), and tried once per page load: a failure shows its reason instead of looping.
  var autoTried = false;
  function noAuto(v) { try { if (v) sessionStorage.setItem('nano_cs_noauto', '1'); else sessionStorage.removeItem('nano_cs_noauto'); } catch (_) { /* */ } }
  function gcAuto() {
    var api = csApi(), g = gc.status; if (autoTried || !api || !g || !g.installed || !g.account || gc.busy || gc.jobs.connect) return;
    try { if (sessionStorage.getItem('nano_cs_noauto')) return; } catch (_) { /* */ }
    if (gc.me && g.account.toLowerCase() !== gc.me.toLowerCase()) return;           // a different account: let the user decide
    var st = api.state(); if (st.status === 'linked') return;
    autoTried = true; gcConnect(api).then(function () { csPaint(true); });
  }
  function gcDo(kind, path, body) {
    gc.busy = kind; csKey = '';
    return tunCall('POST', path, body).then(function (d) {
      gc.busy = '';
      if (d && d.job) gc.jobs[kind] = d.job; else if (d && !d.ok) gc.jobs[kind] = { kind: kind, state: 'failed', log: [d.error === 'manual_install' ? 'Install gcloud from ' + d.url : String(d.error || 'failed')] };
      csKey = ''; return d;
    });
  }
  function gcConnect(api) {
    gc.manual = false; delete gc.jobs.connect;
    // An unpaired session may be stale (the portal forgot it, e.g. after a restart): always start from a fresh code.
    return (api.state().status === 'pairing' ? api.newCode() : api.connect()).then(function (st) {
      var m = /^curl -fsSL (\S+)\/compute\/cloudshell\.py \| python3 - (\S+)$/.exec(st.command || '');
      if (!m) { gc.jobs.connect = { kind: 'connect', state: 'failed', log: ['Unexpected pairing command; paste it manually.'] }; return; }
      return gcDo('connect', '/cloudshell/gcloud/connect', { portal: m[1], code: m[2] });
    });
  }
  function csApi() { return window.NanoVM && window.NanoVM.cloudshell; }
  function csState() { var a = csApi(); try { return a ? a.state() : { status: 'none', instances: 0 }; } catch (_) { return { status: 'none', instances: 0 }; } }
  function csPaint(force) {
    if (!csBtn) return;
    var st = csState(), key = st.status + '|' + st.code + '|' + st.instances + '|' + tunOk() + '|' + JSON.stringify([gc.status && [gc.status.installed, gc.status.account], gc.jobs, gc.manual, gc.busy]);
    var small = st.status === 'linked' ? 'linked · ' + st.instances + ' instance' + (st.instances === 1 ? '' : 's') : st.status === 'pairing' ? 'waiting for the paste' : 'not connected';
    csBtn.classList.toggle('on', cur === 'cs'); csBtn.classList.toggle('up', st.status === 'linked'); csBtn.querySelector('small').textContent = small;
    csChip.className = st.status === 'linked' ? 'up' : st.status === 'pairing' ? 'wait' : ''; csChip.style.display = 'inline-flex';
    csChip.querySelector('span').textContent = 'Cloud Shell: ' + (st.status === 'linked' ? 'linked' : st.status === 'pairing' ? 'waiting' : 'not connected');
    if (cur !== 'cs' || (!force && key === csKey)) return;
    csKey = key;
    var api = csApi(), el = function (t, a, k) { var e = document.createElement(t); for (var x in (a || {})) e.setAttribute(x, a[x]); (k || []).forEach(function (c) { e.append(c); }); return e; };
    var btn = function (label, fn, cls) { var b = el('button', cls ? { class: cls } : {}, [label]); b.onclick = fn; return b; };
    csPanel.textContent = '';
    var cj = gc.jobs.connect, usingGc = tunOk() && !gc.manual;
    if ((st.status === 'none' || (st.status === 'pairing' && !cj)) && usingGc && gc.status) {
      var g = gc.status, ij = gc.jobs.install, lj = gc.jobs.login, mine = gc.me;
      var row = function (ok, title, body) { return el('div', { style: 'margin:6px 0' }, [el('span', { class: ok ? 'ok' : 'warn' }, [ok ? '✓ ' : '• ']), el('b', {}, [title]), ' ', body || '']); };
      var logOf = function (j) { return j && j.log && j.log.length ? el('div', { class: 'sub', style: 'font-family:ui-monospace,Menlo,monospace;white-space:pre-wrap' }, [j.log.slice(-3).join('\n')]) : ''; };
      csPanel.append(el('div', {}, [el('b', {}, ['Connect your Google Cloud Shell']), ' with the gcloud on this computer (no paste).']));
      if (!g.installed) {
        var inst = btn(ij && ij.state === 'running' ? 'Installing…' : g.install.label, function () { gcDo('install', '/cloudshell/gcloud/install'); }, 'pri'); if (ij && ij.state === 'running') inst.disabled = true;
        csPanel.append(row(false, '1. gcloud is not installed', ''), el('div', { class: 'sub' }, [g.install.command ? 'This will run: ' + g.install.command : 'Open ' + ((g.install || {}).url || 'https://cloud.google.com/sdk/docs/install') + ' and install it.']), inst, logOf(ij),
          ij && ij.state === 'failed' ? el('div', { class: 'sub warn' }, ['The install did not finish. Install gcloud yourself, then reopen this tab, or paste manually below.']) : '');
        csPanel.append(row(false, '2. Sign in to Google (gcloud)', el('span', { class: 'sub' }, ['after gcloud is installed'])), row(false, '3. Connect Google Cloud Shell', ''));
      } else {
        csPanel.append(row(true, '1. gcloud is installed', el('span', { class: 'sub' }, [g.path])));
        if (!g.account) {
          var li = btn(lj && lj.state === 'running' ? 'Waiting for the browser sign-in…' : 'Sign in with Google', function () { gcDo('login', '/cloudshell/gcloud/login', { account: mine || undefined }); }, 'pri'); if (lj && lj.state === 'running') li.disabled = true;
          csPanel.append(row(false, '2. Sign in to Google (gcloud)', ''), el('div', { class: 'sub' }, ['Opens Google’s own sign-in in your browser' + (mine ? ' for ' + mine : '') + '. Vyomi never sees your password or token.']), li, logOf(lj));
          csPanel.append(row(false, '3. Connect Google Cloud Shell', ''));
        } else {
          var diff = mine && g.account.toLowerCase() !== mine.toLowerCase();
          csPanel.append(row(true, '2. Signed in as ' + g.account, diff ? el('span', { class: 'sub warn' }, [' — not your Vyomi account (' + mine + '); instances will use ' + g.account + '’s Cloud Shell.']) : ''));
          if (diff) csPanel.append(btn('Sign in as ' + mine, function () { gcDo('login', '/cloudshell/gcloud/login', { account: mine }); }));
          var cb = btn(gc.busy === 'connect' ? 'Starting…' : 'Connect Google Cloud Shell', function () { noAuto(false); gcConnect(api).then(function () { csPaint(true); }); }, 'pri'); if (gc.busy === 'connect') cb.disabled = true;
          csPanel.append(row(false, '3. Connect Google Cloud Shell', ''), cb);
          if (cj && cj.state === 'failed') csPanel.append(el('div', { class: 'sub warn' }, ['Could not start it with gcloud: ' + ((cj.log || []).slice(-1)[0] || 'unknown error')]));
        }
      }
      csPanel.append(el('div', { class: 'sub' }, [el('a', { href: '#', style: 'color:#7cc4ff', onclick: function (e) { e.preventDefault(); gc.manual = true; csKey = ''; csPaint(true); } }, ['Paste a command in Cloud Shell instead'])]));
    } else if (st.status === 'pairing' && usingGc && cj && cj.state === 'running') {
      csPanel.append(el('div', {}, [el('b', {}, ['Starting your Google Cloud Shell with gcloud… ']), el('span', { class: 'sub' }, ['the first start can take a minute'])]),
        el('div', { class: 'sub', style: 'font-family:ui-monospace,Menlo,monospace;white-space:pre-wrap' }, [(cj.log || []).slice(-4).join('\n')]),
        btn('Cancel', function () { noAuto(true); api.end().then(function () { delete gc.jobs.connect; csPaint(true); }); }),
        el('a', { href: '#', style: 'color:#7cc4ff;font-size:12px', onclick: function (e) { e.preventDefault(); gc.manual = true; csKey = ''; csPaint(true); } }, ['Paste a command instead']));
    } else if (st.status === 'none') {
      csPanel.append(el('div', {}, [el('b', {}, ['Connect your Google Cloud Shell']), ' (one time per Cloud Shell session)']),
        el('div', { class: 'sub' }, ['Launch compute in the Debian 12 (x86_64, Docker container) image, and it runs as a container in your own Google Cloud Shell. Connect it first here, then launch from the console.']),
        btn('Connect Google Cloud Shell', function () { api.connect().then(function () { csPaint(true); }); }, 'pri'));
    } else if (st.status === 'pairing') {
      if (usingGc && cj && cj.state === 'failed') csPanel.append(el('div', { class: 'sub warn' }, ['gcloud could not start it: ' + ((cj.log || []).slice(-1)[0] || 'unknown error') + '. Paste the command below instead.']));
      var cmd = el('pre', { 'data-nano-cmd': '1' }, [st.command]);
      var cp = el('button', { class: 'cp', title: 'Copy the command', 'aria-label': 'Copy the command' }, ['Copy']);
      cp.onclick = function () { try { navigator.clipboard.writeText(st.command); cp.textContent = 'Copied ✓'; setTimeout(function () { cp.textContent = 'Copy'; }, 1500); } catch (_) { cp.textContent = 'Copy failed'; } };
      var cmdBox = el('div', { class: 'cmdbox' }, [cmd, cp]);
      csPanel.append(el('div', {}, [el('b', {}, ['Paste this command in ']),
          el('a', { href: st.shellUrl || 'https://shell.cloud.google.com/?show=terminal', target: '_blank', rel: 'noopener', style: 'color:#7cc4ff;font-weight:600' }, ['Google Cloud Shell ↗']),
          el('b', {}, [' and press Enter ']),
          el('span', { class: 'info', tabindex: '0', 'aria-label': 'About this command', 'data-tip': 'It starts a small agent that connects out to Vyomi (nothing connects into your Cloud Shell) and keeps running in the background, so you can close that terminal. The code works once and expires in 15 minutes.' }, ['i'])]),
        cmdBox,
        el('div', { class: 'sub warn' }, ['Waiting for Cloud Shell to link… this tab turns green by itself.']),
        btn('New code', function () { api.newCode().then(function () { csPaint(true); }); }), btn('Cancel', function () { noAuto(true); api.end().then(function () { csPaint(true); }); }));
    } else {
      csPanel.append(el('div', {}, [el('b', { class: 'ok' }, ['Linked ✓ ']), 'Your Google Cloud Shell is connected. ' + st.instances + ' instance' + (st.instances === 1 ? '' : 's') + ' running in it.']),
        el('div', { class: 'sub' }, ['Launch more from the console with the Debian 12 (x86_64, Docker container) image; they reuse this link, no paste needed. The agent runs in your Cloud Shell and ends when Cloud Shell recycles (about 20 minutes idle).']),
        btn('Disconnect (terminates the instances)', function () { if (confirm('Disconnect Google Cloud Shell? Its instances will be terminated.')) { noAuto(true); api.end().then(function () { csPaint(true); }); } }));
    }
  }
  function csOpenTab() {
    cur = 'cs'; gcPoll(); if (!pane.classList.contains('open')) { var lb = document.getElementById('nano-foot-logs'); if (lb) lb.click(); }
    paint();
  }
  function csEnable() {
    if (csBtn) return;
    csBtn = document.createElement('button'); csBtn.dataset.k = 'cs'; csBtn.innerHTML = '<i></i>Google Cloud Shell <small>not connected</small>';
    tabs.appendChild(csBtn);
    csChip = document.createElement('button'); csChip.id = 'nano-cs-chip'; csChip.innerHTML = '<i></i><span></span>'; csChip.onclick = csOpenTab;
    var sp = foot.querySelector('.sp'); foot.insertBefore(csChip, sp || foot.lastChild);
    addEventListener('vyomi-cloudshell-need', csOpenTab);
    setInterval(function () { csPaint(false); }, 1500); csPaint(false);
    gcPoll(); setInterval(function () { if (cur === 'cs' || !autoTried) gcPoll(); }, 2500);
  }
  fetch('/api/auth/me', { credentials: 'include' }).then(function (r) { return r.ok ? r.json() : {}; }).then(function (m) {
    if (m && m.authenticated !== false && String(m.auth_provider || '').toLowerCase() === 'google' && m.cloudshell_compute === true) { gc.me = String(m.email || ''); csEnable(); }
  }, function () {});
  function active() {   // which tunnel is carrying the relay right now
    var l = (foot.querySelector('.lbl') || {}).textContent || '';
    if (!/connect/.test(l)) return null;
    return /local/.test(l) ? 'local' : /cloud|Cloudflare/.test(l) ? 'cloud' : null;
  }
  function paint() {
    var act = active();
    ['local', 'cloud'].forEach(function (k) {
      var b = tabs.querySelector('[data-k=' + k + ']'), r = info[k];
      b.classList.toggle('up', !!r); b.classList.toggle('on', k === cur);
      b.querySelector('small').textContent = r === null ? 'checking…' : act === k ? 'running · in use' : r ? 'running' : (k === 'local' ? 'not running' : 'not in use');
    });
    var rows = [], r = info[cur], yes = '<span class="good">yes</span>', no = '<span class="bad">no</span>';
    if (cur === 'local') {
      rows.push('Reachable: <b>' + (r === null ? '…' : r ? yes : no) + '</b>', 'Endpoint: <b>127.0.0.1:8090</b>');
      if (health) rows.push('Version: <b>' + (health.version || '?') + '</b>', 'Browser tabs: <b>' + (health.tabs != null ? health.tabs : '?') + '</b>',
        'Features: <b>' + ((health.features || []).join(', ') || '—') + '</b>', 'VM ports forwarded: <b>' + ((health.vms || []).length) + '</b>');
      if (r === false) rows.push('Install: <b>npm i -g vyomi-tunnel</b> or <b>brew install vyomi-cloud/tap/vyomi-tunnel</b>, then run <b>vyomi-tunnel</b>');
    } else {
      rows.push(act === 'cloud' ? 'Reachable: <b>' + (r === null ? '…' : r ? yes : no) + '</b>' : 'Status: <b>not in use (the relay is only checked while connected through Cloudflare)</b>', 'Endpoint: <b>relay.vyomi.cloud</b>', 'VM / SSH bridge: <b>not available</b>');
    }
    det.innerHTML = rows.map(function (x) { return '<span>' + x + '</span>'; }).join('');
    var show = act === cur && cur !== 'cs';   // the worker log belongs to the connected tunnel only
    pre.style.display = show ? '' : 'none'; idle.style.display = show || cur === 'cs' ? 'none' : 'block';
    det.style.display = cur === 'cs' ? 'none' : '';
    csPanel.style.display = cur === 'cs' ? 'block' : 'none';
    pane.style.height = cur === 'cs' ? '340px' : '';      // the pairing steps need more room than the log view
    if (cur === 'cs') csPaint(true);
    idle.innerHTML = act ? 'The relay is connected through the <b>' + (act === 'local' ? 'Local tunnel' : 'Cloudflare') + '</b> tab — its log is shown there. This tunnel is not carrying traffic.'
      : 'Not connected. Click <code>Start tunnel</code> — the relay prefers the local tunnel when it is running, and falls back to Cloudflare.';
  }
  function probe(k, url) {
    var ac = new AbortController(), t = setTimeout(function () { ac.abort(); }, 4000);
    fetch(url, { mode: 'no-cors', cache: 'no-store', signal: ac.signal }).then(function () { clearTimeout(t); info[k] = true; paint(); },
                                                                              function () { clearTimeout(t); info[k] = false; paint(); });
  }
  function tick() {
    probe('local', 'http://127.0.0.1:8090/health');
    // The hosted relay answers 503 ("no Nano tab registered") to anyone not connected through it, so it is only
    // probed while the Cloudflare tab is the one carrying traffic; otherwise it is simply idle, not "unreachable".
    if (active() === 'cloud') probe('cloud', 'https://relay.vyomi.cloud/health'); else { info.cloud = false; paint(); }
    fetch('http://127.0.0.1:8090/health', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (j) { health = j; paint(); }, function () { health = null; });
  }
  tabs.addEventListener('click', function (e) { var b = e.target.closest('button'); if (b) { cur = b.dataset.k; if (cur === 'cs') gcPoll(); paint(); } });
  tick(); setInterval(tick, 8000); paint();
  var mo = new MutationObserver(paint); mo.observe(foot, { attributes: true, attributeFilter: ['class'] });
  var lb = foot.querySelector('.lbl'); if (lb) mo.observe(lb, { childList: true, characterData: true, subtree: true });
})();
