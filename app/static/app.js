// VIE Scraper : petites améliorations de l'interface, tout fonctionne aussi sans JavaScript.
(() => {
  const csrf = document.querySelector('meta[name="csrf"]')?.content;
  const view = new URLSearchParams(location.search).get('status') || '';
  const LABEL = { saved: 'Ajoutée aux favoris', applied: 'Marquée « postulé »', hidden: 'Offre masquée', new: 'Remise à traiter' };

  // ── Bascule de thème clair / sombre ──
  const themeBtn = document.querySelector('[data-theme-toggle]');
  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      const root = document.documentElement;
      const sysDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
      const current = root.dataset.theme || (sysDark ? 'dark' : 'light');
      const next = current === 'dark' ? 'light' : 'dark';
      root.dataset.theme = next;
      try { localStorage.setItem('vw-theme', next); } catch { /* privé */ }
    });
  }

  // ── Message temporaire en bas de l'écran, avec un bouton facultatif (« Annuler ») ──
  let toastEl, toastTimer;
  function toast(text, action) {
    if (!toastEl) {
      toastEl = document.createElement('div');
      toastEl.className = 'toast';
      toastEl.setAttribute('role', 'status');
      document.body.append(toastEl);
    }
    const hide = () => toastEl.classList.remove('show');
    toastEl.replaceChildren(Object.assign(document.createElement('span'), { textContent: text }));
    if (action) {
      const b = Object.assign(document.createElement('button'), { type: 'button', textContent: action.label });
      b.addEventListener('click', () => { hide(); action.run(); });
      toastEl.append(b);
    }
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(hide, action ? 5000 : 3500);
  }

  async function setStatus(uid, status) {
    const r = await fetch('/api/status', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF': csrf },
      body: JSON.stringify({ uid, status }),
    });
    if (r.status === 403) throw new Error('Session expirée : recharge la page.');
    if (!r.ok) throw new Error("Impossible d'enregistrer, réessaie.");
  }

  function paint(scope, status) {
    scope.dataset.current = status;
    scope.querySelectorAll('[data-status]').forEach(b => {
      const on = b.dataset.status === status;
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', on);
    });
    if (scope.classList.contains('card')) scope.className = scope.className.replace(/status-\w+/, 'status-' + status);
  }

  function syncFollow() {
    document.querySelectorAll('[data-section]').forEach(sec => {
      const name = sec.dataset.section;
      const n = [...sec.children].filter(c => !c.hidden && !c.classList.contains('leaving')).length;
      sec.classList.toggle('has-cards', n > 0);
      document.querySelectorAll(`[data-count="${name}"]`).forEach(el => { el.textContent = String(n); });
      const empty = document.querySelector(`[data-empty="${name}"]`);
      if (empty) empty.hidden = n > 0;
    });
  }

  // Une carte change de statut : elle reste, change de section (page Suivi) ou quitte la liste
  function place(card, status, before, undoing) {
    const section = document.querySelector(`[data-section="${status}"]`);
    const onFollow = !!document.querySelector('[data-section]');
    if (onFollow && section) {
      section.prepend(card);
      syncFollow();
      return;
    }
    const leaves = onFollow ||
      (status === 'hidden' && view !== 'hidden' && view !== 'all') ||
      (view && view !== 'all' && view !== status);
    if (!leaves) return;
    card.classList.add('leaving');
    if (onFollow) syncFollow();
    setTimeout(() => { card.hidden = true; card.classList.remove('leaving'); if (onFollow) syncFollow(); }, 220);
    if (undoing) return;
    toast(LABEL[status] || 'Enregistré', {
      label: 'Annuler',
      run: async () => {
        try {
          await setStatus(card.dataset.uid, before);
          card.hidden = false;
          card.classList.remove('leaving');
          paint(card, before);
          const back = document.querySelector(`[data-section="${before}"]`);
          if (back) back.prepend(card);
          if (onFollow) syncFollow();
        } catch (err) { toast(err.message); }
      },
    });
  }

  // Boutons favori / postulé / masquer (cartes et page de détail) : sans recharger la page.
  // Retoucher un statut actif le retire.
  document.addEventListener('click', async (e) => {
    const btn = e.target.closest('button[data-status]');
    const scope = btn?.closest('[data-uid]');
    if (!scope) return;
    e.preventDefault();
    const before = scope.dataset.current || 'new';
    const status = btn.classList.contains('on') ? 'new' : btn.dataset.status;
    btn.disabled = true;
    try {
      await setStatus(scope.dataset.uid, status);
      paint(scope, status);
      // Nouvelle candidature (ou annulée) : la page recharge pour afficher (ou retirer) l'étape et le rappel
      const tracked = document.querySelector('[data-section]') || !scope.classList.contains('card');
      if (tracked && (status === 'applied' || before === 'applied')) { location.reload(); return; }
      if (scope.classList.contains('card')) place(scope, status, before);
      else toast(LABEL[status] || 'Enregistré');
    } catch (err) {
      toast(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  // Notes de la page de détail : enregistrées sur place + Ctrl/Cmd+Entrée
  document.querySelectorAll('form.note textarea').forEach(ta => {
    const out = ta.closest('form.note')?.querySelector('.saved');
    ta.addEventListener('input', () => {
      if (out) { out.textContent = 'Modifié…'; out.classList.remove('okc'); }
    });
    ta.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        ta.closest('form.note')?.requestSubmit();
      }
    });
  });

  document.addEventListener('submit', async (e) => {
    const form = e.target.closest('form.note[action$="/note"]');
    if (!form) return;
    e.preventDefault();
    const out = form.querySelector('.saved');
    try {
      const r = await fetch(form.action, { method: 'POST', body: new FormData(form), headers: { Accept: 'application/json' } });
      if (r.status === 403) throw new Error('Session expirée : recharge la page.');
      if (!r.ok) throw new Error("Impossible d'enregistrer, réessaie.");
      if (out) { out.textContent = '✓ Enregistré'; out.classList.add('okc'); }
      setTimeout(() => { if (out && out.textContent === '✓ Enregistré') out.textContent = ''; }, 2500);
    } catch (err) { toast(err.message); }
  });

  // Sur mobile, replie la barre de filtres par défaut pour afficher les offres dès l'ouverture
  const fd = document.querySelector('details.filter-disclosure');
  if (fd && window.matchMedia('(max-width: 640px)').matches) fd.open = false;

  // Filtres : appliqués dès qu'on change un menu ou la case
  document.addEventListener('change', (e) => {
    const el = e.target;
    const id = el.getAttribute?.('form');
    if (el.closest?.('form[data-autosubmit]')) { el.closest('form').requestSubmit(); return; }
    if (id && el.matches('select, input[type="checkbox"]')) document.getElementById(id)?.requestSubmit();
  });

  // « ← Retour » : revient à la liste telle qu'on l'a laissée (filtres, position)
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[data-back]');
    if (!a) return;
    try {
      if (history.length > 1 && document.referrer && new URL(document.referrer).origin === location.origin) {
        e.preventDefault();
        history.back();
      }
    } catch { /* lien normal */ }
  });

  // Longue description : repliée, avec « Afficher toute la description »
  document.querySelectorAll('.desc').forEach(d => {
    if (d.scrollHeight < 640) return;
    d.classList.add('clamped');
    const b = Object.assign(document.createElement('button'), {
      type: 'button', className: 'btn small more-desc', textContent: 'Afficher toute la description',
    });
    b.addEventListener('click', () => { d.classList.remove('clamped'); b.remove(); });
    d.after(b);
  });

  // Raccourcis clavier discrets sur la liste d'offres (j/k naviguer, o/Entrée ouvrir, s/a/x statuts)
  let focusedIdx = -1;
  document.addEventListener('keydown', (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.target.closest('input, textarea, select, button, [contenteditable]')) return;
    const cards = [...document.querySelectorAll('.card:not([hidden])')];
    if (!cards.length) return;
    if (e.key === 'j' || e.key === 'k') {
      e.preventDefault();
      cards.forEach(c => c.classList.remove('kb-focus'));
      focusedIdx = e.key === 'j' ? Math.min(cards.length - 1, focusedIdx + 1) : Math.max(0, focusedIdx - 1);
      const c = cards[focusedIdx];
      c.classList.add('kb-focus');
      c.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    } else if (focusedIdx >= 0 && focusedIdx < cards.length) {
      const c = cards[focusedIdx];
      if (e.key === 'o' || e.key === 'Enter') {
        const link = c.querySelector('a.title');
        if (link) { e.preventDefault(); link.click(); }
      } else if (e.key === 's') {
        e.preventDefault(); c.querySelector('button[data-status="saved"]')?.click();
      } else if (e.key === 'a') {
        e.preventDefault(); c.querySelector('button[data-status="applied"]')?.click();
      } else if (e.key === 'x') {
        e.preventDefault(); c.querySelector('button[data-status="hidden"]')?.click();
      }
    }
  });

  // Scan en cours : on suit son avancement, puis on propose d'afficher les nouvelles offres
  const box = document.querySelector('[data-scan][data-running="1"]');
  if (box) {
    const timer = setInterval(async () => {
      let s;
      try { s = await (await fetch('/api/scan', { cache: 'no-store' })).json(); } catch { return; }
      const text = box.querySelector('.scan-text') || box;
      if (s.running) {
        text.textContent = 'Recherche de nouvelles offres…' + (s.source ? ` (${s.source})` : '');
        return;
      }
      clearInterval(timer);
      if (box.dataset.reload) { location.reload(); return; }
      const n = s.new || 0;
      text.replaceChildren(`Scan terminé : ${n ? n + ' nouvelle' + (n > 1 ? 's' : '') + ' offre' + (n > 1 ? 's' : '') : 'aucune nouvelle offre'} · `);
      text.append(Object.assign(document.createElement('a'), { href: location.pathname + location.search, textContent: 'Afficher' }));
      document.querySelectorAll('form[action="/scan"] button').forEach(b => { b.disabled = false; });
      document.querySelectorAll('.i.spin').forEach(i => i.classList.remove('spin'));
      const dot = box.querySelector('.status-dot');
      if (dot) { dot.classList.remove('running'); dot.classList.add('ok'); }
    }, 10000);
  }

  // Réglages : détecter automatiquement le Chat ID Telegram via getUpdates
  const tgBtn = document.querySelector('[data-tg-detect]');
  if (tgBtn) {
    tgBtn.addEventListener('click', async () => {
      const tokenEl = document.getElementById('telegram_token');
      const chatEl = document.getElementById('telegram_chat_id');
      const statusEl = document.querySelector('[data-tg-status]');
      tgBtn.disabled = true;
      if (statusEl) statusEl.textContent = 'Recherche en cours…';
      try {
        const r = await fetch('/api/telegram-detect', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRF': csrf },
          body: JSON.stringify({ token: tokenEl?.value || '' }),
        });
        const data = await r.json();
        if (!r.ok || !data.ok) {
          throw new Error(data.error || 'Impossible de contacter Telegram.');
        }
        const chats = data.chats || [];
        if (!chats.length) {
          if (statusEl) statusEl.textContent = 'Aucun message trouvé : envoie /start à ton bot sur Telegram puis réessaie.';
        } else {
          if (chatEl) chatEl.value = chats[0].id;
          const who = chats[0].name ? ` (${chats[0].name})` : '';
          if (statusEl) statusEl.textContent = `Chat ID détecté : ${chats[0].id}${who} — clique sur Enregistrer.`;
        }
      } catch (err) {
        if (statusEl) statusEl.textContent = err.message;
      } finally {
        tgBtn.disabled = false;
      }
    });
  }

  // Réglages : adapter l'aide, le placeholder et les champs HTML selon le type de source personnalisé
  const kindSel = document.querySelector('[data-source-kind]');
  if (kindSel) {
    const syncKind = () => {
      const opt = kindSel.selectedOptions[0];
      const lbl = document.querySelector('[data-target-label]');
      const inp = document.querySelector('[data-target-input]');
      if (lbl && opt?.dataset.hint) lbl.textContent = opt.dataset.hint;
      if (inp && opt?.dataset.placeholder) inp.placeholder = opt.dataset.placeholder;
      const isHtml = kindSel.value === 'html';
      document.querySelectorAll('.html-only').forEach(el => { el.hidden = !isHtml; });
    };
    kindSel.addEventListener('change', syncKind);
    syncKind();
  }

  // Réglages / Setup : compteur en direct et bouton « Tout cocher / Tout décocher » par catégorie métier
  document.querySelectorAll('[data-domain-card]').forEach(card => {
    const boxes = [...card.querySelectorAll('input[name="sub_domains"]')];
    const badge = card.querySelector('[data-domain-badge]');
    const toggle = card.querySelector('[data-domain-toggle]');
    const sync = () => {
      const checked = boxes.filter(b => b.checked).length;
      card.classList.toggle('has-sel', checked > 0);
      if (badge) {
        badge.hidden = checked === 0;
        badge.textContent = checked === boxes.length ? 'Tout' : `${checked}/${boxes.length}`;
      }
      if (toggle) {
        toggle.textContent = checked === boxes.length ? 'Tout décocher' : 'Tout cocher';
      }
    };
    card.addEventListener('change', (e) => {
      if (e.target.matches('input[name="sub_domains"]')) sync();
    });
    if (toggle) {
      toggle.addEventListener('click', () => {
        const allChecked = boxes.every(b => b.checked);
        boxes.forEach(b => { b.checked = !allChecked; });
        sync();
      });
    }
    sync();
  });
})();
