(() => {
  // Resolve before paint. Keep the same preference across both language pages.
  const key = 'erechnung-theme';
  const root = document.documentElement;
  const system = window.matchMedia('(prefers-color-scheme: dark)');
  let preference;
  try {
    const saved = localStorage.getItem(key);
    if (saved === 'light' || saved === 'dark') preference = saved;
  } catch (_) { /* System preference still works when storage is unavailable. */ }

  function apply(theme) {
    root.dataset.theme = theme;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = theme === 'dark' ? '#16181c' : '#ffffff';
    const button = document.querySelector('#theme-toggle');
    if (button) {
      button.hidden = false;
      button.setAttribute('aria-pressed', String(theme === 'dark'));
      button.title = root.lang === 'de'
        ? (theme === 'dark' ? 'Zum hellen Design wechseln' : 'Zum dunklen Design wechseln')
        : (theme === 'dark' ? 'Switch to light appearance' : 'Switch to dark appearance');
    }
  }
  const current = () => preference || (system.matches ? 'dark' : 'light');
  apply(current());
  document.addEventListener('DOMContentLoaded', () => apply(current()), { once: true });
  system.addEventListener('change', () => { if (!preference) apply(current()); });
  document.addEventListener('click', event => {
    if (!event.target.closest('#theme-toggle')) return;
    preference = root.dataset.theme === 'dark' ? 'light' : 'dark';
    apply(preference);
    try { localStorage.setItem(key, preference); } catch (_) { /* Retain this visit's choice. */ }
  });
  window.addEventListener('storage', event => {
    if (event.key !== key && event.key !== null) return;
    preference = event.newValue === 'light' || event.newValue === 'dark' ? event.newValue : undefined;
    apply(current());
  });
})();
