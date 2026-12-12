// Boutons ★ ✓ ✕ des cartes : mise à jour sans recharger la page.
(() => {
  const csrf = document.querySelector('meta[name="csrf"]')?.content;
  const params = new URLSearchParams(location.search);
  const view = params.get('status') || '';

  document.addEventListener('click', async (e) => {
    const btn = e.target.closest('button.act[data-status]');
    if (!btn) return;
    const card = btn.closest('.card');
    const uid = card.dataset.uid;
    // Re-cliquer sur un statut actif le retire
    const status = btn.classList.contains('on') ? 'new' : btn.dataset.status;
    btn.disabled = true;
    try {
      const r = await fetch('/api/status', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF': csrf },
        body: JSON.stringify({ uid, status }),
      });
      if (!r.ok) throw new Error(await r.text());
      card.querySelectorAll('button.act').forEach(b => b.classList.toggle('on', b.dataset.status === status));
      card.className = card.className.replace(/status-\w+/, 'status-' + status);
      // Masquée dans la vue par défaut → on la fait disparaître
      const leaves = (status === 'hidden' && view !== 'hidden' && view !== 'all') ||
                     (view && view !== 'all' && view !== status);
      if (leaves) {
        card.classList.add('leaving');
        setTimeout(() => card.remove(), 220);
      }
    } catch (err) {
      alert("Impossible d'enregistrer : " + err.message);
    } finally {
      btn.disabled = false;
    }
  });
})();
