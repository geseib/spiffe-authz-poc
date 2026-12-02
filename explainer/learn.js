/* Learning aids for the explainer (index.html and v1.html):
   1. Warm-up poll: commit to a belief before reading; chapters call back to it.
   2. Predict first: interactive figures hold their verdict until you predict, then give quick, specific feedback.
   Everything is kept in this browser only (localStorage). */
(function () {
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var esc = function (s) { return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); };
  var load = function (k, d) { try { return JSON.parse(localStorage.getItem(k)) || d; } catch (e) { return d; } };
  var save = function (k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };

  /* ---------- 1. Warm-up poll ---------- */
  var B = [
    { id: 'b1', ch: 'credentials', chName: 'Credentials', s: 'An API key is safe as long as it is only ever sent over TLS.', truth: 'no',
      why: 'TLS protects the key on the wire, not after it arrives. An API key is a bearer credential: copied from a log, a config file, a laptop or a compromised client, it works for whoever holds it until someone revokes it. That is why this chapter prefers proof of possession and short lifetimes.' },
    { id: 'b2', ch: 'mtls', chName: 'Mutual TLS', s: 'A caller that proves who it is with a valid certificate should be let in.', truth: 'no',
      why: 'A valid identity is necessary, not sufficient. The payments agent has a valid certificate and Postgres still refuses it, because no database role is mapped to it. Authentication says who; authorization decides what.' },
    { id: 'b3', ch: 'oauth', chName: 'OAuth and delegation', s: 'An AI agent working for Alice should simply run with Alice’s permissions.', truth: 'no',
      why: 'That is impersonation, and it causes three problems. The agent can do everything Alice can, not just this task. Logs say Alice did it, so nobody can tell her actions from the agent\u2019s. And policy can\u2019t keep the agent out of steps meant for a human, like approving a payment. Instead the agent\u2019s token carries both names (sub is Alice, act is the agent) and one task, for a few minutes, and policy checks all three. The opposite mistake, giving the agent broad access of its own, invites the confused deputy: anyone it serves, or a prompt injection, could steer that access toward accounts they can\u2019t touch.' },
    { id: 'b4', ch: 'cedar', chName: 'Cedar', s: 'Policy rules are checked top to bottom, and the first matching rule wins.', truth: 'no',
      why: 'That is how firewall lists work, not Cedar. Cedar has no order: with no matching permit the answer is deny, and one matching forbid beats any number of permits.' },
    { id: 'b5', ch: 'realtime', chName: 'Real-time data', s: 'The safest design asks every source system (HR, entitlements, risk) live on every request.', truth: 'no',
      why: 'Each live call adds latency and another way to fail, and those risks multiply: with six systems, a slow or failed lookup becomes routine. Safer is to move the data to the decision (carry it in the token, push and cache it with a staleness budget), pull only rare facts with a deadline, and fail closed for writes.' }
  ];
  var KEY = 'warmup-v1';
  var ans = load(KEY, {});
  var OPTS = [['yes', 'Agree'], ['no', 'Disagree'], ['unsure', 'Not sure']];
  var said = { yes: 'agreed', no: 'disagreed', unsure: 'weren’t sure' };

  var css = `
.wu{text-align:left;margin:22px 0 0;border:1.5px solid var(--edge);border-radius:14px;padding:16px 18px;background:var(--bg)}
.wu h3{margin:0 0 2px;font-size:17px}
.wu>p{margin:0 0 12px;font-size:14.5px;color:var(--soft)}
.wu ol{list-style:none;margin:0;padding:0;display:grid;gap:10px}
.wu li{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px 16px;align-items:center;padding-top:10px;border-top:1px solid var(--edge)}
.wu li:first-child{border-top:0;padding-top:0}
.wu li,.wu .st{text-align:left}
.wu .st{font-size:15.5px;line-height:1.4}
.seg{display:inline-flex;border:1.5px solid var(--edge);border-radius:10px;overflow:hidden;flex:none}
.seg button{border:0;border-left:1.5px solid var(--edge);background:var(--bg);color:var(--ink);font:600 14px Figtree,system-ui,sans-serif;min-height:40px;padding:0 12px;cursor:pointer}
.seg button:first-child{border-left:0}
.seg button[aria-pressed=true]{background:var(--ink);color:var(--bg)}
.wu .done{margin:12px 0 0;font-size:14px;color:var(--soft)}
.wu .done a{font-weight:700}
.cb{margin:6px 0 18px;border-radius:12px;padding:12px 14px;background:var(--panel);border-left:5px solid var(--c,var(--k));font-size:15.5px;line-height:1.5}
.cb .lbl{display:block;font-size:12.5px;font-weight:800;letter-spacing:.06em;text-transform:uppercase;color:var(--soft);margin-bottom:4px}
.cb q{font-style:italic;quotes:"“" "”"}
.cb .seg{margin:8px 0 2px}
.cb .res{display:block;margin-top:6px}
.cb .res b.ok{color:var(--ok)}.cb .res b.no{color:var(--no)}
@media(max-width:640px){.wu li{grid-template-columns:1fr}.seg{width:100%}.seg button{flex:1}}
.pf{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;margin:10px 0 2px}
.pf .q{font-weight:700;font-size:15px}
.pf .seg button{min-height:44px;padding:0 16px}
.pf .skip{margin-left:auto;border:0;background:none;color:var(--soft);font:600 13px Figtree,system-ui,sans-serif;text-decoration:underline;cursor:pointer;min-height:44px}
.fb{font-size:15px;font-weight:700;margin:8px 0 0}
.fb.ok{color:var(--ok)}.fb.no{color:var(--no)}
.fb small{font-weight:600;color:var(--soft);margin-left:8px}
.fig.hold .verdict,.fig.hold .verdict+.figcap{display:none}
.fig.hold .rule.hit{border-color:var(--edge);box-shadow:none}
.fig.hold .tl li.cur .pill{visibility:hidden}
.fig.hold .lanes{display:none}
.pf-on{border:0;background:none;color:var(--soft);font:600 13px Figtree,system-ui,sans-serif;text-decoration:underline;cursor:pointer;min-height:36px;padding:0}
`;
  var st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);

  var seg = function (name, cur) {
    return '<span class="seg" role="group" aria-label="' + esc(name) + '">' + OPTS.map(function (o) {
      return '<button type="button" data-v="' + o[0] + '" aria-pressed="' + (cur === o[0]) + '">' + o[1] + '</button>';
    }).join('') + '</span>';
  };

  var poll = $('#warmup');
  var renderPoll = function () {
    if (!poll) return;
    var n = B.filter(function (b) { return ans[b.id]; }).length;
    poll.innerHTML = '<h3>Before you start: what do you think?</h3><p>No right answers yet. Pick one for each; each chapter comes back to what you said. Kept in this browser only.</p><ol>' +
      B.map(function (b) { return '<li data-b="' + b.id + '"><span class="st">' + esc(b.s) + '</span>' + seg(b.s, ans[b.id]) + '</li>'; }).join('') + '</ol>' +
      (n ? '<p class="done">' + (n === B.length ? 'All set. ' : n + ' of ' + B.length + ' answered. ') + 'Watch for <b>“You said”</b> boxes in ' +
        B.filter(function (b) { return ans[b.id]; }).map(function (b) { return '<a href="#' + b.ch + '">' + esc(b.chName) + '</a>'; }).join(', ') + '.</p>' : '');
  };
  var cbFor = function (b) {
    var a = ans[b.id];
    if (!a) {
      return '<span class="lbl">Quick check</span>Agree or disagree? <q>' + esc(b.s) + '</q><br>' + seg(b.s, null);
    }
    var right = a === b.truth;
    var verdict = a === 'unsure' ? '<b>Here’s the answer.</b>' : right ? '<b class="ok">You were right.</b>' : '<b class="no">This chapter shows why not.</b>';
    return '<span class="lbl">You said</span>You ' + said[a] + ': <q>' + esc(b.s) + '</q><span class="res">' + verdict + ' ' + esc(b.why) + '</span>';
  };
  var renderCallbacks = function () {
    document.querySelectorAll('.cb[data-belief]').forEach(function (el) {
      var b = B.filter(function (x) { return x.id === el.dataset.belief; })[0];
      if (b) el.innerHTML = cbFor(b);
    });
  };
  document.addEventListener('click', function (e) {
    var btn = e.target.closest('.wu .seg button, .cb .seg button');
    if (!btn) return;
    var holder = btn.closest('[data-b]') || btn.closest('[data-belief]');
    var id = holder.dataset.b || holder.dataset.belief;
    ans[id] = btn.dataset.v; save(KEY, ans);
    renderPoll(); renderCallbacks();
    var again = document.querySelector((holder.dataset.b ? '.wu [data-b="' : '.cb[data-belief="') + id + '"] button[data-v="' + btn.dataset.v + '"]');
    if (again && holder.dataset.b) again.focus();
  });
  renderPoll(); renderCallbacks();

  /* ---------- 2. Predict first ---------- */
  var PKEY = 'predict-v1';
  var pst = load(PKEY, { off: false, right: 0, tries: 0 });
  var figs = [];
  document.querySelectorAll('.fig[data-predict]').forEach(function (fig) {
    var v = fig.querySelector('.verdict'); if (!v) return;
    var labels = fig.dataset.predict.split('|'); // [ok label, no label, question]
    var bar = document.createElement('div');
    bar.className = 'pf';
    bar.innerHTML = '<span class="q">' + esc(labels[2] || 'Your call?') + '</span><span class="seg" role="group" aria-label="Your prediction">' +
      '<button type="button" data-p="ok">' + esc(labels[0]) + '</button><button type="button" data-p="no">' + esc(labels[1]) + '</button></span>' +
      '<button type="button" class="skip">Just show me</button>';
    var fb = document.createElement('p'); fb.className = 'fb'; fb.setAttribute('aria-live', 'polite');
    v.parentNode.insertBefore(bar, v);
    v.parentNode.insertBefore(fb, v);
    var on = document.createElement('button');
    on.type = 'button'; on.className = 'pf-on'; on.textContent = 'Turn on \u201Cpredict first\u201D';
    on.onclick = function () { pst.off = false; save(PKEY, pst); figs.forEach(function (x) { x.hold(); }); };
    v.parentNode.insertBefore(on, v);
    var f = { fig: fig, v: v, bar: bar, fb: fb, on: on, key: '' };
    figs.push(f);
    var sig = function () { return v.className + '|' + v.textContent + '|' + fig.querySelectorAll('.rule.hit').length; };
    var hold = function () {
      on.hidden = !pst.off;
      if (pst.off) { fig.classList.remove('hold'); bar.hidden = true; fb.textContent = ''; return; }
      fig.classList.add('hold'); bar.hidden = false; fb.textContent = ''; fb.className = 'fb';
      bar.querySelectorAll('[data-p]').forEach(function (b) { b.setAttribute('aria-pressed', 'false'); b.disabled = false; });
    };
    f.hold = hold;
    new MutationObserver(function () { var s = sig(); if (s !== f.key) { f.key = s; hold(); } }).observe(v, { childList: true, characterData: true, subtree: true, attributes: true });
    f.key = sig(); hold();
    bar.addEventListener('click', function (e) {
      var b = e.target.closest('button'); if (!b) return;
      if (b.classList.contains('skip')) { pst.off = true; save(PKEY, pst); figs.forEach(function (x) { x.hold(); }); return; }
      var actual = v.classList.contains('ok') ? 'ok' : 'no';
      var right = b.dataset.p === actual;
      pst.tries++; if (right) pst.right++; save(PKEY, pst);
      bar.querySelectorAll('[data-p]').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); x.disabled = true; });
      var said = b.textContent;
      fb.className = 'fb ' + (right ? 'ok' : 'no');
      fb.innerHTML = (right ? '✓ Right: ' + esc(said) + '.' : '✗ You said ' + esc(said) + '; the answer is ' + esc(v.textContent) + '. The reason is below.') +
        '<small>' + pst.right + ' of ' + pst.tries + ' predictions right</small>';
      fig.classList.remove('hold');
    });
  });
})();
