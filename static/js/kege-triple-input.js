/* BooStudy KEGE Informatics 19-21 triple answer input enhancer.
 * Upgrades any [data-kege-triple-host] holding a text input/textarea into
 * 3 separate labeled inputs ("Ответ 19", "Ответ 20", "Ответ 21") while keeping
 * the underlying field synced in canonical "19: ...\n20: ...\n21: ..." format.
 */
(function () {
  function parseTriple(raw) {
    const out = { '19': '', '20': '', '21': '' };
    if (!raw) return out;
    String(raw).split(/\r?\n/).forEach(function (line) {
      const m = line.match(/^\s*(19|20|21)\s*[:=]\s*(.*)$/);
      if (m) out[m[1]] = m[2].trim();
    });
    return out;
  }

  function formatTriple(vals) {
    return '19: ' + (vals['19'] || '').trim() + '\n20: ' + (vals['20'] || '').trim() + '\n21: ' + (vals['21'] || '').trim();
  }

  function upgradeHost(host) {
    if (!host || host.dataset.kegeTripleReady === '1') return;
    const source = host.querySelector('input, textarea');
    if (!source) return;
    host.dataset.kegeTripleReady = '1';

    const readonly = Boolean(source.readOnly || source.disabled);
    const parsed = parseTriple(source.value);

    const grid = document.createElement('div');
    grid.className = 'kege-triple-grid';
    grid.style.cssText = 'display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-top:6px;';

    const inputs = {};
    ['19', '20', '21'].forEach(function (num) {
      const wrap = document.createElement('label');
      wrap.style.cssText = 'display:flex;flex-direction:column;gap:4px;font-size:12px;font-weight:700;color:#475569;';
      wrap.textContent = 'Ответ ' + num;

      const inp = document.createElement('input');
      inp.type = 'text';
      inp.value = parsed[num] || '';
      inp.placeholder = num === '20' ? 'Например: 12 15' : 'Введите число';
      inp.disabled = readonly;
      inp.readOnly = readonly;
      inp.dataset.kegeTriplePart = num;
      inp.style.cssText = 'width:100%;padding:9px 12px;border:1px solid #cbd5e1;border-radius:12px;font-size:14px;font-weight:600;color:#0f172a;background:' + (readonly ? '#f8fafc' : '#fff') + ';';

      inp.addEventListener('input', sync);
      inp.addEventListener('change', sync);
      inputs[num] = inp;
      wrap.appendChild(inp);
      grid.appendChild(wrap);
    });

    function sync() {
      source.value = formatTriple({
        '19': inputs['19'].value,
        '20': inputs['20'].value,
        '21': inputs['21'].value,
      });
      source.dispatchEvent(new Event('input', { bubbles: true }));
      source.dispatchEvent(new Event('change', { bubbles: true }));
    }

    source.style.display = 'none';
    host.appendChild(grid);
  }

  function initAll() {
    document.querySelectorAll('[data-kege-triple-host]').forEach(upgradeHost);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initAll);
  } else {
    initAll();
  }
  window.initKegeTripleInputs = initAll;
})();
