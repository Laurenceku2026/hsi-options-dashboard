/* Runtime check for the language switch on the three topic directories.
   Run: node scripts/test_topic_lang.js
   Extracts the two inline <script> blocks from each shipped page and runs
   them in a minimal DOM stub, so the test exercises the real code. */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const APPS = path.join(__dirname, '..', 'site', 'apps');
const SLUGS = ['dfss', 'hsi-options', 'life-tools'];
let passed = 0, failed = 0;
function check(ok, label) {
  if (ok) { passed++; } else { failed++; console.log('FAIL: ' + label); }
}

function elem(id, extra = {}) {
  const classes = new Set(id === 'btn-zh' ? ['active'] : []);
  const e = {
    id, attrs: {}, dataset: {},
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

function makeEnv(browserLangs, storage) {
  const store = Object.assign({}, storage || {});
  const localStorage = {
    getItem: k => Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null,
    setItem: (k, v) => { store[k] = String(v); },
    removeItem: k => { delete store[k]; }
  };
  const navigator = { language: (browserLangs && browserLangs[0]) || '' };
  if (browserLangs !== null) navigator.languages = browserLangs;
  const rootAttrs = {};
  const root = {
    lang: 'zh-Hant',
    getAttribute: k => Object.prototype.hasOwnProperty.call(rootAttrs, k) ? rootAttrs[k] : null,
    setAttribute: (k, v) => { rootAttrs[k] = String(v); }
  };
  const nodes = [
    { dataset: {}, textContent: '中文標題' },
    { dataset: {}, textContent: '門戶工具' }
  ];
  nodes[0].dataset.en = 'English heading';
  nodes[1].dataset.en = 'Portal tool';
  function meta() { const m = { content: '' }; m.setAttribute = (k, v) => { m.content = v; }; return m; }
  const desc = meta(), ogTitle = meta(), ogDesc = meta();
  const btnAuto = elem('btn-auto', { dataset: { enTitle: 'Follow the browser language setting' } });
  const byId = {
    'btn-zh': elem('btn-zh'), 'btn-en': elem('btn-en'),
    'btn-auto': btnAuto, 'lang-note': elem('lang-note')
  };
  const document = {
    documentElement: root,
    title: 'zh-title',
    querySelectorAll: sel => sel === '[data-en]' ? nodes : [],
    querySelector: sel => sel.indexOf('og:title') >= 0 ? ogTitle
                        : sel.indexOf('og:description') >= 0 ? ogDesc
                        : sel.indexOf('description') >= 0 ? desc : null,
    getElementById: id => byId[id]
  };
  return {
    sandbox: { document, navigator, localStorage, String, Array, Object, Error },
    root, nodes, desc, ogTitle, ogDesc, byId, store, document
  };
}

function run(blocks, langs, storage) {
  const env = makeEnv(langs, storage);
  vm.runInNewContext(blocks[0], env.sandbox);
  const afterHead = {
    lang: env.root.lang, title: env.document.title,
    autoLang: env.root.getAttribute('data-auto-lang')
  };
  vm.runInNewContext(blocks[1], env.sandbox);
  return Object.assign(env, { afterHead });
}

function jsString(src, key, lang) {
  const re = new RegExp('var ' + key + ' = \\{ zh: \'([^\']*)\', en: \'([^\']*)\' \\};');
  const m = src.match(re);
  return m ? (lang === 'en' ? m[2] : m[1]) : null;
}

for (const slug of SLUGS) {
  const p = path.join(APPS, slug, 'index.html');
  const html = fs.readFileSync(p, 'utf8');
  const blocks = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
  check(blocks.length === 2, slug + ': two inline script blocks');
  if (blocks.length !== 2) continue;
  const zhTitle = html.match(/<title>(.*?)<\/title>/)[1];
  const enTitle = jsString(blocks[1], 'TITLE', 'en');
  const enDesc = jsString(blocks[1], 'DESC', 'en');
  const zhDesc = jsString(blocks[1], 'DESC', 'zh');
  check(!!enTitle && enTitle !== zhTitle, slug + ': distinct English title in main script');
  check(!!enDesc && !!zhDesc, slug + ': bilingual descriptions in main script');
  check(blocks[0].indexOf("document.title = '" + enTitle + "'") >= 0,
        slug + ': bootstrap uses the same English title');

  const zh = run(blocks, ['zh-TW'], {});
  check(zh.root.lang === 'zh-Hant', slug + ': zh browser keeps zh-Hant');
  check(zh.afterHead.lang === 'zh-Hant', slug + ': no flash on zh');
  check(zh.document.title === zhTitle, slug + ': zh title applied');
  check(zh.desc.content === zhDesc, slug + ': zh description applied');
  check(zh.nodes[0].textContent === '中文標題', slug + ': zh content applied');
  check(Object.keys(zh.store).length === 0, slug + ': automatic choice not persisted');

  const en = run(blocks, ['en-US'], {});
  check(en.root.lang === 'en', slug + ': en browser switches to en');
  check(en.afterHead.title === enTitle, slug + ': head sets English title before paint');
  check(en.document.title === enTitle, slug + ': en title applied');
  check(en.desc.content === enDesc, slug + ': en description applied');
  check(en.ogTitle.content === enTitle && en.ogDesc.content === enDesc,
        slug + ': Open Graph tags translated');
  check(en.nodes[0].textContent === 'English heading', slug + ': en content applied');
  check(en.byId['btn-en'].classList.contains('active') === false,
        slug + ': automatic choice does not activate a manual button');
  check(en.byId['btn-auto'].title === 'Follow the browser language setting',
        slug + ': auto button title in English');

  const manual = run(blocks, ['en-US'], { 'tls-lang': 'zh' });
  check(manual.root.lang === 'zh-Hant', slug + ': remembered zh overrides browser');
  check(manual.document.title === zhTitle, slug + ': remembered zh title applied');
  manual.byId['btn-en'].on_click();
  check(manual.document.title === enTitle, slug + ': clicking English switches immediately');
  check(manual.store['tls-lang'] === 'en', slug + ': manual choice persists');
}

console.log((failed ? 'FAILED ' : 'OK ') + passed + ' checks, ' + failed + ' failures');
process.exit(failed ? 1 : 0);
