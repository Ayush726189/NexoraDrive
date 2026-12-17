
(function(){
  const sym = document.getElementById('cur-sym');
  const pos = document.getElementById('cur-pos');
  const thou = document.getElementById('cur-thou');
  const dec = document.getElementById('cur-dec');
  const places = document.getElementById('cur-places');
  const rows = document.querySelectorAll('#cur-preview tr[data-amt]');

  function fmt(n){
    const s = (sym.value || '').trim() || '₹';
    const p = pos.value === 'after' ? 'after' : 'before';
    const t = thou.value;
    const d = dec.value || '.';
    const pl = Math.max(0, Math.min(4, parseInt(places.value || '0', 10) || 0));
    let num = Number(n);
    if (!isFinite(num)) num = 0;
    let core;
    if (pl === 0 && Math.abs(num - Math.round(num)) < 1e-9) {
      core = Math.round(num).toString();
    } else {
      core = num.toFixed(pl);
    }
    // insert thousands
    const parts = core.split('.');
    if (t) {
      parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, t);
    }
    core = parts.length > 1 ? parts[0] + d + parts[1] : parts[0];
    const gap = s.length > 1 ? ' ' : '';
    return p === 'after' ? (core + gap + s) : (s + gap + core);
  }

  function refresh(){
    rows.forEach(function(tr){
      const n = tr.getAttribute('data-amt');
      const cell = tr.querySelector('.prev-cell');
      if (cell) cell.innerHTML = '<b>' + fmt(n) + '</b>';
    });
  }

  [sym, pos, thou, dec, places].forEach(function(el){
    if (el) el.addEventListener('input', refresh);
    if (el) el.addEventListener('change', refresh);
  });

  document.querySelectorAll('.cur-quick').forEach(function(btn){
    btn.addEventListener('click', function(){
      sym.value = btn.getAttribute('data-sym') || '';
      refresh();
      sym.focus();
    });
  });
})();
