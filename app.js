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
      const feedback = message?.dataset[link.dataset.download === 'windows' ? 'messageWindows' : 'messageMac'];
      if (!feedback) return;
      clearTimeout(hideMessage);
      message.textContent = feedback;
      message.hidden = false;
      hideMessage = setTimeout(() => { message.hidden = true; }, 10000);
    });
  });
})();
