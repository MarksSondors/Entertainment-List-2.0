/**
 * Watchlist button on the TV show page. It flips at once and flips back if the server says no
 * (elWatchlist, static/js/el-notify.js). The button carries data-tvshow-id.
 */
function tvWatchlistButton() {
    return document.querySelector('button[data-tvshow-id]');
}

function setTvWatchlist(add) {
    const button = tvWatchlistButton();
    const tvShowId = button && button.getAttribute('data-tvshow-id');
    if (!tvShowId) {
        elToast('Could not find this show. Refresh the page and try again.', { kind: 'error' });
        return;
    }
    elWatchlist(button, {
        url: '/tvshows/watchlist/', id: tvShowId, add,
        onState: inList => button.setAttribute('onclick', inList ? 'removeFromWatchlist()' : 'addToWatchlist()'),
    });
}

function addToWatchlist() { setTvWatchlist(true); }

function removeFromWatchlist() { setTvWatchlist(false); }

/**
 * Get CSRF token from cookie for secure requests
 */
function getCookie(name) {
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
        const cookies = document.cookie.split(';');
        for (let i = 0; i < cookies.length; i++) {
            const cookie = cookies[i].trim();
            if (cookie.substring(0, name.length + 1) === (name + '=')) {
                cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
                break;
            }
        }
    }
    return cookieValue;
}