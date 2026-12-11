/* Settings page (custom_auth/templates/settings_page.html): push on this device, Copy for the
   API key, and the admin broadcast form. Messages go through elToast (js/el-notify.js); the
   push state is a word in #subscription-status, coloured by its data-state. */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const toast = (text, error) => window.elToast(text, error ? { kind: 'error' } : {});

  function csrfToken() {
    const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }

  // ---- push notifications on this device ----
  const subscribeBtn = $('subscribe-btn');
  const unsubscribeBtn = $('unsubscribe-btn');
  const testBtn = $('test-notification-btn');      // staff only
  const state = $('subscription-status');
  const hint = $('permission-status');
  const push = window.pushNotificationManager;

  function show(kind, word, text) {
    state.dataset.state = kind;
    state.textContent = word;
    hint.textContent = text || '';
  }

  async function refresh() {
    try {
      const on = await push.isSubscribed();
      const permission = Notification.permission;
      subscribeBtn.hidden = on;
      unsubscribeBtn.hidden = !on;
      unsubscribeBtn.disabled = !on;
      if (testBtn) { testBtn.hidden = !on; testBtn.disabled = !on; }
      if (on) {
        show('on', 'On', 'This device gets the notifications ticked below.');
      } else if (permission === 'denied') {
        subscribeBtn.disabled = true;
        show('blocked', 'Blocked', 'Notifications are blocked for this site. Allow them in the browser settings, then reload.');
      } else {
        subscribeBtn.disabled = false;
        show('off', 'Off', 'Turn on to get the notifications ticked below on this device.');
      }
    } catch (e) {
      console.error('Push status', e);
      show('error', 'Unknown', 'Could not check this device.');
    }
  }

  async function setup() {
    if (!push || !push.isSupported) {
      show('error', 'Not supported', 'This browser cannot receive push notifications.');
      return;
    }
    try {
      await push.initialize();
    } catch (e) {
      console.error('Push setup', e);
      show('error', 'Unknown', 'Could not start notifications: ' + e.message);
      return;
    }
    await refresh();
  }

  subscribeBtn.addEventListener('click', async () => {
    subscribeBtn.disabled = true;
    subscribeBtn.textContent = 'Turning on…';
    try {
      await push.subscribe();
      localStorage.removeItem('notificationAlertDismissed');
      toast('Notifications are on for this device');
    } catch (e) {
      console.error('Subscribe', e);
      toast('Could not turn notifications on: ' + e.message, true);
    }
    subscribeBtn.textContent = 'Turn on';
    await refresh();
  });

  unsubscribeBtn.addEventListener('click', async () => {
    if (!await window.elConfirm('Stop push notifications on this device?',
                                { title: 'Notifications', ok: 'Turn off', danger: true })) return;
    unsubscribeBtn.disabled = true;
    unsubscribeBtn.textContent = 'Turning off…';
    try {
      await push.unsubscribe();
      toast('Notifications are off for this device');
    } catch (e) {
      console.error('Unsubscribe', e);
      toast('Could not turn notifications off: ' + e.message, true);
    }
    unsubscribeBtn.textContent = 'Turn off';
    await refresh();
  });

  if (testBtn) {
    testBtn.addEventListener('click', async () => {
      testBtn.disabled = true;
      testBtn.textContent = 'Sending…';
      try {
        const r = await fetch('/api/notifications/test/', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
          credentials: 'same-origin',
          body: JSON.stringify({ type: 'movie' }),
        });
        const data = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(data.detail || data.error || `HTTP ${r.status}`);
        const sent = data.result?.success || 0;
        const failed = data.result?.failed || 0;
        if (sent) toast(`Test sent to ${sent} device${sent === 1 ? '' : 's'}`);
        else if (failed) toast(`The test failed on ${failed} device${failed === 1 ? '' : 's'}`, true);
        else toast('No device is subscribed', true);
      } catch (e) {
        toast('Could not send the test: ' + e.message, true);
      } finally {
        testBtn.disabled = false;
        testBtn.textContent = 'Send test';
      }
    });
  }

  setup();

  // ---- API key ----
  $('copy-api-key').addEventListener('click', async () => {
    const field = $('api_key');
    field.select();
    field.setSelectionRange(0, field.value.length);
    try {
      await navigator.clipboard.writeText(field.value);
    } catch (e) {
      if (!document.execCommand('copy')) { toast('Could not copy. The key is selected; copy it by hand.', true); return; }
    }
    toast('API key copied');
  });

  // ---- broadcast (staff) ----
  // Posts to this page; the reply is the redirected settings page, whose message carries the count.
  const broadcast = $('broadcast-form');
  if (broadcast) {
    broadcast.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!await window.elConfirm('Send this notification to ALL users?',
                                  { title: 'Broadcast', ok: 'Send', danger: true })) return;
      const btn = $('broadcast-submit-btn');
      const label = btn.textContent;
      btn.disabled = true;
      btn.textContent = 'Sending…';
      try {
        const r = await fetch(window.location.href, { method: 'POST', body: new FormData(broadcast), credentials: 'same-origin' });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const doc = new DOMParser().parseFromString(await r.text(), 'text/html');
        const said = doc.querySelector('.el-set-alert .el-alert-text');   // the view's one message
        if (said && !said.classList.contains('broadcast-success-message')) throw new Error(said.textContent.trim());
        toast(said ? said.textContent.trim() : 'Broadcast sent');
        broadcast.reset();
      } catch (err) {
        console.error('Broadcast', err);
        toast('Could not send the broadcast: ' + err.message, true);
      } finally {
        btn.disabled = false;
        btn.textContent = label;
      }
    });
  }
})();
