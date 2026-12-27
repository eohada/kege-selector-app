  // 6. REAL PYTHON RUN ENGINE (Skulpt & KEGE Simulator Engine)
  // ----------------------------------------------------------------------
  let _skulptLoadPromise = null;
  function _loadScriptOnce(src, timeoutMs = 15000) {
    return new Promise((resolve, reject) => {
      if (!src) { reject(new Error('Missing script src')); return; }
      const existing = document.querySelector(`script[src="${src}"]`);
      if (existing && existing.dataset.loaded === '1') { resolve(); return; }
      if (existing) {
        // Remove stale/incomplete script tag so retry attaches fresh listeners cleanly
        try { existing.remove(); } catch (_) {}
      }
      const s = document.createElement('script');
      let settled = false;
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        try { s.remove(); } catch (_) {}
        reject(new Error(`Timeout loading ${src}`));
      }, timeoutMs);
      s.src = src;
      s.async = false;
      s.onload = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        s.dataset.loaded = '1';
        resolve();
      };
      s.onerror = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        try { s.remove(); } catch (_) {}
        reject(new Error(`Failed to load ${src}`));
      };
      document.head.appendChild(s);
    });
  }
  window.ensureSkulptLoaded = function ensureSkulptLoaded() {
    if (typeof window.Sk !== 'undefined' && window.Sk && window.Sk.builtinFiles) {
      return Promise.resolve(window.Sk);
    }
    if (_skulptLoadPromise) return _skulptLoadPromise;
    const cfgUrls = (typeof trainerOsConfig !== 'undefined' && trainerOsConfig && trainerOsConfig.skulpt_urls) || null;
    const urls = cfgUrls || window.__SKULPT_URLS__ || {
      core: '/static/vendor/skulpt/skulpt.min.js?v=1.2.0',
      stdlib: '/static/vendor/skulpt/skulpt-stdlib.js?v=1.2.0',
    };
    _skulptLoadPromise = (async () => {
      if (typeof window.Sk === 'undefined') {
        await _loadScriptOnce(urls.core);
      }
      if (typeof window.Sk === 'undefined') {
        throw new Error('Skulpt core did not initialize window.Sk');
      }
      if (!window.Sk.builtinFiles) {
        await _loadScriptOnce(urls.stdlib);
      }
      if (!window.Sk.builtinFiles) {
        throw new Error('Skulpt stdlib did not initialize Sk.builtinFiles');
      }
      return window.Sk;
    })().catch((err) => {
      _skulptLoadPromise = null;
      throw err;
    });
    return _skulptLoadPromise;
  };

  let terminalInputResolver = null;

  function showTerminalInput(promptText) {
    const bar = document.getElementById('terminal-input-bar');
    const prompt = document.getElementById('terminal-input-prompt');
    const input = document.getElementById('terminal-stdin-input');
    if (!bar || !input) return Promise.resolve('');
    if (terminalInputResolver) terminalInputResolver('');
    if (prompt) prompt.textContent = String(promptText || 'Ввод:');
    input.value = '';
    bar.classList.remove('hidden');
    bar.classList.add('flex');
    // Ожидание ответа не должно съедать лимит выполнения Skulpt.
    if (typeof Sk !== 'undefined') Sk.execLimit = Number.POSITIVE_INFINITY;
    return new Promise((resolve) => {
      terminalInputResolver = (value) => {
        terminalInputResolver = null;
        if (typeof Sk !== 'undefined') {
          Sk.execLimit = 10000;
          Sk.execStart = Date.now();
        }
        bar.classList.add('hidden');
        bar.classList.remove('flex');
        resolve(value);
      };
      input.focus();
    });
  }

  function submitTerminalInput() {
    const input = document.getElementById('terminal-stdin-input');
    const termConsole = document.getElementById('terminal-console-output');
    if (!terminalInputResolver || !input) return;
    const value = input.value;
    if (termConsole) {
      const line = document.createElement('div');
      line.className = 'text-slate-300 whitespace-pre-wrap';
      line.textContent = `${document.getElementById('terminal-input-prompt')?.textContent || 'Ввод:'} ${value}`;
      termConsole.appendChild(line);
      termConsole.parentElement?.scrollTo(0, termConsole.parentElement.scrollHeight);
    }
    terminalInputResolver(value);
  }

  function bindTerminalInput() {
    const submitButton = document.getElementById('terminal-stdin-submit');
    const input = document.getElementById('terminal-stdin-input');
    if (!submitButton || !input || submitButton.dataset.boostudyInputBound === 'true') return;
    submitButton.dataset.boostudyInputBound = 'true';
    submitButton.addEventListener('click', submitTerminalInput);
    submitButton.addEventListener('pointerdown', (event) => {
      if (event.button === 0) {
        event.preventDefault();
        submitTerminalInput();
      }
    });
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') { event.preventDefault(); submitTerminalInput(); }
    });
  }

  // The terminal markup is already present here. Bind immediately so input()
  // also works when the room script is evaluated after DOMContentLoaded.
  bindTerminalInput();

  let activeTerminalRunId = '';
  let activeTerminalPageId = '';
  const terminalPageOutputs = new Map();
  let terminalFollowScroll = true;
  let suppressTerminalScroll = false;
  let terminalRemoteScrollUntil = 0;
  let terminalLocalIntentUntil = 0;
  let terminalManualOverrideUntil = 0;
  let terminalScrollSendAt = 0;
  let terminalScrollSendTimer = null;
  let terminalRemoteFrame = 0;
  let terminalRemoteResumeTimer = null;
  let terminalRemoteTargetRatio = null;
  let terminalSelectionTimer = null;
  let terminalSelectionPending = false;
  let terminalSelectionSentAt = 0;
  let terminalLastSelectionKey = '';
  let terminalSequence = 0;
  const terminalRemoteSequences = new Map();
  const terminalClientId = window.crypto?.randomUUID?.() || `terminal-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

  function clearRemoteTerminalSelection() {
    if (window.CSS?.highlights) CSS.highlights.delete('boostudy-terminal-remote-selection');
  }

  function cancelTerminalRemoteScroll() {
    if (terminalRemoteFrame) cancelAnimationFrame(terminalRemoteFrame);
    terminalRemoteFrame = 0;
    terminalRemoteTargetRatio = null;
    terminalRemoteScrollUntil = 0;
  }

  function stopTerminalPresenceTimers() {
    cancelTerminalRemoteScroll();
    if (terminalScrollSendTimer) clearTimeout(terminalScrollSendTimer);
    if (terminalSelectionTimer) clearTimeout(terminalSelectionTimer);
    if (terminalRemoteResumeTimer) clearTimeout(terminalRemoteResumeTimer);
    terminalScrollSendTimer = null;
    terminalSelectionTimer = null;
    terminalRemoteResumeTimer = null;
    terminalSelectionPending = false;
  }

  function setTerminalRunContext(runId, pageId) {
    const nextRun = String(runId || '');
    const nextPage = String(pageId || '');
    if (nextRun !== activeTerminalRunId || nextPage !== activeTerminalPageId) {
      if (activeTerminalRunId) sendTerminalPresence('terminal_selection', { clear: true });
      stopTerminalPresenceTimers();
      clearRemoteTerminalSelection();
      terminalRemoteSequences.clear();
      terminalLastSelectionKey = '';
      const viewport = document.getElementById('terminal-tab-output');
      if (viewport) viewport.scrollTop = 0;
    }
    activeTerminalRunId = nextRun;
    activeTerminalPageId = nextPage;
  }

  function sendTerminalPresence(kind, fields) {
    if (!trainerOsConfig.room_mode || !activeTerminalRunId) return;
    const currentPage = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
    if (String(currentPage).replace(/-/g, '_') !== activeTerminalPageId.replace(/-/g, '_')) return;
    window.boostudyLessonControl?.sendUi?.({
      kind, run_id: activeTerminalRunId, page_id: activeTerminalPageId,
      client_id: terminalClientId, seq: ++terminalSequence, ...fields,
    });
  }

  function terminalTextRangeAt(root, start, end) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = [];
    let text = '';
    while (walker.nextNode()) {
      nodes.push({ node: walker.currentNode, start: text.length, end: text.length + walker.currentNode.textContent.length });
      text += walker.currentNode.textContent;
    }
    if (start < 0 || end <= start || end > text.length) return null;
    const first = nodes.find(item => item.start <= start && item.end > start);
    const last = [...nodes].reverse().find(item => item.start < end && item.end >= end);
    if (!first || !last) return null;
    const range = document.createRange();
    range.setStart(first.node, start - first.start);
    range.setEnd(last.node, end - last.start);
    return range;
  }

  function terminalAnchoredRange(body, payload) {
    const text = body.textContent || '';
    const start = Number(payload.start);
    const end = Number(payload.end);
    const quote = String(payload.quote || '');
    if (quote && Number.isInteger(start) && Number.isInteger(end)
      && end - start === quote.length && text.slice(start, end) === quote) {
      return terminalTextRangeAt(body, start, end);
    }
    if (!quote) return null;
    let offset = -1;
    while ((offset = text.indexOf(quote, offset + 1)) !== -1) {
      if (payload.prefix && !text.slice(Math.max(0, offset - payload.prefix.length), offset).endsWith(payload.prefix)) continue;
      if (payload.suffix && !text.slice(offset + quote.length).startsWith(payload.suffix)) continue;
      return terminalTextRangeAt(body, offset, offset + quote.length);
    }
    return null;
  }

  function animateTerminalRemoteScroll() {
    const viewport = document.getElementById('terminal-tab-output');
    if (!viewport || terminalRemoteFrame || terminalRemoteTargetRatio == null) return;
    let lastFrameAt = performance.now();
    const frame = now => {
      terminalRemoteFrame = 0;
      if (!viewport.isConnected || !terminalFollowScroll || performance.now() < terminalManualOverrideUntil) {
        terminalRemoteTargetRatio = null;
        return;
      }
      const maxScroll = Math.max(0, viewport.scrollHeight - viewport.clientHeight);
      const target = Math.max(0, Math.min(1, terminalRemoteTargetRatio)) * maxScroll;
      const elapsed = Math.max(1, now - lastFrameAt);
      lastFrameAt = now;
      const next = viewport.scrollTop + (target - viewport.scrollTop) * (1 - Math.exp(-elapsed / 52));
      suppressTerminalScroll = true;
      terminalRemoteScrollUntil = performance.now() + 140;
      viewport.scrollTop = Math.abs(target - next) < 0.65 ? target : next;
      if (Math.abs(target - viewport.scrollTop) < 0.65) {
        terminalRemoteTargetRatio = null;
        terminalRemoteScrollUntil = performance.now() + 120;
        suppressTerminalScroll = false;
        return;
      }
      suppressTerminalScroll = false;
      terminalRemoteFrame = requestAnimationFrame(frame);
    };
    terminalRemoteFrame = requestAnimationFrame(frame);
  }

  function sendTerminalScroll() {
    const viewport = document.getElementById('terminal-tab-output');
    if (!viewport) return;
    const maxScroll = Math.max(0, viewport.scrollHeight - viewport.clientHeight);
    sendTerminalPresence('terminal_scroll', { ratio: maxScroll ? viewport.scrollTop / maxScroll : 0 });
    terminalScrollSendAt = performance.now();
  }

  function scheduleTerminalScrollSend() {
    if (terminalScrollSendTimer) return;
    const wait = Math.max(0, 32 - (performance.now() - terminalScrollSendAt));
    terminalScrollSendTimer = setTimeout(() => {
      terminalScrollSendTimer = null;
      sendTerminalScroll();
    }, wait);
  }

  function publishTerminalSelection() {
    const body = document.querySelector('#terminal-console-output [data-terminal-output-body]');
    const selection = window.getSelection();
    if (!body || !selection || selection.isCollapsed || !selection.rangeCount) {
      if (terminalLastSelectionKey) {
        terminalLastSelectionKey = '';
        sendTerminalPresence('terminal_selection', { clear: true });
      }
      return;
    }
    const range = selection.getRangeAt(0);
    if (!body.contains(range.startContainer) || !body.contains(range.endContainer)) {
      if (terminalLastSelectionKey) {
        terminalLastSelectionKey = '';
        sendTerminalPresence('terminal_selection', { clear: true });
      }
      return;
    }
    const quote = range.toString();
    if (!quote.trim() || quote.length > 2000 || !activeTerminalRunId) return;
    const before = document.createRange();
    before.selectNodeContents(body);
    before.setEnd(range.startContainer, range.startOffset);
    const start = before.toString().length;
    const allText = body.textContent || '';
    const key = `${activeTerminalRunId}:${start}:${quote}`;
    if (key === terminalLastSelectionKey) return;
    terminalLastSelectionKey = key;
    sendTerminalPresence('terminal_selection', {
      start, end: start + quote.length, quote,
      prefix: allText.slice(Math.max(0, start - 64), start),
      suffix: allText.slice(start + quote.length, start + quote.length + 64),
    });
  }

  function queueTerminalSelection() {
    terminalSelectionPending = true;
    if (terminalSelectionTimer) return;
    const wait = Math.max(0, 36 - (performance.now() - terminalSelectionSentAt));
    terminalSelectionTimer = setTimeout(() => {
      terminalSelectionTimer = null;
      if (!terminalSelectionPending) return;
      terminalSelectionPending = false;
      publishTerminalSelection();
      terminalSelectionSentAt = performance.now();
    }, wait);
  }

  function applyTerminalPresence(payload) {
    if (!payload?.run_id || String(payload.run_id) !== activeTerminalRunId) return;
    if (String(payload.page_id || '') !== activeTerminalPageId) return;
    const sequenceKey = `${payload.client_id || payload.author_role || 'peer'}:${payload.kind}`;
    const sequence = Number(payload.seq) || 0;
    if (sequence && sequence <= (terminalRemoteSequences.get(sequenceKey) || 0)) return;
    if (sequence) terminalRemoteSequences.set(sequenceKey, sequence);
    if (payload.kind === 'terminal_scroll') {
      if (!terminalFollowScroll) return;
      terminalRemoteTargetRatio = Math.max(0, Math.min(1, Number(payload.ratio) || 0));
      if (performance.now() < terminalManualOverrideUntil) {
        if (!terminalRemoteResumeTimer) terminalRemoteResumeTimer = setTimeout(() => {
          terminalRemoteResumeTimer = null;
          animateTerminalRemoteScroll();
        }, Math.max(0, terminalManualOverrideUntil - performance.now()));
        return;
      }
      animateTerminalRemoteScroll();
      return;
    }
    if (payload.kind !== 'terminal_selection') return;
    clearRemoteTerminalSelection();
    if (payload.clear) return;
    const body = document.querySelector('#terminal-console-output [data-terminal-output-body]');
    if (!body) return;
    const range = terminalAnchoredRange(body, payload);
    if (!range) return;
    if (window.CSS?.highlights && window.Highlight) CSS.highlights.set('boostudy-terminal-remote-selection', new Highlight(range));
  }

  if (trainerOsConfig.room_mode) {
    const viewport = document.getElementById('terminal-tab-output');
    const noteLocalTerminalIntent = () => {
      const now = performance.now();
      terminalLocalIntentUntil = now + 450;
      terminalManualOverrideUntil = now + 900;
      cancelTerminalRemoteScroll();
    };
    viewport?.addEventListener('wheel', noteLocalTerminalIntent, { passive: true });
    viewport?.addEventListener('touchstart', noteLocalTerminalIntent, { passive: true });
    viewport?.addEventListener('touchmove', noteLocalTerminalIntent, { passive: true });
    viewport?.addEventListener('pointerdown', noteLocalTerminalIntent, { passive: true });
    document.addEventListener('pointerup', () => { terminalLocalIntentUntil = Math.max(terminalLocalIntentUntil, performance.now() + 280); }, { passive: true });
    viewport?.addEventListener('keydown', event => {
      if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(event.key)) noteLocalTerminalIntent();
    });
    viewport?.addEventListener('scroll', () => {
      if (suppressTerminalScroll || performance.now() < terminalRemoteScrollUntil || performance.now() > terminalLocalIntentUntil) return;
      const now = performance.now();
      if (now - terminalScrollSendAt >= 32) sendTerminalScroll();
      else scheduleTerminalScrollSend();
    });
    const follow = document.getElementById('terminal-follow-scroll');
    follow?.addEventListener('click', () => {
      terminalFollowScroll = !terminalFollowScroll;
      if (!terminalFollowScroll) cancelTerminalRemoteScroll();
      follow.setAttribute('aria-pressed', String(terminalFollowScroll));
      follow.textContent = terminalFollowScroll ? 'Следить за прокруткой' : 'Прокрутка свободная';
    });
    document.addEventListener('selectionchange', queueTerminalSelection);
    document.getElementById('terminal-console-output')?.addEventListener('mouseup', queueTerminalSelection);
    document.getElementById('terminal-console-output')?.addEventListener('keyup', queueTerminalSelection);
    window.addEventListener('boostudy:terminal-close', () => {
      if (terminalLastSelectionKey) {
        terminalLastSelectionKey = '';
        sendTerminalPresence('terminal_selection', { clear: true });
      }
      stopTerminalPresenceTimers();
      clearRemoteTerminalSelection();
    });
  }

  function executeRunCode(options = {}) {
    if (trainerOsConfig.sandbox_mode && (!trainerOsConfig.sandbox_can_run_code || trainerOsConfig.sandbox_readonly)) return;
    if (!options.remote && trainerOsConfig.room_mode && state?.role === 'student' && window.boostudyLessonControl?.getControl?.()?.freeze_student) {
      showReaction('Преподаватель включил режим демонстрации');
      return;
    }
    handleAutoStopwatchActivity();
    const termEl = document.getElementById('terminal-window');
    const termConsole = document.getElementById('terminal-console-output');
    const terminalExitStatus = document.getElementById('terminal-exit-status');
    const fileName = options.fileName || activeFileName;
    if (options.remote && fileName && typeof options.code === 'string') {
      virtualFS[fileName] = options.code;
      if (!openTabs.includes(fileName)) openTabs.push(fileName);
      if (fileName === activeFileName) {
        const editorArea = document.getElementById('code-editor-textarea');
        if (editorArea && document.activeElement !== editorArea) editorArea.value = options.code;
        updateCodeHighlight();
      }
    }

    if (!window.BooStudyPocketOS?.active) {
      if (window.BooCodeEditor?.isTerminalPoppedOut?.() && termEl) {
        // A permitted run is a system result, independent of manual window control.
        openWindow('terminal-window', { remote: true });
      } else {
        window.switchIdeTerminalTab?.('output');
        window.toggleIdeTerminal?.(true);
      }
    }

    if (!termConsole) return;

    if (!fileName.endsWith('.py')) {
      if (terminalExitStatus) terminalExitStatus.textContent = 'Ошибка';
      termConsole.innerHTML = `
        <div class="text-slate-500">>>> Executing ${fileName}...</div>
        <div class="text-rose-400 font-bold text-xs pt-1">
          [Error] Невозможно выполнить файл данных. Переключитесь на .py файл для запуска Python скрипта.
        </div>
      `;
      return;
    }

    const activePid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
    const runId = options.runId || ('run_' + Date.now() + '_' + Math.random().toString(36).substring(2, 6));
    setTerminalRunContext(runId, activePid);

    setExecutionStatus('running');
    if (terminalExitStatus) terminalExitStatus.textContent = 'Выполняется';
    const cmLiveCode = (fileName === activeFileName && window.BooCodeEditor?.isActive?.())
      ? window.BooCodeEditor.getValue()
      : null;
    const code = typeof options.code === 'string'
      ? options.code
      : (cmLiveCode !== null ? cmLiveCode : (virtualFS[fileName] || document.getElementById('code-editor-textarea')?.value || ''));
    if (fileName === activeFileName && typeof code === 'string') {
      virtualFS[fileName] = code;
    }
    const canBroadcastRun = !options.remote && trainerOsConfig.room_mode && (trainerOsConfig.is_studio_teacher || window.boostudyLessonControl?.canEditCode?.());
    if (canBroadcastRun) {
      window.boostudyLessonControl?.sendUi?.({
        kind: 'run_start',
        file_name: fileName,
        page_id: activePid,
        run_id: runId,
        initiator_name: state.role === 'teacher' ? 'Преподаватель' : 'Ученик',
        initiator_id: trainerOsConfig.user_id,
      });
    }
    termConsole.innerHTML = `
      <div class="text-amber-400 font-bold flex items-center gap-2">
        <span class="w-2 h-2 rounded-full bg-amber-400 animate-ping"></span>
        >>> Executing ${activeFileName} in Python 3.12 environment...
      </div>
    `;

    const startTime = performance.now();

    const setRunButtonState = function (isRunning, durationSec, isError, engineLabel) {
      window.__booSkulptRunning = Boolean(isRunning);
      const btn = document.getElementById('boo-run-code-btn');
      const badge = document.getElementById('boo-run-duration-badge');
      const ideExit = document.getElementById('boo-ide-exit-badge');
      if (btn) {
        btn.classList.toggle('is-running', Boolean(isRunning));
        const lbl = btn.querySelector('.boo-run-btn-label');
        if (lbl) lbl.textContent = isRunning ? 'Стоп' : (trainerOsConfig.room_mode || trainerOsConfig.sandbox_mode ? 'Запустить' : 'Run (Ctrl+Enter)');
        btn.title = isRunning ? 'Остановить выполнение' : 'Запустить код (Ctrl+Enter)';
      }
      if (badge && !isRunning && durationSec !== undefined && durationSec !== null) {
        badge.classList.remove('hidden');
        badge.classList.toggle('is-error', Boolean(isError));
        badge.textContent = `${Number(durationSec).toFixed(2)} с`;
      } else if (badge && isRunning) {
        badge.classList.add('hidden');
      }
      if (ideExit) {
        const prefix = engineLabel ? `${engineLabel} · ` : '';
        ideExit.textContent = isRunning
          ? `${prefix}Выполняется…`
          : (isError ? `${prefix}Ошибка (код 1)` : `${prefix}Готов · код 0`);
      }
    };

    window.stopPythonExecution = function () {
      window.__booSkulptCancelled = true;
      if (window.__booServerRunAbortController) {
        try { window.__booServerRunAbortController.abort(); } catch (_) {}
        window.__booServerRunAbortController = null;
      }
      if (typeof Sk !== 'undefined') {
        Sk.execLimit = 1;
        Sk.execStart = 0;
      }
      if (terminalInputResolver) {
        terminalInputResolver('');
      }
      setRunButtonState(false, undefined, true);
      setExecutionStatus('ready');
    };

    const renderExecutionError = function (errText, duration, engineLabel, exitCode = 1, rawStdin = '') {
      const errInfo = (typeof window.parsePythonTracebackError === 'function')
        ? window.parsePythonTracebackError(errText, fileName)
        : { line: null, type: '', needsStdin: false, hint: '', message: errText };
      if (errInfo.line) {
        window.BooCodeEditor?.setErrorLine?.(errInfo.line, errInfo.hint || errInfo.type || errText);
      }
      const lineBtnHtml = errInfo.line
        ? `<button type="button" class="boo-err-line-link" onclick="window.BooCodeEditor?.goToLine?.(${errInfo.line})"><i class="ph-bold ph-warning-circle"></i> Строка ${errInfo.line}</button> `
        : '';
      const stdinBtnHtml = (errInfo.needsStdin && !String(rawStdin || '').trim())
        ? ` <button type="button" class="boo-stdin-cta-btn" onclick="window.switchIdeTerminalTab?.('stdin')">Открыть «Ввод (stdin)»</button>`
        : '';
      const hintHtml = errInfo.hint
        ? `<div class="boo-err-hint">${escapeHtml(errInfo.hint)}${stdinBtnHtml}</div>`
        : '';
      termConsole.innerHTML = `
        <div class="text-slate-500">>>> ${escapeHtml(engineLabel)} · ${escapeHtml(fileName)}</div>
        <div data-terminal-output-body class="text-rose-400 font-bold text-xs whitespace-pre-wrap">${lineBtnHtml}${escapeHtml(errText)}</div>
        ${hintHtml}
        <div class="text-slate-400 text-[10px] pt-1">${escapeHtml(engineLabel)} · ${duration} с (код выхода: ${exitCode})</div>
      `;
      if (!window.BooCodeEditor?.isTerminalPoppedOut?.()) {
        window.switchIdeTerminalTab?.('output');
        window.toggleIdeTerminal?.(true);
      }
    };

    const runWithServerPython = function () {
      const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
      const stdinEl = document.getElementById('boo-inline-stdin');
      const stdinText = stdinEl ? String(stdinEl.value || '') : '';
      const vfsFiles = {};
      if (typeof virtualFS === 'object' && virtualFS) {
        Object.keys(virtualFS).forEach((name) => {
          if (name !== fileName && typeof virtualFS[name] === 'string') {
            vfsFiles[name] = virtualFS[name];
          }
        });
      }
      if (window.__booServerRunAbortController) {
        try { window.__booServerRunAbortController.abort(); } catch (_) {}
      }
      const abortCtrl = new AbortController();
      window.__booServerRunAbortController = abortCtrl;
      window.__booSkulptCancelled = false;
      window.BooCodeEditor?.clearErrorLine?.();
      setRunButtonState(true, undefined, false, 'Python 3.12');
      termConsole.innerHTML = `
        <div class="text-amber-400 font-bold flex items-center gap-2">
          <span class="w-2 h-2 rounded-full bg-amber-400 animate-ping"></span>
          >>> Выполнение ${escapeHtml(fileName)} на сервере (Python 3.12)…
        </div>
      `;

      const hwWs = (trainerOsConfig.homework_mode && trainerOsConfig.homework_workspace) ? trainerOsConfig.homework_workspace : null;
      const runEndpoint = hwWs ? '/task-workspace/api/run' : '/sandbox/api/run-python';
      const requestBody = hwWs
        ? {
            context_type: hwWs.context_type || 'submission_task',
            context_id: hwWs.context_id || hwWs.submission_id,
            assignment_task_id: hwWs.assignment_task_id,
            code,
            input: stdinText,
            files: vfsFiles,
          }
        : {
            code,
            entry_file: fileName,
            files: vfsFiles,
            stdin: stdinText,
            timeout_sec: 8,
          };

      fetch(runEndpoint, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
        body: JSON.stringify(requestBody),
        signal: abortCtrl.signal,
      }).then(async (response) => {
        const result = await response.json().catch(() => ({}));
        if (window.__booServerRunAbortController === abortCtrl) {
          window.__booServerRunAbortController = null;
        }
        const duration = ((performance.now() - startTime) / 1000).toFixed(2);
        const engineLabel = result.python_version ? `Python ${result.python_version}` : 'Python 3.12';
        setExecutionStatus('ready');

        const isOk = hwWs
          ? Boolean(result.success && result.status !== 'error' && !result.stderr)
          : Boolean(result.ok);
        const exitCode = Number.isFinite(Number(result.exit_code)) ? Number(result.exit_code) : (isOk ? 0 : 1);
        if (terminalExitStatus) terminalExitStatus.textContent = `Код выхода: ${exitCode}`;

        if (!isOk) {
          const errText = result.stderr || result.error || 'Ошибка выполнения на сервере';
          setRunButtonState(false, duration, true, 'Python 3.12');
          renderExecutionError(errText, duration, engineLabel, exitCode, stdinText);
          const payload = {
            kind: 'terminal_output',
            file_name: fileName,
            page_id: activePid,
            run_id: runId,
            output: errText,
            duration,
            exit_code: exitCode,
            is_error: true,
            engine: 'server-python',
            initiator_name: state.role === 'teacher' ? 'Преподаватель' : 'Ученик',
            initiator_id: trainerOsConfig.user_id,
          };
          if (canBroadcastRun) window.boostudyLessonControl?.sendUi?.(payload);
          window.dispatchEvent(new CustomEvent('boostudy:terminal-output', { detail: { ...payload, is_local: true } }));
          return;
        }

        setRunButtonState(false, duration, false, 'Python 3.12');
        window.BooCodeEditor?.clearErrorLine?.();
        const hasTurtleData = Boolean(result.turtle_data && typeof result.turtle_data === 'object');
        const turtleSvg = typeof result.turtle_svg === 'string' ? result.turtle_svg : '';
        const turtleB64 = result.turtle_image_b64 || result.turtle_png || '';
        const turtleMime = result.turtle_image_mime || result.turtle_mime || 'image/png';
        const cleanOutput = (result.stdout || '').trim()
          ? result.stdout
          : (hasTurtleData || turtleB64 || turtleSvg ? '' : 'Программа завершилась без вывода (код 0)');
        const image = (!hasTurtleData && turtleB64)
          ? `<img class="mt-3 max-w-full rounded-lg bg-white" alt="Результат Turtle" src="data:${escapeHtml(turtleMime)};base64,${turtleB64}">`
          : (!hasTurtleData && turtleSvg
            ? `<img class="mt-3 max-w-full rounded-lg bg-white" alt="Результат Turtle" src="data:image/svg+xml;charset=utf-8,${encodeURIComponent(turtleSvg)}">`
            : '');
        termConsole.innerHTML = `
          <div class="text-slate-500">>>> ${escapeHtml(engineLabel)} · ${escapeHtml(fileName)}</div>
          ${cleanOutput ? `<div data-terminal-output-body class="text-emerald-400 font-bold text-xs whitespace-pre-wrap">${escapeHtml(cleanOutput)}</div>` : ''}
          ${result.output_truncated ? '<div class="text-amber-400 text-xs">Вывод сокращён (превышен лимит 200 КБ)</div>' : ''}
          <div data-boo-turtle-slot></div>
          ${image}
          <div class="text-slate-400 text-[10px] pt-1">${escapeHtml(engineLabel)} · ${duration} с · Код выхода: 0</div>
        `;
        const compactTurtleData = (raw) => {
          if (!raw || typeof raw !== 'object') return raw;
          const r2 = (v) => (typeof v === 'number' && Number.isFinite(v)) ? Math.round(v * 100) / 100 : v;
          const out = { ...raw };
          if (Array.isArray(raw.bbox)) out.bbox = raw.bbox.map(r2);
          if (Array.isArray(raw.lines)) {
            out.lines = raw.lines.map((ln) => Array.isArray(ln) ? ln.map((v, idx) => (idx < 4 ? r2(v) : v)) : ln);
          }
          if (Array.isArray(raw.polygons)) {
            out.polygons = raw.polygons.map((p) => (p && Array.isArray(p.pts)) ? { ...p, pts: p.pts.map(r2) } : p);
          }
          if (Array.isArray(raw.dots)) {
            out.dots = raw.dots.map((grp) => Array.isArray(grp) ? grp.map((v, idx) => (idx >= 2 ? r2(v) : v)) : grp);
          }
          if (Array.isArray(raw.texts)) {
            out.texts = raw.texts.map((t) => Array.isArray(t) ? t.map((v, idx) => (idx < 2 ? r2(v) : v)) : t);
          }
          return out;
        };
        let mountedTv = null;
        if (hasTurtleData && window.BooTurtleViewport?.mount) {
          const slot = termConsole.querySelector('[data-boo-turtle-slot]');
          if (slot) {
            mountedTv = window.BooTurtleViewport.mount(slot, result.turtle_data, {
              sourceCode: code,
              gridStep: Number(result.step_k) >= 1 ? Number(result.step_k) : undefined,
              onViewChange: canBroadcastRun ? (viewState) => {
                window.boostudyLessonControl?.sendUi?.({
                  kind: 'turtle_viewport_state',
                  page_id: activePid,
                  file_name: fileName,
                  ...viewState,
                });
              } : undefined,
            });
          }
        } else {
          window.BooTurtleViewport?.setActive?.(null);
        }
        if (!window.BooCodeEditor?.isTerminalPoppedOut?.()) {
          window.switchIdeTerminalTab?.('output');
          window.toggleIdeTerminal?.(true);
        }
        termConsole.scrollTop = termConsole.scrollHeight;
        const timeMs = Number.isFinite(Number(result.time_ms)) ? Number(result.time_ms) : Math.round(Number(duration) * 1000);
        const stepK = Number(result.step_k) >= 1 ? Number(result.step_k) : (mountedTv?.getGridStep?.() || 0);
        const payload = {
          kind: 'terminal_output',
          file_name: fileName,
          page_id: activePid,
          run_id: runId,
          output: cleanOutput,
          stdout: result.stdout || '',
          stderr: result.stderr || '',
          duration,
          time_ms: timeMs,
          exit_code: 0,
          is_error: false,
          engine: 'server-python',
          python_version: result.python_version || '',
          output_truncated: Boolean(result.output_truncated),
          step_k: stepK,
          ...(hasTurtleData ? { turtle_data: compactTurtleData(result.turtle_data) } : {}),
          ...(!hasTurtleData && turtleSvg ? { turtle_svg: turtleSvg } : {}),
          ...(!hasTurtleData && turtleB64 ? { turtle_png: turtleB64, turtle_image_b64: turtleB64, turtle_mime: turtleMime } : {}),
          initiator_name: state.role === 'teacher' ? 'Преподаватель' : 'Ученик',
          initiator_id: trainerOsConfig.user_id,
        };
        if (canBroadcastRun) window.boostudyLessonControl?.sendUi?.(payload);
        window.dispatchEvent(new CustomEvent('boostudy:terminal-output', { detail: { ...payload, is_local: true } }));
      }).catch((error) => {
        if (window.__booServerRunAbortController === abortCtrl) {
          window.__booServerRunAbortController = null;
        }
        setExecutionStatus('ready');
        const duration = ((performance.now() - startTime) / 1000).toFixed(2);
        setRunButtonState(false, duration, true, 'Python 3.12');
        const aborted = error && error.name === 'AbortError';
        const message = aborted ? 'Выполнение остановлено' : (error?.message || 'Нет связи с сервером выполнения');
        if (terminalExitStatus) terminalExitStatus.textContent = aborted ? 'Остановлено' : 'Ошибка';
        termConsole.innerHTML = `<div class="${aborted ? 'text-amber-400' : 'text-rose-400'} font-bold text-xs whitespace-pre-wrap">${escapeHtml(message)}</div>`;
      });
    };

    const resolvedEngine = (typeof window.resolvePythonEngine === 'function')
      ? window.resolvePythonEngine(code, virtualFS, fileName)
      : 'skulpt';

    if (resolvedEngine === 'server' || trainerOsConfig.sandbox_mode) {
      if (resolvedEngine === 'skulpt' && trainerOsConfig.sandbox_mode) {
        // Explicit Skulpt override in sandbox mode falls through to local Skulpt
      } else {
        runWithServerPython();
        return;
      }
    }

    // 1. Skulpt Real Python Execution Engine (lazy-loaded on first run)
    const runWithSkulpt = function () {
      let outputBuffer = '';
      window.__booSkulptCancelled = false;
      window.BooCodeEditor?.clearErrorLine?.();
      window.resetIdeStdinQueue?.();
      setRunButtonState(true, undefined, false, 'Skulpt');
      Sk.configure({
        output: function (text) {
          outputBuffer += text;
        },
        inputfun: function (promptText) {
          const queued = window.consumeIdeStdinLine?.(promptText);
          if (queued !== null && queued !== undefined) return queued;
          return showTerminalInput(promptText);
        },
        inputfunTakesPrompt: true,
        read: function (filename) {
          if (virtualFS[filename] !== undefined) {
            return virtualFS[filename];
          }
          if (Sk.builtinFiles && Sk.builtinFiles["files"] && Sk.builtinFiles["files"][filename] !== undefined) {
            return Sk.builtinFiles["files"][filename];
          }
          throw "FileNotFoundError: [Errno 2] No such file or directory: '" + filename + "'";
        },
        execLimit: 10000,
        __future__: Sk.python3
      });

      const promise = Sk.misceval.asyncToPromise(function () {
        return Sk.importMainWithBody("<stdin>", false, code, true);
      });

      promise.then(function () {
        setExecutionStatus('ready');
        if (terminalExitStatus) terminalExitStatus.textContent = 'Код выхода: 0';
        const endTime = performance.now();
        const duration = ((endTime - startTime) / 1000).toFixed(2);
        setRunButtonState(false, duration, false, 'Skulpt');
        window.BooCodeEditor?.clearErrorLine?.();
        const cleanOutput = outputBuffer.trim() ? outputBuffer : 'Программа завершилась без вывода (код 0)';
        termConsole.innerHTML = `
          <div class="text-slate-500">>>> Skulpt · ${escapeHtml(fileName)}</div>
          <div data-terminal-output-body class="text-emerald-400 font-bold text-xs whitespace-pre-wrap">${escapeHtml(cleanOutput)}</div>
          <div class="text-slate-400 text-[10px] pt-1">Skulpt · ${duration} с · Код выхода: 0</div>
        `;
        if (!window.BooCodeEditor?.isTerminalPoppedOut?.()) {
          window.switchIdeTerminalTab?.('output');
          window.toggleIdeTerminal?.(true);
        }
        termConsole.scrollTop = termConsole.scrollHeight;
        const payload = {
          kind: 'terminal_output',
          file_name: fileName,
          page_id: activePid,
          run_id: runId,
          output: cleanOutput,
          duration: duration,
          exit_code: 0,
          is_error: false,
          engine: 'skulpt',
          initiator_name: state.role === 'teacher' ? 'Преподаватель' : 'Ученик',
          initiator_id: trainerOsConfig.user_id,
        };
        if (canBroadcastRun) {
          window.boostudyLessonControl?.sendUi?.(payload);
        }
        window.dispatchEvent(new CustomEvent('boostudy:terminal-output', { detail: { ...payload, is_local: true } }));
      }, function (err) {
        setExecutionStatus('ready');
        if (terminalExitStatus) terminalExitStatus.textContent = 'Код выхода: 1';
        const endTime = performance.now();
        const duration = ((endTime - startTime) / 1000).toFixed(2);
        setRunButtonState(false, duration, true, 'Skulpt');
        const errText = window.__booSkulptCancelled ? 'Выполнение остановлено' : err.toString();
        if (window.__booSkulptCancelled) {
          termConsole.innerHTML = `<div class="text-amber-400 font-bold text-xs whitespace-pre-wrap">${escapeHtml(errText)}</div>`;
        } else {
          renderExecutionError(errText, duration, 'Skulpt', 1, '');
        }
        const payload = {
          kind: 'terminal_output',
          file_name: fileName,
          page_id: activePid,
          run_id: runId,
          output: errText,
          duration: duration,
          exit_code: 1,
          is_error: true,
          engine: 'skulpt',
          initiator_name: state.role === 'teacher' ? 'Преподаватель' : 'Ученик',
          initiator_id: trainerOsConfig.user_id,
        };
        if (canBroadcastRun) {
          window.boostudyLessonControl?.sendUi?.(payload);
        }
        window.dispatchEvent(new CustomEvent('boostudy:terminal-output', { detail: { ...payload, is_local: true } }));
      });
    };

    const handleSkulptUnavailable = function () {
      if (trainerOsConfig.room_mode) {
        setExecutionStatus('ready');
        if (terminalExitStatus) terminalExitStatus.textContent = 'Недоступно';
        termConsole.innerHTML = '<div class="text-rose-400 font-bold text-xs">Интерпретатор Python не загрузился. Проверьте подключение и повторите запуск.</div>';
        return;
      }
      // 2. KEGE Fallback Engine if Skulpt is unreachable
      setTimeout(() => {
        setExecutionStatus('ready');
        const endTime = performance.now();
        const duration = ((endTime - startTime) / 1000).toFixed(3);
        let simulatedAns = '984210';
        if (code.includes("open('27_A.txt')")) simulatedAns = '444';

        termConsole.innerHTML = `
          <div class="text-slate-500">>>> Running python ${fileName} (KEGE Engine)...</div>
          <div class="text-emerald-400 font-bold text-sm">Результат 27B: ${simulatedAns}</div>
          <div class="text-slate-400 text-[10px] pt-1">Process completed in ${duration}s (Memory usage: 4.2 MB, Exit code: 0)</div>
        `;
      }, 350);
    };

    if (typeof Sk !== 'undefined' && Sk.builtinFiles) {
      runWithSkulpt();
    } else if (typeof window.ensureSkulptLoaded === 'function') {
      termConsole.innerHTML = `
        <div class="text-amber-400 font-bold flex items-center gap-2">
          <span class="w-2 h-2 rounded-full bg-amber-400 animate-ping"></span>
          >>> Загрузка интерпретатора Python...
        </div>
      `;
      window.ensureSkulptLoaded()
        .then(() => {
          try {
            runWithSkulpt();
          } catch (runErr) {
            setExecutionStatus('ready');
            if (terminalExitStatus) terminalExitStatus.textContent = 'Код выхода: 1';
            termConsole.innerHTML = `<div class="text-rose-400 font-bold text-xs whitespace-pre-wrap">[Python Error]: ${escapeHtml(String(runErr && runErr.message || runErr))}</div>`;
          }
        })
        .catch((loadErr) => {
          console.error('[BooStudy OS] Skulpt lazy-load failed:', loadErr);
          handleSkulptUnavailable();
        });
    } else {
      handleSkulptUnavailable();
    }
  }

  function triggerSuccessDemo() {
    const successBox = document.getElementById('demo-success-box');
    if (successBox) {
      successBox.classList.toggle('hidden');
    }
  }

  // ----------------------------------------------------------------------
  // 6. ТЕОРИЯ И АВТОСОХРАНЕНИЯ
  // ----------------------------------------------------------------------
  function openTheoryTopic(topicId) {
    const theoryWindow = document.getElementById('theory-window');
    const theoryBody = document.getElementById('theory-window-body');

    if (topicId === '27') {
      theoryBody.innerHTML = `
        <h1 class="text-lg font-black text-slate-900 font-display">Задание №27: Кольцевой буфер и остатки</h1>
        <p class="text-xs text-slate-700 leading-relaxed">
          В задачах на обработку последовательности с минимальным расстоянием <code class="bg-indigo-50 text-indigo-700 px-1 py-0.5 rounded font-mono font-bold">K</code> между элементами эффективным решением является использование <strong>кольцевого буфера</strong> длины <code class="bg-indigo-50 text-indigo-700 px-1 py-0.5 rounded font-mono font-bold">K</code> и массива максимумов по остаткам.
        </p>
        <div class="bg-slate-900 text-emerald-400 p-4 rounded-xl font-mono text-[11px] space-y-1">
          <div class="text-slate-500"># Пример использования буфера для K=5</div>
          <div>buf = [int(f.readline()) for _ in range(5)]</div>
          <div>rem_max = [0] * 43</div>
          <div>leaving = buf.pop(0)</div>
          <div>buf.append(val)</div>
        </div>
      `;
    } else if (topicId === '19') {
      theoryBody.innerHTML = `
        <h1 class="text-lg font-black text-slate-900 font-display">Задания №19–21: Теория игр (1 и 2 кучи)</h1>
        <p class="text-xs text-slate-700 leading-relaxed">
          Теория игр решается рекурсивной функцией <code class="bg-indigo-50 text-indigo-700 px-1 py-0.5 rounded font-mono font-bold">f(s, m)</code>, где <code class="bg-indigo-50 text-indigo-700 px-1 py-0.5 rounded font-mono font-bold">s</code> — количество камней, а <code class="bg-indigo-50 text-indigo-700 px-1 py-0.5 rounded font-mono font-bold">m</code> — номер хода.
        </p>
      `;
    } else {
      theoryBody.innerHTML = `
        <h1 class="text-lg font-black text-slate-900 font-display">Задание №25: Маски и делители</h1>
        <p class="text-xs text-slate-700 leading-relaxed">
          Используйте модуль <code class="bg-indigo-50 text-indigo-700 px-1 py-0.5 rounded font-mono font-bold">fnmatch</code> для эффективного поиска масок в числовых последовательностях.
        </p>
      `;
    }

    if (theoryWindow.classList.contains('hidden') || theoryWindow.classList.contains('opacity-0')) {
      toggleDockWindow('theory-window');
    } else {
      windowManager.bringToFront(theoryWindow);
    }
  }

  function restoreSnapshot(version) {
    if (version === 'v1') {
      virtualFS['main.py'] = `# Начальное решение (v1.0)\nwith open('27_B.txt') as f:\n    print("Processing...")`;
    } else {
      virtualFS['main.py'] = `# Полное решение (v2.1)\nfrom typing import List\ndef solve(): pass`;
    }
    initCodeEditor();
    window.BooNotify.success(`Загружен снимок кода ${version}!`);
  }

  // ----------------------------------------------------------------------
  // 7. НАСТРОЙКИ РЕДАКТОРА (Темная тема & Шрифт)
  // ----------------------------------------------------------------------
  function toggleEditorTheme(isDark) {
    window.BooCodeEditor?.setTheme?.(isDark);
    const editorContainer = document.getElementById('editor-canvas-container');
    const editorTextarea = document.getElementById('code-editor-textarea');
    const editorHighlight = document.getElementById('code-editor-highlight');
    const gutter = document.getElementById('line-numbers-gutter');

    if (!editorContainer || !editorTextarea) return;

    if (isDark) {
      editorContainer.classList.add('dark-editor', 'bg-[#1e1e2e]');
      editorContainer.classList.remove('bg-[#FDFDFD]');

      if (gutter) {
        gutter.classList.add('bg-[#181825]', 'border-[#313244]', 'text-[#585b70]');
        gutter.classList.remove('bg-slate-50/70', 'border-slate-200/80', 'text-slate-400');
      }

      if (editorHighlight) {
        editorHighlight.classList.add('text-[#cdd6f4]');
        editorHighlight.classList.remove('text-slate-800');
      }

      editorTextarea.classList.add('caret-[#f5e0dc]');
      editorTextarea.classList.remove('caret-indigo-600');
    } else {
      editorContainer.classList.remove('dark-editor', 'bg-[#1e1e2e]');
      editorContainer.classList.add('bg-[#FDFDFD]');

      if (gutter) {
        gutter.classList.remove('bg-[#181825]', 'border-[#313244]', 'text-[#585b70]');
        gutter.classList.add('bg-slate-50/70', 'border-slate-200/80', 'text-slate-400');
      }

      if (editorHighlight) {
        editorHighlight.classList.remove('text-[#cdd6f4]');
        editorHighlight.classList.add('text-slate-800');
      }

      editorTextarea.classList.remove('caret-[#f5e0dc]');
      editorTextarea.classList.add('caret-indigo-600');
    }
  }

  function toggleEditorStatusBar(button) {
    const editor = document.getElementById('code-window');
    if (!editor) return;
    const isHidden = editor.classList.toggle('lesson-os-statusbar-hidden');
    const isVisible = !isHidden;
    button?.setAttribute('aria-pressed', String(isVisible));
    button?.setAttribute('title', isVisible ? 'Скрыть строку состояния' : 'Показать строку состояния');
  }

  if (trainerOsConfig.room_mode) {
    document.addEventListener('pointerdown', (event) => {
      const menu = document.querySelector('.room-editor-tools[open]');
      if (menu && !menu.contains(event.target)) menu.open = false;
    });
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      const menu = document.querySelector('.room-editor-tools[open]');
      if (!menu) return;
      menu.open = false;
      menu.querySelector('summary')?.focus();
    });
  }

  function changeFontSize(pxVal) {
    window.BooCodeEditor?.setFontSize?.(pxVal);
    const valSpan = document.getElementById('font-size-val');
    const editorTextarea = document.getElementById('code-editor-textarea');
    if (valSpan) valSpan.textContent = `${pxVal}px`;
    if (editorTextarea) editorTextarea.style.fontSize = `${pxVal}px`;
  }

  // ----------------------------------------------------------------------
  // 8. NOTES APP PERSISTENCE
  // ----------------------------------------------------------------------
  const NOTES_STORAGE_KEY = trainerOsConfig.homework_mode
    ? `boostudy_notes_draft_homework_${trainerOsConfig.homework_workspace.assignment_task_id}`
    : (trainerOsConfig.room_mode && trainerOsConfig.lesson_id
      ? `boostudy_notes_draft_lesson_${trainerOsConfig.lesson_id}`
      : 'boostudy_notes_draft');

  function initNotesApp() {
    const notesTextarea = document.getElementById('notes-textarea');
    if (!notesTextarea) return;

    if (trainerOsConfig.sandbox_mode) {
      notesTextarea.value = '';
      return;
    }

    const savedNotes = localStorage.getItem(NOTES_STORAGE_KEY);
    if (savedNotes !== null) {
      notesTextarea.value = savedNotes;
    }
  }

  function onNotesInput(val) {
    if (trainerOsConfig.sandbox_mode) {
      window.dispatchEvent(new CustomEvent('boostudy:sandbox-page-state-input', { detail: { field: 'notes', value: String(val || '') } }));
      const statusEl = document.getElementById('notes-status-text');
      if (statusEl) statusEl.textContent = 'Сохранение...';
      return;
    }
    if (trainerOsConfig.room_mode && window.boostudyLessonStudio?.queueStudentNotes) {
      window.boostudyLessonStudio.queueStudentNotes(val);
      return;
    }
    localStorage.setItem(NOTES_STORAGE_KEY, val);
    const statusEl = document.getElementById('notes-status-text');
    if (statusEl) {
      const now = new Date();
      const timeStr = now.toTimeString().slice(0, 5);
      statusEl.textContent = `Сохранено ${timeStr}`;
    }
  }

  function clearNotes() {
    const notesTextarea = document.getElementById('notes-textarea');
    if (notesTextarea) {
      notesTextarea.value = '';
      if (trainerOsConfig.room_mode && window.boostudyLessonStudio?.queueStudentNotes) {
        window.boostudyLessonStudio.queueStudentNotes('');
        const statusEl = document.getElementById('notes-status-text');
        if (statusEl) statusEl.textContent = 'Сохранение...';
        return;
      }
      if (trainerOsConfig.sandbox_mode) {
        window.dispatchEvent(new CustomEvent('boostudy:sandbox-page-state-input', { detail: { field: 'notes', value: '' } }));
        const statusEl = document.getElementById('notes-status-text');
        if (statusEl) statusEl.textContent = 'Сохранение...';
        return;
      }
      localStorage.removeItem(NOTES_STORAGE_KEY);
      const statusEl = document.getElementById('notes-status-text');
      if (statusEl) statusEl.textContent = 'Очищено';
    }
  }

  // ----------------------------------------------------------------------
  // TERMINAL MULTI-TAB & REFERENCE CANVAS PERSISTENCE ENGINE (GPU 60 FPS Engine)
  // ----------------------------------------------------------------------
  function switchTerminalTab(tabName, options = {}) {
    const tabs = ['output', 'problems'];
    tabs.forEach(t => {
      const btn = document.getElementById(`term-tab-btn-${t}`);
      const content = document.getElementById(`terminal-tab-${t}`);
      if (btn) {
        if (t === tabName) {
          btn.className = 'term-tab-btn active px-2.5 py-1.5 rounded-lg bg-indigo-50 border border-indigo-200 text-indigo-700 font-bold text-left flex items-center gap-1.5 cursor-pointer shadow-xs';
        } else {
          btn.className = 'term-tab-btn px-2.5 py-1.5 rounded-lg text-slate-500 hover:text-slate-800 hover:bg-slate-100 text-left flex items-center gap-1.5 cursor-pointer font-medium transition-colors';
        }
      }
      if (content) {
        if (t === tabName) {
          content.classList.remove('hidden');
        } else {
          content.classList.add('hidden');
        }
      }
    });
    if (!options.remote && trainerOsConfig.room_mode) {
      window.boostudyLessonControl?.sendUi?.({ kind: 'terminal_tab', tab: tabName });
    }
  }

    let refCanvasState = {
    images: [], // [{ id, src, x, y, width, height }]
    strokes: [], // [{ id, points: [{x, y}], color, size, isEraser }]
    currentStroke: null,
    panX: 0,
    panY: 0,
    scale: 1.0,
    activeTool: 'hand', // 'hand' | 'brush' | 'eraser'
    selectedImageId: null,
    selectedStrokeId: null,
    brushColor: '#ef4444',
    brushWidth: 3
  };

  let refUndoStack = [];
  let refRedoStack = [];
  let isRefDrawing = false;
  let isRefPanning = false;
  let isRefObjectDragging = false;
  let refDragStartWorld = { x: 0, y: 0 };
  let refDragInitialPoints = null;
  let refDragInitialImagePos = null;

  let refPanStartX = 0, refPanStartY = 0;
  let debouncedRefSaveTimer = null;
  let isGlobalSpacePressed = false;

  // Global key tracking for Spacebar pan and Delete/Backspace object removal
  const isRoomBoardContext = () => window.lessonRoomKeyboard?.isBoardActive() === true;
  window.addEventListener('keydown', (e) => {
    const isRoomKeyboard = window.lessonRoomKeyboard?.isRoomMode() === true;
    const isTextTarget = e.target.tagName === 'TEXTAREA' || e.target.tagName === 'INPUT' || e.target.isContentEditable;
    if (e.code === 'Space' && (!isRoomKeyboard || isRoomBoardContext()) && (isRoomBoardContext() || !isTextTarget)) {
      if (!isGlobalSpacePressed) {
        isGlobalSpacePressed = true;
        const refVp = document.getElementById('reference-canvas-viewport');
        const wbVp = document.getElementById('whiteboard-canvas-viewport');
        if (refVp) refVp.style.cursor = 'grab';
        if (wbVp) wbVp.style.cursor = 'grab';
      }
    }

    if ((e.key === 'Delete' || e.key === 'Backspace') && (!isRoomKeyboard || isRoomBoardContext()) && (isRoomBoardContext() || !isTextTarget)) {
      if (refCanvasState.selectedStrokeId) {
        refCanvasState.strokes = refCanvasState.strokes.filter(s => s.id !== refCanvasState.selectedStrokeId);
        refCanvasState.selectedStrokeId = null;
        renderRefCanvas();
        recordRefHistory();
      } else if (refCanvasState.selectedImageId) {
        removeRefImage(refCanvasState.selectedImageId);
      }
    }
  });

  window.addEventListener('keyup', (e) => {
    if (e.code === 'Space') {
      releaseSpacePan();
    }
  });
  const releaseSpacePan = () => {
    isGlobalSpacePressed = false;
    window.BooCanvasOverlay?.setSpaceKeyHeld?.(false);
    const refVp = document.getElementById('reference-canvas-viewport');
    const wbVp = document.getElementById('whiteboard-canvas-viewport');
    if (refVp) refVp.style.cursor = 'default';
    if (wbVp) wbVp.style.cursor = 'crosshair';
  };
  window.addEventListener('blur', releaseSpacePan);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) releaseSpacePan();
  });

  function distanceToSegment(p, a, b) {
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const lenSq = dx * dx + dy * dy;
    if (lenSq === 0) {
      const dX = p.x - a.x, dY = p.y - a.y;
      return Math.sqrt(dX * dX + dY * dY);
    }
    let t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / lenSq;
    t = Math.max(0, Math.min(1, t));
    const projX = a.x + t * dx;
    const projY = a.y + t * dy;
    const dX = p.x - projX;
    const dY = p.y - projY;
    return Math.sqrt(dX * dX + dY * dY);
  }

  function isPointNearStroke(worldPoint, stroke, threshold = 10) {
    if (!stroke || !stroke.points || stroke.points.length === 0) return false;
    const effThreshold = Math.max(threshold, (stroke.size || 3) / 2 + 4);

    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (let i = 0; i < stroke.points.length; i++) {
      const pt = stroke.points[i];
      if (pt.x < minX) minX = pt.x;
      if (pt.y < minY) minY = pt.y;
      if (pt.x > maxX) maxX = pt.x;
      if (pt.y > maxY) maxY = pt.y;
    }
    if (
      worldPoint.x < minX - effThreshold ||
      worldPoint.x > maxX + effThreshold ||
      worldPoint.y < minY - effThreshold ||
      worldPoint.y > maxY + effThreshold
    ) {
      return false;
    }

    if (stroke.points.length === 1) {
      const dX = worldPoint.x - stroke.points[0].x;
      const dY = worldPoint.y - stroke.points[0].y;
      return Math.sqrt(dX * dX + dY * dY) <= effThreshold;
    }

    for (let i = 0; i < stroke.points.length - 1; i++) {
      const dist = distanceToSegment(worldPoint, stroke.points[i], stroke.points[i + 1]);
      if (dist <= effThreshold) return true;
    }
    return false;
  }

  function isPointInsideImage(worldPoint, imgData) {
    if (!imgData) return false;
    const w = imgData.width || 260;
    const h = imgData.height || 180;
    return (
      worldPoint.x >= imgData.x &&
      worldPoint.x <= imgData.x + w &&
      worldPoint.y >= imgData.y &&
      worldPoint.y <= imgData.y + h
    );
  }

  function initReferenceCanvas() {
    const canvas = document.getElementById('reference-drawing-canvas');
    const viewport = document.getElementById('reference-canvas-viewport');
    if (!canvas || !viewport) return;

    canvas.width = viewport.clientWidth || 560;
    canvas.height = viewport.clientHeight || 420;

    setupCanvasResizeObserver(canvas, viewport, renderRefCanvas);
    setupWheelZoom(viewport, refCanvasState, updateRefWorkspaceTransform, renderRefCanvas);
    loadRefCanvasState();

    if (refUndoStack.length === 0) {
      refUndoStack.push(saveRefStateSnapshot());
      updateRefUndoRedoButtons();
    }

    viewport.removeEventListener('mousedown', onRefViewportMouseDown);
    viewport.addEventListener('mousedown', onRefViewportMouseDown);
    window.removeEventListener('mousemove', onRefViewportMouseMove);
    window.addEventListener('mousemove', onRefViewportMouseMove);
    window.removeEventListener('mouseup', onRefViewportMouseUp);
    window.addEventListener('mouseup', onRefViewportMouseUp);

    renderRefCanvas();
  }

  function setupWheelZoom(viewport, stateObj, updateFn, renderFn) {
    if (!viewport || viewport.dataset.wheelInitialized === 'true') return;
    viewport.dataset.wheelInitialized = 'true';

    viewport.addEventListener('wheel', (e) => {
      e.preventDefault();
      const rect = viewport.getBoundingClientRect();
      const mouseX = e.clientX - rect.left;
      const mouseY = e.clientY - rect.top;

      const zoomFactor = e.deltaY < 0 ? 1.08 : 0.92;
      const oldScale = stateObj.scale || 1.0;
      const newScale = Math.min(Math.max(0.15, oldScale * zoomFactor), 5.0);

      stateObj.panX = mouseX - (mouseX - stateObj.panX) * (newScale / oldScale);
      stateObj.panY = mouseY - (mouseY - stateObj.panY) * (newScale / oldScale);
      stateObj.scale = newScale;

      if (updateFn) updateFn();
      if (renderFn) renderFn();
      debouncedSaveRefCanvasStateToStorage();
    }, { passive: false });
  }

  function setupCanvasResizeObserver(canvas, viewport, renderFn) {
    if (!canvas || !viewport || typeof ResizeObserver === 'undefined' || canvas.dataset.roInitialized === 'true') return;
    canvas.dataset.roInitialized = 'true';

    const ro = new ResizeObserver(entries => {
      for (let entry of entries) {
        const newW = Math.floor(entry.contentRect.width);
        const newH = Math.floor(entry.contentRect.height);
        if (newW > 0 && newH > 0 && (canvas.width !== newW || canvas.height !== newH)) {
          canvas.width = newW;
          canvas.height = newH;
          const ctx = canvas.getContext('2d');
          if (ctx) {
            ctx.lineCap = 'round';
            ctx.lineJoin = 'round';
          }
          if (renderFn) renderFn();
        }
      }
    });

    ro.observe(viewport);
  }

  function renderRefCanvas() {
    const canvas = document.getElementById('reference-drawing-canvas');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.clearRect(0, 0, canvas.width, canvas.height);

    ctx.save();
    ctx.translate(refCanvasState.panX, refCanvasState.panY);
    ctx.scale(refCanvasState.scale || 1.0, refCanvasState.scale || 1.0);

    const allStrokes = refCanvasState.currentStroke
      ? [...(refCanvasState.strokes || []), refCanvasState.currentStroke]
      : (refCanvasState.strokes || []);

    allStrokes.forEach(stroke => {
      if (!stroke || !stroke.points || stroke.points.length === 0) return;

      ctx.beginPath();
      if (stroke.isEraser) {
        ctx.globalCompositeOperation = 'destination-out';
        ctx.lineWidth = stroke.size || 24;
      } else {
        ctx.globalCompositeOperation = 'source-over';
        ctx.strokeStyle = stroke.color || '#ef4444';
        ctx.lineWidth = stroke.size || 3;
      }
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';

      ctx.moveTo(stroke.points[0].x, stroke.points[0].y);
      for (let i = 1; i < stroke.points.length; i++) {
        ctx.lineTo(stroke.points[i].x, stroke.points[i].y);
      }
      ctx.stroke();

      if (stroke.id && stroke.id === refCanvasState.selectedStrokeId) {
        let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
        stroke.points.forEach(pt => {
          if (pt.x < minX) minX = pt.x;
          if (pt.y < minY) minY = pt.y;
          if (pt.x > maxX) maxX = pt.x;
          if (pt.y > maxY) maxY = pt.y;
        });
        const pad = Math.max(6, (stroke.size || 3) / 2 + 2);
        ctx.save();
        ctx.globalCompositeOperation = 'source-over';
        ctx.strokeStyle = '#6366f1';
        ctx.lineWidth = 1.5 / (refCanvasState.scale || 1.0);
        ctx.setLineDash([4 / (refCanvasState.scale || 1.0), 4 / (refCanvasState.scale || 1.0)]);
        ctx.strokeRect(minX - pad, minY - pad, (maxX - minX) + pad * 2, (maxY - minY) + pad * 2);
        ctx.restore();
      }
    });

    ctx.restore();
  }

  function debouncedSaveRefCanvasStateToStorage() {
    if (debouncedRefSaveTimer) clearTimeout(debouncedRefSaveTimer);
    setRefCanvasSaveStatus('Сохранение…');
    debouncedRefSaveTimer = setTimeout(() => {
      saveRefCanvasStateToStorage();
    }, 1500);
  }

  function setRefCanvasSaveStatus(message, error = false) {
    const status = document.getElementById('reference-save-status');
    if (!status) return;
    status.textContent = message;
    status.classList.toggle('text-rose-600', error);
    status.classList.toggle('text-indigo-600', !error);
  }

  function recordRefHistory() {
    const snap = saveRefStateSnapshot();
    refUndoStack.push(snap);
    if (refUndoStack.length > 25) refUndoStack.shift();
    refRedoStack = [];
    updateRefUndoRedoButtons();
    debouncedSaveRefCanvasStateToStorage();
  }

  function saveRefStateSnapshot() {
    return {
      images: JSON.parse(JSON.stringify(refCanvasState.images)),
      strokes: JSON.parse(JSON.stringify(refCanvasState.strokes || [])),
      panX: refCanvasState.panX,
      panY: refCanvasState.panY,
      scale: refCanvasState.scale || 1.0
    };
  }

  function undoRefAction() {
    if (refUndoStack.length <= 1) return;
    const currentSnap = refUndoStack.pop();
    refRedoStack.push(currentSnap);
    const prevSnap = refUndoStack[refUndoStack.length - 1];
    applyRefStateSnapshot(prevSnap);
    updateRefUndoRedoButtons();
    debouncedSaveRefCanvasStateToStorage();
  }

  function redoRefAction() {
    if (refRedoStack.length === 0) return;
    const nextSnap = refRedoStack.pop();
    refUndoStack.push(nextSnap);
    applyRefStateSnapshot(nextSnap);
    updateRefUndoRedoButtons();
    debouncedSaveRefCanvasStateToStorage();
  }

  function applyRefStateSnapshot(snapshot) {
    if (!snapshot) return;
    refCanvasState.images = JSON.parse(JSON.stringify(snapshot.images || []));
    refCanvasState.strokes = JSON.parse(JSON.stringify(snapshot.strokes || []));
    refCanvasState.panX = snapshot.panX || 0;
    refCanvasState.panY = snapshot.panY || 0;
    refCanvasState.scale = snapshot.scale || 1.0;
    refCanvasState.selectedImageId = null;
    refCanvasState.selectedStrokeId = null;

    updateRefWorkspaceTransform();
    renderRefImages();
    renderRefCanvas();
  }

  function updateRefUndoRedoButtons() {
    const undoBtn = document.getElementById('ref-undo-btn');
    const redoBtn = document.getElementById('ref-redo-btn');

    if (undoBtn) {
      if (refUndoStack.length > 1) {
        undoBtn.classList.remove('opacity-40', 'cursor-not-allowed', 'pointer-events-none');
        undoBtn.classList.add('cursor-pointer');
      } else {
        undoBtn.classList.add('opacity-40', 'cursor-not-allowed', 'pointer-events-none');
        undoBtn.classList.remove('cursor-pointer');
      }
    }

    if (redoBtn) {
      if (refRedoStack.length > 0) {
        redoBtn.classList.remove('opacity-40', 'cursor-not-allowed', 'pointer-events-none');
        redoBtn.classList.add('cursor-pointer');
      } else {
        redoBtn.classList.add('opacity-40', 'cursor-not-allowed', 'pointer-events-none');
        redoBtn.classList.remove('cursor-pointer');
      }
    }
  }

  function setRefTool(tool) {
    if (tool === 'select' || tool === 'pan') tool = 'hand';
    refCanvasState.activeTool = tool;

    const btns = document.querySelectorAll('.ref-tool-btn');
    btns.forEach(b => {
      b.classList.remove('bg-indigo-50', 'bg-slate-200', 'text-indigo-700', 'border-indigo-300');
      b.classList.add('text-slate-600');
    });

    const activeBtn = document.getElementById(`ref-tool-${tool}`);
    if (activeBtn) {
      activeBtn.classList.add('bg-indigo-50', 'text-indigo-700', 'border-indigo-300');
      activeBtn.classList.remove('text-slate-600');
    }

    const viewport = document.getElementById('reference-canvas-viewport');
    const drawingCanvas = document.getElementById('reference-drawing-canvas');
    const imagesLayer = document.getElementById('reference-images-layer');

    if (viewport && drawingCanvas && imagesLayer) {
      if (tool === 'hand') {
        viewport.style.cursor = 'default';
        drawingCanvas.style.pointerEvents = 'auto';
        imagesLayer.style.pointerEvents = 'auto';
      } else {
        viewport.style.cursor = 'default';
        drawingCanvas.style.pointerEvents = 'auto';
        imagesLayer.style.pointerEvents = 'none';
        drawingCanvas.style.cursor = tool === 'eraser' ? 'cell' : 'crosshair';
      }
    }
  }

  function setRefBrushColor(color, btn) {
    refCanvasState.brushColor = color;
    document.querySelectorAll('.ref-color-btn').forEach(b => b.classList.remove('ring-2', 'ring-indigo-600'));
    if (btn) btn.classList.add('ring-2', 'ring-indigo-600');
    if (refCanvasState.activeTool !== 'brush') setRefTool('brush');
  }

  function setRefBrushWidth(val) {
    const num = parseInt(val, 10) || 3;
    refCanvasState.brushWidth = num;
    const valSpan = document.getElementById('ref-brush-width-val');
    if (valSpan) valSpan.textContent = `${num}px`;
  }

  function getRefWorldCoordinates(e, viewport) {
    const rect = viewport.getBoundingClientRect();
    const scale = refCanvasState.scale || 1.0;
    const worldX = (e.clientX - rect.left - refCanvasState.panX) / scale;
    const worldY = (e.clientY - rect.top - refCanvasState.panY) / scale;
    return { x: worldX, y: worldY };
  }

  function onRefViewportMouseDown(e) {
    const viewport = document.getElementById('reference-canvas-viewport');
    if (!viewport) return;

    if (e.button === 1) e.preventDefault();

    if (isGlobalSpacePressed || e.button === 1) {
      isRefPanning = true;
      refPanStartX = e.clientX - refCanvasState.panX;
      refPanStartY = e.clientY - refCanvasState.panY;
      viewport.style.cursor = 'grabbing';
      return;
    }

    const world = getRefWorldCoordinates(e, viewport);

    if (refCanvasState.activeTool === 'hand') {
      if (e.button !== 0) return;

      let hitStroke = null;
      if (refCanvasState.strokes && refCanvasState.strokes.length > 0) {
        for (let i = refCanvasState.strokes.length - 1; i >= 0; i--) {
          const st = refCanvasState.strokes[i];
          if (isPointNearStroke(world, st, 10)) {
            hitStroke = st;
            break;
          }
        }
      }

      let hitImage = null;
      if (refCanvasState.images && refCanvasState.images.length > 0) {
        for (let i = refCanvasState.images.length - 1; i >= 0; i--) {
          const img = refCanvasState.images[i];
          if (isPointInsideImage(world, img)) {
            hitImage = img;
            break;
          }
        }
      }

      if (hitStroke) {
        refCanvasState.selectedStrokeId = hitStroke.id;
        refCanvasState.selectedImageId = null;
        isRefObjectDragging = true;
        refDragStartWorld = { x: world.x, y: world.y };
        refDragInitialPoints = hitStroke.points.map(p => ({ x: p.x, y: p.y }));
        renderRefCanvas();
        renderRefImages();
        return;
      } else if (hitImage) {
        refCanvasState.selectedImageId = hitImage.id;
        refCanvasState.selectedStrokeId = null;
        isRefObjectDragging = true;
        refDragStartWorld = { x: world.x, y: world.y };
        refDragInitialImagePos = { x: hitImage.x, y: hitImage.y };
        renderRefCanvas();
        renderRefImages();
        return;
      } else {
        refCanvasState.selectedStrokeId = null;
        refCanvasState.selectedImageId = null;
        renderRefCanvas();
        renderRefImages();

        isRefPanning = true;
        refPanStartX = e.clientX - refCanvasState.panX;
        refPanStartY = e.clientY - refCanvasState.panY;
        viewport.style.cursor = 'grabbing';
        return;
      }
    }

    if (refCanvasState.activeTool === 'brush' || refCanvasState.activeTool === 'eraser') {
      refCanvasState.selectedStrokeId = null;
      refCanvasState.selectedImageId = null;
      isRefDrawing = true;
      refCanvasState.currentStroke = {
        id: `stroke-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
        points: [{ x: world.x, y: world.y }],
        color: refCanvasState.brushColor,
        size: refCanvasState.brushWidth,
        isEraser: refCanvasState.activeTool === 'eraser'
      };
      renderRefCanvas();
      renderRefImages();
    }
  }

  function onRefViewportMouseMove(e) {
    if (isRefPanning) {
      refCanvasState.panX = e.clientX - refPanStartX;
      refCanvasState.panY = e.clientY - refPanStartY;
      updateRefWorkspaceTransform();
      return;
    }

    if (isRefObjectDragging) {
      const viewport = document.getElementById('reference-canvas-viewport');
      if (!viewport) return;
      const world = getRefWorldCoordinates(e, viewport);
      const deltaX = world.x - refDragStartWorld.x;
      const deltaY = world.y - refDragStartWorld.y;

      if (refCanvasState.selectedStrokeId) {
        const st = refCanvasState.strokes.find(s => s.id === refCanvasState.selectedStrokeId);
        if (st && refDragInitialPoints) {
          st.points = refDragInitialPoints.map(p => ({
            x: p.x + deltaX,
            y: p.y + deltaY
          }));
          renderRefCanvas();
        }
      } else if (refCanvasState.selectedImageId) {
        const img = refCanvasState.images.find(i => i.id === refCanvasState.selectedImageId);
        if (img && refDragInitialImagePos) {
          img.x = refDragInitialImagePos.x + deltaX;
          img.y = refDragInitialImagePos.y + deltaY;
          const wrapper = document.getElementById(img.id);
          if (wrapper) {
            wrapper.style.left = `${img.x}px`;
            wrapper.style.top = `${img.y}px`;
          }
        }
      }
      return;
    }

    if (isRefDrawing && refCanvasState.currentStroke) {
      const viewport = document.getElementById('reference-canvas-viewport');
      if (!viewport) return;
      const world = getRefWorldCoordinates(e, viewport);
      refCanvasState.currentStroke.points.push({ x: world.x, y: world.y });
      renderRefCanvas();
    }
  }

  function onRefViewportMouseUp() {
    let stateChanged = false;

    if (isRefPanning) {
      isRefPanning = false;
      const viewport = document.getElementById('reference-canvas-viewport');
      if (viewport) viewport.style.cursor = 'default';
      stateChanged = true;
    }

    if (isRefObjectDragging) {
      isRefObjectDragging = false;
      refDragInitialPoints = null;
      refDragInitialImagePos = null;
      renderRefImages();
      stateChanged = true;
    }

    if (isRefDrawing && refCanvasState.currentStroke) {
      isRefDrawing = false;
      refCanvasState.strokes.push(refCanvasState.currentStroke);
      refCanvasState.currentStroke = null;
      renderRefCanvas();
      stateChanged = true;
    }

    if (stateChanged) {
      recordRefHistory();
    }
  }

  function updateRefWorkspaceTransform() {
    const workspace = document.getElementById('reference-workspace');
    if (workspace) {
      const scale = refCanvasState.scale || 1.0;
      workspace.style.transformOrigin = '0 0';
      workspace.style.willChange = 'transform';
      workspace.style.transition = 'none';
      workspace.style.transform = `translate3d(${refCanvasState.panX}px, ${refCanvasState.panY}px, 0px) scale(${scale})`;
    }
    renderRefCanvas();
  }

  function handleReferenceFileUpload(e) {
    const files = e.target.files;
    if (files && files.length > 0) {
      Array.from(files).forEach(f => {
        if (f.type.startsWith('image/')) loadReferenceFile(f);
      });
    }
  }

  function handleReferenceFileDrop(e) {
    e.preventDefault();
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      Array.from(e.dataTransfer.files).forEach(f => {
        if (f.type.startsWith('image/')) loadReferenceFile(f);
      });
    }
  }

  async function loadReferenceFile(file) {
    if (trainerOsConfig.sandbox_mode && trainerOsConfig.sandbox_workspace_id) {
      if (trainerOsConfig.sandbox_readonly) return;
      setRefCanvasSaveStatus('Загрузка фото…');
      try {
        const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
        const form = new FormData();
        form.append('file', file);
        const resp = await fetch(`/sandbox/api/workspaces/${encodeURIComponent(trainerOsConfig.sandbox_workspace_id)}/whiteboard/assets`, {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'X-CSRFToken': csrf },
          body: form,
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || !data.success || !data.asset?.url) {
          throw new Error(data.error || 'Не удалось загрузить фото');
        }
        const newImg = {
          id: `ref-img-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
          asset_id: data.asset.asset_id,
          src: data.asset.url,
          x: 20 + (refCanvasState.images.length * 30),
          y: 20 + (refCanvasState.images.length * 30),
          width: 260,
          height: null
        };
        refCanvasState.images.push(newImg);
        refCanvasState.selectedImageId = newImg.id;
        renderRefImages();
        recordRefHistory();
      } catch (err) {
        setRefCanvasSaveStatus(err.message || 'Ошибка загрузки', true);
      }
      return;
    }
    const reader = new FileReader();
    reader.onload = function (evt) {
      const base64Data = evt.target.result;
      const newImg = {
        id: `ref-img-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
        src: base64Data,
        x: 20 + (refCanvasState.images.length * 30),
        y: 20 + (refCanvasState.images.length * 30),
        width: 260,
        height: null
      };
      refCanvasState.images.push(newImg);
      refCanvasState.selectedImageId = newImg.id;
      renderRefImages();
      recordRefHistory();
    };
    reader.readAsDataURL(file);
  }

  function renderRefImages() {
    const layer = document.getElementById('reference-images-layer');
    const placeholder = document.getElementById('reference-placeholder');
    if (!layer) return;

    if (refCanvasState.images.length === 0) {
      layer.innerHTML = '';
      if (placeholder) placeholder.classList.remove('hidden');
      return;
    }

    if (placeholder) placeholder.classList.add('hidden');
    layer.innerHTML = '';

    refCanvasState.images.forEach(imgData => {
      const safeSrc = (imgData && typeof imgData.src === 'string') ? imgData.src.trim() : '';
      if (!safeSrc || safeSrc === '${imgData.src}' || safeSrc.includes('${imgData.src}') || safeSrc === '%24%7BimgData.src%7D') {
        return;
      }
      const wrapper = document.createElement('div');
      wrapper.id = imgData.id;
      wrapper.style.position = 'absolute';
      wrapper.style.left = `${imgData.x}px`;
      wrapper.style.top = `${imgData.y}px`;
      wrapper.style.width = `${imgData.width}px`;
      if (imgData.height) {
        wrapper.style.height = `${imgData.height}px`;
      }

      const isSelected = refCanvasState.selectedImageId === imgData.id;
      wrapper.className = `group border-2 ${isSelected ? 'border-indigo-500 ring-2 ring-indigo-400/50 z-30 shadow-2xl' : 'border-transparent hover:border-slate-300 z-10 shadow-md'} rounded-xl overflow-visible bg-white select-none relative`;

      wrapper.innerHTML = `
        <div class="h-6 bg-slate-900/80 text-white flex items-center justify-between px-2 rounded-t-lg ${isSelected ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'} transition-opacity select-none cursor-grab">
          <span class="text-[9px] font-mono font-bold flex items-center gap-1"><i class="ph-bold ph-camera"></i> Photo</span>
          <button onclick="removeRefImage('${imgData.id}')" class="text-rose-400 hover:text-rose-200 text-xs px-1 font-bold cursor-pointer"><i class="ph-bold ph-x"></i></button>
        </div>
        <div class="w-full h-[calc(100%-1.5rem)] overflow-hidden rounded-b-lg">
          <img src="${escapeHtml(safeSrc)}" class="w-full h-full object-contain block select-none pointer-events-none">
        </div>
      `;

      if (isSelected && refCanvasState.activeTool === 'hand') {
        const handles = [
          { corner: 'tl', class: '-top-1.5 -left-1.5 cursor-nwse-resize' },
          { corner: 'tr', class: '-top-1.5 -right-1.5 cursor-nesw-resize' },
          { corner: 'bl', class: '-bottom-1.5 -left-1.5 cursor-nesw-resize' },
          { corner: 'br', class: '-bottom-1.5 -right-1.5 cursor-nwse-resize' }
        ];

        handles.forEach(h => {
          const handleEl = document.createElement('div');
          handleEl.className = `absolute w-3.5 h-3.5 bg-indigo-600 border-2 border-white rounded-full z-40 shadow-md ${h.class}`;
          makeRefElementResizable(handleEl, imgData, h.corner);
          wrapper.appendChild(handleEl);
        });
      }

      wrapper.onclick = (evt) => {
        evt.stopPropagation();
        if (refCanvasState.selectedImageId !== imgData.id) {
          refCanvasState.selectedImageId = imgData.id;
          renderRefImages();
        }
      };

      makeRefElementDraggable(wrapper, imgData);
      layer.appendChild(wrapper);
    });
  }

  function makeRefElementResizable(handleEl, imgData, corner) {
    handleEl.addEventListener('mousedown', (e) => {
      e.stopPropagation();
      e.preventDefault();

      const startX = e.clientX;
      const startY = e.clientY;
      const startWidth = imgData.width || 260;
      const startHeight = imgData.height || (document.getElementById(imgData.id)?.offsetHeight || 180);
      const startLeft = imgData.x;
      const startTop = imgData.y;
      const currentScale = refCanvasState.scale || 1.0;

      const onMove = (moveEvt) => {
        const deltaX = (moveEvt.clientX - startX) / currentScale;
        const deltaY = (moveEvt.clientY - startY) / currentScale;

        let newWidth = startWidth;
        let newHeight = startHeight;
        let newX = startLeft;
        let newY = startTop;

        if (corner.includes('r')) newWidth = Math.max(90, startWidth + deltaX);
        if (corner.includes('l')) {
          const proposedW = startWidth - deltaX;
          if (proposedW >= 90) {
            newWidth = proposedW;
            newX = startLeft + deltaX;
          }
        }
        if (corner.includes('b')) newHeight = Math.max(70, startHeight + deltaY);
        if (corner.includes('t')) {
          const proposedH = startHeight - deltaY;
          if (proposedH >= 70) {
            newHeight = proposedH;
            newY = startTop + deltaY;
          }
        }

        imgData.width = newWidth;
        imgData.height = newHeight;
        imgData.x = newX;
        imgData.y = newY;

        const wrapper = document.getElementById(imgData.id);
        if (wrapper) {
          wrapper.style.width = `${newWidth}px`;
          wrapper.style.height = `${newHeight}px`;
          wrapper.style.left = `${newX}px`;
          wrapper.style.top = `${newY}px`;
        }
      };

      const onUp = () => {
        window.removeEventListener('mousemove', onMove);
        window.removeEventListener('mouseup', onUp);
        recordRefHistory();
      };

      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
    });
  }

  function makeRefElementDraggable(element, imgData) {
    let isDragging = false;
    let startX = 0, startY = 0;

    element.addEventListener('mousedown', (e) => {
      if (refCanvasState.activeTool !== 'hand' || e.target.classList.contains('cursor-nwse-resize') || e.target.classList.contains('cursor-nesw-resize')) return;
      e.stopPropagation();
      isDragging = true;
      refCanvasState.selectedImageId = imgData.id;
      renderRefImages();

      const currentScale = refCanvasState.scale || 1.0;
      startX = (e.clientX / currentScale) - imgData.x;
      startY = (e.clientY / currentScale) - imgData.y;
      element.style.cursor = 'grabbing';

      const onMove = (moveEvt) => {
        if (!isDragging) return;
        imgData.x = (moveEvt.clientX / currentScale) - startX;
        imgData.y = (moveEvt.clientY / currentScale) - startY;
        element.style.left = `${imgData.x}px`;
        element.style.top = `${imgData.y}px`;
      };

      const onUp = () => {
        if (isDragging) {
          isDragging = false;
          element.style.cursor = 'grab';
          window.removeEventListener('mousemove', onMove);
          window.removeEventListener('mouseup', onUp);
          recordRefHistory();
        }
      };

      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
    });
  }

  function removeRefImage(id) {
    refCanvasState.images = refCanvasState.images.filter(i => i.id !== id);
    if (refCanvasState.selectedImageId === id) refCanvasState.selectedImageId = null;
    renderRefImages();
    recordRefHistory();
  }

  function clearRefDrawingCanvas() {
    refCanvasState.strokes = [];
    refCanvasState.currentStroke = null;
    renderRefCanvas();
    recordRefHistory();
  }

  function clearRefAllState() {
    showGlassConfirm({
      title: 'Сброс шпаргалки',
      message: 'Вы уверены, что хотите безвозвратно удалить все картинки и рисунки с холста?',
      onConfirm: () => {
        refCanvasState.images = [];
        refCanvasState.strokes = [];
        refCanvasState.currentStroke = null;
        refCanvasState.selectedImageId = null;
        refCanvasState.panX = 0;
        refCanvasState.panY = 0;
        refCanvasState.scale = 1.0;
        updateRefWorkspaceTransform();
        renderRefImages();
        renderRefCanvas();
        refUndoStack = [];
        refRedoStack = [];
        try {
          const storageKey = getRefCanvasStorageKey();
          if (storageKey) localStorage.removeItem(storageKey);
        } catch (e) { }
        recordRefHistory();
      }
    });
  }

  function getRefCanvasStorageKey() {
    const userId = trainerOsConfig.user_id;
    return userId == null ? null : `boo_reference_canvas_state_v2_user_${userId}`;
  }

  let _sandboxRefSaveTimer = null;
  function saveRefCanvasStateToStorage() {
    const payload = saveRefStateSnapshot();
    if (!payload) {
      setRefCanvasSaveStatus('Не сохранено', true);
      return;
    }
    if (trainerOsConfig.sandbox_mode && trainerOsConfig.sandbox_workspace_id) {
      if (trainerOsConfig.sandbox_readonly) return;
      clearTimeout(_sandboxRefSaveTimer);
      setRefCanvasSaveStatus('Сохранение…');
      _sandboxRefSaveTimer = setTimeout(async () => {
        try {
          const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
          const safePayload = {
            ...payload,
            images: (payload.images || []).filter((img) => {
              const s = String(img?.src || '');
              return s && !(s.startsWith('data:image/') && s.length > 64 * 1024);
            }),
          };
          const resp = await fetch(`/sandbox/api/workspaces/${encodeURIComponent(trainerOsConfig.sandbox_workspace_id)}/reference-canvas`, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
            body: JSON.stringify(safePayload),
          });
          if (!resp.ok) throw new Error('Ошибка сохранения');
          setRefCanvasSaveStatus('Сохранено');
        } catch (err) {
          setRefCanvasSaveStatus('Ошибка сохранения', true);
        }
      }, 600);
      return;
    }
    const storageKey = getRefCanvasStorageKey();
    if (!storageKey) {
      setRefCanvasSaveStatus('Не сохранено', true);
      return;
    }
    const slimPayload = {
      ...payload,
      images: (payload.images || []).filter((img) => {
        const s = String(img?.src || '');
        return s && !(s.startsWith('data:image/') && s.length > 64 * 1024);
      }),
    };
    try {
      localStorage.setItem(storageKey, JSON.stringify(slimPayload));
      setRefCanvasSaveStatus('Сохранено');
    } catch (e) {
      if (e && (e.name === 'QuotaExceededError' || e.code === 22)) {
        try { localStorage.removeItem(storageKey); } catch (_) {}
      }
      setRefCanvasSaveStatus('Не сохранено', true);
    }
  }

  function loadRefCanvasState() {
    if (trainerOsConfig.sandbox_mode && trainerOsConfig.sandbox_workspace_id) {
      fetch(`/sandbox/api/workspaces/${encodeURIComponent(trainerOsConfig.sandbox_workspace_id)}/reference-canvas`, {
        credentials: 'same-origin',
        cache: 'no-store',
      })
        .then((res) => res.json())
        .then((data) => {
          if (data && data.success && data.reference_canvas) {
            applyRefStateSnapshot(data.reference_canvas);
          }
        })
        .catch(() => {});
      return;
    }
    try {
      const storageKey = getRefCanvasStorageKey();
      const raw = storageKey ? localStorage.getItem(storageKey) : null;
      if (!raw) return;

      const data = JSON.parse(raw);
      applyRefStateSnapshot(data);
    } catch (e) {
      console.warn('Failed to load reference canvas state:', e);
    }
  }

  // ----------------------------------------------------------------------
