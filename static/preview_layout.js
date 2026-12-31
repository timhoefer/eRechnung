/* A4 geometry belongs to the viewer. Changing the zoom level must not
   change the layout of the HTML invoice or trigger a new preview request. */
(() => {
  const A4_W = 794; // 210 mm bei 96 dpi – logische Breite der Mini-Vorschau
  const A4_H = 1123; // 297 mm bei 96 dpi – A4-Höhe (eine Seite)
  function fitPreviewColumn(col, wrap) {
    // Das gestapelte Layout nutzt wie bisher die volle Formularbreite.
    const style = getComputedStyle(col);
    if (style.position !== "sticky") return Infinity;

    // Vom ursprünglichen Layout-Start aus messen. Die Sticky-Position ändert
    // sich beim Scrollen, die Größe des Blatts soll dabei konstant bleiben.
    const layout = col.parentElement;
    const controls = col.getBoundingClientRect().height - wrap.getBoundingClientRect().height;
    const room = document.documentElement.clientHeight - layout.offsetTop - 2 * parseFloat(style.marginTop);
    const height = Math.max(120, room - controls);
    const borders = col.clientWidth - wrap.clientWidth;
    const width = Math.floor(height * A4_W / A4_H) + borders + "px";
    if (layout.style.getPropertyValue("--preview-width") !== width) {
      layout.style.setProperty("--preview-width", width);
    }
    return height;
  }

  function attach(frame, onLoad) {
    const column = frame?.closest(".preview-col");
    function resize() {
      const inner = frame && frame.parentElement;
      const wrap = inner && inner.parentElement;
      if (!frame || !inner || !wrap) return;
      const available = column ? fitPreviewColumn(column, wrap) : Infinity;
      const wrapW = wrap.clientWidth;
      if (wrapW <= 0) return;
      const pageWidth = Math.min(wrapW, available * A4_W / A4_H);
      const scale = pageWidth / A4_W;
      const height = A4_H * scale;
      // Archiv-PDFs selbst auf die Blattbreite einpassen lassen. Nur die
      // HTML-Vorschau skalieren, für XML die volle Spaltenbreite nutzen.
      const type = frame.dataset.previewType;
      const width = type === "xml" ? wrapW : pageWidth;
      frame.style.width = (type ? width : A4_W) + "px";
      frame.style.height = (type ? height : A4_H) + "px";
      frame.style.transform = type ? "none" : "scale(" + scale + ")";
      inner.style.width = width + "px";
      inner.style.height = height + "px";
    }

    if (frame) {
      frame.addEventListener("load", () => {
        resize();
        onLoad();
        // Font metrics can change wrapping. Don't remeasure an already
        // replaced document, or access the native PDF viewer.
        if (frame.dataset.previewType) return;
        const doc = frame.contentDocument;
        doc?.fonts?.ready.then(() => {
          if (doc === frame.contentDocument) onLoad();
        });
      });
      window.addEventListener("resize", resize);
      document.fonts?.ready.then(resize);
    }
    // Text wrapping can change the height available for A4. Defer resizing
    // until the next frame to avoid ResizeObserver loops in WebKit.
    if (column && window.ResizeObserver) {
      const observer = new ResizeObserver(() => requestAnimationFrame(resize));
      const header = document.querySelector("header");
      if (header) observer.observe(header);
      for (const element of column.querySelectorAll(".preview-head, .preview-bank-notice, .preview-actions, .preview-note")) {
        observer.observe(element);
      }
    }
    return {resize};
  }

  // The invoice must fit above the bottom margin. The fixed, overflow-hidden
  // body can report clientHeight even if the last item extends past it.
  function overflows(doc) {
    const body = doc.body;
    const padding = parseFloat(doc.defaultView.getComputedStyle(body).paddingBottom) || 0;
    const last = body.lastElementChild;
    const bottom = last ? last.offsetTop + last.offsetHeight : body.scrollHeight;
    return bottom > body.clientHeight - padding + 4;
  }

  window.PreviewLayout = {attach, overflows};
})();
