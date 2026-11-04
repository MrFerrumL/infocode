/* Several difficulty levels at once: [data-level-pick] holds checkboxes; its `value` is the ticked codes joined by commas
   («easy,medium», '' = any level), so the pickers read and restore it like the value of a <select>.
   The dropdown variant (<details>) shows the choice in its summary and closes on a click outside. */
(() => {
  'use strict';
  const setup = root => {
    if (root.dataset.levelReady) return;
    root.dataset.levelReady = '1';
    const boxes = () => Array.from(root.querySelectorAll('input[type=checkbox]'));
    const summary = root.querySelector('summary');
    const show = () => {
      if (!summary) return;
      const titles = boxes().filter(box => box.checked).map(box => box.parentElement.textContent.trim());
      summary.textContent = !titles.length ? 'Все уровни' : titles.length <= 2 ? titles.join(', ') : `Уровни: ${titles.length}`;
      summary.title = titles.length ? titles.join(', ') : 'Можно выбрать несколько уровней сложности';
      root.classList.toggle('is-set', titles.length > 0);
    };
    Object.defineProperty(root, 'value', {
      configurable: true,
      get: () => boxes().filter(box => box.checked).map(box => box.value).join(','),
      set: value => {
        const wanted = new Set(String(value || '').split(',').map(code => code.trim()));
        boxes().forEach(box => { box.checked = wanted.has(box.value); });
        show();
      },
    });
    root.addEventListener('change', show);
    const clear = root.querySelector('[data-level-clear]');
    if (clear) clear.addEventListener('click', () => {
      boxes().forEach(box => { box.checked = false; });
      show();
      root.dispatchEvent(new Event('change', {bubbles: true}));
    });
    show();
  };
  const start = () => document.querySelectorAll('[data-level-pick]').forEach(setup);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
  document.addEventListener('click', event => {
    document.querySelectorAll('details.level-drop[open]').forEach(drop => { if (!drop.contains(event.target)) drop.removeAttribute('open'); });
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') document.querySelectorAll('details.level-drop[open]').forEach(drop => drop.removeAttribute('open'));
  });
})();
