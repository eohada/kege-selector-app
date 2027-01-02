/* ==========================================================================
   BooStudy v3.51.3 — BooLinks Rich-Chip Editor & Backlinks Frontend
   - Automatically upgrades every `<textarea data-boolinks="1">` to a clean
     contenteditable rich-chip editor (`.bl-rich-editor`) while keeping the
     original `<textarea>` hidden and 100% bidirectionally synced.
   - Flat inline chip flow (`height: 22px`, `vertical-align: baseline`),
     preserved Range across `[[` / `+ Ссылка`, Enter inserts `<br>` (no div/p).
   - Immediate preview teardown (`hidePreviewImmediate`) on chip delete,
     input, blur, cut, undo/redo, or detached DOM node.
   - Per-editor Undo/Redo stack (`Ctrl+Z` / `Ctrl+Shift+Z` / `Ctrl+Y` / Cmd).
   ========================================================================== */
(function () {
  'use strict';

  if (window.BooLinks) return;

  const BOOLINK_RE = /\[\[([a-z_]{2,40}):([^|\]]{1,128})\|([^\]]{1,255})\]\]/g;
  const ENTITY_META = {
    page: { icon: 'ph-compass', tone: 'slate', label: 'Раздел' },
    student: { icon: 'ph-user', tone: 'indigo', label: 'Ученик' },
    group: { icon: 'ph-users-three', tone: 'indigo', label: 'Группа' },
    lesson: { icon: 'ph-video-camera', tone: 'emerald', label: 'Урок' },
    assignment: { icon: 'ph-clipboard-text', tone: 'amber', label: 'Работа' },
    assignment_task: { icon: 'ph-file-text', tone: 'amber', label: 'Задача в работе' },
    task: { icon: 'ph-file-code', tone: 'violet', label: 'Задача банка' },
    analytics_matrix: { icon: 'ph-hash', tone: 'rose', label: 'Матрица' },
    analytics_tab: { icon: 'ph-chart-line-up', tone: 'rose', label: 'Аналитика' },
    checkpoint: { icon: 'ph-flag-checkered', tone: 'sky', label: 'Точка' },
    theory: { icon: 'ph-notebook', tone: 'teal', label: 'Теория' },
    course: { icon: 'ph-graduation-cap', tone: 'teal', label: 'Курс' },
    library_material: { icon: 'ph-folder-open', tone: 'slate', label: 'Материал' },
    storage_file: { icon: 'ph-folder-open', tone: 'slate', label: 'Файл' },
    material_asset: { icon: 'ph-paperclip', tone: 'slate', label: 'Библиотека' },
    workspace_file: { icon: 'ph-file', tone: 'slate', label: 'Файл' },
    template: { icon: 'ph-stack', tone: 'amber', label: 'Шаблон' },
    note_item: { icon: 'ph-lock-simple', tone: 'violet', label: 'Личная заметка' },
    family_comment: { icon: 'ph-chat-circle-text', tone: 'sky', label: 'Комментарий семье' },
    call_request: { icon: 'ph-tray', tone: 'amber', label: 'Обращение' },
  };

  const previewCache = new Map();
  const resolveCache = new Map();
  const chipMetaCache = new Map();
  const editorRegistry = new WeakMap();
  const editorStateMap = new WeakMap();
  const UNDO_LIMIT = 50;
  const rawValueSetter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
  const rawValueGetter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').get;

  let globalContext = {
    studentId: null,
    lessonId: null,
  };

  function setContext(ctx) {
    if (!ctx) return;
    if ('studentId' in ctx) globalContext.studentId = ctx.studentId ? String(ctx.studentId) : null;
    if ('lessonId' in ctx) globalContext.lessonId = ctx.lessonId ? String(ctx.lessonId) : null;
  }

  function getContextForTextarea(textarea) {
    return {
      studentId: (textarea && textarea.dataset && textarea.dataset.boolinksStudentId) || globalContext.studentId || null,
      lessonId: (textarea && textarea.dataset && textarea.dataset.boolinksLessonId) || globalContext.lessonId || null,
    };
  }

  function escHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function csrfToken() {
    const m = document.querySelector('meta[name="csrf-token"]');
    return m ? (m.getAttribute('content') || '') : '';
  }

  function formatToken(item) {
    const safeLabel = String(item.title || item.label || item.type + ':' + item.id)
      .replace(/[\[\]|]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 120);
    return '[[' + item.type + ':' + item.id + '|' + safeLabel + ']]';
  }

  function hasTokens(text) {
    if (!text) return false;
    BOOLINK_RE.lastIndex = 0;
    return BOOLINK_RE.test(String(text));
  }

  function createInlineChip(item) {
    const etype = String(item.type || '').toLowerCase();
    const eid = String(item.id || '');
    const safeLabel = String(item.title || item.label || (etype + ':' + eid))
      .replace(/[\[\]|]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 120);
    const token = '[[' + etype + ':' + eid + '|' + safeLabel + ']]';
    const meta = ENTITY_META[etype] || { icon: 'ph-link-simple', tone: 'slate', label: 'Ссылка' };
    const cached = chipMetaCache.get(etype + ':' + eid) || resolveCache.get(etype + ':' + eid);
    const tone = item.tone || (cached && cached.tone) || meta.tone;
    const icon = item.icon || (cached && cached.icon) || meta.icon;
    const url = item.url || (cached && cached.accessible !== false && cached.url) || '';

    if (url) {
      chipMetaCache.set(etype + ':' + eid, { url: url, icon: icon, tone: tone, label: safeLabel });
    }

    const chip = document.createElement(url ? 'a' : 'span');
    chip.className = 'bl-chip bl-chip--inline bl-tone-' + tone;
    chip.setAttribute('contenteditable', 'false');
    chip.setAttribute('data-boolink-token', token);
    chip.setAttribute('data-boolink-type', etype);
    chip.setAttribute('data-boolink-id', eid);
    chip.setAttribute('data-boolink-label', safeLabel);
    chip.setAttribute('data-bl-type', etype);
    chip.setAttribute('data-bl-id', eid);
    if (url) {
      chip.setAttribute('href', url);
      chip.setAttribute('target', '_blank');
      chip.setAttribute('rel', 'noopener noreferrer');
    }

    const ic = document.createElement('i');
    ic.className = 'ph-bold ' + icon;
    ic.setAttribute('aria-hidden', 'true');
    const lbl = document.createElement('span');
    lbl.className = 'bl-chip-label';
    lbl.textContent = safeLabel;
    const rm = document.createElement('button');
    rm.type = 'button';
    rm.className = 'bl-chip-remove';
    rm.setAttribute('tabindex', '-1');
    rm.setAttribute('aria-label', 'Удалить ссылку');
    rm.textContent = '×';

    chip.append(ic, lbl, rm);
    return chip;
  }

  function serializeEditor(editor) {
    let out = '';
    function walk(node) {
      if (!node) return;
      if (node.nodeType === 3) {
        out += (node.nodeValue || '').replace(/\u00a0/g, ' ');
        return;
      }
      if (node.nodeType !== 1) return;
      if (node.hasAttribute('data-boolink-token')) {
        out += node.getAttribute('data-boolink-token') || '';
        return;
      }
      const tag = node.tagName;
      if (tag === 'BR') {
        out += '\n';
        return;
      }
      const isBlock = (tag === 'DIV' || tag === 'P');
      if (isBlock && out.length > 0 && !out.endsWith('\n')) {
        out += '\n';
      }
      for (let i = 0; i < node.childNodes.length; i += 1) {
        walk(node.childNodes[i]);
      }
    }
    for (let i = 0; i < editor.childNodes.length; i += 1) {
      walk(editor.childNodes[i]);
    }
    return out.replace(/\r\n/g, '\n');
  }

  function updateEmptyState(editor) {
    const hasChip = Boolean(editor.querySelector('[data-boolink-token]'));
    const txt = (editor.textContent || '').replace(/\u200b/g, '').trim();
    editor.classList.toggle('is-empty', !hasChip && !txt);
  }

  function syncEditorToTextarea(textarea, editor, emitEvent) {
    const serialized = serializeEditor(editor);
    rawValueSetter.call(textarea, serialized);
    updateEmptyState(editor);
    if (emitEvent) {
      textarea.dispatchEvent(new Event('input', { bubbles: true }));
      textarea.dispatchEvent(new Event('change', { bubbles: true }));
    }
  }

  function populateEditorFromText(editor, text, resolvedMap) {
    if (activeChip && editor.contains(activeChip)) hidePreviewImmediate();
    editor.innerHTML = '';
    const raw = String(text == null ? '' : text);
    const map = resolvedMap || {};
    let lastIdx = 0;
    BOOLINK_RE.lastIndex = 0;
    let m;
    while ((m = BOOLINK_RE.exec(raw)) !== null) {
      const before = raw.slice(lastIdx, m.index);
      if (before) appendPlainTextWithBreaks(editor, before);
      const etype = m[1].toLowerCase();
      const eid = m[2].trim();
      const label = m[3].trim();
      const key = etype + ':' + eid;
      const info = map[key] || resolveCache.get(key) || chipMetaCache.get(key);
      const chip = createInlineChip({
        type: etype,
        id: eid,
        label: (info && info.label) || label,
        url: (info && info.accessible !== false && info.url) ? info.url : '',
        icon: info && info.icon,
        tone: info && info.tone,
      });
      editor.appendChild(chip);
      lastIdx = m.index + m[0].length;
    }
    const tail = raw.slice(lastIdx);
    if (tail) appendPlainTextWithBreaks(editor, tail);
    updateEmptyState(editor);
  }

  function appendPlainTextWithBreaks(container, text) {
    const parts = String(text).split('\n');
    parts.forEach(function (part, idx) {
      if (idx > 0) container.appendChild(document.createElement('br'));
      if (part) container.appendChild(document.createTextNode(part));
    });
  }

  // ---- Logical caret helpers (each chip = 1 logical unit, each char / <br> = 1) ----
  function nodeLogicalLength(node) {
    if (!node) return 0;
    if (node.nodeType === 3) return (node.nodeValue || '').length;
    if (node.nodeType !== 1) return 0;
    if (node.hasAttribute('data-boolink-token')) return 1;
    if (node.tagName === 'BR') return 1;
    let sum = 0;
    for (let i = 0; i < node.childNodes.length; i += 1) {
      sum += nodeLogicalLength(node.childNodes[i]);
    }
    return sum;
  }

  function getLogicalCaretOffset(editor) {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount) return nodeLogicalLength(editor);
    const range = sel.getRangeAt(0);
    if (!editor.contains(range.startContainer)) return nodeLogicalLength(editor);
    let offset = 0;
    let done = false;
    function walk(node) {
      if (done || !node) return;
      if (node === range.startContainer) {
        if (node.nodeType === 3) {
          offset += range.startOffset;
        } else {
          for (let i = 0; i < range.startOffset && i < node.childNodes.length; i += 1) {
            offset += nodeLogicalLength(node.childNodes[i]);
          }
        }
        done = true;
        return;
      }
      if (node.nodeType === 3) {
        offset += (node.nodeValue || '').length;
        return;
      }
      if (node.nodeType === 1) {
        if (node.hasAttribute('data-boolink-token') || node.tagName === 'BR') {
          if (node.contains(range.startContainer)) {
            done = true;
            return;
          }
          offset += 1;
          return;
        }
        for (let i = 0; i < node.childNodes.length; i += 1) {
          walk(node.childNodes[i]);
          if (done) return;
        }
      }
    }
    for (let i = 0; i < editor.childNodes.length; i += 1) {
      walk(editor.childNodes[i]);
      if (done) break;
    }
    return offset;
  }

  function setLogicalCaret(editor, targetOffset) {
    const maxLen = nodeLogicalLength(editor);
    const goal = Math.max(0, Math.min(targetOffset, maxLen));
    const sel = window.getSelection();
    if (!sel) return;
    const range = document.createRange();
    let cur = 0;
    let placed = false;

    function walk(node) {
      if (placed || !node) return;
      if (node.nodeType === 3) {
        const len = (node.nodeValue || '').length;
        if (cur + len >= goal) {
          range.setStart(node, goal - cur);
          range.collapse(true);
          placed = true;
          return;
        }
        cur += len;
        return;
      }
      if (node.nodeType === 1) {
        if (node.hasAttribute('data-boolink-token') || node.tagName === 'BR') {
          if (cur === goal) {
            range.setStartBefore(node);
            range.collapse(true);
            placed = true;
            return;
          }
          if (cur + 1 === goal) {
            range.setStartAfter(node);
            range.collapse(true);
            placed = true;
            return;
          }
          cur += 1;
          return;
        }
        for (let i = 0; i < node.childNodes.length; i += 1) {
          walk(node.childNodes[i]);
          if (placed) return;
        }
      }
    }

    for (let i = 0; i < editor.childNodes.length; i += 1) {
      walk(editor.childNodes[i]);
      if (placed) break;
    }
    if (!placed) {
      range.selectNodeContents(editor);
      range.collapse(false);
    }
    sel.removeAllRanges();
    sel.addRange(range);
  }

  // ---- Per-editor Undo/Redo snapshot stack ----
  function getEditorState(editor) {
    let st = editorStateMap.get(editor);
    if (!st) {
      st = {
        undoStack: [],
        redoStack: [],
        typingTimer: 0,
        lastCommittedText: '',
        lastCommittedCaret: 0,
        isRestoring: false,
        lastRange: null,
      };
      editorStateMap.set(editor, st);
    }
    return st;
  }

  function captureSnapshot(editor) {
    return {
      text: serializeEditor(editor),
      caret: getLogicalCaretOffset(editor),
    };
  }

  function pushUndoSnapshot(st, snap, clearRedo) {
    if (!snap) return;
    const top = st.undoStack[st.undoStack.length - 1];
    if (top && top.text === snap.text) {
      top.caret = snap.caret;
    } else {
      st.undoStack.push({ text: snap.text, caret: snap.caret });
      if (st.undoStack.length > UNDO_LIMIT) st.undoStack.shift();
    }
    if (clearRedo) st.redoStack.length = 0;
  }

  function resetEditorHistory(editor) {
    const st = getEditorState(editor);
    window.clearTimeout(st.typingTimer);
    st.typingTimer = 0;
    st.undoStack.length = 0;
    st.redoStack.length = 0;
    st.lastCommittedText = serializeEditor(editor);
    st.lastCommittedCaret = getLogicalCaretOffset(editor);
  }

  function commitBeforeMutation(editor, explicitSnap) {
    const st = getEditorState(editor);
    if (st.isRestoring) return;
    window.clearTimeout(st.typingTimer);
    st.typingTimer = 0;
    const snap = explicitSnap || captureSnapshot(editor);
    pushUndoSnapshot(st, snap, true);
  }

  function markCommittedState(editor) {
    const st = getEditorState(editor);
    if (st.isRestoring) return;
    st.lastCommittedText = serializeEditor(editor);
    st.lastCommittedCaret = getLogicalCaretOffset(editor);
  }

  function restoreSnapshot(textarea, editor, snap) {
    const st = getEditorState(editor);
    st.isRestoring = true;
    hidePreviewImmediate();
    populateEditorFromText(editor, snap.text, {});
    editor.focus();
    setLogicalCaret(editor, snap.caret);
    st.lastRange = saveSelection(editor);
    syncEditorToTextarea(textarea, editor, true);
    st.lastCommittedText = snap.text;
    st.lastCommittedCaret = snap.caret;
    st.isRestoring = false;
  }

  function performUndo(textarea, editor) {
    const st = getEditorState(editor);
    window.clearTimeout(st.typingTimer);
    st.typingTimer = 0;
    if (!st.undoStack.length) return false;
    const current = captureSnapshot(editor);
    const prev = st.undoStack.pop();
    st.redoStack.push(current);
    if (st.redoStack.length > UNDO_LIMIT) st.redoStack.shift();
    restoreSnapshot(textarea, editor, prev);
    return true;
  }

  function performRedo(textarea, editor) {
    const st = getEditorState(editor);
    window.clearTimeout(st.typingTimer);
    st.typingTimer = 0;
    if (!st.redoStack.length) return false;
    const current = captureSnapshot(editor);
    const next = st.redoStack.pop();
    st.undoStack.push(current);
    if (st.undoStack.length > UNDO_LIMIT) st.undoStack.shift();
    restoreSnapshot(textarea, editor, next);
    return true;
  }

  function ensureFlatInline(editor) {
    let node = editor.firstChild;
    while (node) {
      const next = node.nextSibling;
      if (node.nodeType === 1 && (node.tagName === 'DIV' || node.tagName === 'P')) {
        const frag = document.createDocumentFragment();
        if (node.previousSibling && !(node.previousSibling.nodeType === 1 && node.previousSibling.tagName === 'BR')) {
          frag.appendChild(document.createElement('br'));
        }
        while (node.firstChild) frag.appendChild(node.firstChild);
        editor.replaceChild(frag, node);
      }
      node = next;
    }
  }

  async function syncFromTextarea(textarea) {
    const editor = editorRegistry.get(textarea);
    if (!editor) return;
    const val = rawValueGetter.call(textarea) || '';
    if (!val) {
      hidePreviewImmediate();
      editor.innerHTML = '';
      updateEmptyState(editor);
      resetEditorHistory(editor);
      return;
    }
    // Render immediately with local metadata, then upgrade URLs via batch resolve
    populateEditorFromText(editor, val, {});
    resetEditorHistory(editor);
    if (hasTokens(val)) {
      const map = await resolveBatch([val]);
      if ((rawValueGetter.call(textarea) || '') === val) {
        const caret = document.activeElement === editor ? getLogicalCaretOffset(editor) : null;
        populateEditorFromText(editor, val, map);
        if (caret !== null) setLogicalCaret(editor, caret);
      }
    }
  }

  function saveSelection(editor) {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount) return null;
    const r = sel.getRangeAt(0);
    if (!editor.contains(r.commonAncestorContainer)) return null;
    return r.cloneRange();
  }

  function insertChipAtSavedRange(textarea, editor, savedRange, item, stripBrackets) {
    const st = getEditorState(editor);
    hidePreviewImmediate();
    editor.focus();
    const sel = window.getSelection();
    let range = savedRange && editor.contains(savedRange.commonAncestorContainer) ? savedRange.cloneRange() : null;
    if (!range) {
      range = document.createRange();
      range.selectNodeContents(editor);
      range.collapse(false);
    }

    // Record pre-insert undo snapshot (without orphan `[[` when triggered via `[[`)
    sel.removeAllRanges();
    sel.addRange(range);
    const rawCaret = getLogicalCaretOffset(editor);

    if (stripBrackets) {
      const sc = range.startContainer;
      if (sc && sc.nodeType === 3 && range.startOffset >= 2) {
        const prefix = (sc.nodeValue || '').slice(range.startOffset - 2, range.startOffset);
        if (prefix === '[[') {
          range.setStart(sc, range.startOffset - 2);
          range.deleteContents();
          commitBeforeMutation(editor, { text: serializeEditor(editor), caret: Math.max(0, rawCaret - 2) });
        } else {
          commitBeforeMutation(editor, { text: serializeEditor(editor), caret: rawCaret });
        }
      } else {
        commitBeforeMutation(editor, { text: serializeEditor(editor), caret: rawCaret });
      }
    } else {
      commitBeforeMutation(editor, { text: serializeEditor(editor), caret: rawCaret });
      range.deleteContents();
    }

    // Insert chip + single regular space inside the same flat inline flow
    const chip = createInlineChip(item);
    const space = document.createTextNode(' ');
    const frag = document.createDocumentFragment();
    frag.appendChild(chip);
    frag.appendChild(space);
    range.insertNode(frag);
    ensureFlatInline(editor);

    // Move caret right after trailing space on the same line
    const afterRange = document.createRange();
    afterRange.setStart(space, 1);
    afterRange.collapse(true);
    sel.removeAllRanges();
    sel.addRange(afterRange);
    st.lastRange = afterRange.cloneRange();

    syncEditorToTextarea(textarea, editor, true);
    markCommittedState(editor);
  }

  function openPickerForTextarea(textarea, savedRange, stripBrackets) {
    if (!window.BooUniversalSearch) return;
    const ctx = getContextForTextarea(textarea);
    const editor = editorRegistry.get(textarea);
    window.BooUniversalSearch.open({
      mode: 'insert_link',
      contextStudentId: ctx.studentId,
      contextLessonId: ctx.lessonId,
      onSelect: function (item) {
        if (editor) {
          insertChipAtSavedRange(textarea, editor, savedRange, item, Boolean(stripBrackets));
        } else {
          // Fallback for non-upgraded textarea
          const token = formatToken(item);
          const cur = rawValueGetter.call(textarea) || '';
          rawValueSetter.call(textarea, cur ? (cur + ' ' + token) : token);
          textarea.dispatchEvent(new Event('input', { bubbles: true }));
        }
      },
    });
  }

  function getPrevSiblingBeforeCaret(editor) {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount || !sel.isCollapsed) return null;
    const r = sel.getRangeAt(0);
    if (!editor.contains(r.startContainer)) return null;
    if (r.startContainer.nodeType === 3) {
      if (r.startOffset > 0) return null;
      let prev = r.startContainer.previousSibling;
      while (prev && prev.nodeType === 3 && prev.nodeValue === '') prev = prev.previousSibling;
      return prev;
    }
    if (r.startContainer === editor && r.startOffset > 0) {
      return editor.childNodes[r.startOffset - 1];
    }
    return null;
  }

  function getNextSiblingAfterCaret(editor) {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount || !sel.isCollapsed) return null;
    const r = sel.getRangeAt(0);
    if (!editor.contains(r.startContainer)) return null;
    if (r.startContainer.nodeType === 3) {
      if (r.startOffset < (r.startContainer.nodeValue || '').length) return null;
      let nxt = r.startContainer.nextSibling;
      while (nxt && nxt.nodeType === 3 && nxt.nodeValue === '') nxt = nxt.nextSibling;
      return nxt;
    }
    if (r.startContainer === editor && r.startOffset < editor.childNodes.length) {
      return editor.childNodes[r.startOffset];
    }
    return null;
  }

  function attach(textarea) {
    if (!textarea || textarea.dataset.boolinksBound === '1') return;
    textarea.dataset.boolinksBound = '1';

    const editor = document.createElement('div');
    editor.className = 'bl-rich-editor';
    editor.setAttribute('contenteditable', 'true');
    editor.setAttribute('role', 'textbox');
    editor.setAttribute('aria-multiline', 'true');
    editor.setAttribute('data-placeholder', textarea.getAttribute('placeholder') || 'Введите текст… ([[ для ссылки)');
    editor.setAttribute('data-for-textarea', textarea.id || '');
    if (textarea.style.minHeight) {
      editor.style.minHeight = textarea.style.minHeight;
    }

    // Visually hide original textarea while keeping it in DOM for forms/JS compatibility
    textarea.classList.add('bl-hidden-textarea');
    textarea.setAttribute('tabindex', '-1');
    textarea.setAttribute('aria-hidden', 'true');
    textarea.insertAdjacentElement('afterend', editor);
    editorRegistry.set(textarea, editor);

    // Intercept programmatic textarea.value = ... so clearing/loading updates rich editor automatically
    const proto = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
    Object.defineProperty(textarea, 'value', {
      configurable: true,
      get: function () {
        return proto.get.call(this);
      },
      set: function (v) {
        const prev = proto.get.call(this);
        proto.set.call(this, v);
        if (String(v == null ? '' : v) !== String(prev == null ? '' : prev)) {
          syncFromTextarea(this);
        }
      },
    });

    // Hydrate any initial value (e.g. inline edit or Lesson Drawer pre-filled text)
    if (rawValueGetter.call(textarea)) {
      syncFromTextarea(textarea);
    } else {
      updateEmptyState(editor);
      resetEditorHistory(editor);
    }

    const st = getEditorState(editor);

    // Track caret range continuously so `+ Ссылка` and `[[` insert in the exact line position
    function rememberCaret() {
      const saved = saveSelection(editor);
      if (saved) st.lastRange = saved;
    }
    editor.addEventListener('keyup', rememberCaret);
    editor.addEventListener('mouseup', rememberCaret);
    editor.addEventListener('focus', rememberCaret);
    editor.addEventListener('blur', function () {
      rememberCaret();
      hidePreviewImmediate();
    });

    // Click inside editor on chip remove button or chip link
    editor.addEventListener('mousedown', function (e) {
      if (e.target.closest('.bl-chip-remove')) {
        hidePreviewImmediate();
      }
    });
    editor.addEventListener('click', function (e) {
      const rmBtn = e.target.closest('.bl-chip-remove');
      if (rmBtn) {
        e.preventDefault();
        e.stopPropagation();
        hidePreviewImmediate();
        const chip = rmBtn.closest('[data-boolink-token]');
        if (chip) {
          // Record caret right before the removed chip so Undo restores it naturally
          const sel = window.getSelection();
          const preRange = document.createRange();
          preRange.setStartBefore(chip);
          preRange.collapse(true);
          if (sel) {
            sel.removeAllRanges();
            sel.addRange(preRange);
          }
          const preCaret = getLogicalCaretOffset(editor);
          commitBeforeMutation(editor, { text: serializeEditor(editor), caret: preCaret + 1 });
          chip.remove();
          editor.focus();
          setLogicalCaret(editor, preCaret);
          st.lastRange = saveSelection(editor);
          syncEditorToTextarea(textarea, editor, true);
          markCommittedState(editor);
        }
        return;
      }
      const chipLink = e.target.closest('a.bl-chip--inline[href]');
      if (chipLink) {
        e.stopPropagation();
        const href = chipLink.getAttribute('href');
        if (href) {
          e.preventDefault();
          window.open(href, '_blank', 'noopener,noreferrer');
        }
      }
    });

    // Plain-text-only paste (no foreign HTML/styles)
    editor.addEventListener('paste', function (e) {
      e.preventDefault();
      hidePreviewImmediate();
      const plain = (e.clipboardData || window.clipboardData).getData('text/plain') || '';
      if (!plain) return;
      commitBeforeMutation(editor);
      if (hasTokens(plain)) {
        const sel = window.getSelection();
        if (sel && sel.rangeCount) {
          const r = sel.getRangeAt(0);
          r.deleteContents();
          const frag = document.createDocumentFragment();
          appendPlainTextWithBreaks(frag, plain);
          const marker = document.createTextNode('');
          frag.appendChild(marker);
          r.insertNode(frag);
          r.setStartAfter(marker);
          r.collapse(true);
          sel.removeAllRanges();
          sel.addRange(r);
        }
        ensureFlatInline(editor);
        const targetCaret = getLogicalCaretOffset(editor);
        const newText = serializeEditor(editor);
        populateEditorFromText(editor, newText, {});
        setLogicalCaret(editor, targetCaret);
        syncEditorToTextarea(textarea, editor, true);
        markCommittedState(editor);
        // Upgrade chip URLs async without wiping history
        resolveBatch([newText]).then(function (map) {
          if ((rawValueGetter.call(textarea) || '') === newText) {
            const c = document.activeElement === editor ? getLogicalCaretOffset(editor) : null;
            populateEditorFromText(editor, newText, map);
            if (c !== null) setLogicalCaret(editor, c);
          }
        });
      } else {
        document.execCommand('insertText', false, plain);
        ensureFlatInline(editor);
        syncEditorToTextarea(textarea, editor, true);
        markCommittedState(editor);
      }
      rememberCaret();
    });

    editor.addEventListener('cut', function () {
      hidePreviewImmediate();
      commitBeforeMutation(editor);
      window.setTimeout(function () {
        ensureFlatInline(editor);
        syncEditorToTextarea(textarea, editor, true);
        markCommittedState(editor);
        rememberCaret();
      }, 0);
    });

    // Custom Undo/Redo + flat Enter (<br>) + smooth Arrow navigation + atomic Backspace/Delete
    editor.addEventListener('keydown', function (e) {
      const mod = e.ctrlKey || e.metaKey;
      const isZ = (e.code === 'KeyZ' || (e.key && e.key.toLowerCase() === 'z'));
      const isY = (e.code === 'KeyY' || (e.key && e.key.toLowerCase() === 'y'));

      if (mod && !e.altKey && isZ && !e.shiftKey) {
        e.preventDefault();
        performUndo(textarea, editor);
        return;
      }
      if (mod && !e.altKey && ((isZ && e.shiftKey) || (isY && !e.shiftKey))) {
        e.preventDefault();
        performRedo(textarea, editor);
        return;
      }

      // Keep flat inline stream by inserting <br> instead of <div>/<p> on Enter
      if (e.key === 'Enter' && !e.shiftKey && !mod && !e.altKey) {
        e.preventDefault();
        hidePreviewImmediate();
        commitBeforeMutation(editor);
        const sel = window.getSelection();
        if (sel && sel.rangeCount) {
          const r = sel.getRangeAt(0);
          r.deleteContents();
          const br = document.createElement('br');
          r.insertNode(br);
          // Ensure trailing caret position exists when inserting <br> at the very end
          if (!br.nextSibling) {
            const zws = document.createTextNode('');
            editor.appendChild(zws);
          }
          const nextR = document.createRange();
          nextR.setStartAfter(br);
          nextR.collapse(true);
          sel.removeAllRanges();
          sel.addRange(nextR);
          st.lastRange = nextR.cloneRange();
        }
        syncEditorToTextarea(textarea, editor, true);
        markCommittedState(editor);
        return;
      }

      // Smooth inline ArrowLeft / ArrowRight across contenteditable="false" chips
      if (e.key === 'ArrowLeft' && !e.shiftKey && !mod && !e.altKey) {
        const prev = getPrevSiblingBeforeCaret(editor);
        if (prev && prev.nodeType === 1 && prev.hasAttribute('data-boolink-token')) {
          e.preventDefault();
          const sel = window.getSelection();
          const r = document.createRange();
          r.setStartBefore(prev);
          r.collapse(true);
          sel.removeAllRanges();
          sel.addRange(r);
          st.lastRange = r.cloneRange();
          return;
        }
      }
      if (e.key === 'ArrowRight' && !e.shiftKey && !mod && !e.altKey) {
        const nxt = getNextSiblingAfterCaret(editor);
        if (nxt && nxt.nodeType === 1 && nxt.hasAttribute('data-boolink-token')) {
          e.preventDefault();
          const sel = window.getSelection();
          const r = document.createRange();
          r.setStartAfter(nxt);
          r.collapse(true);
          sel.removeAllRanges();
          sel.addRange(r);
          st.lastRange = r.cloneRange();
          return;
        }
      }

      if (e.key === 'Backspace') {
        const prev = getPrevSiblingBeforeCaret(editor);
        if (prev && prev.nodeType === 1 && prev.hasAttribute('data-boolink-token')) {
          e.preventDefault();
          hidePreviewImmediate();
          const preCaret = getLogicalCaretOffset(editor);
          commitBeforeMutation(editor, { text: serializeEditor(editor), caret: preCaret });
          prev.remove();
          setLogicalCaret(editor, Math.max(0, preCaret - 1));
          st.lastRange = saveSelection(editor);
          syncEditorToTextarea(textarea, editor, true);
          markCommittedState(editor);
          return;
        }
      }
      if (e.key === 'Delete') {
        const nxt = getNextSiblingAfterCaret(editor);
        if (nxt && nxt.nodeType === 1 && nxt.hasAttribute('data-boolink-token')) {
          e.preventDefault();
          hidePreviewImmediate();
          const preCaret = getLogicalCaretOffset(editor);
          commitBeforeMutation(editor, { text: serializeEditor(editor), caret: preCaret });
          nxt.remove();
          setLogicalCaret(editor, preCaret);
          st.lastRange = saveSelection(editor);
          syncEditorToTextarea(textarea, editor, true);
          markCommittedState(editor);
          return;
        }
      }
    });

    // Detect `[[` trigger, debounce typing Undo snapshot (350ms), hide preview, sync textarea
    editor.addEventListener('input', function () {
      hidePreviewImmediate();
      if (!st.isRestoring) {
        if (!st.typingTimer) {
          pushUndoSnapshot(st, { text: st.lastCommittedText, caret: st.lastCommittedCaret }, true);
        }
        window.clearTimeout(st.typingTimer);
        st.typingTimer = window.setTimeout(function () {
          st.typingTimer = 0;
          markCommittedState(editor);
        }, 350);
      }
      ensureFlatInline(editor);
      syncEditorToTextarea(textarea, editor, true);
      rememberCaret();
      const sel = window.getSelection();
      if (sel && sel.rangeCount && sel.isCollapsed) {
        const r = sel.getRangeAt(0);
        if (r.startContainer && r.startContainer.nodeType === 3 && r.startOffset >= 2) {
          const txt = r.startContainer.nodeValue || '';
          if (txt.slice(r.startOffset - 2, r.startOffset) === '[[') {
            openPickerForTextarea(textarea, r.cloneRange(), true);
          }
        }
      }
    });

    // Toolbar with `+ Ссылка` button
    if (textarea.dataset.boolinksNoBtn === '1') return;

    const toolbar = document.createElement('div');
    toolbar.className = 'bl-toolbar';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'bl-add-btn';
    btn.innerHTML = '<i class="ph-bold ph-link-simple" aria-hidden="true"></i><span>+ Ссылка</span>';
    btn.title = 'Вставить живую ссылку BooLink (или введите [[)';
    btn.addEventListener('mousedown', function (e) {
      e.preventDefault(); // preserve editor caret selection
      hidePreviewImmediate();
      st.lastRange = saveSelection(editor) || st.lastRange;
    });
    btn.addEventListener('click', function (e) {
      e.preventDefault();
      hidePreviewImmediate();
      openPickerForTextarea(textarea, st.lastRange, false);
    });
    const hint = document.createElement('span');
    hint.className = 'bl-add-hint';
    hint.textContent = 'Введите [[ или выберите реальный объект';
    toolbar.append(btn, hint);
    editor.insertAdjacentElement('afterend', toolbar);
  }

  function attachAll(root) {
    (root || document).querySelectorAll('textarea[data-boolinks="1"]').forEach(attach);
  }

  async function resolveBatch(texts) {
    const clean = (Array.isArray(texts) ? texts : [texts]).filter(function (t) { return hasTokens(t); });
    if (!clean.length) return {};
    const combined = clean.join('\n');
    const missing = [];
    BOOLINK_RE.lastIndex = 0;
    let m;
    while ((m = BOOLINK_RE.exec(combined)) !== null) {
      const key = m[1].toLowerCase() + ':' + m[2].trim();
      if (!resolveCache.has(key)) missing.push(m[0]);
    }
    if (missing.length) {
      try {
        const resp = await fetch('/api/links/resolve', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken(),
            Accept: 'application/json',
          },
          body: JSON.stringify({ text: missing.join('\n') }),
        });
        if (resp.ok) {
          const data = await resp.json();
          const map = (data && data.links) || {};
          Object.keys(map).forEach(function (k) { resolveCache.set(k, map[k]); });
        }
      } catch (_) {}
    }
    const out = {};
    resolveCache.forEach(function (v, k) { out[k] = v; });
    return out;
  }

  function renderHtml(text, resolvedMap) {
    const raw = String(text == null ? '' : text);
    const map = resolvedMap || {};
    let out = '';
    let lastIdx = 0;
    BOOLINK_RE.lastIndex = 0;
    let m;
    while ((m = BOOLINK_RE.exec(raw)) !== null) {
      out += escHtml(raw.slice(lastIdx, m.index));
      const etype = m[1].toLowerCase();
      const eid = m[2].trim();
      const fallbackLabel = m[3].trim();
      const key = etype + ':' + eid;
      const meta = ENTITY_META[etype] || { icon: 'ph-link-simple', tone: 'slate', label: 'Ссылка' };
      const info = map[key];
      if (info && info.accessible === false) {
        out += '<span class="bl-chip is-locked" title="Нет доступа к объекту">' +
          '<i class="ph-bold ph-lock-simple" aria-hidden="true"></i>' +
          '<span class="bl-chip-label">Недоступно</span></span>';
      } else {
        const url = (info && info.url) ? info.url : '';
        const tone = (info && info.tone) || meta.tone;
        const icon = (info && info.icon) || meta.icon;
        const label = (info && info.label) || fallbackLabel;
        if (url) {
          out += '<a class="bl-chip bl-tone-' + escHtml(tone) + '" href="' + escHtml(url) + '"' +
            ' data-bl-type="' + escHtml(etype) + '" data-bl-id="' + escHtml(eid) + '">' +
            '<i class="ph-bold ' + escHtml(icon) + '" aria-hidden="true"></i>' +
            '<span class="bl-chip-label">' + escHtml(label) + '</span></a>';
        } else {
          out += '<span class="bl-chip bl-tone-' + escHtml(tone) + '"' +
            ' data-bl-type="' + escHtml(etype) + '" data-bl-id="' + escHtml(eid) + '">' +
            '<i class="ph-bold ' + escHtml(icon) + '" aria-hidden="true"></i>' +
            '<span class="bl-chip-label">' + escHtml(label) + '</span></span>';
        }
      }
      lastIdx = m.index + m[0].length;
    }
    out += escHtml(raw.slice(lastIdx));
    return out.replace(/\n/g, '<br>');
  }

  async function hydrateContainers(root) {
    const nodes = Array.from((root || document).querySelectorAll('[data-boolinks-render]'));
    if (!nodes.length) return;
    const texts = nodes.map(function (n) { return n.getAttribute('data-boolinks-raw') || n.textContent || ''; });
    const map = await resolveBatch(texts);
    nodes.forEach(function (n, idx) {
      n.innerHTML = renderHtml(texts[idx], map);
    });
  }

  // Hover preview controller (works both on saved chips AND inline chips inside editor!)
  let previewCard = null;
  let previewTimer = 0;
  let hideTimer = 0;
  let activeChip = null;

  function ensurePreviewCard() {
    if (previewCard) return previewCard;
    previewCard = document.createElement('div');
    previewCard.className = 'bl-preview-card';
    previewCard.hidden = true;
    previewCard.addEventListener('mouseenter', function () { window.clearTimeout(hideTimer); });
    previewCard.addEventListener('mouseleave', scheduleHidePreview);
    document.body.appendChild(previewCard);
    return previewCard;
  }

  function hidePreviewImmediate() {
    window.clearTimeout(previewTimer);
    window.clearTimeout(hideTimer);
    previewTimer = 0;
    hideTimer = 0;
    activeChip = null;
    if (previewCard) {
      previewCard.hidden = true;
      previewCard.innerHTML = '';
    }
  }

  function scheduleHidePreview() {
    window.clearTimeout(previewTimer);
    window.clearTimeout(hideTimer);
    hideTimer = window.setTimeout(function () {
      if (previewCard) previewCard.hidden = true;
      activeChip = null;
    }, 160);
  }

  function positionCard(chip) {
    const card = ensurePreviewCard();
    const rect = chip.getBoundingClientRect();
    const cw = Math.min(320, window.innerWidth - 24);
    card.style.width = cw + 'px';
    let left = rect.left;
    if (left + cw > window.innerWidth - 12) left = window.innerWidth - cw - 12;
    if (left < 12) left = 12;
    let top = rect.bottom + 8;
    const ch = card.offsetHeight || 120;
    if (top + ch > window.innerHeight - 12 && rect.top - ch - 8 > 12) {
      top = rect.top - ch - 8;
    }
    card.style.left = Math.round(left) + 'px';
    card.style.top = Math.round(top) + 'px';
  }

  async function showPreviewForChip(chip) {
    const etype = chip.getAttribute('data-bl-type');
    const eid = chip.getAttribute('data-bl-id');
    if (!etype || !eid) return;
    const key = etype + ':' + eid;
    let data = previewCache.get(key);
    if (!data) {
      try {
        const resp = await fetch(
          '/api/links/preview?type=' + encodeURIComponent(etype) + '&id=' + encodeURIComponent(eid),
          { credentials: 'same-origin', headers: { Accept: 'application/json' } }
        );
        if (!resp.ok) return;
        const json = await resp.json();
        if (!json.success || !json.preview) return;
        data = json.preview;
        previewCache.set(key, data);
      } catch (_) {
        return;
      }
    }
    if (activeChip !== chip || !chip.isConnected) {
      hidePreviewImmediate();
      return;
    }
    const card = ensurePreviewCard();
    const meta = ENTITY_META[etype] || { icon: 'ph-link-simple', label: 'Объект' };
    card.innerHTML = '';

    const top = document.createElement('div');
    top.className = 'bl-preview-top';
    const typeEl = document.createElement('span');
    typeEl.className = 'bl-preview-type';
    typeEl.innerHTML = '<i class="ph-bold ' + escHtml(data.icon || meta.icon) + '" aria-hidden="true"></i>';
    typeEl.appendChild(document.createTextNode(' ' + meta.label));
    top.appendChild(typeEl);
    if (data.status) {
      const st = document.createElement('span');
      st.className = 'bl-preview-status';
      st.textContent = data.status;
      top.appendChild(st);
    }

    const title = document.createElement('div');
    title.className = 'bl-preview-title';
    title.textContent = data.title || '';

    const sub = document.createElement('div');
    sub.className = 'bl-preview-sub';
    sub.textContent = data.subtitle || '';

    card.append(top, title);
    if (data.subtitle) card.appendChild(sub);
    if (data.snippet) {
      const sn = document.createElement('div');
      sn.className = 'bl-preview-snippet';
      sn.textContent = data.snippet;
      card.appendChild(sn);
    }
    card.hidden = false;
    positionCard(chip);
  }

  document.addEventListener('mouseover', function (e) {
    if (activeChip && !activeChip.isConnected) hidePreviewImmediate();
    const chip = e.target.closest('.bl-chip[data-bl-type][data-bl-id]');
    if (!chip) return;
    if (e.target.closest('.bl-chip-remove')) {
      hidePreviewImmediate();
      return;
    }
    window.clearTimeout(hideTimer);
    if (activeChip === chip) return;
    activeChip = chip;
    window.clearTimeout(previewTimer);
    previewTimer = window.setTimeout(function () {
      if (!chip.isConnected) { hidePreviewImmediate(); return; }
      showPreviewForChip(chip);
    }, 200);
  });
  document.addEventListener('mouseout', function (e) {
    if (activeChip && !activeChip.isConnected) { hidePreviewImmediate(); return; }
    const chip = e.target.closest('.bl-chip[data-bl-type][data-bl-id]');
    if (!chip) return;
    const related = e.relatedTarget;
    if (related && (chip.contains(related) || (previewCard && previewCard.contains(related)))) return;
    scheduleHidePreview();
  });
  window.addEventListener('scroll', hidePreviewImmediate, { passive: true, capture: true });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && previewCard && !previewCard.hidden) {
      hidePreviewImmediate();
    }
  });

  async function loadBacklinks(container, targetType, targetId, opts) {
    if (!container || !targetType || !targetId) return;
    opts = opts || {};
    container.innerHTML = '';
    try {
      const resp = await fetch(
        '/api/links/backlinks?type=' + encodeURIComponent(targetType) + '&id=' + encodeURIComponent(targetId),
        { credentials: 'same-origin', headers: { Accept: 'application/json' } }
      );
      if (!resp.ok) {
        if (opts.hideWhenEmpty) container.hidden = true;
        return;
      }
      const data = await resp.json();
      const links = (data && Array.isArray(data.backlinks)) ? data.backlinks : [];
      if (!links.length) {
        if (opts.hideWhenEmpty) {
          container.hidden = true;
          return;
        }
        container.hidden = false;
        container.innerHTML =
          '<div class="bl-backlinks">' +
          '<div class="bl-backlinks-head"><span><i class="ph-bold ph-link-simple" aria-hidden="true"></i> Упомянуто в…</span><span class="bl-backlinks-count">0</span></div>' +
          '<div class="bl-backlinks-empty">Пока нет обратных ссылок из заметок или итогов уроков.</div>' +
          '</div>';
        return;
      }

      container.hidden = false;
      const box = document.createElement('div');
      box.className = 'bl-backlinks';
      const head = document.createElement('div');
      head.className = 'bl-backlinks-head';
      head.innerHTML = '<span><i class="ph-bold ph-link-simple" aria-hidden="true"></i> Упомянуто в…</span>';
      const cnt = document.createElement('span');
      cnt.className = 'bl-backlinks-count';
      cnt.textContent = String(links.length);
      head.appendChild(cnt);

      const list = document.createElement('div');
      list.className = 'bl-backlinks-list';
      links.forEach(function (item) {
        const a = document.createElement('a');
        a.className = 'bl-backlink-item';
        a.href = item.source_url || '#';
        const ic = document.createElement('i');
        ic.className = 'ph-bold ' + (item.icon || 'ph-link-simple');
        ic.setAttribute('aria-hidden', 'true');
        const copy = document.createElement('div');
        copy.className = 'bl-backlink-copy';
        const t = document.createElement('div');
        t.className = 'bl-backlink-title';
        t.textContent = item.source_title || item.source_label || 'Запись';
        const m = document.createElement('div');
        m.className = 'bl-backlink-meta';
        const visLabel = item.visibility === 'private_teacher' ? 'Личное' : 'Семье';
        m.textContent = (item.source_label || 'Запись') + ' · ' + visLabel;
        copy.append(t, m);
        const arr = document.createElement('i');
        arr.className = 'ph-bold ph-arrow-up-right';
        arr.setAttribute('aria-hidden', 'true');
        a.append(ic, copy, arr);
        list.appendChild(a);
      });
      box.append(head, list);
      container.appendChild(box);
    } catch (_) {
      if (opts.hideWhenEmpty) container.hidden = true;
    }
  }

  function init() {
    attachAll(document);
    hydrateContainers(document);
    const mo = new MutationObserver(function (mutations) {
      mutations.forEach(function (mut) {
        mut.addedNodes.forEach(function (n) {
          if (n && n.nodeType === 1) {
            if (n.matches && n.matches('textarea[data-boolinks="1"]')) attach(n);
            else attachAll(n);
          }
        });
      });
    });
    mo.observe(document.body, { childList: true, subtree: true });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  window.BooLinks = {
    attach: attach,
    attachAll: attachAll,
    setContext: setContext,
    syncFromTextarea: syncFromTextarea,
    hasTokens: hasTokens,
    resolveBatch: resolveBatch,
    renderHtml: renderHtml,
    hydrateContainers: hydrateContainers,
    loadBacklinks: loadBacklinks,
    openPickerForTextarea: openPickerForTextarea,
    formatToken: formatToken,
  };
})();
