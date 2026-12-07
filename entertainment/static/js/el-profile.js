/* Profile page (custom_auth/templates/profile_page.html): the Top rated tabs, the picture,
   and "Show more" for Recent activity (/activity/recent/<username>/?without=watchlist).
   Rows are drawn like the server's (services/profile_page.py feed_row); keep the two in step. */
(() => {
  'use strict';

  // Tabs: [role=tablist][data-tabs] > [role=tab][aria-controls]
  document.querySelectorAll('[role=tablist][data-tabs]').forEach((list) => {
    const tabs = [...list.querySelectorAll('[role=tab]')];
    const pick = (tab, focus) => {
      tabs.forEach((t) => {
        const on = t === tab;
        t.setAttribute('aria-selected', on);
        t.tabIndex = on ? 0 : -1;
        document.getElementById(t.getAttribute('aria-controls')).hidden = !on;
      });
      if (focus) tab.focus();
    };
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => pick(t));
      t.addEventListener('keydown', (e) => {
        const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
        if (to === undefined) return;
        e.preventDefault();
        pick(tabs[(to + tabs.length) % tabs.length], true);
      });
    });
  });

  // The picture, full size
  const zoom = document.getElementById('pfZoom');
  document.querySelectorAll('[data-zoom]').forEach((b) => b.addEventListener('click', () => {
    if (zoom && zoom.showModal) zoom.showModal();
  }));
  if (zoom) zoom.addEventListener('click', (e) => { if (e.target === zoom) zoom.close(); });

  // Recent activity: "Show more"
  const KIND = { Movie: 'movies', 'TV Show': 'tv', Game: 'games', Book: 'books' };
  const LABEL = { movies: 'Movie', tv: 'TV', games: 'Game', books: 'Book' };
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  const ago = (iso) => {
    const s = (Date.now() - new Date(iso)) / 1000;
    const units = [[31536000, 'year'], [2592000, 'month'], [604800, 'week'], [86400, 'day'], [3600, 'hour'], [60, 'minute']];
    for (const [size, name] of units) {
      if (s >= size) { const n = Math.floor(s / size); return `${n} ${name}${n === 1 ? '' : 's'} ago`; }
    }
    return 'just now';
  };
  const row = (a, user) => {
    const kind = KIND[a.content_type];
    const id = a.media_id;
    let url = kind === 'movies' && a.tmdb_id ? `/movies/${a.tmdb_id}/`
      : kind === 'tv' && a.tmdb_id ? `/tvshows/${a.tmdb_id}/`
        : kind === 'games' && id ? `/games/${id}/`
          : kind === 'books' && id ? `/books/${id}/` : null;
    let title = a.title || '';
    const action = (a.action || '').replace('to database', 'to the site');
    let what;
    if (a.kind === 'bundle') {
      title = (a.items || []).map((i) => i.title || '').join(', ');
      what = cap(action);
      url = null;
    } else if (a.rating != null) what = a.episode_label ? `Watched ${a.episode_label}, rated` : 'Rated';
    else if ('episode_count' in a) what = a.episode_label ? `Watched ${a.episode_label}` : 'Watched';
    else what = cap(action);

    const li = el('li', 'el-pf-item');
    li.dataset.key = `${kind}:${id}`;
    const quote = (a.content || '').trim();
    const box = el(url ? 'a' : 'div', `el-pf-row${quote ? ' has-quote' : ''}`);
    if (url) box.href = url;
    if (a.poster_path) {
      const img = el('img', 'el-pf-thumb');
      img.src = a.poster_path.replace(/\/w\d+\//, '/w154/');
      img.alt = ''; img.loading = 'lazy'; img.decoding = 'async';
      box.append(img);
    } else {
      const none = el('span', 'el-pf-thumb is-empty', (title[0] || '?').toUpperCase());
      none.setAttribute('aria-hidden', 'true');
      box.append(none);
    }
    const text = el('span', 'el-pf-text');
    text.append(el('span', 'el-pf-title', title));
    const meta = el('span', 'el-pf-meta', `${LABEL[kind] ? `${LABEL[kind]} · ` : ''}${what} · `);
    const t = el('time', null, ago(a.timestamp_iso));
    t.dateTime = a.timestamp_iso || '';
    t.title = a.timestamp || '';
    meta.append(t);
    text.append(meta);
    if (quote) text.append(el('span', 'el-pf-quote', quote));
    box.append(text);
    if (a.rating != null) {
      const r = Math.round(a.rating * 10) / 10;
      const chip = el('span', `el-chip el-chip-score is-${r >= 7 ? 'good' : r >= 5 ? 'mid' : 'bad'}`, String(r));
      chip.title = `${user}'s rating, out of 10`;
      box.append(chip);
    }
    li.append(box);
    return li;
  };

  document.querySelectorAll('[data-more]').forEach((btn) => {
    const list = document.getElementById(btn.dataset.more);
    const { user, limit } = btn.dataset;
    let page = 1;
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      btn.setAttribute('aria-busy', 'true');
      try {
        const r = await fetch(`/activity/recent/${encodeURIComponent(user)}/?without=watchlist&limit=${limit}&page=${page + 1}`,
          { headers: { Accept: 'application/json' } });
        if (!r.ok) throw new Error(r.status);
        const data = await r.json();
        page += 1;
        let last = list.lastElementChild && list.lastElementChild.dataset.key;
        (data.results || []).forEach((a) => {
          const li = row(a, user);
          // "added to the site" right after a row for the same title says nothing new
          if (!(a.action === 'added to database' && li.dataset.key === last)) list.append(li);
          last = li.dataset.key;
        });
        btn.textContent = 'Show more';
        if (!(data.pagination && data.pagination.has_more)) { btn.hidden = true; return; }
        btn.disabled = false;
      } catch (e) {
        btn.textContent = 'Could not load more. Try again';
        btn.disabled = false;
      } finally {
        btn.removeAttribute('aria-busy');
      }
    });
  });
})();
