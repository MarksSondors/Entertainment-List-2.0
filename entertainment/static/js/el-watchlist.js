/* Watchlist page (custom_auth/templates/watchlist_page.html).
   A tab per type, TV split into Watching / Not started / Finished, search + genre + country + sort
   in the browser (the data comes with the page as #wlData, see custom_auth/services/watchlist_page.py),
   rows drawn 40 at a time as you scroll, remove with Undo. The view state lives in the URL
   (?type=&show=&q=&genre=&country=&sort=) so Back from a title returns to the same list.
   Styles: .el-wl-* in static/css/el/components.css. */
(() => {
  'use strict';
  const dataEl = document.getElementById('wlData');
  if (!dataEl) return;
  const D = JSON.parse(dataEl.textContent);
  const $ = (id) => document.getElementById(id);
  const els = {
    tabs: $('wlTabs'), panel: $('wlPanel'), search: $('wlSearch'), genre: $('wlGenre'),
    country: $('wlCountry'), countryWrap: $('wlCountryWrap'), sort: $('wlSort'), groups: $('wlGroups'),
    list: $('wlList'), empty: $('wlEmpty'), emptyText: $('wlEmptyText'), clear: $('wlClear'),
    discover: $('wlDiscover'), more: $('wlMore'), status: $('wlStatus'), total: $('wlTotal'),
    toast: $('wlToast'), toastText: $('wlToastText'), undo: $('wlUndo'),
  };
  const KINDS = ['tv', 'movies', 'books', 'games'];
  const NOUN = { tv: ['show', 'shows'], movies: ['movie', 'movies'], books: ['book', 'books'], games: ['game', 'games'] };
  const GROUP_NAME = { watching: 'Watching', new: 'Not started', finished: 'Finished' };
  const CHUNK = 40;
  const UNDO_MS = 6000;
  const collator = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });
  const dateFmt = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
  const nf = new Intl.NumberFormat();

  // ---------- helpers ----------
  const norm = (s) => (s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  for (const k of KINDS) for (const x of D[k]) x._s = norm(x.title + ' ' + (x.by || ''));

  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const plural = (n, kind) => `${nf.format(n)} ${NOUN[kind][n === 1 ? 0 : 1]}`;
  const tone = (v) => (v >= 7 ? 'is-good' : v >= 5 ? 'is-mid' : 'is-bad');
  const minutes = (m) => {
    if (!m) return '';
    const h = Math.floor(m / 60), r = m % 60;
    return h ? (r ? `${h} h ${r} min` : `${h} h`) : `${r} min`;
  };
  const hours = (m) => `${nf.format(Math.round(m / 60))} h`;
  const day = (iso) => {
    const [y, mo, d] = iso.split('-').map(Number);
    return dateFmt.format(new Date(y, mo - 1, d));
  };
  // One number per title for "Highest rated", out of 10, from the source the row names.
  const score = (x) => {
    if (x.imdb != null) return x.imdb;
    if (x.tmdb != null) return x.tmdb;
    if (x.hardcover != null) return x.hardcover * 2;
    if (x.metacritic != null) return x.metacritic / 10;
    if (x.rawg != null) return x.rawg * 2;
    return null;
  };
  const nullsLast = (get, dir) => (a, b) => {
    const va = get(a), vb = get(b);
    if (va == null || va === '') return vb == null || vb === '' ? 0 : 1;
    if (vb == null || vb === '') return -1;
    return (va < vb ? -1 : va > vb ? 1 : 0) * dir;
  };

  const SORTS = {
    last: ['Last watched', nullsLast((x) => x.last, -1)],
    left: ['Fewest left', nullsLast((x) => x.left, 1)],
    added: ['Newest added', (a, b) => b.added - a.added],
    'added-old': ['Oldest added', (a, b) => a.added - b.added],
    title: ['Title A\u2013Z', (a, b) => collator.compare(a.title, b.title)],
    release: ['Newest release', nullsLast((x) => x.date, -1)],
    'release-old': ['Oldest release', nullsLast((x) => x.date, 1)],
    score: ['Highest rated', nullsLast(score, -1)],
    users: ['Users\u2019 rating', nullsLast((x) => (x.community ? x.community[0] : null), -1)],
    short: ['Shortest', nullsLast((x) => x.minutes, 1)],
    pages: ['Fewest pages', nullsLast((x) => x.pages, 1)],
  };
  const sortsFor = (kind, group) => {
    if (kind === 'tv' && group === 'watching') return ['last', 'left', 'added', 'added-old', 'title', 'score', 'users'];
    if (kind === 'tv') return ['added', 'added-old', 'title', 'release', 'release-old', 'score', 'users', 'short'];
    if (kind === 'movies') return ['added', 'added-old', 'title', 'release', 'release-old', 'score', 'users', 'short'];
    if (kind === 'books') return ['added', 'added-old', 'title', 'release', 'release-old', 'score', 'users', 'pages'];
    return ['added', 'added-old', 'title', 'release', 'release-old', 'score', 'users'];
  };

  // ---------- state ----------
  const st = { kind: 'tv', group: 'watching', q: '', genre: '', country: '', sort: '' };
  const groupCounts = (items) => {
    const c = { watching: 0, new: 0, finished: 0 };
    for (const x of items) c[x.group]++;
    return c;
  };
  const defaultGroup = () => {
    const c = groupCounts(D.tv);
    return c.watching ? 'watching' : c.new ? 'new' : c.finished ? 'finished' : 'watching';
  };
  const defaultSort = () => sortsFor(st.kind, st.group)[0];

  (function readState() {
    const p = new URLSearchParams(location.search);
    let saved = null;
    try { saved = localStorage.getItem('el-wl-kind'); } catch (e) { /* private mode */ }
    const want = p.get('type') || saved;
    st.kind = KINDS.includes(want) ? want : (KINDS.find((k) => D[k].length) || 'tv');
    if (!p.get('type') && !D[st.kind].length) st.kind = KINDS.find((k) => D[k].length) || 'tv';
    st.group = GROUP_NAME[p.get('show')] ? p.get('show') : defaultGroup();
    st.q = p.get('q') || '';
    st.genre = D.genres[st.kind] && D.genres[st.kind][p.get('genre')] ? p.get('genre') : '';
    st.country = D.countries[st.kind] && D.countries[st.kind][p.get('country')] ? p.get('country') : '';
    st.sort = sortsFor(st.kind, st.group).includes(p.get('sort')) ? p.get('sort') : defaultSort();
  })();

  function writeState() {
    const p = new URLSearchParams();
    p.set('type', st.kind);
    if (st.kind === 'tv') p.set('show', st.group);
    if (st.q) p.set('q', st.q);
    if (st.genre) p.set('genre', st.genre);
    if (st.country) p.set('country', st.country);
    if (st.sort !== defaultSort()) p.set('sort', st.sort);
    history.replaceState(history.state, '', `${location.pathname}?${p}`);
    try { localStorage.setItem('el-wl-kind', st.kind); } catch (e) { /* private mode */ }
  }

  // ---------- filtering ----------
  const matchesQ = (x, q) => !q || x._s.includes(q);
  function matches(x) {
    if (st.genre && !x.genres.includes(+st.genre)) return false;
    if (st.country && !(x.countries || []).includes(+st.country)) return false;
    return matchesQ(x, norm(st.q.trim()));
  }
  const filtersOn = () => Boolean(st.q.trim() || st.genre || st.country);

  // ---------- controls ----------
  function fillSelect(sel, first, entries, value) {
    sel.textContent = '';
    if (first) sel.append(new Option(first, ''));
    for (const [v, label] of entries) sel.append(new Option(label, v));
    sel.value = value;
  }

  function drawControls() {
    const q = norm(st.q.trim());
    for (const tab of els.tabs.querySelectorAll('.el-tab')) {
      const k = tab.dataset.kind;
      const on = k === st.kind;
      tab.setAttribute('aria-selected', String(on));
      tab.tabIndex = on ? 0 : -1;
      const n = q ? D[k].filter((x) => matchesQ(x, q)).length : D[k].length;
      tab.querySelector('.el-wl-n').textContent = nf.format(n);
      if (on) els.panel.setAttribute('aria-labelledby', tab.id);
    }
    const g = D.genres[st.kind] || {};
    fillSelect(els.genre, 'All genres', Object.entries(g), st.genre);
    const hasCountry = st.kind === 'movies' || st.kind === 'tv';
    els.countryWrap.hidden = !hasCountry;
    if (hasCountry) fillSelect(els.country, 'All countries', Object.entries(D.countries[st.kind] || {}), st.country);
    fillSelect(els.sort, '', sortsFor(st.kind, st.group).map((k) => [k, SORTS[k][0]]), st.sort);
    els.search.placeholder = `Search ${NOUN[st.kind][1]}`;
    if (els.search.value !== st.q) els.search.value = st.q;

    els.groups.hidden = st.kind !== 'tv';
    if (st.kind === 'tv') {
      const c = groupCounts(D.tv.filter(matches));
      for (const b of els.groups.querySelectorAll('[data-group]')) {
        b.setAttribute('aria-pressed', String(b.dataset.group === st.group));
        b.querySelector('.el-wl-n').textContent = nf.format(c[b.dataset.group]);
      }
    }
  }

  // ---------- rows ----------
  function pic(x) {
    if (!x.pic) return el('span', 'el-wl-pic is-empty', (x.title || '?').trim().charAt(0).toUpperCase());
    const img = el('img', 'el-wl-pic');
    img.src = x.pic;
    img.alt = '';
    img.width = 32;
    img.height = 48;
    img.loading = 'lazy';
    img.decoding = 'async';
    img.addEventListener('error', () => img.replaceWith(el('span', 'el-wl-pic is-empty', (x.title || '?').trim().charAt(0).toUpperCase())), { once: true });
    return img;
  }

  const genreNames = (x, kind, n) => x.genres.map((id) => D.genres[kind][id]).filter(Boolean).slice(0, n).join(', ');
  const years = (x) => (x.year ? (x.end && x.end !== x.year ? `${x.year}\u2013${x.end}` : String(x.year)) : '');
  const source = (x) => {
    if (x.imdb != null) return `IMDb ${x.imdb.toFixed(1)}`;
    if (x.tmdb != null) return `TMDB ${x.tmdb.toFixed(1)}`;
    if (x.hardcover != null) return `Hardcover ${x.hardcover.toFixed(1)}/5`;
    if (x.metacritic != null) return `Metacritic ${x.metacritic}`;
    if (x.rawg != null) return `RAWG ${x.rawg.toFixed(1)}/5`;
    return '';
  };
  const when = (x) => (x.upcoming && x.date ? `Out ${day(x.date)}` : x.year ? String(x.year) : '');

  function lines(x, kind) {
    let meta = [], extra = [];
    if (kind === 'movies') {
      meta = [when(x), minutes(x.minutes), source(x)];
      extra = [genreNames(x, kind, 2)];
    } else if (kind === 'tv' && x.group === 'watching') {
      const n = x.next;
      meta = [n ? `Next S${n.season} E${n.episode}` : '', x.left != null ? `${x.left} left` : '', x.minutes ? `${hours(x.minutes)} to go` : ''];
      extra = [{ progress: x.episodes ? x.seen / x.episodes : 0 }, `${x.seen} of ${x.episodes}`, source(x)];
    } else if (kind === 'tv') {
      const status = x.status === 'Returning Series' ? 'Returning' : x.status === 'Canceled' ? 'Cancelled' : x.status;
      meta = [years(x), x.episodes ? `${x.episodes} ep` : '', source(x)];
      extra = x.group === 'finished' ? [`All watched${status === 'Returning' ? ', more coming' : ''}`, genreNames(x, kind, 1)] : [status, genreNames(x, kind, 2)];
    } else if (kind === 'books') {
      meta = [x.by, x.year ? String(x.year) : '', x.pages ? `${nf.format(x.pages)} pages` : ''];
      extra = [source(x), genreNames(x, kind, 2)];
    } else {
      meta = [when(x), source(x)];
      extra = [genreNames(x, kind, 2)];
    }
    return [meta.filter(Boolean), extra.filter(Boolean)];
  }

  function row(x, kind) {
    const li = el('li', 'el-wl-item');
    li.dataset.id = x.id;
    const a = el('a', 'el-wl-link');
    a.href = x.url;
    const body = el('span', 'el-wl-text');
    const title = el('span', 'el-wl-title', x.title);
    title.title = x.title;   // the full name when it is cut short
    body.append(title);
    const [meta, extra] = lines(x, kind);
    body.append(el('span', 'el-wl-meta', meta.join(' \u00b7 ')));
    const ex = el('span', 'el-wl-extra');
    for (const part of extra) {
      if (typeof part === 'object') {
        const bar = el('span', 'el-progress el-wl-progress');
        bar.setAttribute('aria-hidden', 'true');
        const done = el('i');
        done.style.width = `${Math.round(part.progress * 100)}%`;
        bar.append(done);
        ex.append(bar);
      } else {
        ex.append(el('span', 'el-wl-part', part));
      }
    }
    if (x.community) {
      const chip = el('span', `el-chip el-chip-score ${tone(x.community[0])}`, `Users ${x.community[0].toFixed(1)} (${x.community[1]})`);
      const n = x.community[1];
      chip.title = `Average of ${n} ${kind === 'tv' ? 'season ' : ''}rating${n === 1 ? '' : 's'} on this site, out of 10`;
      ex.append(chip);
    }
    body.append(ex);
    a.append(pic(x), body);
    const rm = el('button', 'el-btn el-wl-remove');
    rm.type = 'button';
    rm.setAttribute('aria-label', `Remove ${x.title} from your watchlist`);
    rm.title = 'Remove from watchlist';
    rm.append(el('span', null, '\u2715'));
    rm.firstChild.setAttribute('aria-hidden', 'true');
    li.append(a, rm);
    return li;
  }

  // ---------- list ----------
  let current = [];
  let shown = 0;
  const byId = new Map();

  function appendChunk() {
    const frag = document.createDocumentFragment();
    const end = Math.min(current.length, shown + CHUNK);
    for (let i = shown; i < end; i++) {
      const li = row(current[i], st.kind);
      byId.set(String(current[i].id), current[i]);
      frag.append(li);
    }
    shown = end;
    els.list.append(frag);
    els.more.hidden = shown >= current.length;
  }

  function totals(items) {
    if (st.kind === 'books') {
      const p = items.reduce((s, x) => s + (x.pages || 0), 0);
      return p ? `${nf.format(p)} pages` : '';
    }
    if (st.kind === 'games') return '';
    const m = items.reduce((s, x) => s + (x.minutes || 0), 0);
    if (!m) return '';
    return st.kind === 'tv' && st.group === 'watching' ? `${hours(m)} left` : `${hours(m)} in all`;
  }

  function draw(keepScroll) {
    drawControls();
    const all = D[st.kind].filter((x) => st.kind !== 'tv' || x.group === st.group);
    current = all.filter(matches).sort(SORTS[st.sort][1]);
    const y = window.scrollY;
    els.list.textContent = '';
    byId.clear();
    shown = 0;
    appendChunk();
    if (keepScroll) {
      while (shown < current.length && els.list.offsetHeight < y + innerHeight) appendChunk();
      window.scrollTo(0, y);
    }
    fill();

    const noun = st.kind === 'tv' ? `${GROUP_NAME[st.group].toLowerCase()} ${NOUN.tv[1]}` : NOUN[st.kind][1];
    els.list.hidden = current.length === 0;
    els.empty.hidden = current.length > 0;
    els.clear.hidden = !(current.length === 0 && filtersOn());
    els.discover.hidden = !(D[st.kind].length === 0);
    if (!current.length) {
      if (!D[st.kind].length) els.emptyText.textContent = `No ${NOUN[st.kind][1]} on your watchlist yet.`;
      else if (filtersOn()) {
        const q = st.q.trim();
        els.emptyText.textContent = q ? `No ${noun} match \u201c${q}\u201d.` : `No ${noun} match these filters.`;
        if (st.kind === 'tv') {
          const c = groupCounts(D.tv.filter(matches));
          const elsewhere = Object.keys(c).filter((g) => g !== st.group && c[g]).map((g) => `${GROUP_NAME[g]} ${c[g]}`);
          if (elsewhere.length) els.emptyText.textContent += ` Matches in ${elsewhere.join(', ')}.`;
        }
      } else if (st.kind === 'tv') {
        els.emptyText.textContent = { watching: 'No shows in progress.', new: 'Every show here has been started.', finished: 'No finished shows on your watchlist.' }[st.group];
      }
    }
    els.status.textContent = current.length === all.length ? plural(all.length, st.kind) : `${nf.format(current.length)} of ${plural(all.length, st.kind)}`;
    if (st.kind === 'tv') els.status.textContent += ` \u00b7 ${GROUP_NAME[st.group]}`;
    els.total.textContent = totals(current);
    els.total.hidden = !els.total.textContent;
    writeState();
  }

  // Draw more rows while the end of the list is within 800px of the screen. A loop, because on a
  // wide screen one chunk can leave the marker in range, and the observer only fires on a change.
  const AHEAD = 800;
  const fill = () => {
    while (shown < current.length && els.more.getBoundingClientRect().top < innerHeight + AHEAD) appendChunk();
  };
  if ('IntersectionObserver' in window) {
    new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) fill();
    }, { rootMargin: `${AHEAD}px 0px` }).observe(els.more);
  } else {
    while (shown < current.length) appendChunk();
  }

  // ---------- events ----------
  function setKind(kind, focus) {
    if (kind === st.kind) return;
    st.kind = kind;
    if (!(D.genres[kind] || {})[st.genre]) st.genre = '';
    if (!(D.countries[kind] || {})[st.country]) st.country = '';
    st.sort = defaultSort();
    draw();
    if (focus) els.tabs.querySelector(`[data-kind="${kind}"]`).focus();
  }

  els.tabs.addEventListener('click', (e) => {
    const tab = e.target.closest('.el-tab');
    if (tab) setKind(tab.dataset.kind, false);
  });
  els.tabs.addEventListener('keydown', (e) => {
    const i = KINDS.indexOf(st.kind);
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: KINDS.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    setKind(KINDS[(to + KINDS.length) % KINDS.length], true);
  });
  els.groups.addEventListener('click', (e) => {
    const b = e.target.closest('[data-group]');
    if (!b || b.dataset.group === st.group) return;
    const wasDefault = st.sort === defaultSort();
    st.group = b.dataset.group;
    if (wasDefault || !sortsFor(st.kind, st.group).includes(st.sort)) st.sort = defaultSort();
    draw();
  });
  let typing = 0;
  els.search.addEventListener('input', () => {
    clearTimeout(typing);
    typing = setTimeout(() => { st.q = els.search.value; draw(); }, 120);
  });
  els.search.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); els.search.blur(); }
  });
  els.genre.addEventListener('change', () => { st.genre = els.genre.value; draw(); });
  els.country.addEventListener('change', () => { st.country = els.country.value; draw(); });
  els.sort.addEventListener('change', () => { st.sort = els.sort.value; draw(); });
  els.clear.addEventListener('click', () => {
    st.q = ''; st.genre = ''; st.country = '';
    draw();
    els.search.focus();
  });

  // ---------- remove, with Undo ----------
  let pending = null;
  let toastTimer = 0;

  function csrf() {
    const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }
  function send(id) {
    return fetch('/api/watchlist/remove/', {
      method: 'POST',
      credentials: 'same-origin',
      keepalive: true,
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
      body: JSON.stringify({ item_id: id }),
    }).then((r) => {
      if (!r.ok && r.status !== 404) throw new Error(String(r.status));   // 404: already gone
    });
  }
  function hideToast() {
    clearTimeout(toastTimer);
    els.toast.hidden = true;
  }
  function showToast(text, undo) {
    els.toastText.textContent = text;
    els.undo.hidden = !undo;
    els.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(undo ? commit : hideToast, UNDO_MS);
  }
  function restore(p) {
    const list = D[p.kind];
    list.splice(Math.min(p.index, list.length), 0, p.item);
  }
  function commit() {
    if (!pending) return;
    const p = pending;
    pending = null;
    hideToast();
    send(p.item.id).catch(() => {
      restore(p);
      if (p.kind === st.kind) draw(true);
      showToast(`Couldn\u2019t remove ${p.item.title}. It\u2019s back in the list.`, false);
    });
  }
  function undo() {
    if (!pending) return;
    const p = pending;
    pending = null;
    hideToast();
    restore(p);
    if (p.kind !== st.kind) setKind(p.kind, false);
    else draw(true);
    const back = els.list.querySelector(`[data-id="${p.item.id}"] .el-wl-link`);
    if (back) back.focus();
  }

  els.list.addEventListener('click', (e) => {
    const b = e.target.closest('.el-wl-remove');
    if (!b) return;
    const li = b.closest('.el-wl-item');
    const item = byId.get(li.dataset.id);
    if (!item) return;
    commit();   // one Undo at a time: the previous removal goes through now
    const list = D[st.kind];
    const index = list.indexOf(item);
    if (index < 0) return;
    list.splice(index, 1);
    pending = { item, kind: st.kind, index };
    const next = li.nextElementSibling || li.previousElementSibling;
    li.remove();
    byId.delete(li.dataset.id);
    const at = current.indexOf(item);
    if (at >= 0) { current.splice(at, 1); shown = Math.max(0, shown - 1); }
    fill();
    drawControls();
    const all = D[st.kind].filter((x) => st.kind !== 'tv' || x.group === st.group);
    els.status.textContent = current.length === all.length ? plural(all.length, st.kind) : `${nf.format(current.length)} of ${plural(all.length, st.kind)}`;
    if (st.kind === 'tv') els.status.textContent += ` \u00b7 ${GROUP_NAME[st.group]}`;
    els.total.textContent = totals(current);
    els.total.hidden = !els.total.textContent;
    if (!current.length) draw(true);
    showToast(`Removed ${item.title}.`, true);
    (next && next.querySelector('.el-wl-remove') || els.undo).focus();
  });
  els.undo.addEventListener('click', undo);
  addEventListener('pagehide', commit);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') commit(); });

  draw();
})();
