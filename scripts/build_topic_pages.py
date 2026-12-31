#!/usr/bin/env python3
"""Build the three bilingual topic directories under site/apps.

The public site is a directory, not a marketing site: each topic page is a
self-contained catalogue (tools + method index + cross links), with its own
title / description / canonical / keywords / CollectionPage JSON-LD.

    python scripts/build_topic_pages.py
"""
from __future__ import annotations

import html
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
SITE = ROOT / "site" / "apps"
BASE = "https://www.techlife-suite.com"
EMAIL = "Techlife2027@gmail.com"

CSS = """
:root {
  --bg: #f5f7fa; --card: #ffffff; --ink: #1c2733; --muted: #5b6b7c;
  --line: #e2e9f1; --accent: #1f4e79; --accent-soft: #eaf1f8;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; scroll-behavior: smooth; }
body {
  margin: 0; background: var(--bg); color: var(--ink);
  font-family: "Noto Sans TC", "PingFang TC", "Microsoft JhengHei", "Segoe UI", Arial, sans-serif;
  font-size: 16px; line-height: 1.8;
}
.wrap { max-width: 1000px; margin: 0 auto; padding: 32px 20px 56px; }
.site-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 20px; }
.head-left { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; }
.brand { font-size: 19px; font-weight: 700; color: var(--accent); text-decoration: none; }
.brand:hover { text-decoration: underline; }
.domain { color: var(--muted); font-size: 13px; letter-spacing: .02em; }
.lang-switch { display: inline-flex; flex-wrap: wrap; justify-content: flex-end; gap: 6px; margin-left: auto; }
.lang-btn {
  font: inherit; font-size: 13px; font-weight: 600; line-height: 1.4;
  cursor: pointer; padding: 5px 14px;
  border: 1px solid #c6d8e8; border-radius: 7px;
  background: #ffffff; color: var(--accent);
}
.lang-btn:hover { background: var(--accent-soft); }
.lang-btn.active { background: var(--accent); color: #ffffff; border-color: var(--accent); }
.lang-btn.auto-btn { font-size: 12px; padding: 5px 10px; color: var(--muted); border-color: var(--line); }
.lang-btn.auto-btn.active { background: var(--muted); color: #ffffff; border-color: var(--muted); }
.lang-note { flex-basis: 100%; text-align: right; font-size: 11px; color: var(--muted); margin: 2px 0 0; }
.card {
  background: var(--card); border: 1px solid var(--line);
  border-radius: 12px; padding: 30px 34px 32px;
  box-shadow: 0 2px 10px rgba(20,40,70,.04);
}
h1 { margin: 0 0 10px; font-size: 28px; color: var(--accent); letter-spacing: .01em; }
h2 { margin: 0; font-size: 20px; color: var(--accent); }
p { margin: 8px 0; }
.lead { color: var(--ink); font-size: 16px; margin: 0 0 12px; }
.intro { color: var(--muted); font-size: 15px; margin: 0; }
.meta { color: var(--muted); font-size: 13px; }
.nav { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 20px; }
.nav a {
  padding: 8px 16px; border: 1px solid #c6d8e8; border-radius: 8px;
  color: var(--accent); text-decoration: none; font-size: 14px; font-weight: 600;
  background: var(--accent-soft);
}
.nav a:hover { background: var(--accent); color: #ffffff; }
.cta {
  display: inline-block; align-self: flex-start; margin-top: 14px;
  background: var(--accent); color: #ffffff;
  padding: 10px 20px; border-radius: 8px;
  text-decoration: none; font-size: 15px; font-weight: 600;
}
.cta:hover { background: #163b5c; }
.section { margin-top: 36px; }
.section > .card { padding: 24px 26px 26px; }
.portal-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; margin-bottom: 10px; }
.portal-en { font-size: 11px; color: var(--muted); letter-spacing: .06em; }
.breadcrumb { font-size: 12px; color: var(--muted); margin-bottom: 14px; }
.breadcrumb a { color: var(--accent); text-decoration: none; }
.breadcrumb a:hover { text-decoration: underline; }
.tools { margin-top: 12px; border-top: 1px solid var(--line); }
.tool {
  display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between;
  gap: 8px; padding: 12px 0; border-bottom: 1px solid var(--line);
}
.tool-name { font-size: 14px; font-weight: 600; color: var(--ink); }
.tool-en { display: block; font-size: 11px; font-weight: 400; color: var(--muted); letter-spacing: .02em; }
html[lang="en"] .tool-en { display: none; }
.tool-note { display: block; font-size: 13px; color: var(--muted); margin-top: 3px; }
.tool-right { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
.tag {
  font-size: 11px; color: var(--accent); background: var(--accent-soft);
  border: 1px solid #d4e3f1; border-radius: 6px; padding: 2px 7px;
}
.launch {
  display: inline-block; padding: 5px 10px;
  border: 1px solid var(--accent); border-radius: 7px;
  color: var(--accent); text-decoration: none; font-size: 12px; font-weight: 600;
}
.launch:hover { background: var(--accent); color: #ffffff; }
.method-list { margin: 14px 0 0; padding: 0; list-style: none; }
.method-list li { padding: 9px 0; border-bottom: 1px solid var(--line); font-size: 14px; }
.method-list li:last-child { border-bottom: 0; }
.method-kw { color: var(--accent); font-weight: 700; }
.cross-list { margin: 12px 0 0; padding: 0; list-style: none; }
.cross-list li { padding: 7px 0; font-size: 14px; }
.cross-list a { color: var(--accent); text-decoration: none; font-weight: 600; }
.cross-list a:hover { text-decoration: underline; }
.site-foot {
  margin-top: 40px; padding-top: 18px;
  border-top: 1px solid var(--line);
  color: var(--muted); font-size: 14px; text-align: center;
}
.site-foot p { margin: 4px 0; }
.site-foot a { color: var(--accent); text-decoration: none; }
.site-foot a:hover { text-decoration: underline; }
@media (max-width: 600px) {
  .wrap { padding: 20px 14px 40px; }
  .card, .section > .card { padding: 20px 18px 24px; }
  h1 { font-size: 23px; }
  .tool { flex-direction: column; align-items: flex-start; }
}
"""

