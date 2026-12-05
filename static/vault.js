/* Credential vault: show or copy a password after giving a reason. The password stays on screen 30 seconds. */
(function () {
  'use strict';
  document.querySelectorAll('form.vault-reveal').forEach((form) => {
    const out = form.querySelector('.vault-out');
    const msg = form.querySelector('.vault-msg');
    let timer = null;
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const action = (e.submitter && e.submitter.value) || 'VIEW';
      const data = new FormData(form);
      data.set('action', action);
      msg.textContent = '';
      let res, body;
      try {
        res = await fetch(form.getAttribute('action'), { method: 'POST', body: data, credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' } });
        body = await res.json();
      } catch (err) { msg.textContent = 'Could not reach the server.'; return; }
      if (!res.ok) { msg.textContent = body.error || 'Refused.'; return; }
      clearTimeout(timer);
      if (action === 'COPY') {
        try { await navigator.clipboard.writeText(body.password); msg.textContent = 'Copied — clipboard cleared in 30 s.'; }
        catch (err) { out.textContent = body.password; out.hidden = false; msg.textContent = 'Copy blocked by the browser; shown instead.'; }
      } else {
        out.textContent = body.password;
        out.hidden = false;
      }
      body.password = '';
      timer = setTimeout(() => {
        out.textContent = ''; out.hidden = true; msg.textContent = '';
        if (action === 'COPY' && navigator.clipboard) navigator.clipboard.writeText('').catch(() => {});
      }, (body.seconds || 30) * 1000);
    });
  });
})();
