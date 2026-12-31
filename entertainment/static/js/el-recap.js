/* The yearly recap on the site's own pages (templates in recap/templates/recap/): the wrapper on
   Discover, the badge that opens a trading card, and the window that hands the badge over.
   The wrapper and the card are drawn by scripts from the recap's package, loaded when needed:
   wrap.js sets window.recapWrap(well) -> {open()}, card.js sets window.recapCard(data, from). */
(() => {
  'use strict';

  const loaded = {};
  const script = (src) => loaded[src] || (loaded[src] = new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = src;
    s.onload = resolve;
    s.onerror = () => { delete loaded[src]; s.remove(); reject(new Error(src)); };
    document.head.append(s);
  }));
  const sheet = (href) => loaded[href] || (loaded[href] = new Promise((resolve, reject) => {
    const l = document.createElement('link');
    l.rel = 'stylesheet';
    l.href = href;
    l.onload = resolve;
    l.onerror = () => { delete loaded[href]; l.remove(); reject(new Error(href)); };
    document.head.append(l);
  }));

  // ---- Discover: the wrapper. Without its script the window is a plain link and still works
  const well = document.querySelector('[data-recap-wrap]');
  if (well && well.dataset.recapWrap) {
    const link = document.querySelector('[data-recap-open]');
    script(well.dataset.recapWrap).then(() => {
      const wrap = window.recapWrap(well);
      if (!well.dataset.href) {
        // still closed: it only shakes
        const foil = well.querySelector('.el-rc-foil');
        const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        well.addEventListener('click', () => {
          if (!still) foil.animate([84, 89, 79, 88, 80, 84].map((a) => ({ transform: `rotate(${a}deg)` })), 420);
        });
        return;
      }
      let busy = false;
      const open = (e) => {
        if (e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault();
        if (busy) return;
        busy = true;
        wrap.open().finally(() => { window.location.href = well.dataset.href; });
      };
      well.addEventListener('click', open);
      if (link) link.addEventListener('click', open);
    }).catch(() => {});
    // back from the recap by the phone's back button: the torn wrapper would still be lying there
    window.addEventListener('pageshow', (e) => { if (e.persisted) window.location.reload(); });
  }

  // ---- the opening, for a page that was left open: reload when it is time and someone is looking
  if (well && well.dataset.recapLeft) {
    const at = Date.now() + Number(well.dataset.recapLeft) * 1000;
    const check = () => {
      if (Date.now() < at || document.hidden || !well.offsetParent) return;   // no offsetParent: search results are up
      window.clearInterval(timer);
      window.location.reload();
    };
    const timer = window.setInterval(check, 5000);
    document.addEventListener('visibilitychange', check);
  }

  // ---- a badge opens its owner's card
  const card = async (button) => {
    if (button.getAttribute('aria-busy') === 'true') return;
    button.setAttribute('aria-busy', 'true');
    try {
      const response = await fetch(button.dataset.recapCard);
      if (!response.ok) throw new Error(response.status);
      const data = await response.json();
      await Promise.all([sheet(`${data.files}card.css`), script(`${data.files}card.js`)]);
      await window.recapCard(data, button);
    } catch (e) {
      window.elToast('Could not open the card', { kind: 'error' });
    } finally {
      button.removeAttribute('aria-busy');
    }
  };

  // ---- "Found New Hardware", once
  const found = document.getElementById('recapFound');
  let opener = null;
  const shut = () => {
    if (!found || found.hidden) return;
    found.hidden = true;
    document.body.classList.remove('el-dlg-open');
    if (opener) opener.focus();
    const token = (document.cookie.match(/(?:^|;\s*)csrftoken=([^;]*)/) || [])[1] || '';
    fetch(found.dataset.event, {
      method: 'POST',
      keepalive: true,
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': decodeURIComponent(token) },
      body: JSON.stringify({ event: 'badge' }),
    }).catch(() => {});
  };
  if (found) {
    opener = document.activeElement;
    found.hidden = false;
    document.body.classList.add('el-dlg-open');
    found.querySelector('.el-dlg-btn-primary').focus();
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') shut(); });
  }

  document.addEventListener('click', (e) => {
    const button = e.target.closest('[data-recap-card]');
    if (button) card(button);
    if (e.target.closest('[data-recap-shut]') || e.target === found) shut();
  });
})();