HEAD_SCRIPT = """<script>
/* Language bootstrap, runs before the body renders so there is no flash of
   the wrong language. Manual choice (localStorage) wins; otherwise follow the
   browser's Accept-Language / navigator.languages. */
(function () {
  function choose() {
    var saved = null;
    try { saved = localStorage.getItem('tls-lang'); } catch (e) {}
    if (saved === 'en' || saved === 'zh') return { lang: saved, auto: false };
    var ls = navigator.languages ||
             [navigator.language || navigator.userLanguage || ''];
    for (var i = 0; i < ls.length; i++) {
      var s = String(ls[i] || '').toLowerCase().replace('_', '-');
      if (!s) continue;
      return { lang: s.indexOf('zh') === 0 ? 'zh' : 'en', auto: true };
    }
    return { lang: 'zh', auto: true };
  }
  var c = choose();
  document.documentElement.lang = c.lang === 'en' ? 'en' : 'zh-Hant';
  document.documentElement.setAttribute('data-auto-lang', c.lang);
  document.documentElement.setAttribute('data-lang-auto', c.auto ? '1' : '0');
  if (c.lang === 'en') document.title = '__TITLE_EN__';
})();
</script>"""

MAIN_SCRIPT = """<script>
(function () {
  var KEY = 'tls-lang';
  var TITLE = { zh: '__TITLE_ZH__', en: '__TITLE_EN__' };
  var DESC = { zh: '__DESC_ZH__', en: '__DESC_EN__' };
  var NOTE = {
    auto: { zh: '語言：依瀏覽器設定自動選擇', en: 'Language: following your browser setting' },
    manual: { zh: '語言：手動選擇（已記住）', en: 'Language: manual choice (remembered)' }
  };
  var root = document.documentElement;
  var nodes = document.querySelectorAll('[data-en]');
  Array.prototype.forEach.call(nodes, function (n) { n.dataset.zh = n.textContent; });
  var btnZh = document.getElementById('btn-zh');
  var btnEn = document.getElementById('btn-en');
  var btnAuto = document.getElementById('btn-auto');
  var note = document.getElementById('lang-note');
  var desc = document.querySelector('meta[name="description"]');
  var ogTitle = document.querySelector('meta[property="og:title"]');
  var ogDesc = document.querySelector('meta[property="og:description"]');
  var ZH_TITLE = '依瀏覽器語言設定自動選擇';

  function browserLang() {
    var ls = navigator.languages ||
             [navigator.language || navigator.userLanguage || ''];
    for (var i = 0; i < ls.length; i++) {
      var s = String(ls[i] || '').toLowerCase().replace('_', '-');
      if (!s) continue;
      return s.indexOf('zh') === 0 ? 'zh' : 'en';
    }
    return 'zh';
  }

  function apply(lang, auto, persist) {
    var en = lang === 'en';
    root.lang = en ? 'en' : 'zh-Hant';
    document.title = en ? TITLE.en : TITLE.zh;
    if (desc) { desc.setAttribute('content', en ? DESC.en : DESC.zh); }
    if (ogTitle) { ogTitle.setAttribute('content', en ? TITLE.en : TITLE.zh); }
    if (ogDesc) { ogDesc.setAttribute('content', en ? DESC.en : DESC.zh); }
    Array.prototype.forEach.call(nodes, function (n) {
      n.textContent = en ? n.dataset.en : n.dataset.zh;
    });
    if (btnAuto) { btnAuto.title = en ? btnAuto.dataset.enTitle : ZH_TITLE; }
    btnZh.classList.toggle('active', !en && !auto);
    btnEn.classList.toggle('active', en && !auto);
    btnZh.setAttribute('aria-pressed', String(!en && !auto));
    btnEn.setAttribute('aria-pressed', String(en && !auto));
    if (btnAuto) {
      btnAuto.classList.toggle('active', auto);
      btnAuto.setAttribute('aria-pressed', String(auto));
    }
    if (note) { note.textContent = (auto ? NOTE.auto : NOTE.manual)[en ? 'en' : 'zh']; }
    if (persist) {
      try {
        if (auto) { localStorage.removeItem(KEY); }
        else { localStorage.setItem(KEY, lang); }
      } catch (e) {}
    }
  }

  var auto = root.getAttribute('data-lang-auto') !== '0';
  apply(root.getAttribute('data-auto-lang') === 'en' ? 'en' : 'zh', auto, false);
  btnZh.addEventListener('click', function () { apply('zh', false, true); });
  btnEn.addEventListener('click', function () { apply('en', false, true); });
  if (btnAuto) {
    btnAuto.addEventListener('click', function () { apply(browserLang(), true, true); });
  }
})();
</script>"""

