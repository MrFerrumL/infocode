/* Search by photo: a picture goes to the server, its text comes back into the search field, the search switches to
   «по смыслу» and runs. The picture can be chosen as a file, PASTED with Ctrl+V (a screenshot from «Ножницы»,
   Win+Shift+S, then Ctrl+V anywhere on the page or in the search field), taken from the clipboard with a button,
   or dropped on the search field. Used by the catalogue and the КР pickers. */
(() => {
  'use strict';
  const boxes = [...document.querySelectorAll('[data-photo-search]')];
  if (!boxes.length) return;

  const scopeOf = box => box.closest('form, [data-picker], dialog') || document;
  const imageOf = transfer => {
    if (!transfer) return null;
    const item = [...(transfer.items || [])].find(i => i.kind === 'file' && i.type.startsWith('image/'));
    if (item) return item.getAsFile();
    return [...(transfer.files || [])].find(f => f.type.startsWith('image/')) || null;
  };

  const send = async (box, file) => {
    const scope = scopeOf(box);
    const status = box.querySelector('[data-photo-status]');
    const token = box.querySelector('[name=csrfmiddlewaretoken]') || document.querySelector('[name=csrfmiddlewaretoken]');
    const data = new FormData();
    data.append('photo', file, file.name || 'photo.png');
    // A small copy of the picture shows that it was taken, and the status says what happens.
    box.querySelector('.photo-thumb')?.remove();
    const thumb = document.createElement('img');
    thumb.className = 'photo-thumb'; thumb.alt = 'Вставленная картинка'; thumb.src = URL.createObjectURL(file);
    status.before(thumb);
    status.textContent = 'Картинка получена, распознаём текст…';
    status.className = 'photo-status working';
    try {
      const response = await fetch(box.dataset.url, {method: 'POST', body: data,
        headers: {'X-CSRFToken': token ? token.value : '', 'X-Requested-With': 'XMLHttpRequest'}});
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'Не удалось распознать текст.');
      const field = scope.querySelector('[data-photo-target]');
      field.value = result.text;
      const mode = scope.querySelector('[data-photo-mode]');
      if (mode) mode.value = 'meaning';
      status.textContent = 'Текст распознан — ищем похожие. Его можно поправить и поискать снова.';
      status.className = 'photo-status';
      if (scope.tagName === 'FORM') scope.requestSubmit();
      else (scope.querySelector('[data-filter-go]') || {click() {}}).click();
    } catch (error) {
      status.textContent = error.message || 'Нет связи с сервером.';
      status.className = 'photo-status error';
    }
  };

  const say = (box, text, bad = true) => {
    const status = box.querySelector('[data-photo-status]');
    status.textContent = text;
    status.className = 'photo-status' + (bad ? ' error' : '');
  };

  boxes.forEach(box => {
    const input = box.querySelector('[data-photo-file]');
    const pick = box.querySelector('[data-photo-pick]');
    pick.title = 'Выбрать файл с фото или скриншотом условия';
    pick.addEventListener('click', () => input.click());
    input.addEventListener('change', () => { if (input.files[0]) send(box, input.files[0]); input.value = ''; });

    // «Из буфера»: the same as Ctrl+V, for a click (the browser may ask once to let the page read the clipboard).
    const clip = document.createElement('button');
    clip.type = 'button'; clip.className = pick.className; clip.setAttribute('data-photo-clip', '');
    clip.textContent = '📋 Из буфера';
    clip.title = 'Вставить скриншот из буфера обмена (Win+Shift+S, затем эта кнопка или Ctrl+V)';
    clip.addEventListener('click', async () => {
      if (!navigator.clipboard || !navigator.clipboard.read) { say(box, 'Этот браузер не даёт читать буфер кнопкой: нажмите Ctrl+V в поле поиска.'); return; }
      try {
        for (const entry of await navigator.clipboard.read()) {
          const type = entry.types.find(t => t.startsWith('image/'));
          if (type) { const blob = await entry.getType(type); send(box, new File([blob], 'screenshot.png', {type})); return; }
        }
        say(box, 'В буфере нет картинки. Сделайте скриншот (Win+Shift+S, «Ножницы») и повторите.');
      } catch {
        say(box, 'Браузер не дал доступ к буферу: нажмите Ctrl+V в поле поиска.');
      }
    });
    pick.after(clip);

    const hint = document.createElement('small');
    hint.className = 'photo-hint';
    hint.textContent = 'скриншот: Ctrl+V';
    clip.after(hint);

    // A picture dropped on the search field works like a chosen file.
    const field = scopeOf(box).querySelector('[data-photo-target]');
    if (field) {
      field.addEventListener('dragover', event => { if ([...(event.dataTransfer?.types || [])].includes('Files')) event.preventDefault(); });
      field.addEventListener('drop', event => {
        const file = imageOf(event.dataTransfer);
        if (!file) return;
        event.preventDefault();
        send(box, file);
      });
    }
  });

  // A picture pasted anywhere on the page (or in the open picker) searches by photo; text is pasted as usual.
  document.addEventListener('paste', event => {
    const file = imageOf(event.clipboardData);
    if (!file) return;
    const open = document.querySelector('dialog[open] [data-photo-search]');
    const box = open || boxes.find(b => b.offsetParent !== null);
    if (!box) return;
    event.preventDefault();
    send(box, file);
  });
})();
