/* Win98 replacements for the browser's alert() and confirm() (issue #15). Loaded on every page
   by components/base.html; styles are .el-toast / .el-ask in static/css/el/components.css.

   elToast(text, {kind: 'error'})          a note at the bottom of the screen that goes away by
                                           itself; errors stay longer and are announced at once.
   elConfirm(text, {title, ok, cancel, danger}) -> Promise<boolean>
                                           the Win98 dialog (.el-dlg). Escape, the X and a tap on
                                           the dimmed page answer no. danger makes Cancel the
                                           default button, so Enter does not delete anything.
   elConfirmSubmit(button, text, opts)     for <button type=submit onclick="return ...">: asks,
                                           then submits the form with that button.
   elWatchlist(button, {url, id, add, labels, onState}) -> Promise<boolean>
                                           flips a watchlist button at once and puts it back if
                                           the server says no. */
(function () {
    'use strict';
    if (window.elToast) return;

    const ready = fn => (document.body ? fn() : document.addEventListener('DOMContentLoaded', fn));

    /* ---- toast ---- */
    let toast, toastText, toastTimer = 0;
    function buildToast() {
        toast = document.createElement('div');
        toast.className = 'window el-toast';
        toast.hidden = true;
        toast.innerHTML = '<div class="el-toast-body"><span class="el-toast-icon" aria-hidden="true"></span>' +
            '<p class="el-toast-text" role="status" aria-live="polite"></p></div>';
        toastText = toast.querySelector('.el-toast-text');
        toast.addEventListener('click', hideToast);
        document.body.appendChild(toast);
    }
    function hideToast() {
        clearTimeout(toastTimer);
        if (toast) toast.hidden = true;
    }
    ready(buildToast);  // the live region exists before anything is said into it

    window.elToast = function (text, opts = {}) {
        if (!toast) buildToast();
        const error = opts.kind === 'error';
        toast.classList.toggle('is-error', error);
        toastText.setAttribute('role', error ? 'alert' : 'status');
        toastText.setAttribute('aria-live', error ? 'assertive' : 'polite');
        toastText.textContent = '';
        toast.hidden = false;
        // a new text node, even when the words repeat, so screen readers say it again
        requestAnimationFrame(() => { toastText.textContent = String(text); });
        clearTimeout(toastTimer);
        toastTimer = setTimeout(hideToast, error ? 6000 : 3000);
    };

    /* ---- confirm ---- */
    let ask, askTitle, askText, askOk, askCancel, answer = null, opener = null, lockedBody = false;
    function buildAsk() {
        ask = document.createElement('div');
        ask.className = 'el-dlg-backdrop el-ask';
        ask.hidden = true;
        ask.innerHTML =
            '<div class="window el-dlg" role="alertdialog" aria-modal="true" aria-labelledby="elAskTitle" aria-describedby="elAskText">' +
            '<div class="title-bar"><div class="title-bar-text" id="elAskTitle"></div>' +
            '<div class="title-bar-controls"><button type="button" aria-label="Close" data-no></button></div></div>' +
            '<div class="window-body el-dlg-body"><p class="el-ask-text" id="elAskText"></p></div>' +
            '<div class="el-dlg-foot"><button type="button" class="el-dlg-btn el-dlg-btn-primary" data-yes></button>' +
            '<button type="button" class="el-dlg-btn" data-no></button></div></div>';
        askTitle = ask.querySelector('#elAskTitle');
        askText = ask.querySelector('#elAskText');
        askOk = ask.querySelector('[data-yes]');
        askCancel = ask.querySelector('.el-dlg-foot [data-no]');
        ask.addEventListener('click', e => {
            if (e.target === ask || e.target.closest('[data-no]')) finish(false);
            else if (e.target.closest('[data-yes]')) finish(true);
        });
        ask.addEventListener('keydown', e => {
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(false); return; }
            if (e.key !== 'Tab') return;
            const f = [askOk, askCancel];  // the X stays out of the tab order, as in Win98
            const i = f.indexOf(document.activeElement);
            e.preventDefault();
            f[(i + (e.shiftKey ? f.length - 1 : 1)) % f.length].focus();
        });
        document.body.appendChild(ask);
    }
    function finish(value) {
        if (!answer) return;
        const done = answer;
        answer = null;
        ask.hidden = true;
        if (lockedBody) document.body.classList.remove('el-dlg-open');
        if (opener && document.contains(opener)) opener.focus({ preventScroll: true });
        opener = null;
        done(value);
    }

    window.elConfirm = function (text, opts = {}) {
        if (!ask) buildAsk();
        if (answer) finish(false);  // a second question replaces the first, which counts as no
        askTitle.textContent = opts.title || 'Entertainment List';
        askText.textContent = String(text);
        askOk.textContent = opts.ok || 'OK';
        askCancel.textContent = opts.cancel || 'Cancel';
        // the default button (bold ring, Enter) is the one with the focus: Cancel when it is risky
        askOk.classList.toggle('el-dlg-btn-primary', !opts.danger);
        askCancel.classList.toggle('el-dlg-btn-primary', !!opts.danger);
        opener = document.activeElement;
        lockedBody = !document.body.classList.contains('el-dlg-open');
        document.body.classList.add('el-dlg-open');
        ask.hidden = false;
        (opts.danger ? askCancel : askOk).focus();
        return new Promise(resolve => { answer = resolve; });
    };

    window.elConfirmSubmit = function (button, text, opts) {
        window.elConfirm(text, opts).then(ok => {
            if (ok && button.form) button.form.requestSubmit(button);
        });
        return false;
    };

    /* ---- watchlist button ---- */
    const csrf = () => {
        const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]*)/);
        return m ? decodeURIComponent(m[1]) : '';
    };
    window.elWatchlist = function (button, { url, id, add, labels, onState } = {}) {
        if (!button || button.getAttribute('aria-busy') === 'true') return Promise.resolve(false);
        const text = labels || { on: 'Remove from Watchlist', off: 'Add to Watchlist' };
        const show = inList => {
            button.textContent = inList ? text.on : text.off;
            if (onState) onState(inList);
        };
        show(add);  // the answer we expect; undone below if it does not come
        button.setAttribute('aria-busy', 'true');
        return fetch(url, {
            method: add ? 'POST' : 'DELETE',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
            body: JSON.stringify({ id }),
        }).then(async response => {
            if (!response.ok) {
                const data = await response.json().catch(() => ({}));
                throw new Error(data.error || data.message || '');
            }
            window.elToast(add ? 'Added to your watchlist' : 'Removed from your watchlist');
            return true;
        }).catch(error => {
            show(!add);
            const why = error && error.message && error.message !== 'Failed to fetch' ? `: ${error.message}` : '';
            window.elToast(`Could not ${add ? 'add to' : 'remove from'} your watchlist${why}`, { kind: 'error' });
            return false;
        }).finally(() => button.removeAttribute('aria-busy'));
    };
})();