TEMPLATE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE_ZH__</title>
<meta name="description" content="__DESC_ZH__">
<link rel="canonical" href="__URL__">
<meta name="keywords" content="__KEYWORDS__">
<meta name="robots" content="index, follow, max-snippet:-1, max-image-preview:large">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Techlife Suite">
<meta property="og:url" content="__URL__">
<meta property="og:title" content="__TITLE_ZH__">
<meta property="og:description" content="__DESC_ZH__">
<meta property="og:locale" content="zh_Hant">
<meta property="og:locale:alternate" content="en">
<meta name="twitter:card" content="summary">
<script type="application/ld+json">
__JSONLD__
</script>
__HEAD_SCRIPT__
<style>__CSS__</style>
</head>
<body>
<div class="wrap">
  <header class="site-head">
    <div class="head-left">
      <a class="brand" href="https://www.techlife-suite.com/">Techlife Suite</a>
      <span class="domain">www.techlife-suite.com</span>
    </div>
    <div class="lang-switch" role="group" aria-label="Language">
      <button type="button" id="btn-zh" class="lang-btn active" aria-pressed="true">中文</button>
      <button type="button" id="btn-en" class="lang-btn" aria-pressed="false">English</button>
      <button type="button" id="btn-auto" class="lang-btn auto-btn" aria-pressed="false"
              title="Follow the browser language setting" data-en-title="依瀏覽器語言設定自動選擇">Auto</button>
      <p class="lang-note" id="lang-note"></p>
    </div>
  </header>

  <main class="card">
    <p class="breadcrumb"><a href="https://www.techlife-suite.com/" data-en="Techlife Suite home">Techlife Suite 首頁</a> / <span data-en="__H1_EN__">__H1_ZH__</span></p>
    <h1 data-en="__H1_EN__">__H1_ZH__</h1>
    <p class="lead" data-en="__LEAD_EN__">__LEAD_ZH__</p>
    <p class="intro" data-en="__INTRO_EN__">__INTRO_ZH__</p>
    <div class="nav">
      <a href="/dfss/" data-en="DFSS engineering tools">DFSS 工程工具</a>
      <a href="/hsi-options/" data-en="Investment HSI Options">Investment HSI Options</a>
      <a href="/life-tools/" data-en="Life data tools">生活數據工具</a>
      <a href="https://www.techlife-suite.com/" data-en="Back to home">返回首頁</a>
    </div>
  </main>

  <section class="section" id="tools">
    <div class="portal-head"><h2 data-en="Tool directory">工具目錄</h2><span class="portal-en">__EYEBROW__</span></div>
    <div class="card">
      <p class="intro" data-en="__TOOLS_INTRO_EN__">__TOOLS_INTRO_ZH__</p>
      <div class="tools">
