/* Verify the language bootstrap in site/apps/index.html against real browser
   scenarios. Run with: node scripts/test_site_lang.js
   Extracts the two inline <script> blocks from the HTML and executes them in a
   minimal DOM stub, so the test exercises the shipped code, not a copy. */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const html = fs.readFileSync(
  path.join(__dirname, '..', 'site', 'apps', 'index.html'), 'utf8');
const blocks = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
let passed = 0, failed = 0;
function check(ok, label) {
  if (ok) { passed++; } else { failed++; console.log('FAIL: ' + label); }
}
check(blocks.length === 2, 'two inline script blocks (head bootstrap + main)');
const ZH_TITLE = 'Techlife Suite | DFSS Engineering Toolset、恆指期權與生活數據工具';
const EN_TITLE = 'Techlife Suite | DFSS Engineering Toolset & HSI Options';
check(html.indexOf('<title>' + ZH_TITLE + '</title>') >= 0, 'shipped title carries SEO keywords');
check(ZH_TITLE.indexOf('DFSS') >= 0 && EN_TITLE.indexOf('Engineering Toolset') >= 0,
      'both titles carry core keywords');

function makeEnv(browserLangs, storage, opts = {}) {
  const store = Object.assign({}, storage || {});
  const localStorage = {
    getItem: k => Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null,
    setItem: (k, v) => { store[k] = String(v); },
    removeItem: k => { delete store[k]; }
  };
  if (opts.blockStorage) {
    localStorage.getItem = () => { throw new Error('SecurityError'); };
    localStorage.setItem = () => { throw new Error('SecurityError'); };
    localStorage.removeItem = () => { throw new Error('SecurityError'); };
  }
  const navigator = { language: (browserLangs && browserLangs[0]) || '' };
  if (browserLangs !== null) navigator.languages = browserLangs;

  const rootAttrs = {};
  const root = {
    lang: 'zh-Hant',
    getAttribute: k => Object.prototype.hasOwnProperty.call(rootAttrs, k) ? rootAttrs[k] : null,
    setAttribute: (k, v) => { rootAttrs[k] = String(v); }
  };
  function elem(id, extra = {}) {
    const classes = new Set(id === 'btn-zh' ? ['active'] : []);
    const e = {
      id, attrs: {},
      classList: {
        toggle: (c, on) => { if (on) classes.add(c); else classes.delete(c); },
        contains: c => classes.has(c)
      },
      setAttribute: (k, v) => { e.attrs[k] = String(v); },
      addEventListener: (ev, fn) => { e['on_' + ev] = fn; }
    };
    Object.assign(e, extra);
    return e;
  }
  const nodes = [
    { dataset: {}, textContent: '中文標題' },
    { dataset: {}, textContent: '門戶工具' }
  ];
  nodes[0].dataset.en = 'English heading';
  nodes[1].dataset.en = 'Portal tool';
  const desc = { setAttribute: (k, v) => { desc.content = v; } };
  const btnAuto = elem('btn-auto', {
    dataset: { enTitle: 'Follow the browser language setting' }
  });
  const byId = {
    'btn-zh': elem('btn-zh'), 'btn-en': elem('btn-en'),
    'btn-auto': btnAuto, 'lang-note': elem('lang-note')
  };
  const document = {
    documentElement: root,
    title: ZH_TITLE,
    querySelectorAll: sel => sel === '[data-en]' ? nodes : [],
    querySelector: sel => sel.indexOf('description') >= 0 ? desc : null,
    getElementById: id => byId[id]
  };
  const sandbox = { document, navigator, localStorage, String, Array, Object, Error };
  return { sandbox, root, nodes, desc, byId, store, document };
}

function run(browserLangs, storage, opts) {
  const env = makeEnv(browserLangs, storage, opts);
  // Head bootstrap only (flash prevention), then the main script.
  vm.runInNewContext(blocks[0], env.sandbox);
  const afterHead = {
    lang: env.root.lang, title: env.document.title,
    autoLang: env.root.getAttribute('data-auto-lang'),
    auto: env.root.getAttribute('data-lang-auto')
  };
  vm.runInNewContext(blocks[1], env.sandbox);
  return Object.assign(env, { afterHead });
}

