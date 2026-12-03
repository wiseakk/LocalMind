(() => {
  const root = document.documentElement;
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  root.classList.add('js');
  const progress = document.querySelector('.progress');
  const updateScroll = () => {
    if (!progress) return;
    const max = document.documentElement.scrollHeight - window.innerHeight;
    progress.style.width = (max > 0 ? Math.min(100, Math.max(0, window.scrollY / max * 100)) : 0) + '%';
  };
  window.addEventListener('scroll', updateScroll, {passive: true});
  window.addEventListener('resize', updateScroll, {passive: true});
  updateScroll();
  const sections = document.querySelectorAll('.reveal');
  if (reduced || !('IntersectionObserver' in window)) {
    sections.forEach(el => el.classList.add('visible'));
  } else {
    const observer = new IntersectionObserver((entries, obs) => {
      entries.forEach(entry => {
        if (entry.isIntersecting) {
          entry.target.classList.add('visible');
          obs.unobserve(entry.target);
        }
      });
    }, {rootMargin:'0px 0px -35px 0px',threshold:.08});
    sections.forEach(el => observer.observe(el));
  }
  const pointer = document.querySelector('.pointer-glow');
  if (pointer && !reduced && matchMedia('(pointer: fine)').matches) {
    document.addEventListener('pointermove', (event) => {
      pointer.style.left = event.clientX + 'px';
      pointer.style.top = event.clientY + 'px';
      pointer.style.opacity = '1';
    }, {passive: true});
    document.addEventListener('pointerleave', () => {pointer.style.opacity = '0';});
  }
})();