__TOOLS__
      </div>
      <p class="meta" data-en="__ACCESS_EN__">__ACCESS_ZH__</p>
__CTA__
    </div>
  </section>

  <section class="section" id="methods">
    <div class="portal-head"><h2 data-en="Method index">方法索引</h2><span class="portal-en">METHODS &amp; TERMS</span></div>
    <div class="card">
      <p class="intro" data-en="A short index of the methods and terms behind these tools.">以下是這些工具所用到的方法與名詞索引。</p>
      <ul class="method-list">
__METHODS__
      </ul>
    </div>
  </section>

  <section class="section" id="more">
    <div class="portal-head"><h2 data-en="Other directories">其他主題目錄</h2><span class="portal-en">MORE DIRECTORIES</span></div>
    <div class="card">
      <ul class="cross-list">
__CROSS__
      </ul>
    </div>
  </section>

  <footer class="site-foot">
    <p>
      <a href="/legal/terms.html" data-en="Terms of Service">服務條款</a> · <a href="/legal/privacy.html" data-en="Privacy Policy">私隱政策</a> · <a href="/legal/refund.html" data-en="Refund Policy">退款政策</a> · <a href="/legal/disclaimer.html" data-en="Disclaimer">免責聲明</a>
    </p>
    <p><span data-en="Contact: ">聯絡：</span><a href="mailto:__EMAIL__">__EMAIL__</a></p>
  </footer>
