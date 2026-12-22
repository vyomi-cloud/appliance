/* vyomi-appbar.js — shared "notch" bar for the cloud consoles (MOCK).
 *   ───────────╲  ⌂ Spaces · Health · Knowledge · SDK&CLI · API  ╱───────────
 * A thin strip above each console's own header; the centre drops into a notch that
 * holds the appliance icons. The cloud is chosen by which space you open, so there are
 * no cloud icons here — only a read-only "Cloud: X" label. Include with:
 *   <script src="/vyomi-appbar.js" data-cloud="gcp" defer></script>
 */
(function () {
  var s = document.currentScript;
  var cloud = (s && s.getAttribute('data-cloud')) || 'aws';
  var CL = (s && s.getAttribute('data-clouds')) || '/clouds';   // appliance page: '/clouds' offline, 'clouds.html' on Nano
  var NAMES = { aws: 'AWS', gcp: 'Google Cloud', azure: 'Azure' };
  // Drawer = the major views (ITEMS). The expand button opens the Marketplace of onboarded simulators (see clouds.html VY_SIMULATORS).
  var ITEMS = [
    ['spaces', 'Spaces', 'M12 2 2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5'],
    ['workspace', 'Health', 'M3 3v18h18M7 12h3v6H7zM12 8h3v10h-3zM17 4h3v14h-3z'],
    ['kc', 'Knowledge Center', 'M4 19.5A2.5 2.5 0 0 1 6.5 17H20M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z'],
    ['usage', 'SDK & CLI usage', 'M4 17l6-6-6-6M12 19h8'],
    ['api', 'API reference', 'M16 18l6-6-6-6M8 6l-6 6 6 6']
  ];
  // Vyomi Labs: the guided 13-layer enterprise-agent build for THIS console's cloud (Nano bundle only: pages live at <bundle>/labs/).
  if (CL !== '/clouds') ITEMS = ITEMS.filter(function (i) { return i[0] !== 'usage' && i[0] !== 'api'; });   // Nano: SDK & CLI usage + API reference are tabs inside Vyomi Labs
  if (CL !== '/clouds') ITEMS.splice(3, 0, ['labs', 'Vyomi Labs', 'M9 3h6M10 3v6.5L4.6 18.6A2 2 0 0 0 6.3 21.5h11.4a2 2 0 0 0 1.7-2.9L14 9.5V3M7.5 15h9']);
  // Vyomi Agent (Nano bundle only): checks that this browser can run the in-browser model, else says it is not supported (agent/index.html).
  if (CL !== '/clouds') ITEMS.splice(4, 0, ['agent', 'Vyomi Agent', 'M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8L12 3zM19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15z']);
  var css = '' +
    '#vy-appbar{position:fixed;left:0;right:0;bottom:0;height:0;z-index:1600;display:flex;justify-content:center;pointer-events:none;font-family:Inter,system-ui,sans-serif}' +
    'body:has(#nano-foot) #vy-appbar{bottom:34px}' +   /* Nano: sit above its relay-tunnel footer bar */
    '#vy-appbar::before{content:"";position:absolute;left:0;right:0;bottom:0;height:2px;background:#0f121c}' +   /* the line along the bottom edge */
    '#vy-appbar .vy-notch{width:auto !important;max-width:none !important;overflow:visible !important;pointer-events:auto;position:absolute;bottom:0;height:44px;padding:0 44px;display:flex;align-items:center;gap:2px;isolation:isolate}' +
    '#vy-appbar .vy-notch::before{content:"";position:absolute;inset:0;z-index:-1;background:#0f121c;clip-path:polygon(30px 0,calc(100% - 30px) 0,100% 100%,0 100%)}' +
    '#vy-appbar .vy-notch .vy-sep{width:1px;height:20px;background:rgba(255,255,255,.18);margin:0 6px}' +
    '#vy-appbar #disk-widget-slot{position:relative !important;top:auto !important;right:auto !important;left:auto !important;z-index:5 !important;display:inline-block}' +
    '#vy-appbar #disk-widget-slot .disk-chip{display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 10px;font:400 12px Inter,system-ui,sans-serif;border:0 !important;border-radius:8px;background:transparent !important;color:#b4b8cc !important;box-shadow:none !important}' +
    '#vy-appbar #disk-widget-slot .disk-chip:hover,#vy-appbar #disk-widget-slot.open .disk-chip{background:rgba(255,255,255,.08) !important;color:#fff !important}' +
    '#vy-appbar #disk-widget-slot .disk-chip *{color:inherit !important;font:inherit !important}' +
    '#vy-appbar #disk-widget-slot .disk-chip .disk-chip-caret{display:none}' +
    '#vy-appbar #disk-widget-slot .disk-popover{padding:0 !important;background:transparent !important;border:0 !important;box-shadow:none !important;overflow:visible !important}' +
    '#vy-appbar #disk-widget-slot .disk-popover > div{border:1px solid #e4e4e7 !important;box-shadow:0 8px 24px rgba(0,0,0,.16),0 2px 6px rgba(0,0,0,.08) !important;background:#fff !important;margin-bottom:0 !important}' +
    '#vy-appbar #disk-widget-slot .disk-popover > div > div:first-child{padding-right:26px}' +   /* keep the status label clear of the close button */
    '#vy-appbar #disk-widget-slot .disk-popover .dp-close{top:10px !important;right:10px !important}' +
    '#vy-appbar #disk-widget-slot .disk-popover{top:auto !important;bottom:calc(100% + 14px) !important;right:auto !important;left:50% !important;transform:translateX(-50%)}' +
    '#vy-appbar .vy-notch a{display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 10px;border-radius:8px;color:#b4b8cc;font-size:12px;text-decoration:none;white-space:nowrap}' +
    '#vy-appbar .vy-notch a:hover{background:rgba(255,255,255,.08);color:#fff}' +
    '#vy-appbar .vy-notch a svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}' +
    '@keyframes vy-tun{0%{box-shadow:0 0 0 0 rgba(77,140,243,.75)}70%{box-shadow:0 0 0 9px rgba(77,140,243,0)}100%{box-shadow:0 0 0 0 rgba(77,140,243,0)}}' +
    '#vy-appbar .vy-notch a.vy-tun{position:relative;color:#fff;animation:vy-tun 1.6s ease-out infinite}' +
    '#vy-appbar .vy-notch a.vy-tun::after{content:"";position:absolute;top:1px;right:1px;width:10px;height:10px;border-radius:50%;background:#f59e0b;box-shadow:0 0 0 2px #0f121c}' +
    '#vy-appbar .vy-notch a.on{background:rgba(77,140,243,.18);color:#fff}' +
    '#vy-modal{position:fixed;inset:0;z-index:3000;background:rgba(10,12,24,.62);display:none;align-items:center;justify-content:center}' +
    '#vy-modal.open{display:flex}' +
    '#vy-modal .box{width:min(1100px,94vw);height:min(760px,90vh);background:#fff;border-radius:14px;box-shadow:0 20px 60px rgba(0,0,0,.45);display:flex;flex-direction:column;overflow:hidden}' +
    '#vy-modal .hd{display:flex;align-items:center;gap:8px;height:46px;padding:0 10px 0 18px;border-bottom:1px solid #e4e7ec;font:600 15px Inter,system-ui,sans-serif;color:#101828}' +
    '#vy-modal .hd{position:relative}#vy-modal .hd>button{margin-left:auto;width:32px;height:32px;border:0;border-radius:50%;background:none;cursor:pointer;font-size:20px;color:#475467}' +
    '#vy-modal .hd>button:hover{background:#f2f4f7}' +
    '#vy-hd-tabs{display:none;position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);gap:4px;padding:3px;border:1px solid #d0d5dd;border-radius:999px;background:#fff}' +
    '#vy-modal.api #vy-hd-tabs{display:inline-flex}' +
    '#vy-hd-tabs button{border:0;background:none;border-radius:999px;padding:4px 14px;font:600 12.5px Inter,system-ui,sans-serif;color:#475467;cursor:pointer}' +
    '#vy-hd-tabs button.on{background:#000;color:#fff}' +
    '#vy-modal.sm .box{width:min(560px,94vw);height:min(660px,92vh);background:transparent;box-shadow:none}#vy-modal.sm .hd{display:none}' +
    '#vy-modal iframe{flex:1;border:0;width:100%}' +
    '#vy-modal.labs .box{width:min(1500px,97vw);height:min(94vh,1000px)}' +
    '#vy-modal.labs #vy-hd-tabs{display:none !important}' +
    '#vy-hd-lab{display:none;margin-left:auto;align-self:stretch;gap:2px}#vy-modal.labs #vy-hd-lab{display:inline-flex}#vy-modal.labs .hd>button{margin-left:8px}' +
    '#vy-hd-lab{align-items:center;align-self:center;gap:6px}#vy-hd-lab button{border:0;background:none;padding:7px 16px;border-radius:8px;font:600 13px Inter,system-ui,sans-serif;color:#475467;cursor:pointer;margin:0}' +
    '#vy-hd-lab button:hover{color:#101828;background:#f2f4f7}#vy-hd-lab button.on,#vy-hd-lab button.on:hover{background:#101828;color:#fff}' +
    'body:has(#vy-modal.open) #vy-beta{display:none!important}' +
    '#vy-modal.labs #vy-modal-t{display:none}' +
    '#vy-acct-btn{flex:none;width:30px;height:30px;overflow:hidden;margin-left:8px;padding:0;border:0;border-radius:50%;background:#4d8cf3;color:#fff;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;box-shadow:0 0 0 2px rgba(255,255,255,.25)}' +
    '#vy-acct-btn:hover,#vy-acct-btn[aria-expanded=true]{background:#2f6fdc}' +
    '#vy-acct-btn svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round}' +
    '#vy-acct-menu{position:fixed;z-index:3050;min-width:250px;display:none;padding:6px;background:#fff;color:#101828;border:1px solid #e4e7ec;border-radius:12px;box-shadow:0 16px 40px rgba(0,0,0,.28);font-family:Inter,system-ui,sans-serif}' +
    '#vy-acct-menu.open{display:block}' +
    '#vy-acct-menu .vy-who{display:flex;align-items:center;gap:10px;padding:8px 12px 10px;font-size:12px;color:#667085;word-break:break-all}' +
    '#vy-acct-menu .vy-av{width:40px;height:40px;flex:none;border-radius:50%;overflow:hidden;background:#4d8cf3;color:#fff;display:inline-flex;align-items:center;justify-content:center;font:700 16px Inter,system-ui,sans-serif}' +
    '#vy-acct-menu .vy-av img,#vy-acct-btn img{width:100%;height:100%;object-fit:cover;border-radius:50%;display:block}' +
    '#vy-acct-menu .vy-av svg{width:22px;height:22px;fill:none;stroke:#fff;stroke-width:2}' +
    '#vy-acct-menu .vy-wt{display:flex;flex-direction:column;min-width:0}#vy-acct-menu .vy-wt b{font-size:14px;color:#101828}' +
    '#vy-acct-menu .vy-wt small{font-size:12px;color:#667085}#vy-acct-menu .vy-wt .vy-via{color:#475467;font-weight:600}' +
    '#vy-acct-btn .vy-ini{font:700 13px Inter,system-ui,sans-serif}' +
    '#vy-acct-menu .vy-hr{height:1px;background:#e4e7ec;margin:4px 0}' +
    '#vy-acct-menu a{display:flex;align-items:center;gap:10px;padding:9px 12px;border-radius:8px;font-size:13.5px;color:#101828;text-decoration:none;cursor:pointer}' +
    '#vy-acct-menu a:hover{background:#f2f4f7}' +
    '#vy-acct-menu a svg{width:17px;height:17px;flex:none;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;color:#475467}' +
    '#vy-acct-menu a .vy-n{margin-left:auto;font-weight:600;font-size:12px;color:#475467}' +
    '#vy-acct-menu a[data-act=signout]{color:#b42318}#vy-acct-menu a[data-act=signout] svg{color:#b42318}' +
    /* ---- per-cloud look of the account menu + sign-out confirmation (follows each console's own account UX) ---- */
    '#vy-so{position:fixed;inset:0;z-index:3100;background:rgba(15,20,30,.55);display:none;align-items:center;justify-content:center}#vy-so.open{display:flex}' +
    '#vy-so .dlg{width:min(440px,92vw);background:#fff;color:#16191f;box-shadow:0 12px 40px rgba(0,0,0,.35)}' +
    '#vy-so h4{margin:0;font-size:18px;font-weight:700}#vy-so p{margin:10px 0 0;font-size:14px;line-height:1.5;color:#414d5c}' +
    '#vy-so .row{display:flex;justify-content:flex-end;gap:10px;margin-top:22px}#vy-so button{cursor:pointer;font:inherit;font-size:14px;font-weight:700}' +
    /* AWS: Cloudscape — navy chrome, 2px radii, orange primary */
    '#vy-acct-btn.vy-aws{background:#545b64;box-shadow:none;border-radius:50%}#vy-acct-btn.vy-aws:hover{background:#687078}' +
    '#vy-acct-menu.vy-aws{min-width:300px;padding:0;border:1px solid #d5dbdb;border-radius:2px;box-shadow:0 1px 1px 0 rgba(0,28,36,.3),1px 1px 1px 0 rgba(0,28,36,.15),-1px 1px 1px 0 rgba(0,28,36,.15);font-family:"Amazon Ember","Helvetica Neue",Arial,sans-serif;color:#16191f}' +
    '#vy-acct-menu.vy-aws .vy-who{padding:16px 20px;border-bottom:1px solid #eaeded;background:#fafafa}#vy-acct-menu.vy-aws .vy-av{width:44px;height:44px;background:#545b64}' +
    '#vy-acct-menu.vy-aws a{padding:10px 20px;border-radius:0;font-size:14px}#vy-acct-menu.vy-aws a:hover{background:#f2f3f3}' +
    '#vy-acct-menu.vy-aws .vy-hr{margin:0;background:#eaeded}#vy-acct-menu.vy-aws a[data-act=signout]{margin:12px 20px;padding:6px 20px;justify-content:center;background:#ec7211;color:#fff;border-radius:2px;font-weight:700}' +
    '#vy-acct-menu.vy-aws a[data-act=signout]:hover{background:#eb5f07}#vy-acct-menu.vy-aws a[data-act=signout] svg{color:#fff}' +
    '#vy-so.vy-aws .dlg{border-radius:2px;padding:20px 24px;font-family:"Amazon Ember","Helvetica Neue",Arial,sans-serif}#vy-so.vy-aws .go{background:#ec7211;color:#fff;border:2px solid #ec7211;border-radius:2px;padding:4px 20px}#vy-so.vy-aws .no{background:#fff;color:#545b64;border:2px solid #545b64;border-radius:2px;padding:4px 20px}' +
    /* Google Cloud: Material 3 account card (Google account chooser) */
    '#vy-acct-btn.vy-gcp{background:#1a73e8;box-shadow:none}' +
    '#vy-acct-menu.vy-gcp{width:340px;min-width:0;padding:12px;background:#e9eef6;border:0;border-radius:28px;box-shadow:0 4px 8px 3px rgba(60,64,67,.15),0 1px 3px rgba(60,64,67,.3);font-family:"Google Sans",Roboto,Arial,sans-serif}' +
    '#vy-acct-menu.vy-gcp .vy-who{flex-direction:column;text-align:center;padding:14px 8px 12px;gap:8px;align-items:center}#vy-acct-menu.vy-gcp .vy-av{width:72px;height:72px;font-size:28px;background:#1a73e8}#vy-acct-menu.vy-gcp .vy-av svg{width:38px;height:38px}' +
    '#vy-acct-menu.vy-gcp .vy-wt{align-items:center}#vy-acct-menu.vy-gcp .vy-wt b{font-size:16px;font-weight:500;color:#1f1f1f}#vy-acct-menu.vy-gcp .vy-wt small{color:#444746}' +
    '#vy-acct-menu.vy-gcp a{background:#fff;padding:12px 16px;border-radius:4px;margin-bottom:2px;font-size:14px;color:#1f1f1f}#vy-acct-menu.vy-gcp a:hover{background:#f6f8fc}' +
    '#vy-acct-menu.vy-gcp a[data-act=activate],#vy-acct-menu.vy-gcp a[data-act=upgrade]{border-radius:16px 16px 4px 4px}#vy-acct-menu.vy-gcp a[href*=github]{border-radius:4px 4px 16px 16px}' +
    '#vy-acct-menu.vy-gcp .vy-hr{display:none}#vy-acct-menu.vy-gcp a[data-act=signout]{margin:8px 0 2px;justify-content:center;border-radius:100px;border:1px solid #747775;background:transparent;color:#1f1f1f;font-weight:500}#vy-acct-menu.vy-gcp a[data-act=signout]:hover{background:#fff}#vy-acct-menu.vy-gcp a[data-act=signout] svg{color:#444746}' +
    '#vy-so.vy-gcp .dlg{border-radius:28px;padding:24px;font-family:"Google Sans",Roboto,Arial,sans-serif;color:#1f1f1f}#vy-so.vy-gcp h4{font-weight:400;font-size:24px}#vy-so.vy-gcp p{color:#444746}#vy-so.vy-gcp button{background:none;border:0;color:#0b57d0;padding:10px 16px;border-radius:100px;font-weight:500}#vy-so.vy-gcp button:hover{background:#e9eef6}#vy-so.vy-gcp .go{background:#0b57d0;color:#fff}#vy-so.vy-gcp .go:hover{background:#0a4cb8}' +
    /* Azure: Fluent flyout — avatar left, "Sign out" link top-right */
    '#vy-acct-btn.vy-azure{background:#0078d4;box-shadow:none;border-radius:50%}#vy-acct-btn.vy-azure:hover{background:#106ebe}' +
    '#vy-acct-menu.vy-azure{width:340px;min-width:0;padding:0;border:1px solid #edebe9;border-radius:2px;box-shadow:0 6.4px 14.4px rgba(0,0,0,.132),0 1.2px 3.6px rgba(0,0,0,.108);font-family:"Segoe UI",system-ui,sans-serif;color:#323130}' +
    '#vy-acct-menu.vy-azure .vy-who{padding:20px 20px 16px;gap:14px;align-items:center;border-bottom:1px solid #edebe9}#vy-acct-menu.vy-azure .vy-av{width:56px;height:56px;background:#0078d4;font-size:22px}#vy-acct-menu.vy-azure .vy-wt{padding-right:70px}' +
    '#vy-acct-menu.vy-azure .vy-wt b{font-size:16px;font-weight:600}#vy-acct-menu.vy-azure a{padding:10px 20px;border-radius:0;font-size:14px;color:#323130}#vy-acct-menu.vy-azure a:hover{background:#f3f2f1}' +
    '#vy-acct-menu.vy-azure .vy-hr{display:none}#vy-acct-menu.vy-azure a[data-act=signout]{position:absolute;top:14px;right:14px;padding:4px 8px;color:#0078d4;font-size:13px}#vy-acct-menu.vy-azure a[data-act=signout]:hover{background:transparent;text-decoration:underline}#vy-acct-menu.vy-azure a[data-act=signout] svg{display:none}' +
    '#vy-so.vy-azure .dlg{border-radius:2px;padding:24px;font-family:"Segoe UI",system-ui,sans-serif;color:#323130}#vy-so.vy-azure h4{font-weight:600}#vy-so.vy-azure button{border-radius:2px;padding:6px 20px;font-weight:600}#vy-so.vy-azure .go{background:#0078d4;color:#fff;border:1px solid #0078d4}#vy-so.vy-azure .no{background:#fff;color:#323130;border:1px solid #8a8886}' +
    '#vy-appbar .vy-notch button.vy-exp{display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;margin-left:2px;padding:0;border:0;border-radius:8px;background:none;color:#b4b8cc;cursor:pointer}' +
    '#vy-appbar .vy-notch button.vy-exp:not(.vy-ic){width:auto;gap:6px;padding:0 10px;font:400 12px Inter,system-ui,sans-serif;white-space:nowrap;box-shadow:0 0 0 1px rgba(255,255,255,.28),0 2px 8px rgba(0,0,0,.4)}#vy-appbar .vy-notch button.vy-exp .vy-exp-l{font:inherit}' +
    '#vy-appbar .vy-notch button.vy-exp:hover,#vy-appbar .vy-notch button.vy-exp[aria-expanded=true]{background:rgba(255,255,255,.08);color:#fff}' +
    '#vy-appbar .vy-notch button.vy-exp:not(.vy-ic){order:9}' +   /* expand = always the last icon; the info/download icons (order 2,3) sit before it */
    /* collapse tab: a tiny chevron straddling the notch's top edge (absolute, so the drawer never grows wider); collapsed = just the tab */
    '#vy-appbar .vy-notch button.vy-tog{position:absolute;left:50%;top:-9px;transform:translateX(-50%);z-index:2;width:30px;height:16px;padding:0;border:0;border-radius:8px 8px 0 0;background:#0f121c;color:#b4b8cc;cursor:pointer;display:flex;align-items:center;justify-content:center}' +
    '#vy-appbar .vy-notch button.vy-tog:hover{color:#fff}#vy-appbar .vy-notch button.vy-tog svg{width:12px;height:12px;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round;transition:transform .15s}' +
    '#vy-appbar.vy-min .vy-notch > *:not(.vy-tog){display:none !important}' +
    '#vy-appbar.vy-min .vy-notch{height:16px;padding:0;gap:0}#vy-appbar.vy-min .vy-notch::before{display:none}#vy-appbar.vy-min::before{display:none}#vy-appbar.vy-min .vy-notch button.vy-tog{position:static;transform:none;top:auto}#vy-appbar.vy-min .vy-notch button.vy-tog svg{transform:rotate(180deg)}' +
    '#vy-appbar .vy-notch button.vy-exp svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}' +
    /* Expanded drawer = Vyomi Marketplace: standard black & white, landing-page grid field, thin borders, no shadows */
    '#vy-cap{position:fixed;inset:0;z-index:3010;background:rgba(0,0,0,.5);display:none;align-items:center;justify-content:center;font-family:Inter,system-ui,-apple-system,"Segoe UI",sans-serif}#vy-cap.open{display:flex}' +
    '#vy-cap .cbox{width:min(1120px,96vw);height:min(720px,90vh);display:flex;flex-direction:column;background:#fff;color:#18181b;border:1px solid #e4e4e7;border-radius:8px;overflow:hidden}' +
    '#vy-cap .chd{display:flex;align-items:center;gap:16px;padding:12px 20px;background:#fff;border-bottom:1px solid #e4e4e7}' +
    '#vy-cap .cbrand{display:flex;align-items:center;gap:8px;font-size:16px;font-weight:700;letter-spacing:-.01em;color:#000;white-space:nowrap}' +
    '#vy-cap .ctabs{margin-left:auto;display:flex;gap:0;align-items:center;padding:0;background:none;border:0}#vy-cap .ctab+.ctab{position:relative;margin-left:9px}#vy-cap .ctab+.ctab::before{content:"";position:absolute;left:-5px;top:50%;height:18px;width:1px;margin-top:-9px;background:#d4d4d8}#vy-cap .ctab{border:0;background:none;font-family:inherit;font-size:13px;font-weight:600;line-height:1;color:#52525b;padding:8px 16px;border-radius:8px;cursor:pointer;white-space:nowrap;display:inline-flex;align-items:center;gap:7px;transition:background .15s,color .15s}#vy-cap .ctab:hover{color:#000}#vy-cap .ctab.on{background:#000;color:#fff;box-shadow:0 1px 2px rgba(0,0,0,.2)}#vy-cap .ctabs+.cx{margin-left:12px}#vy-cap .cx{margin-left:auto;flex:none;display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;border:1px solid #e4e4e7;border-radius:6px;background:#fff;color:#18181b;cursor:pointer}#vy-cap .cx:hover{border-color:#000}' +
    '#vy-cap .cx svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}' +
    '#vy-cap .cbody{flex:1;min-height:0;display:flex;background:#fff}#vy-cap .cbody iframe{flex:1;border:0;width:100%;background:#fff}' +
    '@media(max-width:900px){#vy-appbar .vy-notch a span{display:none}#vy-appbar .vy-cloud{display:none}}' +
    /* phones: the notch is as wide as the screen (it grew past it and the dock scrolled sideways): flat bar, icons spread evenly, no slants */
    '@media(max-width:640px){#vy-appbar .vy-notch{left:0;right:0;box-sizing:border-box;max-width:100vw !important;padding:0 6px;gap:0;justify-content:space-between}' +
      '#vy-appbar .vy-notch::before{clip-path:none}#vy-appbar .vy-notch .vy-sep{display:none}' +
      '#vy-appbar .vy-notch a{padding:0 7px}#vy-appbar .vy-notch button.vy-exp:not(.vy-ic){padding:0 8px;margin-left:0}#vy-appbar .vy-notch button.vy-exp .vy-exp-l{display:none}' +
      '#vy-appbar #disk-widget-slot .disk-chip{padding:0 6px}}';
  function build() {
    if (document.getElementById('vy-appbar')) return;
    // The drawer is fixed over the bottom 44px: reserve that strip so nothing is hidden or unclickable under it
    // (a 1280x720 window put e.g. the APIM "Metrics" sub-tab right under the drawer).
    var RES = { aws: '.page{min-height:calc(100vh - 40px - 36px - 44px) !important}' +
                     // Cloudscape's side panels are sticky to the window bottom (z-index 830): full height, running BEHIND the dock (the dock is
                     // z-index 1600, above these panels and the services flyouts), so nothing is cut short above it.
                     '[class*="awsui_navigation-container_"],[class*="awsui_tools-container_"]{height:calc(100vh - 40px) !important}',
                // collapsed service nav (64px rail): the service icon and the "Expand navigation" button shared one 48px row and overlapped (then the button was half cut off); stack them: icon above, button below
                gcp: '.body{min-height:calc(100vh - 56px - 44px) !important}nav.MuiBox-root>div:has(>button[aria-label="Expand navigation"]){flex-direction:column !important;align-items:center !important;justify-content:center !important;gap:6px !important;height:auto !important;min-height:0 !important;padding:10px 0 6px !important}',
                azure: '.body{height:calc(100vh - 48px - 44px) !important}#blade{bottom:0 !important;height:auto !important}' };
    var st = document.createElement('style'); st.textContent = css + (RES[cloud] || ''); document.head.appendChild(st);
    if (cloud !== 'azure' && !document.getElementById('vy-spacer')) { var spc = document.createElement('div'); spc.id = 'vy-spacer'; spc.style.cssText = 'height:44px;flex:none'; document.body.appendChild(spc); }
    var bar = document.createElement('div'); bar.id = 'vy-appbar';
    var links = ITEMS.map(function (i) {
      return '<a href="' + CL + '#' + i[0] + '" data-v="' + i[0] + '" title="' + i[1] + '"><svg viewBox="0 0 24 24"><path d="' + i[2] + '"/></svg><span>' + i[1] + '</span></a>';
    }).join('');
    bar.innerHTML = '<div class="vy-notch" role="navigation" aria-label="Appliance">' + links + '</div>';
    document.body.appendChild(bar);
    var disk = document.getElementById('disk-widget-slot');          // the disk-usage chip lives in the drawer too
    if (disk) { var nav = bar.querySelector('.vy-notch'); var sp = document.createElement('span'); sp.className = 'vy-sep'; nav.appendChild(sp); nav.appendChild(disk); }
    // ---- expand: the Marketplace of onboarded simulators. The dialog hosts the Marketplace view of the Spaces page
    //      (?embed=1#marketplace): cards are generated from its single simulator registry, never hard-coded here.
    var cap = document.createElement('div'); cap.id = 'vy-cap';
    cap.innerHTML = '<div class="cbox" role="dialog" aria-modal="true" aria-labelledby="vy-cap-t"><div class="chd"><div class="cbrand" id="vy-cap-t"><img src="assets/brand/vyomi-logo.png" alt="vyomi" style="height:24px;width:auto;display:block"><span style="display:inline-flex;align-items:center;gap:8px;font-weight:600;color:#18181b;padding-left:10px;border-left:1px solid #d4d4d8"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#000" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 3h7v7H3zM14 3h7v7h-7zM14 14h7v7h-7zM3 14h7v7H3z"/></svg>Marketplace</span></div>' +
      '<div class="ctabs" role="tablist"><button type="button" class="ctab on" data-tab="cur" aria-selected="true"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l2.4 1.8 3-.2 1 2.8 2.4 1.8-.9 2.9.9 2.9-2.4 1.8-1 2.8-3-.2L12 21l-2.4-1.8-3 .2-1-2.8L3.2 14.8l.9-2.9-.9-2.9 2.4-1.8 1-2.8 3 .2z"/><path d="M8.5 12l2.4 2.4 4.6-4.8"/></svg>Your current plan</button><button type="button" class="ctab" data-tab="plan" aria-selected="false"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"/></svg>Subscription Plan</button><button type="button" class="ctab" data-tab="payg" aria-selected="false"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 8h14l-1 12H6zM9 8V6a3 3 0 0 1 6 0v2"/></svg>Pay as you go</button></div>' +
      '<button type="button" class="cx" aria-label="Collapse" title="Collapse"><svg viewBox="0 0 24 24"><path d="M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7"/></svg></button></div>' +
      '<div class="cbody"><iframe title="Marketplace"></iframe></div></div>';
    document.body.appendChild(cap);
    var capFr = cap.querySelector('iframe');
    var expBtn = document.createElement('button'); expBtn.type = 'button'; expBtn.className = 'vy-exp'; expBtn.title = 'Marketplace'; expBtn.setAttribute('aria-label', 'Marketplace'); expBtn.setAttribute('aria-expanded', 'false');
    expBtn.innerHTML = '<svg viewBox="0 0 24 24"><g fill="currentColor" stroke="none"><rect x="3.5" y="3.5" width="7" height="7" rx="1.4"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.4"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.4"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.4"/></g></svg><span class="vy-exp-l">Marketplace</span>';
    bar.querySelector('.vy-notch').appendChild(expBtn);
    // collapse / expand the drawer (remembered per browser)
    var tog = document.createElement('button'); tog.type = 'button'; tog.className = 'vy-tog';
    tog.innerHTML = '<svg viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></svg>';
    function setMin(m, keep) { bar.classList.toggle('vy-min', m); tog.title = m ? 'Expand drawer' : 'Collapse drawer'; tog.setAttribute('aria-label', tog.title); tog.setAttribute('aria-expanded', String(!m)); if (!keep) { try { localStorage.setItem('vyDrawerMin', m ? '1' : '0'); } catch (e) {} } }
    var wasMin = false; try { wasMin = localStorage.getItem('vyDrawerMin') === '1'; } catch (e) {}
    setMin(wasMin, true);
    tog.addEventListener('click', function () { setMin(!bar.classList.contains('vy-min')); });
    bar.querySelector('.vy-notch').appendChild(tog);
    function closeCap() { cap.classList.remove('open'); expBtn.setAttribute('aria-expanded', 'false'); capFr.removeAttribute('src'); }
    function openCap() { capFr.src = CL + '?embed=1#marketplace'; cap.querySelectorAll('.ctab').forEach(function (x, i) { x.classList.toggle('on', i === 0); x.setAttribute('aria-selected', i === 0); }); cap.classList.add('open'); expBtn.setAttribute('aria-expanded', 'true'); setTimeout(function () { expBtn.blur(); capFr.focus(); }, 60); }
    expBtn.addEventListener('click', function () { if (cap.classList.contains('open')) closeCap(); else openCap(); });
    cap.addEventListener('click', function (e) { if (e.target === cap) closeCap(); });
    cap.querySelector('.cx').addEventListener('click', closeCap);
    cap.querySelectorAll('.ctab').forEach(function (b) { b.addEventListener('click', function () {
      cap.querySelectorAll('.ctab').forEach(function (x) { var on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-selected', on); });
      try { capFr.contentWindow.vyMktTab(b.dataset.tab); } catch (e) {} }); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeCap(); });
    // Enterprise / Codespaces: spaces are pre-provisioned by the admin, so there is no Marketplace. The button is shown by
    // default (a normal appliance never waits on this) and removed as soon as the runtime profile says sandbox / restricted.
    fetch('/api/runtime/profile', { cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
      if (j && (j.sandbox || j.restricted)) { closeCap(); expBtn.remove(); cap.remove(); window.__vySandbox = true; }
    }).catch(function () {});
    var m = document.createElement('div'); m.id = 'vy-modal';
    m.innerHTML = '<div class="box" role="dialog" aria-modal="true" aria-labelledby="vy-modal-t"><div class="hd"><span id="vy-modal-t"></span><div id="vy-hd-lab" role="tablist"><button type="button" class="on" data-t="labs">Course</button><button type="button" data-t="api">API reference</button></div><div id="vy-hd-tabs" role="tablist"><button type="button" class="on" data-c="aws">AWS</button><button type="button" data-c="gcp">Google Cloud</button><button type="button" data-c="azure">Azure</button></div><button type="button" aria-label="Close">\u2715</button></div><iframe title="Appliance"></iframe></div>';
    document.body.appendChild(m);
    var fr = m.querySelector('iframe');
    function close() { m.classList.remove('open'); fr.removeAttribute('src'); }
    m.addEventListener('click', function (e) { if (e.target === m) close(); });
    m.querySelector('.hd>button').addEventListener('click', close);
    m.querySelectorAll('#vy-hd-tabs button').forEach(function (b) { b.addEventListener('click', function () {
      m.querySelectorAll('#vy-hd-tabs button').forEach(function (x) { x.classList.toggle('on', x === b); });
      try { fr.contentWindow.__apiCloud(b.dataset.c); } catch (e) {} }); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') close(); });
    function labTab(t) {   // Vyomi Labs dialog: Course | API reference
      m.querySelectorAll('#vy-hd-lab button').forEach(function (x) { x.classList.toggle('on', x.dataset.t === t); });
      m.classList.toggle('api', t === 'api');
      m.querySelectorAll('#vy-hd-tabs button').forEach(function (x, i) { x.classList.toggle('on', i === 0); });
      fr.src = t === 'labs' ? CL.replace(/clouds\.html$/, '') + 'labs/index.html?embed=1&cloud=' + cloud : CL + '?embed=1&only=' + cloud + '#' + t;   // this console's cloud only
    }
    m.querySelectorAll('#vy-hd-lab button').forEach(function (b) { b.addEventListener('click', function () { labTab(b.dataset.t); }); });
    function openView(view, title, small) {
      if (CL !== '/clouds' && (view === 'usage' || view === 'api')) { m.querySelector('#vy-modal-t').textContent = 'Vyomi Labs'; m.classList.remove('sm'); m.classList.add('labs'); labTab(view); m.classList.add('open'); return; }
      m.querySelector('#vy-hd-lab') && m.querySelectorAll('#vy-hd-lab button').forEach(function (x) { x.classList.toggle('on', x.dataset.t === 'labs'); });
      m.querySelector('#vy-modal-t').textContent = title;
      m.classList.toggle('sm', !!small); m.classList.toggle('api', view === 'api');
      m.querySelectorAll('#vy-hd-tabs button').forEach(function (x, i) { x.classList.toggle('on', i === 0); });
      m.classList.toggle('labs', view === 'labs');
      fr.src = view === 'labs' ? CL.replace(/clouds\.html$/, '') + 'labs/index.html?embed=1&cloud=' + cloud
        : view === 'agent' ? CL.replace(/clouds\.html$/, '') + 'agent/index.html?embed=1&cloud=' + cloud
        : CL + '?embed=1' + (view === 'acct' ? '&acct=1' : '') + '#' + (view === 'acct' ? 'spaces' : view);
      m.classList.add('open');
    }
    // Arrived from the enterprise dashboard (cloudpick.js): open the requested drawer view's modal straight away.
    try {
      var pend = sessionStorage.getItem('vyomi.openView');
      if (pend) {
        sessionStorage.removeItem('vyomi.openView');
        setTimeout(function () {
          if (pend === 'disk') { var dc = document.querySelector('#disk-widget-slot .disk-chip'); if (dc) dc.click(); return; }
          var it = ITEMS.filter(function (i) { return i[0] === pend; })[0]; if (it) openView(it[0], it[1], false);
        }, 400);
      }
    } catch (_) {}
    // ---- account menu: a button in the console's main header (top-right) -> Activate appliance · GitHub ★ · Sign out
    var nav = bar.querySelector('.vy-notch'), NANO = CL !== '/clouds', st = { tier: 'free', trial: null }, authed = false, who = '', prof = { email: '', name: '', avatar: '', via: '', edition: '', role: '' };
    // Nano: pulse the SDK & CLI usage item until the local vyomi-tunnel has been seen running on this machine.
    if (NANO) {
      var tl = nav.querySelector('a[data-v="usage"]') || nav.querySelector('a[data-v="labs"]');
      var seen = function () { try { return localStorage.getItem('vyomi.tunnel.seen') === '1'; } catch (_) { return false; } };
      var probe = function () {
        if (seen()) { tl && tl.classList.remove('vy-tun'); return; }
        tl && tl.classList.add('vy-tun');
        fetch('http://127.0.0.1:8090/health', { mode: 'no-cors', cache: 'no-store' }).then(function () {
          try { localStorage.setItem('vyomi.tunnel.seen', '1'); } catch (_) {}
          tl && tl.classList.remove('vy-tun');
        }).catch(function () {});
      };
      probe(); setInterval(probe, 6000);
    }
    function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
    var PERSON = '<svg viewBox="0 0 24 24"><circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7"/></svg>';
    var hdr = document.querySelector('header'), host = document.querySelector('header .right') || (function () { var h = document.querySelectorAll('header .hicons'); return h.length ? h[h.length - 1] : hdr; })();
    var ab = document.getElementById('avatarBtn'); if (ab && ab.classList.contains('avatar')) ab.style.display = 'none';   // GCP's inert "U" avatar: ours replaces it
    var btn = document.createElement('button'); btn.type = 'button'; btn.id = 'vy-acct-btn'; btn.className = 'vy-' + cloud; btn.title = 'Vyomi account'; btn.setAttribute('aria-haspopup', 'true'); btn.setAttribute('aria-expanded', 'false');
    btn.innerHTML = PERSON;
    if (host) host.appendChild(btn);
    // Edition label next to the avatar ("Enterprise" for enterprise sandboxes), filled from /api/sandbox/whoami in a gated Codespace.
    var edp = document.createElement('span'); edp.id = 'vy-ed-pill'; edp.style.cssText = 'display:none;margin-left:8px;padding:2px 8px;border:1px solid currentColor;border-radius:999px;font:700 10.5px Inter,system-ui,sans-serif;letter-spacing:.06em;text-transform:uppercase;white-space:nowrap;align-self:center';
    if (host) host.insertBefore(edp, btn);
    var menu = document.createElement('div'); menu.id = 'vy-acct-menu'; menu.className = 'vy-' + cloud; menu.setAttribute('role', 'menu');
    var who$ = document.createElement('div'); who$.className = 'vy-who';
    var act = document.createElement('a'); act.href = '#'; act.setAttribute('data-act', 'activate'); act.setAttribute('role', 'menuitem');
    var gh = document.createElement('a'); gh.href = 'https://github.com/vyomi-cloud/appliance'; gh.target = '_blank'; gh.rel = 'noopener noreferrer'; gh.setAttribute('role', 'menuitem');
    gh.innerHTML = '<svg viewBox="0 0 24 24"><path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z"/></svg><span>Star on GitHub</span><b class="vy-n"></b>';
    var so = document.createElement('a'); so.href = '#'; so.setAttribute('data-act', 'signout'); so.setAttribute('role', 'menuitem'); so.style.display = 'none';
    so.innerHTML = '<svg viewBox="0 0 24 24"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/></svg><span>Sign out</span>';
    // vyomi-tunnel access key + secret (AWS-CLI style): created and downloaded on the portal, saved as ~/.vyomi/credentials
    var tc = document.createElement('a'); tc.href = '/admin/credentials'; tc.setAttribute('data-act', 'tunnel-credentials'); tc.setAttribute('role', 'menuitem'); tc.style.display = 'none';
    tc.innerHTML = '<svg viewBox="0 0 24 24"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.78 7.78 5.5 5.5 0 0 1 7.78-7.78zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/></svg><span>Access Key</span>';
    // Dashboard: the signed-in user's own dashboard on the portal (admin console for admins, account page for personal accounts); URL comes from /api/auth/me
    var db = document.createElement('a'); db.href = '/dashboard'; db.setAttribute('data-act', 'dashboard'); db.setAttribute('role', 'menuitem'); db.style.display = 'none';
    db.innerHTML = '<svg viewBox="0 0 24 24"><path d="M3 3h8v10H3zM13 3h8v6h-8zM13 11h8v10h-8zM3 15h8v6H3z"/></svg><span>Dashboard</span>';
    var hr = document.createElement('div'); hr.className = 'vy-hr';
    var bo = document.createElement('a'); bo.href = '#'; bo.setAttribute('data-act', 'mesh'); bo.setAttribute('role', 'menuitem'); bo.style.display = 'none';
    function paintMesh() {
      var B = window.VyomiMesh, x = B && B.session && B.session(); if (!x || !x.entitled) { bo.style.display = 'none'; return; }
      var ss = x.session, live = !!x.active, label, tip = '';
      if (!x.github || !x.github.connected) label = 'Mesh \u00b7 Connect GitHub';
      else if (live) { var sec = ss.countdown_seconds | 0; label = (ss.state === 'running' ? 'Leave the Mesh \u00b7 ' + Math.floor(sec / 3600) + 'h ' + String(Math.floor(sec % 3600 / 60)).padStart(2, '0') + 'm left' : 'Mesh starting\u2026 (Stop)'); }
      else label = 'Join the Mesh \u00b7 ' + (x.hours_used != null && x.allowance_hours ? x.hours_used + ' of ' + x.allowance_hours + ' h used' : '');
      bo.innerHTML = '<svg viewBox="0 0 24 24"><path d="M13 2L4 14h7l-1 8 9-12h-7z"/></svg><span>' + esc(label) + '</span>'; bo.style.display = '';
    }
    window.addEventListener('vyomi-mesh-session', paintMesh); setInterval(paintMesh, 15000);
    [who$, act, bo, gh, db, tc, hr, so].forEach(function (n) { menu.appendChild(n); }); document.body.appendChild(menu);
    function closeMenu() { menu.classList.remove('open'); btn.setAttribute('aria-expanded', 'false'); }
    btn.addEventListener('click', function (e) {
      e.stopPropagation();
      if (menu.classList.contains('open')) { closeMenu(); return; }
      var r = btn.getBoundingClientRect(); menu.style.top = (r.bottom + 8) + 'px'; menu.style.right = Math.max(8, window.innerWidth - r.right) + 'px';
      menu.classList.add('open'); btn.setAttribute('aria-expanded', 'true'); paintMesh();
    });
    // The v4 consoles render their own account chip (AWS "Account" button, GCP avatar, Azure .vy-account) after this script runs, so the
    // header button above may never attach. Make those native chips open the same Vyomi account menu (with Sign out).
    document.addEventListener('click', function (e) {
      var chip = e.target.closest && e.target.closest('button[aria-label="Account"],[aria-label="Vyomi · local simulator"],button.vy-account');
      if (!chip || btn.isConnected) return;
      e.preventDefault(); e.stopPropagation();
      if (menu.classList.contains('open')) { closeMenu(); return; }
      paintMesh(); var r = chip.getBoundingClientRect(); menu.style.top = (r.bottom + 8) + 'px'; menu.style.right = Math.max(8, window.innerWidth - r.right) + 'px';
      menu.classList.add('open');
    }, true);
    document.addEventListener('click', function (e) { if (!menu.contains(e.target) && !(e.target.closest && e.target.closest('button[aria-label="Account"],[aria-label="Vyomi · local simulator"],button.vy-account'))) closeMenu(); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeMenu(); });
    // Show the signed-in user (avatar / initial + name) on each console's own account chip, like old Nano's header avatar.
    var skinBusy = false;
    function avHtml(sz) {
      var em = prof.email || who || '';
      if (prof.avatar) return '<img src="' + esc(prof.avatar) + '" alt="" referrerpolicy="no-referrer" style="width:100%;height:100%;object-fit:cover;border-radius:50%;display:block">';
      return esc((em || '?').charAt(0).toUpperCase());
    }
    function skin() {
      if (skinBusy || !(authed || prof.email)) return; skinBusy = true;
      try {
        var em = prof.email || who || '', nm = prof.name || (em ? em.split('@')[0] : 'Account');
        var circ = function (sz) { return 'display:inline-flex;align-items:center;justify-content:center;width:' + sz + 'px;height:' + sz + 'px;border-radius:50%;overflow:hidden;background:#4d8cf3;color:#fff;font:700 ' + Math.round(sz * .5) + 'px/1 sans-serif;flex:none;vertical-align:middle'; };
        var aws = document.querySelector('button[aria-label="Account"]');
        if (aws) {
          var tn = null; var w = document.createTreeWalker(aws, NodeFilter.SHOW_TEXT); while (w.nextNode()) { if (/\S/.test(w.currentNode.nodeValue) && !w.currentNode.parentElement.closest('[data-vy-av]')) { tn = w.currentNode; break; } }
          if (tn && tn.nodeValue.trim() !== nm) tn.nodeValue = nm;
          var ex = aws.querySelector('[data-vy-av]'); if (!ex) { ex = document.createElement('span'); ex.setAttribute('data-vy-av', '1'); ex.style.cssText = circ(24) + ';margin-right:8px'; aws.insertBefore(ex, aws.firstChild); }
          if (ex.getAttribute('data-k') !== (prof.avatar || em)) { ex.innerHTML = avHtml(); ex.setAttribute('data-k', prof.avatar || em); }
        }
        var g = document.querySelector('[aria-label="Vyomi \u00b7 local simulator"]');
        if (g && g.getAttribute('data-k') !== (prof.avatar || em)) { g.innerHTML = avHtml(); g.setAttribute('data-k', prof.avatar || em); g.title = em; g.style.overflow = 'hidden'; }
        var az = document.querySelector('button.vy-account');
        if (az) {
          var ini = az.querySelector('.fui-Avatar__initials'); if (ini && ini.getAttribute('data-k') !== (prof.avatar || em)) { ini.innerHTML = avHtml(); ini.setAttribute('data-k', prof.avatar || em); }
          az.querySelectorAll('*').forEach(function (n) { if (n.children.length === 0) { var t = n.textContent.trim(); if (/@simulator\.local$/i.test(t) && t !== em) n.textContent = em; else if (/^VYOMI SIMULATOR/i.test(t)) n.textContent = nm; } });
        }
      } catch (e) {}
      skinBusy = false;
    }
    try { new MutationObserver(function () { clearTimeout(window.__vySkinT); window.__vySkinT = setTimeout(skin, 150); }).observe(document.body, { childList: true, subtree: true }); } catch (e) {}
    function paintAcct() {
      setTimeout(skin, 0);
      var t = st.trial, ic = '<svg viewBox="0 0 24 24"><path d="M9 12l2 2 4-4M12 2l2.4 1.8 3-.2.9 2.9 2.5 1.7-.9 2.9.9 2.9-2.5 1.7-.9 2.9-3-.2L12 22l-2.4-1.8-3 .2-.9-2.9-2.5-1.7.9-2.9-.9-2.9 2.5-1.7.9-2.9 3 .2z"/></svg>';
      if (t && t.active) { act.title = 'Free trial running — upgrade'; act.setAttribute('data-act', 'upgrade'); act.innerHTML = ic + '<span>' + String(st.tier || 'pro').toUpperCase() + ' trial · Upgrade</span>'; }
      else if (t && t.ended) { act.title = 'Your free trial has ended — upgrade'; act.setAttribute('data-act', 'upgrade'); act.innerHTML = ic + '<span>Trial ended · Upgrade</span>'; }
      else if (st.tier && st.tier !== 'free') { act.title = 'Appliance activated — re-bind to a different account'; act.setAttribute('data-act', 'activate'); act.innerHTML = ic + '<span>Activated · ' + String(st.tier).toUpperCase() + '</span>'; }
      else { act.title = 'Sign in to activate — starts your free 14-day Pro trial'; act.setAttribute('data-act', 'activate'); act.innerHTML = ic + '<span>Activate appliance</span>'; }
      var em = prof.email || who, nm = prof.name || (em ? em.split('@')[0] : ''), signed = authed || (!NANO && st.tier && st.tier !== 'free');
      var av = prof.avatar ? '<img src="' + esc(prof.avatar) + '" alt="" referrerpolicy="no-referrer">' : (em ? '<span class="vy-ini">' + esc(em.charAt(0).toUpperCase()) + '</span>' : PERSON);
      var edl = prof.edition === 'enterprise' ? 'Enterprise' : (prof.edition === 'personal' ? 'Personal' : ''); edp.textContent = edl; edp.style.display = edl ? 'inline-block' : 'none';
      btn.innerHTML = av; btn.title = signed && em ? 'Vyomi account \u2014 ' + em : 'Vyomi account';
      who$.innerHTML = signed ? '<span class="vy-av">' + av + '</span><span class="vy-wt"><b>' + esc(nm || 'Signed in') + '</b>' + (em && em !== nm ? '<small>' + esc(em) + '</small>' : '') + (prof.via ? '<small class="vy-via">Signed in with ' + esc(prof.via) + '</small>' : '') + (edl ? '<small class="vy-via">' + esc(edl) + (prof.role ? ' \u00b7 ' + esc(prof.role.charAt(0).toUpperCase() + prof.role.slice(1)) : '') + '</small>' : '') + '</span>' : '<span class="vy-wt"><small>Not signed in</small></span>';
      so.style.display = (authed || (!NANO && st.tier && st.tier !== 'free') || (!NANO && t && t.activated)) ? '' : 'none';
      db.href = prof.dash || '/dashboard'; db.style.display = NANO && authed ? '' : 'none';   // Dashboard + Access Key live on the portal: shown in the Nano console once signed in
      tc.style.display = NANO && authed ? '' : 'none';      // the keys live on the portal: shown in the Nano console once signed in
    }
    function refreshAcct() {
      fetch('/api/license/status', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (d) {
        st = { tier: d && d.active_tier, trial: d && d.trial }; who = (d && (d.issued_to || (d.license && (d.license.email || d.license.issued_to)))) || who; paintAcct();
      }).catch(function () { paintAcct(); });
      if (!NANO) fetch('/api/sandbox/whoami', { cache: 'no-store', credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (j) {
        if (j && j.authenticated) { authed = true; prof.email = j.email || ''; who = prof.email || j.login || ''; prof.avatar = j.avatar || ''; prof.name = j.name || j.login || ''; prof.via = 'GitHub'; prof.edition = j.edition || ''; prof.role = j.role || ''; paintAcct(); }
      }).catch(function () {});
      if (NANO) { try { var x = new XMLHttpRequest(); x.open('GET', '/api/auth/me', true); x.withCredentials = true;
        x.onload = function () { try { var j = JSON.parse(x.responseText); authed = !!j.authenticated; if (j.email) { who = j.email; prof.email = j.email; } prof.avatar = j.avatar_url || ''; prof.dash = (typeof j.dashboard_url === 'string' && j.dashboard_url.charAt(0) === '/' && j.dashboard_url.charAt(1) !== '/') ? j.dashboard_url : ''; prof.name = j.name || j.github_login || ''; prof.via = j.provider || ((j.github_login || /githubusercontent|github\.com/.test(j.avatar_url || '')) ? 'GitHub' : ''); } catch (e) {} paintAcct(); }; x.send(); } catch (e) {} }
    }
    paintAcct(); refreshAcct();
    try {                                                    // live GitHub star count (cached for the tab session, same key as the Spaces page)
      var c = JSON.parse(sessionStorage.getItem('vyomi.community.stars') || 'null'), nEl = gh.querySelector('.vy-n');
      var show = function (n) { nEl.textContent = '★ ' + (n >= 1000 ? (n / 1000).toFixed(1).replace(/\.0$/, '') + 'k' : n); };
      if (c && c.count != null && Date.now() - c.at < 3600e3) show(c.count);
      else fetch('https://api.github.com/repos/vyomi-cloud/appliance').then(function (r) { return r.json(); }).then(function (j) {
        if (j && typeof j.stargazers_count === 'number') { show(j.stargazers_count); try { sessionStorage.setItem('vyomi.community.stars', JSON.stringify({ count: j.stargazers_count, at: Date.now() })); } catch (e) {} }
      }).catch(function () {});
    } catch (e) {}
    var so$ = document.createElement('div'); so$.id = 'vy-so'; so$.className = 'vy-' + cloud;
    so$.innerHTML = '<div class="dlg" role="alertdialog" aria-modal="true" aria-labelledby="vy-so-t"><h4 id="vy-so-t">Sign out of Vyomi?</h4><p></p><div class="row"><button type="button" class="no">Cancel</button><button type="button" class="go">Sign out</button></div></div>';
    document.body.appendChild(so$);
    function closeSo() { so$.classList.remove('open'); }
    so$.addEventListener('click', function (e) { if (e.target === so$) closeSo(); });
    so$.querySelector('.no').addEventListener('click', closeSo);
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeSo(); });
    function signOut() {
      so$.querySelector('p').textContent = NANO ? 'You will be signed out of your Vyomi account on this device.' : 'Your tier reverts to Free until you re-activate this appliance.';
      so$.classList.add('open'); so$.querySelector('.go').focus();
    }
    so$.querySelector('.go').addEventListener('click', function () {
      closeSo();
      var done = function () { if (NANO) location.href = '/dashboard'; else location.reload(); };
      try { var l = new XMLHttpRequest(); l.open('POST', '/api/auth/logout', true); l.withCredentials = true; l.onloadend = done; l.send(); } catch (e) { done(); }
    });
    window.addEventListener('message', function (e) {
      if (e.data && e.data.vy === 'close-modal') { close(); refreshAcct(); }
      else if (e.data && e.data.vy === 'open-spaces') { closeCap(); openView('spaces', 'Spaces', false); }       // a simulator was added: show it in Spaces
      else if (e.data && e.data.vy === 'open-marketplace' && !window.__vySandbox) { close(); openCap(); }      // Spaces' empty state -> Marketplace
    });
    function onItem(e) {
      var l = e.target.closest('a'); if (!l) return; if (menu.contains(l)) closeMenu();
      var ac = l.getAttribute('data-act');
      if (ac === 'activate') { e.preventDefault(); openView('acct', 'Activate this appliance', true); return; }
      if (ac === 'upgrade') { e.preventDefault(); window.open((st.trial && st.trial.upgrade_url) || 'https://vyomi.cloud/pricing', '_blank', 'noopener'); return; }
      if (ac === 'mesh') {
        e.preventDefault(); var B = window.VyomiMesh, x = B && B.session && B.session(); if (!B || !x) return;
        if (!x.github || !x.github.connected) { B.connectModal(false); return; }
        var live = !!x.active, span = l.querySelector('span'); if (span) span.textContent = live ? 'Stopping\u2026' : 'Starting\u2026';
        (live ? B.sessionStop() : B.sessionStart()).then(function (r) {
          paintMesh();
          if (r && r.cancelled) return;
          var er = r && !r.ok && r.j; if (!er) return;
          if (er.action === 'reconnect') { B.connectModal(true); }
          else B.toast(er.message || er.error || 'Could not start the mesh.');
        }, function () { paintMesh(); });
        return;
      }
      if (ac === 'signout') { e.preventDefault(); signOut(); return; }
      if (!l.getAttribute('data-v')) return;
      e.preventDefault();
      openView(l.getAttribute('data-v'), l.title, false);
    }
    nav.addEventListener('click', onItem); menu.addEventListener('click', onItem);
    // The vyomi logo in a console header opens the same Spaces dialog (never the old full-page UI).
    document.addEventListener('click', function (e) {
      var lg = e.target.closest && e.target.closest('a.vy-co'); if (!lg) return;
      e.preventDefault(); e.stopPropagation(); openView('spaces', 'Spaces', false);
    }, true);
  }
  // ---- Beta pill beside the vyomi logo in every console header (v4.0.0 is a full uplift). The headers are React-owned, so the
  //      pill is a fixed-position overlay tracked to the logo's rect rather than a child node (survives re-renders).
  function betaPill() {
    var el = document.createElement('span'); el.id = 'vy-beta'; el.textContent = 'Beta'; el.title = 'Vyomi v4.0.0 beta';
    el.style.cssText = 'position:absolute;z-index:5000;display:none;pointer-events:none;transform:translateX(-100%);font:600 8px/1 Inter,system-ui,sans-serif;letter-spacing:.14em;text-transform:uppercase';   // plain text under the wordmark, right-aligned (the Google "beta" look)
    document.body.appendChild(el);   // re-parented into the header on first place(): inside it the pill scrolls with the header natively (no script lag)
    function logo() {
      var l = document.querySelector('a.vy-co img'); if (l) return l;
      var im = document.querySelectorAll('img[src^="data:image/svg+xml"]');
      for (var i = 0; i < im.length; i++) {
        if (!im[i].closest('#vyomi-top, header')) continue;   // only the header's own logo: page icons scrolling through the top of the viewport must never capture the pill
        var r = im[i].getBoundingClientRect(); if (r.width > 30 && r.top < 70 && r.left < 260 && r.bottom > 0) return im[i];
      }
      return null;
    }
    var raf = 0;
    function place() {
      raf = 0; var l = logo();
      if (!l) { el.style.display = 'none'; return; }
      var hd = l.closest('#vyomi-top, header');
      if (hd && el.parentNode !== hd) { if (getComputedStyle(hd).position === 'static') hd.style.position = 'relative'; hd.appendChild(el); }
      var r = l.getBoundingClientRect(), hr = (hd || document.documentElement).getBoundingClientRect(); el.style.display = 'block';
      // v4 headers draw the wordmark and the cloud label ("| AWS") as one image: pin the pill to the wordmark's top-right corner.
      var legacy = !!l.closest('a.vy-co'), cl = (document.querySelector('script[data-cloud][src*="vyomi-appbar"]') || {}).dataset || {};
      var wm = legacy ? r.width : ({ aws: 88, gcp: 104, azure: 90 }[cl.cloud] || r.width);
      el.style.color = cl.cloud === 'gcp' ? '#5f6368' : cl.cloud === 'aws' ? '#5f6b7a' : 'rgba(255,255,255,.85)';   // the AWS bar is light (#fafafa): white text vanished
      el.style.left = Math.round(r.left - (hd ? hr.left : 0) + wm) + 'px'; el.style.top = Math.round(r.bottom - (hd ? hr.top : 0) - (legacy ? 3 : 5)) + 'px';
    }
    function sched() { if (!raf) raf = requestAnimationFrame(place); }
    addEventListener('resize', sched); new MutationObserver(sched).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['src', 'class', 'style'] });
    place(); setTimeout(place, 1500);
  }
  function startBeta() { if (!document.getElementById('vy-beta')) betaPill(); }
  if (document.body) startBeta(); else document.addEventListener('DOMContentLoaded', startBeta);
  if (document.body) build(); else document.addEventListener('DOMContentLoaded', build);
})();
