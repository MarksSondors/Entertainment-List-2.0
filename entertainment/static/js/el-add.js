/* Add a movie, TV show, game or book (components/add_dialog.html).
   Find: tap a result to open it. Details: Add, or change the poster or backdrop. A picture
   picker opens from Details; tapping a picture uses it and goes straight back. Back always
   goes one level out (picker -> Details -> Find). One button bar, Back and Add, in the same
   place and with the same labels in every step; only enabled/disabled changes. Loading dims
   the content instead of replacing it. */
(function () {
    'use strict';
    const root = document.getElementById('elAddDialog');
    if (!root || root.dataset.ready) return;
    root.dataset.ready = '1';

    const $ = id => document.getElementById(id);
    const d = root.dataset;
    const body = $('elAddBody'), list = $('elAddList'), query = $('elAddQuery'), grid = $('elAddGrid');
    const goBtn = $('elAddGo'), backBtn = $('elAddBack');
    const watch = $('elAddWatch'), anime = $('elAddAnime'), status = $('elAddStatus');
    const csrf = () => (root.querySelector('input[name=csrfmiddlewaretoken]') || {}).value || '';

    const TMDB = 'https://image.tmdb.org/t/p/';
    const year = s => (s ? String(s).slice(0, 4) : '');
    const plural = (n, one, many) => `${n.toLocaleString()} ${n === 1 ? one : many}`;
    // details rows: [label, value]; empty values are dropped. A score names its source in the label.
    const fmtDate = s => {
        if (!s) return '';
        const t = new Date(`${String(s).slice(0, 10)}T00:00:00Z`);
        return isNaN(t) ? String(s) : t.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
    };
    const named = type => code => {
        if (!code) return '';
        try { const n = new Intl.DisplayNames(['en'], { type }).of(code); return n && n !== code ? n : ''; } catch (e) { return ''; }
    };
    const langName = named('language'), regionName = named('region');
    const score = (src, v, max, n, one, many) => (v && n ? `${(+v).toFixed(1)} / ${max} on ${src} (${plural(n, one, many)})` : '');
    const joinList = (arr, n) => (arr || []).filter(Boolean).slice(0, n || 99).join(', ');
    const label = (arr, one, many, n) => ((arr || []).filter(Boolean).slice(0, n || 99).length === 1 ? one : many);
    async function getJSON(url, params) {
        const u = new URL(url, location.origin);
        Object.entries(params || {}).forEach(([k, v]) => u.searchParams.set(k, v));
        const r = await fetch(u, { headers: { 'X-Requested-With': 'XMLHttpRequest', Accept: 'application/json' }, credentials: 'same-origin' });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        let data = await r.json();
        if (typeof data === 'string') data = JSON.parse(data); // movie/TV images come JSON-encoded twice
        return data;
    }
    async function postJSON(url, payload) {
        const r = await fetch(url, {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf(), 'X-Requested-With': 'XMLHttpRequest' },
            body: JSON.stringify(payload),
        });
        let data = {};
        try { data = await r.json(); } catch (e) { /* empty body */ }
        return { status: r.status, ok: r.ok, data };
    }

    // ---- the four kinds: where to search, how a result reads, where its pictures come from, how to add it
    const tmdbImages = (url, param) => async item => {
        const data = await getJSON(url, { [param]: item.id });
        // TMDB lists every language by votes; English posters and text-free backdrops first.
        // The sort is stable, so the vote order holds inside each group.
        const rank = order => x => { const i = order.indexOf(x.iso_639_1 || null); return i < 0 ? order.length : i; };
        const pick = (arr, size, order) => (arr || []).slice().sort((a, b) => rank(order)(a) - rank(order)(b)).slice(0, 60)
            .map(x => ({ thumb: TMDB + size + x.file_path, value: x.file_path, full: TMDB + 'w780' + x.file_path }));
        return { posters: pick(data.posters, 'w185', ['en', null]), backdrops: pick(data.backdrops, 'w300', [null, 'en']) };
    };
    const KINDS = {
        movie: {
            noun: 'Movie', one: 'movie', nouns: 'movies', ph: 'Search movies…', anime: 'This is an anime movie',
            async search(q, page) {
                const r = await getJSON(d.urlMovieSearch, { query: q, page });
                return { items: (r.results || []).map(x => ({
                    id: x.id, title: x.title || x.original_title || '', year: year(x.release_date),
                    sub: '', overview: x.overview || '',
                    rows: [
                        ['Original title', x.original_title && x.original_title !== x.title ? x.original_title : ''],
                        ['Released', fmtDate(x.release_date)],
                        [label(x.genre_names, 'Genre', 'Genres'), joinList(x.genre_names)],
                        ['Language', langName(x.original_language)],
                        ['Rating', score('TMDB', x.vote_average, 10, x.vote_count, 'vote', 'votes')],
                    ],
                    thumb: x.poster_path ? TMDB + 'w92' + x.poster_path : '',
                    poster: x.poster_path ? { value: x.poster_path, full: TMDB + 'w342' + x.poster_path } : null,
                    backdrop: x.backdrop_path ? { value: x.backdrop_path, full: TMDB + 'w780' + x.backdrop_path } : null,
                    have: !!x.in_database, watch: !!x.in_watchlist, href: `/movies/${x.id}/`,
                })), total: r.total_results || 0, pages: r.total_pages || 1 };
            },
            images: tmdbImages(d.urlMovieImages, 'movie_id'),
            async add(item, opts) {
                const r = await postJSON(d.urlMovieCreate, { id: item.id, poster: item.poster ? item.poster.value : null, backdrop: item.backdrop ? item.backdrop.value : null, is_anime: opts.anime, add_to_watchlist: opts.watch });
                if (!r.ok) throw new Error(r.data.error || r.data.message || 'Could not add the movie.');
                return { href: item.href };
            },
        },
        tv: {
            noun: 'TV Show', one: 'TV show', nouns: 'TV shows', ph: 'Search TV shows…', anime: 'This is an anime series',
            async search(q, page) {
                const r = await getJSON(d.urlTvSearch, { query: q, page });
                return { items: (r.results || []).map(x => ({
                    id: x.id, title: x.name || x.original_name || '', year: year(x.first_air_date),
                    sub: '', overview: x.overview || '',
                    rows: [
                        ['Original title', x.original_name && x.original_name !== x.name ? x.original_name : ''],
                        ['First aired', fmtDate(x.first_air_date)],
                        [label(x.genre_names, 'Genre', 'Genres'), joinList(x.genre_names)],
                        [label(x.origin_country, 'Country', 'Countries'), joinList((x.origin_country || []).map(regionName))],
                        ['Language', langName(x.original_language)],
                        ['Rating', score('TMDB', x.vote_average, 10, x.vote_count, 'vote', 'votes')],
                    ],
                    thumb: x.poster_path ? TMDB + 'w92' + x.poster_path : '',
                    poster: x.poster_path ? { value: x.poster_path, full: TMDB + 'w342' + x.poster_path } : null,
                    backdrop: x.backdrop_path ? { value: x.backdrop_path, full: TMDB + 'w780' + x.backdrop_path } : null,
                    have: !!x.in_database, watch: !!x.in_watchlist, href: `/tvshows/${x.id}/`,
                })), total: r.total_results || 0, pages: r.total_pages || 1 };
            },
            images: tmdbImages(d.urlTvImages, 'show_id'),
            async add(item, opts) {
                const r = await postJSON(d.urlTvCreate, { id: item.id, poster: item.poster ? item.poster.value : null, backdrop: item.backdrop ? item.backdrop.value : null, is_anime: opts.anime, add_to_watchlist: opts.watch });
                if (!r.ok) throw new Error(r.data.error || r.data.message || 'Could not add the TV show.');
                if (!r.data.task_id) return { href: item.href };
                // created in the background: poll for up to two minutes
                setStatus('Adding… a TV show can take a minute.');
                for (let i = 0; i < 60; i++) {
                    await new Promise(res => setTimeout(res, 2000));
                    let t;
                    try { t = await getJSON(d.urlTvTask, { task_id: r.data.task_id }); } catch (e) { continue; }
                    if (t.complete) {
                        if (t.success) return { href: item.href };
                        throw new Error(t.error || 'Could not add the TV show.');
                    }
                }
                return { href: item.href, later: true };
            },
        },
        game: {
            noun: 'Game', one: 'game', nouns: 'games', ph: 'Search games…',
            async search(q, page) {
                const r = await getJSON(d.urlGameSearch, { query: q, page });
                return { items: (r.results || []).map(x => {
                    const y = year(x.released);
                    // RAWG tells same-named games apart in the name: "Hades (2016)"
                    const title = (x.name || '').replace(new RegExp(`\\s*\\(${y}\\)$`), '') || x.name || '';
                    const platforms = (x.platforms || []).map(p => p.platform && p.platform.name).filter(Boolean);
                    const genres = (x.genres || []).map(g => g.name).filter(Boolean);
                    const bg = x.background_image || '';
                    return {
                        id: x.id, title, year: y, sub: platforms.slice(0, 3).join(', '),
                        overview: '', // RAWG's search has no description
                        rows: [
                            ['Released', x.tba ? 'To be announced' : fmtDate(x.released)],
                            [label(genres, 'Genre', 'Genres'), joinList(genres)],
                            [label(platforms, 'Platform', 'Platforms'), joinList(platforms)],
                            ['Metacritic', x.metacritic ? `${x.metacritic} / 100` : ''],
                            ['Rating', score('RAWG', x.rating, 5, x.ratings_count, 'rating', 'ratings')],
                            ['Playtime', x.playtime ? `${plural(x.playtime, 'hour', 'hours')} on average` : ''],
                            ['Age rating', x.esrb_rating && x.esrb_rating.name ? `ESRB ${x.esrb_rating.name}` : ''],
                        ],
                        thumb: bg ? bg.replace('/media/games/', '/media/resize/200/-/games/') : '',
                        poster: null, posterPending: true,
                        backdrop: bg ? { value: bg, full: bg.replace('/media/games/', '/media/resize/640/-/games/') } : null,
                        have: !!x.in_database, watch: !!x.in_watchlist,
                        href: x.local_id ? `/games/${x.local_id}/` : '',
                        rawgName: x.name || '',
                    };
                }), total: r.total_results || r.count || 0, pages: r.total_pages || 1 };
            },
            async poster(item) { // SteamGridDB's tall cover; RAWG only has wide pictures
                const r = await getJSON(d.urlGamePoster, { name: item.rawgName });
                return r.poster_url ? { value: r.poster_url, full: r.poster_url } : null;
            },
            async images(item) {
                const [c, b, s] = await Promise.all([
                    getJSON(d.urlGameCovers, { name: item.rawgName }).catch(() => ({})),
                    getJSON(d.urlGameBackdrops, { game_id: item.id }).catch(() => ({})),
                    getJSON(d.urlGameScreenshots, { game_id: item.id }).catch(() => ({})),
                ]);
                // RAWG has one or two background pictures per game; its screenshots are the same size and shape
                const seen = new Set();
                const wide = [...(b.results || []), ...(s.results || [])].map(x => x.image).filter(u => u && !seen.has(u) && seen.add(u));
                const small = u => u.replace(/\/media\/(games|screenshots)\//, '/media/resize/420/-/$1/');
                return {
                    // SteamGridDB "grids" come tall and wide; a poster is the tall kind. An <img> cannot
                    // show an animated grid's .webm thumbnail, so those use the picture itself.
                    posters: (c.results || []).filter(x => x.url && (!(x.width && x.height) || x.height > x.width))
                        .slice(0, 60).map(x => ({ thumb: x.thumb && !/\.webm$/i.test(x.thumb) ? x.thumb : x.url, value: x.url, full: x.url })),
                    backdrops: wide.slice(0, 60).map(u => ({ thumb: small(u), value: u, full: u })),
                };
            },
            async add(item, opts) {
                const r = await postJSON(d.urlGameCreate, { id: item.id, poster: item.poster ? item.poster.value : null, backdrop: item.backdrop ? item.backdrop.value : null, add_to_watchlist: opts.watch });
                if (!r.ok) throw new Error(r.data.error || 'Could not add the game.');
                return { href: r.data.game_id ? `/games/${r.data.game_id}/` : item.href };
            },
        },
        book: {
            noun: 'Book', one: 'book', nouns: 'books', ph: 'Search books or authors…', perPage: 25,
            async search(q, page) {
                const r = await getJSON(d.urlBookSearch, { q, page, per_page: 25 });
                const total = r.total || 0;
                return { items: (r.results || []).map(x => {
                    const fs = x.featured_series && x.featured_series.series;
                    const pos = x.featured_series_position;
                    const authors = (x.author_names || []).join(', ');
                    const moods = joinList((x.moods || []).map(m => String(m).toLowerCase()));
                    return {
                        id: x.hardcover_id || x.id, title: x.title || '', year: x.release_year ? String(x.release_year) : '',
                        sub: authors, subtitle: x.subtitle || '', overview: x.description || '',
                        rows: [
                            [(x.author_names || []).length > 1 ? 'Authors' : 'Author', authors],
                            ['Published', x.release_year ? String(x.release_year) : ''],
                            ['Pages', x.pages ? x.pages.toLocaleString() : ''],
                            ['Series', fs && fs.name ? `${fs.name}${pos ? ' #' + (+pos) : ''}` : ''],
                            [label(x.genres, 'Genre', 'Genres', 4), joinList(x.genres, 4)],
                            [label(x.moods, 'Mood', 'Moods'), moods && moods[0].toUpperCase() + moods.slice(1)],
                            ['Rating', score('Hardcover', x.rating, 5, x.ratings_count, 'rating', 'ratings')],
                        ],
                        thumb: x.cover_url || '', poster: x.cover_url ? { value: x.cover_url, full: x.cover_url } : null,
                        backdrop: null, have: !!x.in_database, watch: !!x.in_watchlist,
                        href: x.local_id ? `/books/${x.local_id}/` : '',
                    };
                }), total, pages: Math.max(1, Math.ceil(total / 25)) };
            },
            async add(item, opts) {
                const r = await postJSON(d.urlBookAdd.replace(/\/0\/$/, `/${item.id}/`), { add_to_watchlist: opts.watch });
                if (!r.ok) throw new Error(r.data.error || 'Could not add the book.');
                return { href: r.data.id ? `/books/${r.data.id}/` : item.href };
            },
        },
    };

    // ---- state
    let kind = 'movie', K = KINDS.movie, step = 'find';
    let items = [], sel = -1, page = 0, pages = 1, total = 0, q = '', loading = false, busy = false, seq = 0;
    let pics = null, picsFor = null, pickWhat = 'posters';
    const missing = () => d['icon' + kind[0].toUpperCase() + kind.slice(1)];

    function setStatus(html, isHTML) {
        if (isHTML) status.innerHTML = html; else status.textContent = html;
    }
    const current = () => (sel >= 0 ? items[sel] : null);
    const canAdd = it => !!it && !(it.have && (it.watch || !watch.checked));

    function refreshButtons() {
        // Find shows a list, not one item, so there is nothing to add yet
        goBtn.disabled = busy || step === 'find' || !canAdd(current());
        backBtn.disabled = busy || step === 'find';
        body.setAttribute('aria-busy', busy ? 'true' : 'false');
    }
    function hasBackdrops() { return kind !== 'book'; }

    function showStep(s) {
        step = s;
        root.dataset.step = s; // CSS: Details is as tall as its content, Find and Pictures fill the sheet
        root.querySelectorAll('.el-add-step').forEach(el => { el.hidden = el.dataset.step !== s; });
        if (s === 'details') fitDesc();
        refreshButtons();
        // focus left on a control the step just hid moves to the new step's heading
        const head = s === 'details' ? $('elAddName') : s === 'pick' ? $('elAddPickHead') : null;
        const a = document.activeElement;
        if (head && (!a || !root.contains(a) || a.offsetParent === null)) head.focus({ preventScroll: true });
    }

    // "Read more" only when the clamp hides something; measured once the step is shown
    function fitDesc() {
        const desc = $('elAddDesc'), more = $('elAddMore');
        more.hidden = desc.hidden || !desc.classList.contains('is-clamped') || desc.scrollHeight <= desc.clientHeight + 1;
    }

    // ---- Find
    function rowFor(it, i) {
        const row = document.createElement('div');
        row.className = 'el-add-row';
        row.setAttribute('role', 'option');
        row.setAttribute('aria-selected', i === sel ? 'true' : 'false');
        row.tabIndex = i === sel || (sel < 0 && i === 0) ? 0 : -1;
        row.dataset.i = i;
        const img = document.createElement('img');
        img.className = 'el-add-thumb';
        img.alt = '';
        img.loading = 'lazy';
        img.decoding = 'async';
        img.width = 32; img.height = 48;
        const fallback = () => { img.src = missing(); img.classList.add('is-missing'); };
        if (it.thumb) { img.src = it.thumb; img.onerror = fallback; } else fallback();
        const t = document.createElement('span');
        t.className = 'el-add-row-title';
        t.textContent = it.title;
        const m = document.createElement('span');
        m.className = 'el-add-row-meta';
        m.textContent = [it.year, it.watch ? 'On your watchlist' : it.have ? 'In the library' : '', it.sub].filter(Boolean).join(' · ');
        row.append(img, t, m);
        return row;
    }

    function renderList(append) {
        if (!append) list.textContent = '';
        const from = append ? list.querySelectorAll('.el-add-row').length : 0;
        const frag = document.createDocumentFragment();
        for (let i = from; i < items.length; i++) frag.append(rowFor(items[i], i));
        list.append(frag);
        if (!items.length) {
            const p = document.createElement('p');
            p.className = 'el-add-note';
            p.textContent = q ? `No ${K.nouns} match “${q}”.` : `Type a name to search ${K.nouns}.`;
            list.append(p);
        }
    }

    function select(i, focus) {
        sel = i;
        list.querySelectorAll('.el-add-row').forEach(r => {
            const on = +r.dataset.i === i;
            r.setAttribute('aria-selected', on ? 'true' : 'false');
            r.tabIndex = on ? 0 : -1;
            if (on && focus) { r.focus({ preventScroll: true }); r.scrollIntoView({ block: 'nearest' }); }
        });
        const it = current();
        if (it) setStatus(`${it.title}${it.year ? ' (' + it.year + ')' : ''} selected`);
        refreshButtons();
    }

    async function search(more) {
        const text = query.value.trim();
        if (!more) {
            q = text; page = 0; pages = 1; total = 0; items = []; sel = -1; pics = null; picsFor = null;
            if (!q) { renderList(false); setStatus('Ready'); refreshButtons(); return; }
        }
        if (loading || page >= pages) return;
        loading = true;
        const mine = ++seq;
        const k = K;
        if (!more) { list.setAttribute('aria-busy', 'true'); }
        setStatus(more ? 'Loading more…' : 'Searching…');
        try {
            const r = await k.search(q, page + 1);
            if (mine !== seq || k !== K) return;
            page += 1; pages = r.pages; total = r.total;
            items = items.concat(r.items);
            renderList(more);
            setStatus(items.length ? `${plural(total, K.one, K.nouns)} found. Pick one to see it.` : `No ${K.nouns} found`);
        } catch (e) {
            if (mine !== seq) return;
            setStatus('Search failed. Check the connection and try again.');
        } finally {
            if (mine === seq) { loading = false; list.removeAttribute('aria-busy'); }
            refreshButtons();
        }
    }

    let typing;
    query.addEventListener('input', () => { clearTimeout(typing); typing = setTimeout(() => search(false), 350); });
    query.addEventListener('keydown', e => {
        if (e.key === 'Enter') { e.preventDefault(); clearTimeout(typing); if (query.value.trim() !== q) search(false); else if (items.length) select(Math.max(sel, 0), true); }
        // arrow keys move through the results; Enter on one opens it
        else if (e.key === 'ArrowDown' && items.length) { e.preventDefault(); select(Math.max(sel, 0), true); }
    });
    list.addEventListener('scroll', () => { if (list.scrollTop + list.clientHeight > list.scrollHeight - 200) search(true); });
    list.addEventListener('click', e => {
        const row = e.target.closest('.el-add-row');
        if (!row || busy) return;
        select(+row.dataset.i, false);
        toDetails(); // one tap opens it
    });
    list.addEventListener('keydown', e => {
        if (!items.length) return;
        if (e.key === 'ArrowDown') { e.preventDefault(); select(Math.min(items.length - 1, sel + 1), true); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); if (sel <= 0) query.focus(); else select(sel - 1, true); }
        else if (e.key === 'Enter' && sel >= 0) { e.preventDefault(); toDetails(); }
    });

    // ---- Details
    function setImg(img, src, fallbackSrc) {
        img.classList.remove('is-missing');
        img.onerror = () => { img.onerror = null; img.src = fallbackSrc; img.classList.add('is-missing'); };
        img.src = src || fallbackSrc;
        if (!src) img.classList.add('is-missing');
    }

    function renderDetails() {
        const it = current();
        if (!it) return;
        $('elAddName').textContent = it.title;
        $('elAddMeta').textContent = it.subtitle || '';
        $('elAddMeta').hidden = !it.subtitle;
        const facts = $('elAddFacts');
        facts.textContent = '';
        (it.rows || []).filter(([, v]) => v).forEach(([k, v]) => {
            const dt = document.createElement('dt'), dd = document.createElement('dd');
            dt.textContent = k; dd.textContent = v;
            facts.append(dt, dd);
        });
        facts.hidden = !facts.children.length;
        const have = $('elAddHave');
        have.hidden = !it.have;
        have.textContent = '';
        if (it.have) {
            have.append(it.watch ? 'On your watchlist. ' : 'Already in the library. ');
            if (it.href) {
                const a = document.createElement('a');
                a.href = it.href;
                a.textContent = `Open ${K.one}`;
                have.append(a);
            }
        }
        const desc = $('elAddDesc');
        // clamped to five lines, paragraph gaps closed up so the cut never lands on a blank line;
        // "Read more" puts back the whole text as written (fitDesc)
        desc.textContent = (it.overview || '').replace(/\s*\n\s*/g, '\n').trim();
        desc.hidden = !it.overview;
        desc.classList.add('is-clamped');
        setImg($('elAddPoster'), it.poster && it.poster.full, missing());
        $('elAddPosterBtn').disabled = !K.images || it.have;
        const bd = $('elAddBackdropBox');
        bd.hidden = !hasBackdrops();
        if (hasBackdrops()) {
            const bi = $('elAddBackdrop');
            bi.onerror = null;
            if (it.backdrop) bi.src = it.backdrop.full; else bi.removeAttribute('src'); // the frame keeps its 16:9 size
            bd.disabled = it.have;
        }
        $('elAddPics').hidden = !K.images;
        $('elAddPickPoster').disabled = $('elAddPickBackdrop').disabled = it.have;
        $('elAddAnimeRow').hidden = !K.anime;
        if (K.anime) $('elAddAnimeLabel').textContent = K.anime;
    }

    $('elAddMore').addEventListener('click', () => {
        const it = current();
        $('elAddDesc').textContent = it ? (it.overview || '').trim() : $('elAddDesc').textContent;
        $('elAddDesc').classList.remove('is-clamped');
        $('elAddMore').hidden = true;
        $('elAddDesc').focus({ preventScroll: true });
    });

    async function toDetails() {
        const it = current();
        if (!it || busy) return;
        if (anime) anime.checked = false;
        renderDetails();
        showStep('details');
        if (kind === 'game' && it.posterPending && !it.have) {
            it.posterPending = false;
            try {
                const p = await K.poster(it);
                if (p && !it.poster) { it.poster = p; if (current() === it) renderDetails(); }
            } catch (e) { /* keep the RAWG picture */ }
        }
        setStatus(it.have ? (it.watch ? 'Already on your watchlist.' : 'In the library; Add puts it on your watchlist.')
            : K.images ? `Add ${it.title} as it is, or change its pictures first.` : `Add ${it.title} to the library.`);
    }

    // ---- Pictures
    async function toPick(what) {
        const it = current();
        if (!it || busy || !K.images) return;
        pickWhat = what;
        $('elAddPickHead').textContent = what === 'posters' ? 'Posters' : 'Backdrops';
        grid.classList.toggle('is-wide', what === 'backdrops');
        showStep('pick');
        if (picsFor !== it) {
            grid.textContent = '';
            busy = true; refreshButtons();
            setStatus('Loading pictures…');
            try {
                pics = await K.images(it);
                picsFor = it;
            } catch (e) {
                pics = { posters: [], backdrops: [] }; picsFor = null;
                setStatus('Could not load pictures. Back keeps the current ones.');
            } finally { busy = false; }
        }
        renderGrid();
        refreshButtons();
    }

    function renderGrid() {
        const it = current();
        const arr = (pics && pics[pickWhat]) || [];
        const chosen = pickWhat === 'posters' ? it.poster : it.backdrop;
        grid.textContent = '';
        $('elAddPickHead').textContent = `${pickWhat === 'posters' ? 'Posters' : 'Backdrops'} (${arr.length})`;
        if (!arr.length) { noPics(); return; }
        const frag = document.createDocumentFragment();
        arr.forEach((x, i) => {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'el-add-tile';
            b.setAttribute('role', 'option');
            b.setAttribute('aria-selected', chosen && chosen.value === x.value ? 'true' : 'false');
            b.setAttribute('aria-label', `${pickWhat === 'posters' ? 'Poster' : 'Backdrop'} ${i + 1}`);
            b.dataset.i = i;
            const img = document.createElement('img');
            img.alt = ''; img.loading = 'lazy'; img.decoding = 'async';
            img.onerror = () => { // a dead link is not a choice
                b.remove();
                if (!grid.querySelector('.el-add-tile')) noPics(arr.length); // found, but none would load
            };
            img.src = x.thumb;
            b.append(img);
            frag.append(b);
        });
        grid.append(frag);
        setStatus(`Pick a ${pickWhat === 'posters' ? 'poster' : 'backdrop'} to use it, or Back to keep the current one.`);
    }

    function noPics(failed) {
        grid.textContent = '';
        $('elAddPickHead').textContent = pickWhat === 'posters' ? 'Posters' : 'Backdrops';
        const p = document.createElement('p');
        p.className = 'el-add-note';
        p.style.gridColumn = '1 / -1';
        const what = failed ? `None of the ${plural(failed, pickWhat.slice(0, -1), pickWhat)} would load.` : `No ${pickWhat} found.`;
        p.textContent = `${what} Back keeps the current one.`;
        grid.append(p);
        setStatus(what);
    }

    // leave the picker for Details, focus on what opened it
    function backToDetails(msg) {
        renderDetails();
        showStep('details');
        setStatus(msg);
        const opener = $(pickWhat === 'posters' ? 'elAddPickPoster' : 'elAddPickBackdrop');
        if (opener && !opener.disabled) opener.focus({ preventScroll: true });
    }

    grid.addEventListener('click', e => {
        const b = e.target.closest('.el-add-tile');
        if (!b || busy) return;
        const it = current(), x = pics[pickWhat][+b.dataset.i];
        if (pickWhat === 'posters') it.poster = { value: x.value, full: x.full }; else it.backdrop = { value: x.value, full: x.full };
        backToDetails(`${pickWhat === 'posters' ? 'Poster' : 'Backdrop'} ${+b.dataset.i + 1} chosen.`);
    });

    $('elAddPosterBtn').addEventListener('click', () => toPick('posters'));
    $('elAddBackdropBox').addEventListener('click', () => toPick('backdrops'));
    $('elAddPickPoster').addEventListener('click', () => toPick('posters'));
    $('elAddPickBackdrop').addEventListener('click', () => toPick('backdrops'));

    // ---- the button bar: Back goes one level out
    backBtn.addEventListener('click', () => {
        if (busy) return;
        if (step === 'pick') backToDetails(`${pickWhat === 'posters' ? 'Poster' : 'Backdrop'} unchanged.`);
        else if (step === 'details') {
            showStep('find');
            select(sel, true); // the one you came from stays marked and focused
            setStatus(`${plural(total, K.one, K.nouns)} found. Pick one to see it.`);
        }
    });
    watch.addEventListener('change', refreshButtons);

    goBtn.addEventListener('click', async () => {
        const it = current();
        if (!canAdd(it) || busy) return;
        busy = true; refreshButtons();
        setStatus(`Adding ${it.title}…`);
        try {
            const res = await K.add(it, { watch: watch.checked, anime: !!(anime && anime.checked && K.anime) });
            it.have = true;
            if (watch.checked) it.watch = true;
            if (res && res.href) it.href = res.href;
            const row = list.querySelector(`.el-add-row[data-i="${sel}"]`);
            if (row) row.replaceWith(rowFor(it, sel));
            renderDetails();
            if (step === 'find' || step === 'pick') showStep('details');
            const where = it.watch ? 'the library and your watchlist' : 'the library';
            const msg = res && res.later ? `${it.title} is still being added; it will appear in ${where} shortly.` : `Added ${it.title} to ${where}.`;
            setStatus(msg);
            if (typeof window.performSearch === 'function' && typeof window.getCurrentQuery === 'function' && window.getCurrentQuery()) {
                try { window.performSearch(window.getCurrentQuery(), window.getCurrentEndpoint && window.getCurrentEndpoint()); } catch (e) { /* the page's own search */ }
            }
        } catch (e) {
            setStatus(e.message || 'Something went wrong. Try again.');
        } finally {
            busy = false; refreshButtons();
        }
    });

    // ---- open / close
    let lastFocus = null;
    function open(k, initial) {
        kind = KINDS[k] ? k : 'movie';
        K = KINDS[kind];
        $('elAddTitle').textContent = `Add ${K.noun}`;
        $('elAddIcon').src = missing();
        goBtn.textContent = `Add ${K.noun}`;
        query.placeholder = K.ph;
        query.value = typeof initial === 'string' ? initial : '';
        watch.checked = true;
        q = null; items = []; sel = -1; busy = false; pics = null; picsFor = null;
        lastFocus = document.activeElement;
        root.hidden = false;
        document.body.classList.add('el-dlg-open');
        showStep('find');
        search(false);
        // a phone keyboard would cover the list when a query came with the call
        if (!query.value || !matchMedia('(pointer: coarse)').matches) query.focus({ preventScroll: true });
    }
    function close() {
        if (root.hidden) return;
        root.hidden = true;
        seq++;
        loading = false;
        document.body.classList.remove('el-dlg-open');
        if (lastFocus && lastFocus.focus) lastFocus.focus({ preventScroll: true });
    }
    root.querySelector('[data-add-close]').addEventListener('click', close);
    root.addEventListener('click', e => { if (e.target === root && !busy) close(); });
    document.addEventListener('keydown', e => {
        if (root.hidden) return;
        if (e.key === 'Escape') { e.preventDefault(); close(); return; }
        if (e.key !== 'Tab') return;
        const f = [...root.querySelectorAll('button, [href], input, [tabindex]:not([tabindex="-1"])')]
            .filter(el => !el.disabled && el.offsetParent !== null);
        if (!f.length) return;
        if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
        else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
    });

    window.elAddOpen = open;
    window.openModal = qs => open('movie', qs);
    window.openTVShowModal = qs => open('tv', qs);
    window.openGameModal = qs => open('game', qs);
    window.openBookModal = qs => open('book', qs);
})();
