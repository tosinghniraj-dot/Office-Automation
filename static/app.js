/* Pro Dashboard UI — shared page behaviour: sidebar toggle, dark mode, Ctrl+K search, toasts, status pill, drop zones, remembered fields, filter chips, busy buttons. */
(function () {
  'use strict';
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } },
  };

  // Sidebar on small screens
  const side = $('#rsSidebar'), burger = $('#rsBurger'), backdrop = $('#rsBackdrop');
  if (side && burger) {
    burger.addEventListener('click', () => side.classList.toggle('open'));
    if (backdrop) backdrop.addEventListener('click', () => side.classList.remove('open'));
  }

  // Dark / light mode
  const themeBtn = $('#rsTheme');
  function paintThemeIcon() {
    if (!themeBtn) return;
    const dark = document.documentElement.getAttribute('data-bs-theme') === 'dark';
    themeBtn.innerHTML = dark ? '<i class="bi bi-sun"></i>' : '<i class="bi bi-moon-stars"></i>';
  }
  if (themeBtn) {
    paintThemeIcon();
    themeBtn.addEventListener('click', () => {
      const next = document.documentElement.getAttribute('data-bs-theme') === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-bs-theme', next);
      store.set('rs-theme', next);
      paintThemeIcon();
    });
  }

  // Ctrl+K / "/" focuses search
  const search = $('#rsSearch');
  document.addEventListener('keydown', (e) => {
    if (!search) return;
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target || {}).tagName || '') || (e.target || {}).isContentEditable;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); search.focus(); search.select(); }
    else if (e.key === '/' && !typing) { e.preventDefault(); search.focus(); }
  });

  // Toasts: close button; info / success fade after a while, warnings and errors stay
  $$('.rs-toast .x').forEach((b) => b.addEventListener('click', () => b.parentElement.remove()));
  // [data-print] buttons print the page (reports)
  $$('[data-print]').forEach((b) => b.addEventListener('click', () => window.print()));
  // <select data-autosubmit> submits its form when changed (staff pickers)
  $$('select[data-autosubmit]').forEach((s) => s.addEventListener('change', () => s.form.submit()));
  // data-confirm="question" on a form or a submit button asks before submitting (no inline script under the CSP)
  $$('form[data-confirm]').forEach((f) => f.addEventListener('submit', (e) => { if (!window.confirm(f.dataset.confirm)) e.preventDefault(); }));
  $$('button[data-confirm]').forEach((b) => b.addEventListener('click', (e) => { if (!window.confirm(b.dataset.confirm)) e.preventDefault(); }));
  $$('.rs-toast').forEach((t) => {
    if (t.dataset.keep === '1') return;
    setTimeout(() => { t.style.transition = 'opacity .4s'; t.style.opacity = '0'; setTimeout(() => t.remove(), 450); }, 6000);
  });

  // Connection status pill: <a id="rsStatus" class="rs-pill wait" data-url="/api/health" data-name="Tally">
  // The endpoint answers JSON {success: bool, label?: str}; the result is cached for a minute per tab.
  const pill = $('#rsStatus');
  function showStatus(ok, text) {
    if (!pill) return;
    pill.classList.remove('wait', 'ok', 'off');
    pill.classList.add(ok ? 'ok' : 'off');
    $('.txt', pill).textContent = text;
  }
  if (pill && pill.dataset.url) {
    const name = pill.dataset.name || 'Service';
    let cached = null;
    try { cached = JSON.parse(sessionStorage.getItem('rs-status') || 'null'); } catch (e) { cached = null; }
    if (cached && Date.now() - cached.at < 60000) {
      showStatus(cached.ok, cached.text);
    } else {
      fetch(pill.dataset.url, { method: pill.dataset.method || 'GET' })
        .then((r) => r.json())
        .then((d) => {
          const ok = !!d.success;
          const text = ok ? name + (d.label ? ' · ' + d.label : ' connected') : name + ' not connected';
          showStatus(ok, text);
          try { sessionStorage.setItem('rs-status', JSON.stringify({ ok, text, at: Date.now() })); } catch (e) {}
        })
        .catch(() => showStatus(false, name + ' not connected'));
    }
  }

  // File inputs become drop zones
  function fmtSize(n) { return n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB'; }
  $$('input[type=file]:not([data-plain])').forEach((input) => {
    if (input.closest('.rs-drop')) return;
    const zone = document.createElement('div');
    zone.className = 'rs-drop';
    const many = input.multiple;
    const accept = (input.getAttribute('accept') || '').replace(/\./g, '').toUpperCase().split(',').filter(Boolean).join(', ');
    zone.innerHTML = '<div class="ic"><i class="bi bi-cloud-arrow-up"></i></div>' +
      '<div class="t">' + (many ? 'Drop the files here' : 'Drop the file here') + ' or <span class="text-primary">browse</span></div>' +
      '<div class="d">' + (accept || 'PDF, Excel, CSV') + '</div><div class="files"></div>';
    input.parentNode.insertBefore(zone, input);
    zone.appendChild(input);
    input.classList.remove('form-control');
    const list = $('.files', zone);
    const paint = () => {
      list.innerHTML = '';
      Array.from(input.files || []).slice(0, 30).forEach((f) => {
        const c = document.createElement('span');
        c.className = 'rs-chip chip-blue';
        c.textContent = f.name + ' · ' + fmtSize(f.size);
        list.appendChild(c);
      });
      if ((input.files || []).length > 30) {
        const c = document.createElement('span');
        c.className = 'rs-chip chip-grey';
        c.textContent = '+' + (input.files.length - 30) + ' more';
        list.appendChild(c);
      }
    };
    input.addEventListener('change', paint);
    ['dragenter', 'dragover'].forEach((ev) => zone.addEventListener(ev, () => zone.classList.add('over')));
    ['dragleave', 'drop'].forEach((ev) => zone.addEventListener(ev, () => zone.classList.remove('over')));
  });

  // Remembered entries (client name, Tally host...) for fields marked data-remember
  $$('[data-remember]').forEach((el) => {
    const key = 'rs-remember-' + el.dataset.remember;
    if (!el.value) { const v = store.get(key); if (v) el.value = v; }
    const form = el.form;
    if (form) form.addEventListener('submit', () => { if (el.value) store.set(key, el.value); });
  });

  // Filter chips: <button class="rs-filter" data-filter="bank" data-target="#tbl"> rows carry data-tags="bank diff"
  $$('[data-filter-group]').forEach((group) => {
    const target = $(group.dataset.filterGroup);
    if (!target) return;
    $$('.rs-filter', group).forEach((btn) => btn.addEventListener('click', () => {
      $$('.rs-filter', group).forEach((b) => { b.classList.remove('on'); b.setAttribute('aria-pressed', 'false'); });
      btn.classList.add('on');
      btn.setAttribute('aria-pressed', 'true');
      const f = btn.dataset.filter;
      $$('[data-tags]', target).forEach((row) => {
        row.style.display = !f || (' ' + row.dataset.tags + ' ').includes(' ' + f + ' ') ? '' : 'none';
      });
    }));
  });

  // Buttons that should show they are working once their form is sent
  $$('form[data-busy]').forEach((form) => form.addEventListener('submit', () => {
    const b = $('button[type=submit], button:not([type])', form);
    if (b && !b.disabled) {
      b.disabled = true;
      b.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>' + (form.dataset.busy || 'Working…');
    }
  }));
})();
