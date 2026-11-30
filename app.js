(() => {
  // Real page links work without JavaScript; keep the section when switching.
  document.querySelectorAll('[data-language-link]').forEach(link => {
    link.addEventListener('click', () => {
      link.hash = window.location.hash;
    });
  });
  const message = document.querySelector('.download-feedback');
  let hideMessage;
  document.querySelectorAll('[data-download]').forEach(link => {
    link.addEventListener('click', () => {
      clearTimeout(hideMessage);
      message.hidden = false;
      hideMessage = setTimeout(() => { message.hidden = true; }, 10000);
    });
  });
})();