</div>
__MAIN_SCRIPT__
</body>
</html>
"""


def e(text: str) -> str:
    return html.escape(text, quote=True)


PAGES = [
    {
        "slug": "dfss",
        "title_zh": "DFSS Engineering Toolset | 六 Sigma 工程分析工具目錄 | Techlife Suite",
        "title_en": "DFSS Engineering Toolset | Six Sigma engineering tools directory | Techlife Suite",
        "desc_zh": "Techlife Suite 的 DFSS / Design for Six Sigma 工程工具目錄：創新評估、產品可行性、AI-DQA（DFMEA）、AI-FA（8D）、蒙特卡羅公差模擬與 EML 健康照明計算器，附方法索引與入口說明。",
        "desc_en": "The DFSS / Design for Six Sigma engineering toolset directory: innovation assessment, product feasibility, AI-DQA (DFMEA), AI-FA (8D), Monte Carlo tolerance simulation and the EML healthy lighting calculator, with a method index and access notes.",
        "keywords": "DFSS, Design for Six Sigma, Engineering Toolset, DFMEA, 8D, Monte Carlo, EML, m-EDI, 創新評估, 產品可行性, 公差模擬, 健康照明計算器",
        "h1_zh": "DFSS 六 Sigma 工程工具集",
        "h1_en": "DFSS / Six Sigma engineering toolset",
        "eyebrow": "ENGINEERING &amp; SIX SIGMA",
        "lead_zh": "Engineering Toolset：以六 Sigma 與 DFSS 的結構化方法，整理成一組可查閱、可開啟的工程分析工具。",
        "lead_en": "Engineering Toolset: a browsable set of engineering analysis tools built on Six Sigma and DFSS methods.",
        "intro_zh": "本頁是工程工具集的主題目錄。六 Sigma 強調以數據與統計降低變異，DFSS（Design for Six Sigma）則把同樣的紀律前移到設計階段；從設計風險、故障分析到公差模擬，各工具對應方法中的一個環節。以下逐項列出工具、英文名、用途說明與開啟方式，並附方法索引，方便按名詞查找。",
        "intro_en": "This page is the topic directory for the engineering toolset. Six Sigma reduces variation with data and statistics; DFSS (Design for Six Sigma) brings the same discipline into the design stage. Each tool below covers one step, from design risk and failure analysis to tolerance simulation, with an English name, a short description, an access link and a method index for looking up terms.",
        "tools_intro_zh": "六項工具由獨立門戶統一提供帳號登入、訂閱管理與工具啟動，並以簽章權杖帶入使用者權限。",
        "tools_intro_en": "All six tools are served through a separate portal that handles sign-in, subscription management and tool launch, passing user permissions via a signed token.",
        "access_zh": "入口：techlife-app.streamlit.app。部分工具需要登入或訂閱；健康照明計算器提供免費唯讀預覽，按「計算」時才會提示登入／升級。",
        "access_en": "Entry point: techlife-app.streamlit.app. Some tools require sign-in or a subscription; the Healthy Lighting Calculator offers a free read-only preview where only the Calculate button prompts sign-in / upgrade.",
        "cta": ("https://techlife-app.streamlit.app/", "進入工具門戶", "Enter tool portal"),
        "tools": [
            ("創新評估", "Innovation Assessment", "以結構化準則評估創新提案的可行性與風險。", "Score innovation proposals against structured criteria for feasibility and risk.", "門戶工具", "Portal tool", None, None, None),
            ("產品可行性分析", "Product Feasibility", "從需求、技術與資源面向檢視產品可行性。", "Review product feasibility across requirements, technology and resources.", "門戶工具", "Portal tool", None, None, None),
            ("設計風險分析", "AI-DQA", "DFMEA 設計失效模式與影響分析的 AI 輔助流程。", "AI-assisted DFMEA design failure mode and effects analysis.", "門戶工具", "Portal tool", None, None, None),
            ("智能故障分析", "AI-FA", "以 8D 架構整理故障原因與矯正措施。", "Structure failure causes and corrective actions with the 8D framework.", "門戶工具", "Portal tool", None, None, None),
            ("蒙特卡羅公差模擬", "Para-Vary", "以蒙地卡羅抽樣模擬公差疊加與良率。", "Simulate tolerance stack-up and yield with Monte Carlo sampling.", "門戶工具", "Portal tool", None, None, None),
            ("健康照明計算器", "EML Calculator", "計算 EML / m-EDI 光照指標；另提供免費唯讀預覽。", "Compute EML / m-EDI lighting metrics; a free read-only preview is available.", "門戶工具", "Portal tool", "https://healthy-light-calculator.streamlit.app/", "免費預覽", "Free preview"),
        ],
        "methods": [
            ("DFSS / Design for Six Sigma", "把六 Sigma 的統計紀律前移到設計階段，在量產前處理變異與風險。", "Bring Six Sigma discipline into the design stage to address variation and risk before production."),
            ("AI-DQA（DFMEA）", "設計失效模式與影響分析：列出潛在失效、評估嚴重度與發生度。", "Design failure mode and effects analysis: list potential failures and rate severity and occurrence."),
            ("AI-FA（8D）", "八步驟故障解決法，用來整理根因、矯正措施與防止再發。", "The eight-discipline problem-solving method for root cause, corrective action and prevention."),
            ("Monte Carlo 公差模擬", "以隨機抽樣估算公差疊加後的尺寸分布與良率。", "Estimate the resulting dimension distribution and yield from tolerance stack-up by random sampling."),
            ("EML / m-EDI 健康照明", "以等效黑視素勒克斯等指標描述光照對生理節律的影響。", "Metrics such as equivalent melanopic lux describing how light affects circadian response."),
        ],
    },
    {
        "slug": "hsi-options",
        "title_zh": "Investment HSI Options 恆指期權 | 策略看板與量化工具目錄 | Techlife Suite",
        "title_en": "Investment HSI Options | HSI options dashboard & quant tools | Techlife Suite",
        "desc_zh": "Investment HSI Options 主題目錄：恆指期權月度策略看板、每日預測區間存檔與對照、回測與參數搜尋，以及股票量化策略；附紫微斗數十二宮人工交叉驗證備忘說明。",
        "desc_en": "Investment HSI Options topic directory: the monthly HSI options strategy dashboard, stored daily forecast ranges and comparison, backtesting and parameter search, plus equity quant strategies, with a note on the Zi Wei Dou Shu twelve-palace cross-check memo.",
        "keywords": "Investment HSI Options, HSI Options, 恆指期權, 恒指期权, 期權策略, 紫微斗數, 紫微斗数, 股票量化, Stock Quant, 月度策略看板",
        "h1_zh": "Investment HSI Options 恆指期權",
        "h1_en": "Investment HSI Options",
        "eyebrow": "INVESTMENT &amp; MARKET DATA",
        "lead_zh": "以數據與規則觀察市場：把恆指期權與股票量化的工具整理成一份可查閱的主題目錄。",
        "lead_en": "Markets through data and rules: a browsable topic directory for HSI options and equity quant tools.",
        "intro_zh": "本頁是投資工具的主題目錄。恆指期權月度策略看板架設於本機服務，內容涵蓋月度策略、每日預測區間的存檔與對照、回測與參數搜尋，並附紫微斗數十二宮人工交叉驗證備忘；股票量化策略則在雲端執行。以下逐項列出工具的用途與開啟方式，並附方法索引，方便按名詞查找。",
        "intro_en": "This page is the topic directory for investment tools. The monthly HSI options strategy dashboard is self-hosted and covers monthly strategies, stored daily forecast ranges and comparison, backtesting and parameter search, plus a Zi Wei Dou Shu twelve-palace cross-check memo; equity quant strategies run in the cloud. Each tool below lists its purpose and access link, followed by a method index.",
        "tools_intro_zh": "本站僅作導覽與連結：除恆指看板於本機服務外，其餘工具都在 Streamlit Cloud 上執行，不佔用本站伺服器資源。",
        "tools_intro_en": "This site is a directory only: except for the self-hosted HSI dashboard, all tools run on Streamlit Cloud and use no resources from this server.",
        "access_zh": "恆指看板可直接在瀏覽器開啟；雲端工具需要登入，部分功能需要訂閱或免費試用額度。",
        "access_en": "The HSI dashboard opens directly in the browser; cloud tools require sign-in and some features need a subscription or free trial quota.",
        "cta": None,
        "tools": [
            ("恆指期權月度策略看板", "HSI Options Dashboard", "月度策略、每日預測區間存檔與對照、回測與參數搜尋，附紫微斗數十二宮人工交叉驗證備忘。", "Monthly strategies, stored daily forecast ranges and comparison, backtesting and parameter search, with a Zi Wei Dou Shu twelve-palace cross-check memo.", "本機服務", "Self-hosted", "https://hsi.techlife-suite.com/", "開啟看板", "Open dashboard"),
            ("股票量化策略", "Stock Quant", "以規則與數據檢視股票量化策略。", "Review equity quant strategies with rules and data.", "雲端工具", "Cloud app", "https://stock-quant-strategy.streamlit.app/", "開啟應用程式", "Open app"),
        ],
        "methods": [
            ("Investment HSI Options · 恆指期權", "以恆生指數期權為標的的月度策略觀察與紀錄。", "Monthly strategy observation and record keeping for Hang Seng Index options."),
            ("每日預測區間與對照", "把每日預測上下軌存檔，再與實際走勢逐日對照。", "Store daily upper/lower forecast bands and compare them with realised moves day by day."),
            ("回測與參數搜尋", "以滑動窗口與訓練／驗證切分，檢視規則 Parameters 的穩定性。", "Use walk-forward windows and train/validation splits to check the stability of rule parameters."),
            ("紫微斗數十二宮交叉驗證備忘", "看板內的人工交叉驗證備忘，僅作對照紀錄，不構成投資建議。", "A manual cross-check memo inside the dashboard, kept as a comparison note and not investment advice."),
            ("Stock Quant 股票量化", "以量化規則整理股票策略的觀察與回測結果。", "Organise equity strategy observations and backtest results with quantitative rules."),
        ],
    },
    {
        "slug": "life-tools",
        "title_zh": "香港賽馬、六合彩、雙色球與八字流年 | 生活數據工具目錄 | Techlife Suite",
        "title_en": "Hong Kong horse racing, Mark Six, Double Color Ball & BaZi | Life data tools | Techlife Suite",
        "desc_zh": "生活數據工具目錄：香港賽馬 AI 評分、六合彩與雙色球開獎資料及智能選號模型、八字流年命理分析；逐項附用途說明與開啟連結。",
        "desc_en": "Life data tools directory: Hong Kong horse racing AI scoring, Mark Six and Double Color Ball draw history and number-picking models, and BaZi annual fortune analysis, each with a short description and an access link.",
        "keywords": "香港賽馬, 香港赛马, 六合彩, 雙色球, 双色球, 八字流年, BaZi, Mark Six, Double Color Ball, 賽馬 AI, 智能選號",
        "h1_zh": "生活數據工具",
        "h1_en": "Life data tools",
        "eyebrow": "LIFE &amp; EVERYDAY DATA",
        "lead_zh": "把資料分析帶進生活：賽事評分、開獎資料、選號模型與命理分析的主題目錄。",
        "lead_en": "Bringing data analysis into everyday life: a topic directory for race scoring, draw history, number-picking models and fortune analysis.",
        "intro_zh": "本頁是生活工具的主題目錄。四項應用分別處理不同型態的資料：賽事評分使用賽前與賽果資訊、六合彩與雙色球整理開獎紀錄與選號模型、八字分析則提供流年運勢解讀。以下逐項列出工具、英文名、用途說明與開啟連結，並附方法索引。所有雲端工具皆在 Streamlit Cloud 上執行，本站僅作導覽。",
        "intro_en": "This page is the topic directory for life tools. The four applications handle different kinds of data: race scoring uses pre-race and result information, Mark Six and Double Color Ball organise draw history and number-picking models, and BaZi analysis offers a yearly fortune reading. Each tool below lists its English name, a short description and an access link, followed by a method index. All cloud tools run on Streamlit Cloud; this site is a directory only.",
        "tools_intro_zh": "四項工具皆為雲端應用程式，可直接從本頁開啟。",
        "tools_intro_en": "All four tools are cloud applications and can be opened directly from this page.",
        "access_zh": "部分雲端工具需要登入，或提供免費瀏覽與試用額度；實際以各工具頁面顯示為準。",
        "access_en": "Some cloud tools require sign-in or offer free browsing and a trial quota; the tool page itself shows the current access rules.",
        "cta": None,
        "tools": [
            ("八字分析", "BaZi · Sigma Fate", "八字命理分析與流年運勢解讀。", "BaZi fortune analysis and yearly fortune reading.", "雲端工具", "Cloud app", "https://sigma-bazi.streamlit.app/", "開啟應用程式", "Open app"),
            ("賽馬 AI 分析", "Horse Racing", "香港賽馬賽事評分與資料整理。", "Hong Kong horse racing scoring and data organisation.", "雲端工具", "Cloud app", "https://hkjc-horse-racing.streamlit.app/", "開啟應用程式", "Open app"),
            ("六合彩智能選號", "Mark Six", "六合彩開獎資料與智能選號模型。", "Mark Six draw history and number-picking models.", "雲端工具", "Cloud app", "https://marksix-ml.streamlit.app/", "開啟應用程式", "Open app"),
            ("雙色球智能選號", "Double Color Ball", "雙色球開獎資料與智能選號模型。", "Double Color Ball draw history and number-picking models.", "雲端工具", "Cloud app", "https://double-color-ball.streamlit.app/", "開啟應用程式", "Open app"),
        ],
        "methods": [
            ("香港賽馬 · 賽事評分", "整理賽前資訊與賽果，以評分方式呈現相對強弱。", "Organise pre-race information and results into scores showing relative strength."),
            ("六合彩 · 開獎資料與選號", "以歷史開獎紀錄為基礎，整理選號模型與分布觀察。", "Use historical draw records to organise number-picking models and distribution observations."),
            ("雙色球 · 選號模型", "同樣以開獎紀錄整理選號模型，與六合彩分開處理。", "Organise number-picking models from draw records, handled separately from Mark Six."),
            ("八字流年 · BaZi annual fortune", "以八字資料解讀流年運勢，屬命理分析而非統計預測。", "Yearly fortune reading from BaZi data; a fortune analysis rather than a statistical forecast."),
        ],
    },
]

CROSS_LINKS = [
    ("/dfss/", "DFSS 工程工具目錄", "DFSS engineering tools directory"),
    ("/hsi-options/", "Investment HSI Options 投資工具目錄", "Investment HSI Options directory"),
    ("/life-tools/", "生活數據工具目錄", "Life data tools directory"),
    ("https://www.techlife-suite.com/", "Techlife Suite 首頁（三大工具集總覽）", "Techlife Suite home (overview of all three toolsets)"),
]


def render_tools(page: dict) -> str:
    rows = []
    for name_zh, name_en, note_zh, note_en, tag_zh, tag_en, href, link_zh, link_en in page["tools"]:
        link = ""
        if href:
            link = ('<a class="launch" href="' + e(href) + '" target="_blank" rel="noopener"'
                    + ' data-en="' + e(link_en) + '">' + e(link_zh) + '</a>')
        rows.append(
            '        <div class="tool"><div>'
            + '<span class="tool-name" data-en="' + e(name_en) + '">' + e(name_zh) + '</span>'
            + '<span class="tool-en">' + e(name_en) + '</span>'
            + '<span class="tool-note" data-en="' + e(note_en) + '">' + e(note_zh) + '</span>'
            + '</div><div class="tool-right">'
            + '<span class="tag" data-en="' + e(tag_en) + '">' + e(tag_zh) + '</span>'
            + link + '</div></div>'
        )
    return "\n".join(rows)


def render_methods(page: dict) -> str:
    rows = []
    for kw, text_zh, text_en in page["methods"]:
        rows.append(
            '        <li><span class="method-kw">' + e(kw) + '</span>：<span data-en="'
            + e(text_en) + '">' + e(text_zh) + '</span></li>'
        )
    return "\n".join(rows)


def render_cross(page: dict) -> str:
    rows = []
    for href, text_zh, text_en in CROSS_LINKS:
        if href.endswith(page["slug"] + "/"):
            continue
        rows.append('        <li><a href="' + e(href) + '" data-en="' + e(text_en) + '">'
                    + e(text_zh) + '</a></li>')
    return "\n".join(rows)


def jsonld(page: dict) -> str:
    url = f"{BASE}/{page['slug']}/"
    items = []
    for i, tool in enumerate(page["tools"], 1):
        items.append({
            "@type": "ListItem", "position": i,
            "name": tool[0], "url": tool[6] or "https://techlife-app.streamlit.app/",
        })
    data = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": page["h1_zh"],
        "url": url,
        "inLanguage": ["zh-Hant", "en"],
        "description": page["desc_zh"],
        "keywords": page["keywords"],
        "isPartOf": {"@type": "WebSite", "name": "Techlife Suite", "url": BASE + "/"},
        "breadcrumb": {
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Techlife Suite", "item": BASE + "/"},
                {"@type": "ListItem", "position": 2, "name": page["h1_zh"], "item": url},
            ],
        },
        "mainEntity": {
            "@type": "ItemList",
            "numberOfItems": len(items),
            "itemListElement": items,
        },
        "publisher": {
            "@type": "Organization", "name": "Techlife Suite",
            "alternateName": "TechLife Suite", "url": BASE + "/", "email": EMAIL,
        },
    }
    return json.dumps(data, ensure_ascii=False, indent=1)


def render(page: dict) -> str:
    url = f"{BASE}/{page['slug']}/"
    cta = ""
    if page["cta"]:
        href, zh, en = page["cta"]
        cta = ('      <a class="cta" href="' + e(href) + '" target="_blank" rel="noopener"'
               + ' data-en="' + e(en) + '">' + e(zh) + '</a>')
    replacements = {
        # Insert the scripts FIRST so their own __TITLE__/__DESC__ placeholders
        # are expanded by the replacements below.
        "__MAIN_SCRIPT__": MAIN_SCRIPT,
        "__TITLE_ZH__": e(page["title_zh"]),
        "__TITLE_EN__": e(page["title_en"]),
        "__DESC_ZH__": e(page["desc_zh"]),
        "__DESC_EN__": e(page["desc_en"]),
        "__URL__": e(url),
        "__KEYWORDS__": e(page["keywords"]),
        "__H1_ZH__": e(page["h1_zh"]),
        "__H1_EN__": e(page["h1_en"]),
        "__EYEBROW__": page["eyebrow"],
        "__LEAD_ZH__": e(page["lead_zh"]),
        "__LEAD_EN__": e(page["lead_en"]),
        "__INTRO_ZH__": e(page["intro_zh"]),
        "__INTRO_EN__": e(page["intro_en"]),
        "__TOOLS_INTRO_ZH__": e(page["tools_intro_zh"]),
        "__TOOLS_INTRO_EN__": e(page["tools_intro_en"]),
        "__ACCESS_ZH__": e(page["access_zh"]),
        "__ACCESS_EN__": e(page["access_en"]),
        "__TOOLS__": render_tools(page),
        "__METHODS__": render_methods(page),
        "__CROSS__": render_cross(page),
        "__CTA__": cta,
        "__JSONLD__": jsonld(page),
        "__CSS__": CSS,
        "__HEAD_SCRIPT__": HEAD_SCRIPT.replace("__TITLE_EN__", e(page["title_en"])),
        "__EMAIL__": EMAIL,
    }
    out = TEMPLATE
    for key, value in replacements.items():
        out = out.replace(key, value)
    import re
    left = sorted(set(re.findall(r"__[A-Z_]+__", out)))
    if left:
        raise RuntimeError(f"Unreplaced placeholders in {page['slug']}: {left}")
    return out


def main() -> int:
    for page in PAGES:
        folder = SITE / page["slug"]
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "index.html"
        text = render(page)
        target.write_text(text, encoding="utf-8", newline="\n")
        print(f"OK {target.relative_to(ROOT)} ({len(text.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
