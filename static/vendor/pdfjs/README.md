Mozilla PDF.js 6.5.438, Apache-2.0.

Unmodified distribution files from:
https://registry.npmjs.org/pdfjs-dist/-/pdfjs-dist-6.5.438.tgz

- `legacy/build/pdf.min.mjs` -> `pdf.mjs`
- `legacy/build/pdf.worker.min.mjs` -> `pdf.worker.mjs`
- `LICENSE` -> `LICENSE`

The legacy build is used for desktop WebKit/WebView2 environments. Only local,
generated PDFs are displayed. Fonts are embedded by the invoice renderer; Wasm
and system-font fallbacks are disabled. The full viewer, scripting and annotation
editing are not used. All assets ship with both desktop builds via `static/`.
