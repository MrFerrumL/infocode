/* Python code the way PyCharm shows it (the dark «Darcula» look): colours for keywords, strings, numbers, comments and
   function names, line numbers, a copy button.
   - Shown code: every <pre> inside .python-block, .submitted-code, .pupil-code or with data-code.
   - Pasted or typed code: every <textarea data-code-editor> becomes a small editor: the same colours while typing, Tab and
     Shift+Tab move the indent, Enter keeps it (and adds a step after a colon), pasted tabs become four spaces.
   Nothing is run or sent anywhere: this is only the look. */
(() => {
  'use strict';
  const KEYWORDS = new Set('False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case'.split(' '));
  const BUILTINS = new Set('print input range len int float str list dict set tuple sum min max abs sorted reversed enumerate zip map filter open bool type isinstance round pow divmod any all chr ord hex bin oct id iter next slice object super format repr vars dir eval exec bytes frozenset'.split(' '));
  const TOKEN = /(#[^\n]*)|("""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$))|([rRbBuUfF]{0,2}(?:"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?))|(@[A-Za-z_][\w.]*)|(\b0[xXbBoO][\da-fA-F_]+\b|\b\d[\d_]*(?:\.\d*)?(?:[eE][+-]?\d+)?j?\b)|([A-Za-z_]\w*)/g;
  const escape = text => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const span = (kind, text) => `<span class="cv-${kind}">${escape(text)}</span>`;

  /** HTML of the code with its colours (every character of the text is kept, so it can sit under a textarea). */
  const paint = source => {
    let html = '', at = 0, previous = '';
    for (const match of source.matchAll(TOKEN)) {
      html += escape(source.slice(at, match.index));
      const text = match[0];
      if (match[1]) html += span('com', text);
      else if (match[2] || match[3]) html += span('str', text);
      else if (match[4]) html += span('dec', text);
      else if (match[5]) html += span('num', text);
      else if (KEYWORDS.has(text)) html += span('kw', text);
      else if (previous === 'def' || previous === 'class') html += span('fn', text);
      else if (text === 'self' || text === 'cls') html += span('self', text);
      else if (BUILTINS.has(text)) html += span('bi', text);
      else html += escape(text);
      previous = match[6] ? text : (/\S/.test(text) ? '' : previous);
      at = match.index + text.length;
    }
    return html + escape(source.slice(at));
  };
  const lineNumbers = source => Array.from({length: source.split('\n').length}, (_, i) => i + 1).join('\n');
  const clean = text => text.replace(/\r\n?/g, '\n').replace(/\t/g, '    ').replace(/ /g, ' ');

  // ---- shown code
  const show = pre => {
    if (pre.dataset.codeView) return;
    pre.dataset.codeView = '1';
    const code = pre.querySelector('code') || pre;
    const source = clean(code.textContent.replace(/\n$/, ''));
    const wrap = document.createElement('div');
    wrap.className = 'code-view';
    const gutter = document.createElement('div');
    gutter.className = 'cv-gutter'; gutter.setAttribute('aria-hidden', 'true'); gutter.textContent = lineNumbers(source);
    const body = document.createElement('pre');
    body.className = 'cv-body';
    const inner = document.createElement('code');
    inner.innerHTML = paint(source);
    body.append(inner);
    const copy = document.createElement('button');
    copy.type = 'button'; copy.className = 'cv-copy'; copy.textContent = 'Копировать'; copy.title = 'Скопировать код';
    copy.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(source); copy.textContent = 'Скопировано ✓'; } catch { copy.textContent = 'Не удалось'; }
      setTimeout(() => { copy.textContent = 'Копировать'; }, 1600);
    });
    wrap.append(gutter, body, copy);
    pre.replaceWith(wrap);
  };

  // ---- an editor over a textarea
  const edit = area => {
    if (area.dataset.codeEditor === 'on') return;
    area.dataset.codeEditor = 'on';
    const wrap = document.createElement('div');
    wrap.className = 'code-editor';
    const gutter = document.createElement('div');
    gutter.className = 'cv-gutter'; gutter.setAttribute('aria-hidden', 'true');
    const stage = document.createElement('div');
    stage.className = 'cv-stage';
    const back = document.createElement('pre');
    back.className = 'cv-body cv-back'; back.setAttribute('aria-hidden', 'true');
    const inner = document.createElement('code');
    back.append(inner);
    area.before(wrap);
    stage.append(back, area);
    wrap.append(gutter, stage);
    area.classList.add('cv-input');
    area.spellcheck = false;
    area.setAttribute('autocapitalize', 'off'); area.setAttribute('autocomplete', 'off'); area.setAttribute('wrap', 'off');

    const refresh = () => {
      const text = area.value;
      inner.innerHTML = paint(text) + '\n';  // the last empty line keeps the height right
      gutter.textContent = lineNumbers(text);
      back.scrollTop = area.scrollTop; back.scrollLeft = area.scrollLeft; gutter.scrollTop = area.scrollTop;
      area.style.height = '';
      const rows = Math.max(text.split('\n').length, +area.dataset.minRows || 7);
      area.style.height = `${rows * 21 + 20}px`;
    };
    const put = (text, from, to, caret) => {  // an edit that keeps the browser's undo working
      area.focus();
      area.setSelectionRange(from, to);
      if (!document.execCommand || !document.execCommand('insertText', false, text)) { area.setRangeText(text, from, to, 'end'); }
      if (caret !== undefined) area.setSelectionRange(caret, caret);
      refresh();
    };
    area.addEventListener('input', refresh);
    area.addEventListener('scroll', () => { back.scrollTop = area.scrollTop; back.scrollLeft = area.scrollLeft; gutter.scrollTop = area.scrollTop; });
    // The answer field of the site has its own Tab and Enter (static/python-answers.js): only the look is added there.
    const own = area.hasAttribute('data-python-answer');
    if (!own) area.addEventListener('paste', event => {
      const text = event.clipboardData && event.clipboardData.getData('text/plain');
      if (!text || !/[\t\r]| /.test(text)) return;  // plain text goes in as the browser does it
      event.preventDefault();
      put(clean(text), area.selectionStart, area.selectionEnd);
    });
    if (!own) area.addEventListener('keydown', event => {
      if (event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
      const {value, selectionStart: from, selectionEnd: to} = area;
      const lineStart = value.lastIndexOf('\n', from - 1) + 1;
      if (event.key === 'Tab') {
        event.preventDefault();
        if (from === to && !event.shiftKey) { put('    ', from, to); return; }
        const end = value.indexOf('\n', to) === -1 ? value.length : value.indexOf('\n', to);
        const block = value.slice(lineStart, end).split('\n');
        const moved = block.map(line => event.shiftKey ? line.replace(/^( {1,4}|\t)/, '') : '    ' + line).join('\n');
        put(moved, lineStart, end, undefined);
        area.setSelectionRange(lineStart, lineStart + moved.length);
      } else if (event.key === 'Enter' && !event.shiftKey) {
        const line = value.slice(lineStart, from);
        const indent = (line.match(/^ */) || [''])[0] + (/:\s*$/.test(line.replace(/#.*$/, '')) ? '    ' : '');
        if (!indent) return;
        event.preventDefault();
        put('\n' + indent, from, to);
      }
    });
    refresh();
  };

  const start = () => {
    document.querySelectorAll('.python-block pre:not(.cv-body), .submitted-code pre:not(.cv-body), .pupil-code pre:not(.cv-body), pre[data-code]:not(.cv-body)').forEach(show);
    document.querySelectorAll('textarea[data-code-editor], textarea[data-python-answer]').forEach(edit);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
  // Code that arrives later (a dialog, a loaded fragment) gets the look too.
  let queued = false;
  new MutationObserver(() => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; start(); });
  }).observe(document.body, {childList: true, subtree: true});
})();
