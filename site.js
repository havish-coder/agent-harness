{
  document.documentElement.classList.add('js');
  const btn = document.querySelector('.menu-btn');
  const nav = document.querySelector('.nav');
  if (btn && nav) {
    btn.addEventListener('click', () => {
      const open = nav.classList.toggle('open');
      btn.setAttribute('aria-expanded', open);
    });
  }
  // Copy buttons: the text of the <pre> next to the button.
  document.querySelectorAll('.copy').forEach((b) => {
    b.addEventListener('click', async () => {
      const pre = b.parentElement.querySelector('pre');
      const text = pre.textContent.replace(/\n$/, '');
      try {
        await navigator.clipboard.writeText(text);
        b.textContent = 'copied';
      } catch (e) {
        const r = document.createRange();
        r.selectNodeContents(pre);
        const s = window.getSelection();
        s.removeAllRanges();
        s.addRange(r);
        b.textContent = 'press Ctrl+C';
      }
      setTimeout(() => { b.textContent = 'Copy'; }, 2000);
    });
  });
}
