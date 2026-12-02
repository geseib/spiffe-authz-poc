/* Shared site bar. Include as the first element of <body>:
   <script src="./site.js" data-page="read-v1|read-v2|workflow|products|quiz"></script>
   It inserts the bar synchronously, so later page scripts can bind to it. */
(function () {
  var me = document.currentScript;
  var page = (me && me.dataset.page) || '';
  /* Feature flags: ?flags=v1 (comma-separated) turns flags on in this browser; a bare ?flags clears them. */
  var flags = [];
  try { flags = JSON.parse(localStorage.getItem('site-flags') || '[]'); } catch (e) {}
  var qf = new URLSearchParams(location.search).get('flags');
  if (qf !== null) {
    flags = qf.split(',').map(function (f) { return f.trim().toLowerCase(); }).filter(Boolean);
    try { localStorage.setItem('site-flags', JSON.stringify(flags)); } catch (e) {}
  }
  var V1 = flags.indexOf('v1') >= 0;
  if (V1) document.documentElement.setAttribute('data-flag-v1', '');
  if (page === 'read-v1' && !V1) { location.replace('./index.html' + location.hash); return; }
  var KEY = 'site-version';
  var ver = '2';
  try { ver = localStorage.getItem(KEY) || '2'; } catch (e) {}
  if (page === 'read-v1') ver = '1';
  if (page === 'read-v2') ver = '2';
  if (!V1) ver = '2';
  try { localStorage.setItem(KEY, ver); } catch (e) {}
  var readHref = ver === '1' ? './v1.html' : './index.html';
  var onRead = page.indexOf('read') === 0;

  var css = `
.sb{--sb-edge:var(--edge,#dfe2e8);--sb-soft:var(--soft,#5b6170);--sb-panel:var(--panel,#f4f5f7);position:relative;z-index:60;background:var(--bg,#fff);color:var(--ink,#111318);border-bottom:1px solid var(--sb-edge);font-family:Figtree,system-ui,sans-serif}
.sb-in{display:flex;align-items:center;gap:14px;min-height:60px;padding:0 max(3vw,14px);max-width:1400px;margin:0 auto;box-sizing:border-box}
.sb-brand{display:flex;align-items:center;gap:10px;text-decoration:none;color:inherit;line-height:1.15;flex:none}
.sb-brand b{display:block;font-weight:800;font-size:15px}
.sb-brand small{display:block;font-weight:500;font-size:12.5px;color:var(--sb-soft)}
.sb-sp{flex:1}
.sb-links{display:flex;align-items:center;gap:2px}
.sb-l{position:relative;display:flex;align-items:center;min-height:44px;padding:0 13px;border-radius:999px;text-decoration:none;color:inherit;font-weight:600;font-size:14.5px;white-space:nowrap}
.sb-l:hover{background:var(--sb-panel)}
.sb-l[aria-current=page]{font-weight:800}
.sb-l[aria-current=page]::after{content:"";position:absolute;left:13px;right:13px;bottom:4px;height:3px;border-radius:2px;background:var(--c)}

html:not([data-flag-v1]) .wv{display:none!important}
.sb-read{display:flex;align-items:center;gap:6px;padding:4px 4px 4px 0;border-radius:999px}
.sb-read.on{background:color-mix(in srgb,var(--b,#0a5cff) 11%,transparent)}
html[data-flag-v1] .sb-read .sb-l{padding-right:6px}
.sb-read.on .sb-l{color:var(--b,#0a5cff)}
.sb-read.on .sb-l::after{display:none}
.sb-ver{display:flex;background:var(--bg,#fff);border:1px solid var(--sb-edge);border-radius:999px;padding:2px}
.sb-ver a{display:flex;align-items:center;min-height:30px;padding:0 11px;border-radius:999px;font:600 12.5px Figtree,system-ui,sans-serif;color:inherit;text-decoration:none}
.sb-ver a[aria-current]{background:var(--b,#0a5cff);color:#fff;font-weight:800}
.sb-present{display:flex;align-items:center;gap:8px;min-height:42px;padding:0 15px;border-radius:10px;background:var(--ink,#111318);color:var(--bg,#fff);text-decoration:none;font-weight:700;font-size:14px;flex:none}
.sb-present::before{content:"";border-left:10px solid currentColor;border-top:6px solid transparent;border-bottom:6px solid transparent}
.sb-menu{display:none;width:44px;height:44px;border:0;border-radius:12px;background:var(--sb-panel);color:inherit;align-items:center;justify-content:center;cursor:pointer;flex:none}
.sb-menu svg{stroke:currentColor}
.sb-sheet{display:none}
.sb-sheet[hidden]{display:none!important}
.sb a:focus-visible,.sb button:focus-visible{outline:2px solid var(--b,#0a5cff);outline-offset:2px}
body.big .sb{display:none}
@media (max-width:980px){.sb-brand small{display:none}}
@media (max-width:860px){
 .sb-links,.sb-present{display:none}
 .sb-menu{display:flex}
 .sb-sheet{display:flex;flex-direction:column;gap:6px;padding:6px max(3vw,14px) 16px;border-top:1px solid var(--sb-edge)}
 .sb-sheet .sb-rd{padding:12px;border-radius:14px;background:color-mix(in srgb,var(--b,#0a5cff) 10%,transparent);display:flex;flex-direction:column;gap:10px}
 .sb-sheet .sb-rd b{font-weight:800;font-size:16px;color:var(--b,#0a5cff)}
 .sb-sheet .sb-ver{display:flex}
 .sb-sheet .sb-ver a{flex:1;justify-content:center;min-height:42px;font-size:14px}
 .sb-sheet .sb-row{display:flex;align-items:center;gap:12px;min-height:50px;padding:0 10px;border-radius:12px;color:inherit;text-decoration:none;font-weight:700;font-size:16px}
 .sb-sheet .sb-row[aria-current=page]{background:var(--sb-panel)}
 .sb-sheet .sb-row i{width:10px;height:10px;border-radius:50%;background:var(--c);flex:none}
 .sb-sheet .sb-row span{margin-left:auto;font-weight:500;font-size:13px;color:var(--sb-soft)}
}
@media print{.sb{display:none}}
.brief{margin:0 0 16px;padding:13px 16px;border-radius:12px;background:var(--bg,#fff);border:1.5px solid var(--edge,#dfe2e8);font-size:15px;line-height:1.5;color:var(--ink,#111318);text-align:left}
.brief p{margin:0}
.brief .bh b{display:inline-block;margin-right:9px;padding:1px 9px;border-radius:999px;background:var(--ink,#111318);color:var(--bg,#fff);font-size:11.5px;font-weight:800;letter-spacing:.07em;text-transform:uppercase;vertical-align:1px}
.brief ol{margin:8px 0 0;padding-left:22px}.brief li{margin:2px 0}
.brief .bl{margin-top:8px}.brief .bl b{font-weight:800}`;
  var st = document.createElement('style');
  st.textContent = css;
  document.head.appendChild(st);

  var deckHref = onRead ? '#present' : readHref + '#present';
  var deckAttr = onRead ? ' data-present' : '';
  var pages = [
    ['workflow', './workflow.html', 'Walkthrough', 'var(--g,#00a05a)', '9 parts'],
    ['products', './products.html', 'Products', 'var(--a,#ffb400)', '11 compared'],
    ['quiz', './quiz.html', 'Quiz', 'var(--r,#e6261f)', '20 questions']
  ];
  var cur = function (id) { return page === id ? ' aria-current="page"' : ''; };
  var verSwitch =
    '<span class="sb-ver" role="group" aria-label="Explainer version">' +
    '<a href="./v1.html"' + (ver === '1' ? ' aria-current="' + (page === 'read-v1' ? 'page' : 'true') + '"' : '') + ' aria-label="Version 1">v1</a>' +
    '<a href="./index.html"' + (ver === '2' ? ' aria-current="' + (page === 'read-v2' ? 'page' : 'true') + '"' : '') + ' aria-label="Version 2">v2</a></span>';
  var logo = '<svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true"><circle cx="6" cy="13" r="4" fill="none" stroke="currentColor" stroke-width="2.2"/><circle cx="20" cy="7" r="3.2" fill="#0a5cff"/><circle cx="20" cy="19" r="3.2" fill="#00a05a"/><path d="M10 12l7-4M10 14l7 4" stroke="currentColor" stroke-width="2"/></svg>';

  var html =
    '<nav class="sb" aria-label="Site"><div class="sb-in">' +
    '<a class="sb-brand" href="' + readHref + '">' + logo + '<span><b>Identity &amp; entitlements</b><small>for the age of AI agents</small></span></a>' +
    '<span class="sb-sp"></span>' +
    '<div class="sb-links">' +
    '<span class="sb-read' + (onRead ? ' on' : '') + '"><a class="sb-l" href="' + readHref + '"' + (onRead ? ' aria-current="page"' : '') + ' style="--c:var(--b,#0a5cff)">Read</a>' + (V1 ? verSwitch : '') + '</span>' +
    '<a class="sb-l" href="' + deckHref + '"' + deckAttr + ' style="--c:var(--k,#111318)">Slides</a>' +
    pages.map(function (p) { return '<a class="sb-l" href="' + p[1] + '"' + cur(p[0]) + ' style="--c:' + p[3] + '">' + p[2] + '</a>'; }).join('') +
    '</div>' +
    '<a class="sb-present" href="' + deckHref + '"' + deckAttr + '>Present</a>' +
    '<button class="sb-menu" type="button" aria-expanded="false" aria-controls="sbSheet" aria-label="Menu"><svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke-width="2.2" stroke-linecap="round"><path d="M3 6h14M3 10h14M3 14h14"/></svg></button>' +
    '</div>' +
    '<div class="sb-sheet" id="sbSheet" hidden>' +
    (V1 ? '<div class="sb-rd"><b>Read the explainer</b>' + verSwitch.replace('>v1<', '>Version 1<').replace('>v2<', '>Version 2<') + '</div>'
        : '<a class="sb-row" href="./index.html"' + (onRead ? ' aria-current="page"' : '') + ' style="--c:var(--b,#0a5cff)"><i></i>Read<span>' + (onRead ? 'you are here' : 'the explainer') + '</span></a>') +
    '<a class="sb-row" href="' + deckHref + '"' + deckAttr + ' style="--c:var(--k,#111318)"><i></i>Slides<span>24 slides</span></a>' +
    pages.map(function (p) { return '<a class="sb-row" href="' + p[1] + '"' + cur(p[0]) + ' style="--c:' + p[3] + '"><i></i>' + p[2] + '<span>' + (page === p[0] ? 'you are here' : p[4]) + '</span></a>'; }).join('') +
    '</div></nav>';

  if (me) me.insertAdjacentHTML('afterend', html);
  var nav = me ? me.nextElementSibling : null;
  if (!nav) return;
  var btn = nav.querySelector('.sb-menu'), sheet = nav.querySelector('.sb-sheet');
  var close = function () { sheet.hidden = true; btn.setAttribute('aria-expanded', 'false'); };
  btn.addEventListener('click', function () {
    var open = sheet.hidden;
    sheet.hidden = !open;
    btn.setAttribute('aria-expanded', String(open));
  });
  sheet.addEventListener('click', function (e) { if (e.target.closest('a')) close(); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !sheet.hidden) { close(); btn.focus(); } });

  // Quiz progress for any [data-quiz-progress] element (hub cards).
  var fill = function () {
    var n = 0, due = 0;
    try { n = Object.keys(JSON.parse(localStorage.getItem('quiz-state-v1') || '{}')).length; } catch (e) {}
    try { var rv = JSON.parse(localStorage.getItem('quiz-review-v1') || '{}'); due = Object.keys(rv).filter(function (k) { return rv[k].due <= Date.now(); }).length; } catch (e) {}
    document.querySelectorAll('[data-quiz-progress]').forEach(function (el) {
      if (due) {
        el.textContent = due + ' due for review';
        el.style.color = 'var(--no,#c4161c)';
        var a = el.closest('a'); if (a) a.href = './quiz.html?review';
      } else el.textContent = n ? n + ' of 20 answered' : '20 questions';
    });
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fill); else fill();
})();
