(() => {
  const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const root = document.documentElement;

  // Hide the invoice before first paint; without JS or with reduced motion,
  // CSS keeps the finished composition visible instead.
  root.classList.toggle('preview-motion', !motion.matches);
  document.addEventListener('DOMContentLoaded', () => {
    const previews = [...document.querySelectorAll('.screenshot-stack')];
    let frame = null;

    function update() {
      frame = null;
      if (motion.matches) return;
      const viewportHeight = window.innerHeight;
      const scroll = window.scrollY;
      const distance = Math.min(420, Math.max(240, viewportHeight * 0.42));
      const progress = previews.map(preview => {
        const top = preview.getBoundingClientRect().top + scroll;
        // Show the app first, including on tall screens where it is already
        // visible at page load. Reveal while the preview moves into focus.
        const start = Math.max(0, top - viewportHeight * 0.62);
        const position = Math.min(1, Math.max(0, (scroll - start) / distance));
        return position * position * (3 - 2 * position);
      });
      previews.forEach((preview, index) => {
        preview.style.setProperty('--preview-progress', progress[index].toFixed(4));
      });
    }

    function scheduleUpdate() {
      if (motion.matches || frame !== null) return;
      frame = window.requestAnimationFrame(update);
    }

    window.addEventListener('scroll', scheduleUpdate, { passive: true });
    window.addEventListener('resize', scheduleUpdate);
    window.addEventListener('pageshow', scheduleUpdate);
    window.addEventListener('load', scheduleUpdate, { once: true });
    if (document.fonts) document.fonts.ready.then(scheduleUpdate);
    motion.addEventListener('change', () => {
      root.classList.toggle('preview-motion', !motion.matches);
      scheduleUpdate();
    });
    update();
  }, { once: true });
})();
