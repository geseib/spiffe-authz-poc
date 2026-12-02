/* Glossary terms, everywhere: a dotted underline on the first use of each glossary
   term in every section and every self-contained box (figure, side note, fold-out,
   table, quiz question, walkthrough caption), with a tooltip showing the definition.
   Needs glossary.js loaded first. Content that redraws (interactives, captions) is
   decorated again automatically.
     Terms.decorate(element)   decorate one element now (used by the walkthrough) */
(function () {
  var G = window.GLOSSARY || [];
  var esc = function (s) { return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); };
  var gid = function (g) { return 'g-' + g[0].toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, ''); };
  // Ordinary words that are also glossary terms match in any case; everything else (acronyms, names) matches exactly.
  var CI = { claim: 1, claims: 1, principal: 1, audience: 1, issuer: 1, scope: 1, scopes: 1, schema: 1, entity: 1, entities: 1,
    entitlement: 1, entitlements: 1, entitled: 1, bundle: 1, attestation: 1, attests: 1, attested: 1, sidecar: 1, hedge: 1, bearer: 1,
    selectors: 1, 'relationship tuple': 1, 'node svid': 1, 'trust domain': 1, 'trust bundle': 1, 'workload api': 1, 'security group': 1,
    'security groups': 1, 'high availability': 1, 'elliptic curve': 1, 'authorization server': 1, 'policy decision point': 1,
    'policy enforcement point': 1, 'decision point': 1, 'enforcement point': 1, 'node attestation': 1, 'ai agent': 1, 'ai agents': 1,
    'new enemy': 1, 'fully consistent': 1, 'registration entries': 1, 'token exchange': 1, 'staleness budget': 1, 'workload': 1, 'workloads': 1 };
  var alias = [];
  G.forEach(function (g, i) { g[3].forEach(function (a) { alias.push([a, i]); }); });
  alias.sort(function (x, y) { return y[0].length - x[0].length; });
  var reEsc = function (s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); };
  var RE = new RegExp('(?<![\\w/.:@#-])(' + alias.map(function (a) { return reEsc(a[0]); }).join('|') + ')(?![\\w-])', 'gi');
  var lookup = function (w) {
    for (var k = 0; k < alias.length; k++) {
      var a = alias[k][0];
      if (a === w) return alias[k][1];
      if (CI[a.toLowerCase()] && a.toLowerCase() === w.toLowerCase()) return alias[k][1];
    }
    return -1;
  };
  var SKIP = 'code,pre,kbd,a,button,select,option,textarea,input,label,h1,h2,h3,h4,svg,script,style,.term,.gtip,.sb,nav,.journey,.dk,.gl-drawer,.gl-fab,.tabs,.chhead,.kick,.wh,.k,.pill,.lbl,[data-no-terms]';
  var SCOPE = '[data-term-scope],.fig,aside,details,table,.wu,.cb,.brief,.q,.card,section,body';

  function decorate(root) {
    if (!root || !G.length) return 0;
    var made = 0;
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: function (t) {
        var p = t.parentElement;
        if (!p || p.closest(SKIP) || !/[A-Za-z]{2}/.test(t.nodeValue)) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });
    var nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    var usedBy = new Map(); // scope element -> Set of glossary indexes already underlined there
    var used = function (scope) {
      if (!usedBy.has(scope)) {
        var s = new Set();
        scope.querySelectorAll('.term[data-g]').forEach(function (b) { if (b.closest(SCOPE) === scope) s.add(+b.dataset.g); });
        usedBy.set(scope, s);
      }
      return usedBy.get(scope);
    };
    nodes.forEach(function (t) {
      var scope = t.parentElement.closest(SCOPE) || document.body;
      var u = used(scope);
      var txt = t.nodeValue, m, last = 0, frag = null;
      RE.lastIndex = 0;
      while ((m = RE.exec(txt))) {
        var gi = lookup(m[1]);
        if (gi < 0 || u.has(gi)) continue;
        u.add(gi);
        frag = frag || document.createDocumentFragment();
        frag.appendChild(document.createTextNode(txt.slice(last, m.index)));
        var b = document.createElement('button');
        b.type = 'button'; b.className = 'term'; b.dataset.g = gi; b.textContent = m[1];
        b.setAttribute('aria-expanded', 'false');
        frag.appendChild(b);
        last = m.index + m[1].length; made++;
      }
      if (frag) { frag.appendChild(document.createTextNode(txt.slice(last))); t.parentNode.replaceChild(frag, t); }
    });
    return made;
  }

  /* ---- the tooltip ---- */
  var css = `
button.term.term{all:unset;display:inline!important;width:auto!important;min-width:0!important;min-height:0!important;height:auto!important;margin:0!important;padding:0!important;flex:none!important;float:none!important;position:static!important;background:none;border:0!important;border-bottom:1.5px dotted currentColor!important;border-radius:0;box-shadow:none!important;color:inherit!important;font:inherit!important;letter-spacing:inherit;text-align:inherit;text-transform:inherit;line-height:inherit;white-space:normal;cursor:help;text-decoration:none}
.term.term:hover,.term.term[aria-expanded=true]{border-bottom-style:solid!important;background:color-mix(in srgb,var(--b,#0a5cff) 9%,transparent);border-radius:3px}
.term:focus-visible{outline:2px solid var(--b,#0a5cff);outline-offset:2px;border-radius:3px}
.gtip{position:absolute;z-index:200;width:max-content;max-width:min(340px,calc(100vw - 16px));box-sizing:border-box;
 background:var(--ink,#111318);color:var(--bg,#fff);border-radius:12px;padding:12px 14px 12px;
 font:500 14px/1.5 Figtree,system-ui,sans-serif;box-shadow:0 14px 34px rgba(0,0,0,.24),0 2px 6px rgba(0,0,0,.12);
 opacity:0;transform:translateY(4px) scale(.98);transition:opacity .14s ease,transform .14s ease;pointer-events:auto}
.gtip.on{opacity:1;transform:none}
.gtip[hidden]{display:none}
.gtip::before{content:"";position:absolute;left:var(--ax,50%);width:12px;height:12px;background:inherit;transform:translateX(-50%) rotate(45deg);border-radius:2px}
.gtip[data-side=below]::before{top:-5px}.gtip[data-side=above]::before{bottom:-5px}
.gtip .gt-h{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 8px;margin-bottom:4px}
.gtip .gt-t{font-weight:800;font-size:15px;letter-spacing:.005em}
.gtip .gt-say{font-size:12px;font-weight:600;padding:1px 8px;border-radius:999px;background:color-mix(in srgb,var(--bg,#fff) 16%,transparent)}
.gtip .gt-d{display:block}
.gtip .gt-more{display:inline-block;margin-top:8px;font-size:12.5px;font-weight:700;color:inherit;opacity:.85;text-decoration:none;border-bottom:1px solid currentColor}
.gtip .gt-more:hover{opacity:1}
@media (prefers-reduced-motion:reduce){.gtip{transition:none}}`;
  var st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);

  var tip = document.createElement('div');
  tip.className = 'gtip'; tip.id = 'termTip'; tip.setAttribute('role', 'tooltip'); tip.hidden = true;
  document.body.appendChild(tip);
  var cur = null, hideT = null, shownAt = 0, lastTouch = -1e9;
  var hasDrawer = function () { return !!document.getElementById('glDrawer'); };

  function place(b) {
    var r = b.getBoundingClientRect();
    tip.style.left = '0px'; tip.style.top = '0px'; tip.hidden = false;
    var w = tip.offsetWidth, h = tip.offsetHeight;
    var x = r.left + r.width / 2 - w / 2; x = Math.max(8, Math.min(innerWidth - w - 8, x));
    var below = r.bottom + 10 + h <= innerHeight - 8 || r.top - h - 10 < 8;
    var y = below ? r.bottom + 10 : r.top - h - 10;
    tip.dataset.side = below ? 'below' : 'above';
    tip.style.setProperty('--ax', Math.max(14, Math.min(w - 14, r.left + r.width / 2 - x)) + 'px');
    tip.style.left = (x + scrollX) + 'px'; tip.style.top = (y + scrollY) + 'px';
  }
  function show(b) {
    clearTimeout(hideT);
    if (cur !== b) shownAt = performance.now();
    if (cur && cur !== b) { cur.removeAttribute('aria-describedby'); cur.setAttribute('aria-expanded', 'false'); }
    cur = b;
    var g = G[+b.dataset.g]; if (!g) return;
    var d = g[2].replace(/\s+$/, ''); if (!/[.!?]$/.test(d)) d += '.';
    tip.innerHTML = '<span class="gt-h"><span class="gt-t">' + esc(g[0]) + '</span>' + (g[1] ? '<span class="gt-say">say “' + esc(g[1]) + '”</span>' : '') +
      '</span><span class="gt-d">' + esc(d) + '</span>' +
      (hasDrawer() ? '<a href="#' + gid(g) + '" class="gt-more" data-open-gloss="' + gid(g) + '">Open in the glossary</a>' : '');
    b.setAttribute('aria-describedby', 'termTip'); b.setAttribute('aria-expanded', 'true');
    place(b);
    requestAnimationFrame(function () { tip.classList.add('on'); });
  }
  function hide() {
    if (cur) { cur.removeAttribute('aria-describedby'); cur.setAttribute('aria-expanded', 'false'); }
    cur = null; tip.classList.remove('on'); tip.hidden = true;
  }
  var later = function () { clearTimeout(hideT); hideT = setTimeout(hide, 180); };
  document.addEventListener('touchstart', function () { lastTouch = performance.now(); }, { passive: true, capture: true });
  document.addEventListener('mouseover', function (e) {
    if (performance.now() - lastTouch < 1000) return;
    var b = e.target.closest && e.target.closest('.term');
    if (b) show(b); else if (e.target.closest && e.target.closest('.gtip')) clearTimeout(hideT);
  });
  document.addEventListener('mouseout', function (e) {
    if (performance.now() - lastTouch < 1000) return;
    if (e.target.closest && (e.target.closest('.term') || e.target.closest('.gtip'))) later();
  });
  document.addEventListener('focusin', function (e) {
    var b = e.target.closest && e.target.closest('.term');
    if (b) show(b); else if (!(e.target.closest && e.target.closest('.gtip'))) hide();
  });
  document.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('.term');
    if (b) {
      e.preventDefault(); e.stopPropagation();
      if (cur === b && !tip.hidden && performance.now() - shownAt > 450) hide(); else show(b);
      return;
    }
    if (e.target.closest && e.target.closest('[data-open-gloss]')) { hide(); return; }
    if (!(e.target.closest && e.target.closest('.gtip'))) hide();
  }, true);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !tip.hidden) { var b = cur; hide(); if (b) b.focus({ preventScroll: true }); e.stopImmediatePropagation(); e.preventDefault(); }
  }, true);
  addEventListener('scroll', function () { if (cur) place(cur); }, { passive: true, capture: true });
  addEventListener('resize', function () { if (cur) place(cur); });

  /* ---- decorate the page, and anything that redraws later ---- */
  var pending = new Set(), queued = false;
  var flush = function () { queued = false; var els = Array.from(pending); pending.clear(); els.forEach(function (el) { if (el.isConnected) decorate(el); }); };
  function watch(el) {
    new MutationObserver(function (muts) {
      muts.forEach(function (m) {
        if (m.type === 'childList' && Array.prototype.some.call(m.addedNodes, function (n) { return !(n.classList && n.classList.contains('term')); })) pending.add(el);
      });
      if (pending.size && !queued) { queued = true; requestAnimationFrame(flush); }
    }).observe(el, { childList: true, subtree: true });
  }
  function init() {
    var main = document.querySelector('[data-terms-root]') || document.querySelector('main') || document.body;
    decorate(main);
    document.querySelectorAll('.fig, .wu, .cb, #cards, #ctab, #qs, #rvb, .quiz, [data-terms-live]').forEach(watch);
  }
  window.Terms = { decorate: decorate, hide: hide };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
