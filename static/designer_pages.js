/* Local PDF pages plus hit areas from the very same print layout. */
(async function () {
  'use strict';
  const scriptUrl = document.currentScript.src, origin = new URL(scriptUrl).origin;
  const identity = document.body.dataset.previewId;
  const notify = state => {
    document.body.dataset.renderState = state;
    parent.postMessage({ type: 'designer-pages', identity, state }, origin);
  };
  let loading, observer;
  window.addEventListener('pagehide', () => { observer?.disconnect(); loading?.destroy(); }, { once: true });
  try {
    const pdfjs = await import('./vendor/pdfjs/pdf.mjs');
    pdfjs.GlobalWorkerOptions.workerSrc = new URL('vendor/pdfjs/pdf.worker.mjs', scriptUrl).href;
    const payload = JSON.parse(document.getElementById('designer-page-data').textContent);
    const bytes = Uint8Array.from(atob(payload.pdf), char => char.charCodeAt(0));
    document.getElementById('designer-page-data').remove();
    loading = pdfjs.getDocument({ data: bytes, isEvalSupported: false, useWasm: false, useSystemFonts: false });
    const pdf = await loading.promise;
    const pending = new Map();
    function render(sheet) {
      if (pending.has(sheet)) return pending.get(sheet);
      const task = (async () => {
        const page = await pdf.getPage(Number(sheet.dataset.page));
        const viewport = page.getViewport({ scale: 96 / 72 });
        // Supersample even on 1x displays: half-pixel rules can otherwise vanish
        // between canvas pixels. Only pages near the viewport are rendered.
        const canvas = sheet.querySelector('canvas'), scale = 2;
        canvas.width = Math.ceil(viewport.width * scale); canvas.height = Math.ceil(viewport.height * scale);
        await page.render({ canvasContext: canvas.getContext('2d'), viewport, transform: [scale, 0, 0, scale, 0, 0] }).promise;
        sheet.dataset.rendered = 'true';
        sheet.querySelectorAll('button').forEach(button => { button.disabled = false; });
      })();
      pending.set(sheet, task);
      return task;
    }
    const sheets = [...document.querySelectorAll('.designer-page')];
    await render(sheets[0]);
    notify('ready');
    if (window.IntersectionObserver) {
      observer = new IntersectionObserver(entries => {
        entries.filter(entry => entry.isIntersecting).forEach(entry => {
          observer.unobserve(entry.target);
          render(entry.target).catch(() => notify('error'));
        });
      }, { rootMargin: '400px' });
      sheets.slice(1).forEach(sheet => observer.observe(sheet));
    } else {
      for (const sheet of sheets.slice(1)) await render(sheet);
    }
  } catch (_) { notify('error'); }
})();
