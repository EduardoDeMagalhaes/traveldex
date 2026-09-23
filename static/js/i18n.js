// ── I18N ─────────────────────────────────────────────────────
// Minimal locale loader: fetches /locales/{lang}.json, exposes t()/tc()
// for JS-rendered content, and applyDomI18n() for static HTML marked
// with data-i18n / data-i18n-placeholder / data-i18n-title attributes.
// English keys are always loaded first as a fallback so a missing key
// in another locale renders in English instead of showing the raw key.

const SUPPORTED_LOCALES = ['en', 'de'];
let LOCALE = 'en';
let STRINGS = {};
let STRINGS_EN = {};

function detectInitialLocale() {
  const stored = localStorage.getItem('wp_lang');
  if (stored && SUPPORTED_LOCALES.includes(stored)) return stored;
  const nav = (navigator.language || 'en').slice(0, 2).toLowerCase();
  return SUPPORTED_LOCALES.includes(nav) ? nav : 'en';
}

async function fetchLocale(lang) {
  try {
    const r = await fetch(`/locales/${lang}.json`);
    if (!r.ok) return {};
    return await r.json();
  } catch (e) {
    console.error('i18n: failed to load locale', lang, e);
    return {};
  }
}

async function loadLocale(lang) {
  if (!SUPPORTED_LOCALES.includes(lang)) lang = 'en';
  LOCALE = lang;
  if (!Object.keys(STRINGS_EN).length) STRINGS_EN = await fetchLocale('en');
  STRINGS = lang === 'en' ? STRINGS_EN : await fetchLocale(lang);
  if (document.documentElement) document.documentElement.lang = lang;
  applyDomI18n();
}

function setLocale(lang) {
  localStorage.setItem('wp_lang', lang);
  return loadLocale(lang).then(() => {
    if (typeof renderHome === 'function' && document.getElementById('homeView')?.style.display !== 'none') renderHome();
    if (typeof renderSidebar === 'function') renderSidebar();
  });
}

// t('key', {name: 'Val'}) → looks up STRINGS, falls back to English, falls back to the key itself.
function t(key, vars) {
  let str = STRINGS[key];
  if (str === undefined) str = STRINGS_EN[key];
  if (str === undefined) return key;
  if (vars) {
    for (const k in vars) str = str.split(`{${k}}`).join(vars[k]);
  }
  return str;
}

// Plural-category rule per language: maps a count to a CLDR-style category
// ('one' | 'few' | 'many' | 'other'). tc() below looks up "baseKey_<category>".
// _default covers English, German, and most other Germanic/Romance
// languages (singular only for exactly 1). A language with richer plural
// forms — Polish/Russian ('few'/'many'), Arabic (six forms) — needs its own
// rule added here; nothing else changes, since call sites and locale JSON
// already key off the category name, not off "_one"/"_other" specifically.
const PLURAL_RULES = {
  _default: (n) => (n === 1 ? 'one' : 'other'),
};

function pluralCategory(lang, n) {
  const rule = PLURAL_RULES[lang] || PLURAL_RULES._default;
  return rule(n);
}

// tc('base.key', n, {vars}) → picks base.key_<category> by count, where the
// category comes from the active language's plural rule (see above). Falls
// back to base.key_other if that specific category has no string yet.
function tc(baseKey, n, vars) {
  const category = pluralCategory(LOCALE, n);
  let key = `${baseKey}_${category}`;
  if (STRINGS[key] === undefined && STRINGS_EN[key] === undefined && category !== 'other') {
    key = `${baseKey}_other`;
  }
  return t(key, { n, ...vars });
}

// Walks static HTML marked with data-i18n attributes and fills it in.
// Safe to call repeatedly (on load and on every setLocale()).
//   data-i18n="key"              → element.textContent = t(key)
//   data-i18n-placeholder="key"  → element.placeholder  = t(key)
//   data-i18n-title="key"        → element.title        = t(key)
function applyDomI18n(root) {
  root = root || document;
  if (!root.querySelectorAll) return;
  root.querySelectorAll('[data-i18n]').forEach(el => {
    el.textContent = t(el.getAttribute('data-i18n'));
  });
  root.querySelectorAll('[data-i18n-html]').forEach(el => {
    el.innerHTML = t(el.getAttribute('data-i18n-html'));
  });
  root.querySelectorAll('[data-i18n-placeholder]').forEach(el => {
    el.placeholder = t(el.getAttribute('data-i18n-placeholder'));
  });
  root.querySelectorAll('[data-i18n-title]').forEach(el => {
    el.title = t(el.getAttribute('data-i18n-title'));
  });
}

// Kick off loading before any render call. boot() awaits this via window.i18nReady.
window.i18nReady = loadLocale(detectInitialLocale());

// i18n.js loads mid-<body>, before later static markup (auth screens, modals)
// exists in the DOM yet. loadLocale()'s applyDomI18n() call may race that
// markup being parsed, so re-run once the full document is ready too.
document.addEventListener('DOMContentLoaded', () => { window.i18nReady.then(() => applyDomI18n()); });