// --- automatic detection -------------------------------------------------
const cases = [
  [['zh-TW'], 'zh'],
  [['zh-HK', 'en-US'], 'zh'],
  [['zh-CN'], 'zh'],
  [['ZH_hk'], 'zh'],
  [['en-US'], 'en'],
  [['en-GB', 'zh-TW'], 'en'],
  [['ja-JP'], 'en'],
  [['fr-FR', 'zh-CN'], 'en'],
  [null, 'zh']                       // no navigator.languages at all
];
for (const [langs, expect] of cases) {
  const e = run(langs, {});
  const label = JSON.stringify(langs) + ' -> ' + expect;
  const want = expect === 'en' ? 'en' : 'zh-Hant';
  check(e.root.lang === want, 'html lang ' + label);
  check(e.afterHead.lang === want, 'no flash: head sets ' + label);
  check(e.afterHead.autoLang === expect, 'bootstrap auto-lang ' + label);
  check(e.afterHead.auto === '1', 'bootstrap marks automatic ' + label);
  check(e.byId['btn-auto'].classList.contains('active'), 'Auto button active ' + label);
  check(!e.byId['btn-zh'].classList.contains('active') &&
        !e.byId['btn-en'].classList.contains('active'), 'no manual button active ' + label);
  check(Object.keys(e.store).length === 0, 'automatic choice is NOT persisted ' + label);
  check(e.nodes[0].textContent === (expect === 'en' ? 'English heading' : '中文標題'),
        'content translated ' + label);
  check(e.document.title === (expect === 'en' ? EN_TITLE : ZH_TITLE),
        'title ' + label);
  check(e.byId['lang-note'].textContent.indexOf(
        expect === 'en' ? 'browser setting' : '瀏覽器設定') >= 0, 'note explains source ' + label);
}
const enCase = run(['en-US'], {});
check(enCase.afterHead.title === EN_TITLE, 'head sets English title before paint');
check(enCase.desc.content.indexOf('Mark Six') >= 0, 'meta description translated');
check(enCase.desc.content.indexOf('DFSS') >= 0, 'english description carries SEO keywords');
check(enCase.byId['btn-auto'].title === 'Follow the browser language setting', 'auto title translated');
const zhCase = run(['zh-TW'], {});
check(zhCase.desc.content.indexOf('香港賽馬') >= 0 && zhCase.desc.content.indexOf('紫微斗數') >= 0,
      'chinese description carries SEO keywords');
check(zhCase.byId['btn-auto'].title === '依瀏覽器語言設定自動選擇', 'auto title in Chinese');

// --- manual override wins on the next visit -------------------------------
const m = run(['zh-TW'], {});
m.byId['btn-en'].on_click();
check(m.root.lang === 'en', 'click English switches immediately');
check(m.byId['btn-en'].classList.contains('active'), 'English button active after click');
check(!m.byId['btn-auto'].classList.contains('active'), 'Auto no longer active');
check(m.store['tls-lang'] === 'en', 'manual choice persisted');
check(m.byId['lang-note'].textContent.indexOf('manual choice') >= 0, 'note says manual');
const m2 = run(['zh-TW'], m.store);
check(m2.root.lang === 'en', 'manual choice beats a Chinese browser on next visit');
check(m2.afterHead.auto === '0', 'bootstrap marks manual mode');
check(m2.byId['btn-auto'].classList.contains('active') === false, 'Auto inactive in manual mode');
m2.byId['btn-zh'].on_click();
check(m2.store['tls-lang'] === 'zh' && m2.root.lang === 'zh-Hant', 'click Chinese persists');
const m3 = run(['en-US'], m2.store);
check(m3.root.lang === 'zh-Hant', 'Chinese manual choice beats English browser');

// --- Auto clears the override and follows the browser again ---------------
const a = run(['en-US'], { 'tls-lang': 'zh' });
check(a.root.lang === 'zh-Hant', 'saved Chinese wins initially');
a.byId['btn-auto'].on_click();
check(a.root.lang === 'en', 'Auto re-detects English browser');
check(a.store['tls-lang'] === undefined, 'Auto clears the saved choice');
check(a.byId['btn-auto'].classList.contains('active'), 'Auto button active again');
check(a.byId['lang-note'].textContent.indexOf('browser setting') >= 0, 'note back to automatic');
const a2 = run(['zh-HK'], a.store);
check(a2.root.lang === 'zh-Hant', 'next visit follows browser again after Auto');

// --- privacy mode / disabled localStorage ---------------------------------
const p = run(['en-US'], {}, { blockStorage: true });
check(p.root.lang === 'en', 'works when localStorage throws');
p.byId['btn-zh'].on_click();
check(p.root.lang === 'zh-Hant', 'manual switch still works without storage');

console.log((failed ? 'FAILED ' : 'OK ') + passed + ' checks, ' + failed + ' failures');
process.exit(failed ? 1 : 0);
