(function () {
    const root = document.querySelector('.tw-shell');
    if (!root) return;

    const ws = window.TASK_WORKSPACE || {};
    const CURRENT_USER_ID = Number(window.TASK_WORKSPACE_USER_ID || 0);
    const code = document.getElementById('tw-code');
    const highlight = document.getElementById('tw-highlight');
    const activeLine = document.getElementById('tw-active-line');
    const pairHl1 = document.getElementById('tw-pair-hl-1');
    const pairHl2 = document.getElementById('tw-pair-hl-2');
    const gutter = document.getElementById('tw-gutter');
    const answer = document.getElementById('tw-answer');
    const codeAnswerInput = document.getElementById('tw-code-answer-input');
    const output = document.getElementById('tw-output');
    const runBtn = document.getElementById('tw-run');
    const saveBtn = document.getElementById('tw-save');
    const playbackStartBtn = document.getElementById('tw-playback-start');
    const playbackStepBackBtn = document.getElementById('tw-playback-step-back');
    const playbackPlayBtn = document.getElementById('tw-playback-play');
    const playbackStepForwardBtn = document.getElementById('tw-playback-step-forward');
    const playbackEndBtn = document.getElementById('tw-playback-end');
    const playbackSpeedSelect = document.getElementById('tw-playback-speed');
    const playbackRange = document.getElementById('tw-playback-range');
    const playbackCounter = document.getElementById('tw-playback-counter');
    const playbackAction = document.getElementById('tw-playback-action');
    const playbackList = document.getElementById('tw-playback-list');
    const versionList = document.getElementById('tw-version-list');
    const versionCount = document.getElementById('tw-version-count');
    const suggestions = document.getElementById('tw-suggestions');
    const suggestionToggle = document.getElementById('tw-toggle-suggestions');
    const importsToggle = document.getElementById('tw-imports-toggle');
    const importsMenu = document.getElementById('tw-imports-menu');
    const presence = document.getElementById('tw-presence');
    const remoteLayer = document.getElementById('tw-remote-layer');
    const statusText = document.getElementById('tw-status-text');
    const statusDot = document.getElementById('tw-status-dot');
    const turtle = document.getElementById('tw-turtle');
    const turtleEmpty = document.getElementById('tw-turtle-empty');
    const notes = document.getElementById('tw-notes');
    const fileList = document.getElementById('tw-file-list');
    const fileUpload = document.getElementById('tw-file-upload');
    const fileCreate = document.getElementById('tw-file-create');
    const fileContent = document.getElementById('tw-file-content');
    const fileSave = document.getElementById('tw-file-save');
    const fileDownload = document.getElementById('tw-file-download');
    const commentsList = document.getElementById('tw-comments-list');
    const commentText = document.getElementById('tw-comment-text');
    const commentSend = document.getElementById('tw-comment-send');
    const modeSwitch = document.querySelector('[data-workspace-mode-switch]');
    const codeWorkspace = document.getElementById('tw-editor-panel');
    const codeOutputWorkspace = document.getElementById('tw-output-panel');
    const answerWorkspace = document.getElementById('tw-answer-workspace');
    const canvasWorkspace = document.getElementById('tw-canvas-workspace');
    const canvasHost = document.getElementById('tw-canvas-host');
    const commentsCard = document.getElementById('tw-comments-card');
    const commentsCodeSlot = document.getElementById('tw-code-comments-slot') || document.getElementById('tw-output-panel');
    const commentsAnswerSlot = document.getElementById('tw-standard-comments-slot');
    let activeWorkspaceMode = null;
    let previousWorkspaceMode = 'answer';
    let selectedWorkspaceFile = null;
    const storageKey = [
        'task-workspace',
        ws.context_type || 'missing-context',
        ws.context_id || 'none',
        ws.assignment_task_id || 'none',
        ws.task_id || 'task'
    ].join(':');
    const modeStorageKey = storageKey + ':workspace-mode';
    const playback = {
        frames: Array.isArray(ws.playback?.frames) ? ws.playback.frames.slice() : [],
        index: 0,
        playing: false,
        timer: null,
        speed: 1,
    };
    const initialUiState = ws.ui_state || {};
    const versionState = {
        items: Array.isArray(ws.versions?.items) ? ws.versions.items.slice() : [],
    };
    let isApplyingPlayback = false;
    let pendingInputMeta = null;
    let autosaveTimer = null;
    let dirtySinceAutosave = false;
    let suggestionsEnabled = false;
    let lastAppliedServerVersionId = null;
    let lastAppliedServerUpdatedAt = '';
    let liveSyncTimer = null;
    let liveSyncBusy = false;
    let workspaceSocket = null;
    let workspaceSocketReady = false;
    let workspaceDraftTimer = null;
    let workspaceLocalDraftTs = 0;
    let workspaceRemoteDraftTs = 0;
    let workspaceCursorTimer = null;
    let remoteCursorRenderTimer = null;
    let lastLocalEditAt = 0;
    const remoteParticipants = new Map();
    let inputSnapshot = '';
    let workspaceServerVersion = Math.max(Number(ws.revision || 0) || 0, Number(ws.version || 0) || 0);
    let workspaceOpSeq = 0;
    const pendingWorkspaceOps = [];
    const seenWorkspaceOpIds = new Set();
    const workspaceClientId = (window.crypto && crypto.randomUUID) ? crypto.randomUUID() : `client-${Date.now()}-${Math.random().toString(16).slice(2)}`;
    let workspaceLocalCode = '';
    const initialTaskCompleted = Boolean(String(ws.plain_answer || '').trim() || (String(ws.code || '').trim() && String(ws.code || '').trim() !== String(ws.starter_code || '').trim()));

    function isCurrentTaskCompleted() {
        const hasAnswer = Boolean(String(answer?.value || codeAnswerInput?.value || '').trim());
        const currentCode = String(code?.value || '').trim();
        const starterCode = String(ws.starter_code || '').trim();
        return hasAnswer || Boolean(currentCode && currentCode !== starterCode);
    }

    function updateWorkspaceProgress() {
        const total = Math.max(1, Number(ws.task_count || 1));
        const hasCurrentResponse = isCurrentTaskCompleted();
        const base = Math.max(0, Number(ws.completed_task_count || 0) - (initialTaskCompleted ? 1 : 0));
        const filledCount = Math.min(total, base + (hasCurrentResponse ? 1 : 0));
        const percent = Math.round((filledCount / total) * 100);
        const orb = document.getElementById('tw-progress-orb');
        const status = document.getElementById('tw-progress-status');
        const percentNode = document.getElementById('tw-progress-percent');
        if (orb) {
            orb.style.setProperty('--task-progress', String(percent));
            orb.setAttribute('aria-label', `Заполнено ${percent} процентов`);
        }
        if (status) status.textContent = `Заполнено ${filledCount} из ${total}`;
        if (percentNode) percentNode.textContent = `${percent}%`;

        // Динамическое обновление иконки и цвета в степпере для текущей задачи
        if (!ws.is_reviewed) {
            const currentNavBtn = (ws.assignment_task_id ? document.querySelector(`.tw-stepper-btn[data-nav-task-id="${ws.assignment_task_id}"]`) : null) || document.querySelector('.tw-stepper-btn.is-active');
            if (currentNavBtn) {
                let iconEl = currentNavBtn.querySelector('i');
                if (hasCurrentResponse) {
                    if (ws.nav_status === 'pending_review') {
                        currentNavBtn.classList.remove('status-draft', 'status-completed', 'status-unanswered');
                        currentNavBtn.classList.add('status-pending_review');
                        if (!iconEl) {
                            currentNavBtn.insertAdjacentHTML('afterbegin', '<i class="ph-bold ph-clock"></i>');
                        } else {
                            iconEl.className = 'ph-bold ph-clock';
                        }
                    } else {
                        currentNavBtn.classList.remove('status-pending_review', 'status-completed', 'status-unanswered');
                        currentNavBtn.classList.add('status-draft');
                        if (!iconEl) {
                            currentNavBtn.insertAdjacentHTML('afterbegin', '<i class="ph-bold ph-check"></i>');
                        } else {
                            iconEl.className = 'ph-bold ph-check';
                        }
                    }
                } else if (ws.nav_status !== 'pending_review') {
                    currentNavBtn.classList.remove('status-pending_review', 'status-completed', 'status-draft');
                    if (iconEl) iconEl.remove();
                }
            }
        }
    }

    function supportedWorkspaceModes() {
        const raw = Array.isArray(ws.answer_spec?.workspace_modes) ? ws.answer_spec.workspace_modes : [];
        const modes = raw.filter((mode) => ['answer', 'code', 'canvas'].includes(mode));
        return modes.length > 0 ? modes : ['answer', 'code', 'canvas'];
    }

    function arrangeCanvasToolbar() {
        // Canvas v2 manages its own canonical floating toolbar and popovers
        return;
    }

    function applyWorkspaceMode(mode, { persist = true, closeCanvas = true } = {}) {
        let next = ['answer', 'code', 'canvas'].includes(mode) ? mode : 'answer';
        if (next === 'canvas') {
            const canvasApi = window.BooCanvasOverlay;
            if (!canvasWorkspace || !canvasHost || typeof canvasApi?.openIn !== 'function') {
                next = previousWorkspaceMode || 'answer';
            } else if (activeWorkspaceMode !== 'canvas') {
                previousWorkspaceMode = activeWorkspaceMode || (ws.presentation_mode === 'code' ? 'code' : 'answer');
                canvasWorkspace.hidden = false;
                const opened = canvasApi.openIn(canvasHost);
                if (opened === false) next = previousWorkspaceMode;
                else arrangeCanvasToolbar();
            }
        } else if (closeCanvas && activeWorkspaceMode === 'canvas') {
            activeWorkspaceMode = next;
            window.BooCanvasOverlay?.close?.();
        }

        activeWorkspaceMode = next;
        if (codeWorkspace) codeWorkspace.hidden = next !== 'code';
        if (codeOutputWorkspace) codeOutputWorkspace.hidden = next !== 'code';
        if (answerWorkspace) answerWorkspace.hidden = next !== 'answer';
        if (canvasWorkspace) canvasWorkspace.hidden = next !== 'canvas';
        document.querySelectorAll('button[data-workspace-mode]').forEach((button) => {
            const active = button.dataset.workspaceMode === next;
            if (button.closest('[data-workspace-mode-switch]')) {
                button.classList.toggle('is-active', active);
                button.setAttribute('aria-pressed', String(active));
            }
        });
        if (commentsCard) {
            const slot = next === 'code' ? commentsCodeSlot : commentsAnswerSlot;
            if (slot && commentsCard.parentElement !== slot) slot.appendChild(commentsCard);
        }
        if (root) root.dataset.workspaceMode = next;
        if (persist) {
            try { sessionStorage.setItem(modeStorageKey, next); } catch (err) {}
        }
        if (next === 'code') {
            requestAnimationFrame(updateEditorChrome);
        } else if (next === 'answer') {
            syncCodeAnswerState();
        }
    }

    function initializeWorkspaceMode() {
        let selected = ws.presentation_mode === 'code' ? 'code' : (ws.answer_spec?.default_workspace_mode || 'answer');
        try {
            const saved = sessionStorage.getItem(modeStorageKey);
            if (supportedWorkspaceModes().includes(saved)) selected = saved;
        } catch (err) {}
        applyWorkspaceMode(selected, { persist: false });
        const canvasButton = modeSwitch?.querySelector('button[data-workspace-mode="canvas"]');
        if (!ws.task_id || typeof window.BooCanvasOverlay?.openIn !== 'function') {
            if (canvasButton) {
                canvasButton.disabled = true;
                canvasButton.title = 'Холст сейчас недоступен';
            }
        }
        window.addEventListener('boo-canvas:statechange', (event) => {
            if (event.detail?.open === false && activeWorkspaceMode === 'canvas') {
                applyWorkspaceMode(previousWorkspaceMode, { persist: true, closeCanvas: false });
            }
        });
        document.querySelectorAll('button[data-workspace-mode]').forEach((button) => {
            button.addEventListener('click', (e) => {
                e.preventDefault();
                applyWorkspaceMode(button.dataset.workspaceMode);
            });
        });
        const lockedField = document.getElementById('tw-locked-answer-field');
        if (lockedField) {
            lockedField.addEventListener('click', () => {
                applyWorkspaceMode('code');
            });
        }
    }

    function csrf() {
        return document.querySelector('meta[name="csrf-token"]')?.content || '';
    }

    function payload() {
        const isEmbedded = document.body.classList.contains('tw-embedded-answer');
        const parentWin = isEmbedded ? window.parent : null;
        const parentWs = parentWin?.boostudyTaskWorkspace;
        const isSameTask = Boolean(parentWs && String(parentWs.assignment_task_id) === String(ws.assignment_task_id));
        let parentMainPy = null;
        if (isEmbedded && isSameTask) {
            if (typeof parentWin.getEditorMainPyCode === 'function') {
                parentMainPy = parentWin.getEditorMainPyCode();
            } else if (parentWin.document?.getElementById('code-editor-textarea')) {
                parentMainPy = parentWin.document.getElementById('code-editor-textarea').value;
            }
        }
        if (parentMainPy !== null && code && code.value !== parentMainPy) {
            code.value = parentMainPy;
        }
        let currentAnswer = answer ? answer.value : '';
        if (parentMainPy !== null && ws.answer_spec?.type === 'code') {
            currentAnswer = parentMainPy;
            if (answer) answer.value = currentAnswer;
        }
        if (!currentAnswer && codeAnswerInput?.value) {
            currentAnswer = codeAnswerInput.value;
            if (answer) answer.value = currentAnswer;
        }
        if (!currentAnswer && ws.answer_spec?.type === 'code' && (code?.value || '').trim()) {
            currentAnswer = code.value;
            if (answer) answer.value = code.value;
        }
        const res = {
            context_type: ws.context_type || '',
            context_id: ws.context_id || null,
            assignment_task_id: ws.assignment_task_id || null,
            client_id: workspaceClientId,
            code: code ? code.value : '',
            answer: currentAnswer,
            notes: notes?.value || '',
            playback_frames: playback.frames,
            ui_state: localUiState(),
        };
        let effectiveRevision = workspaceServerVersion;
        if (isEmbedded && isSameTask && typeof parentWin?.getHomeworkRevision === 'function') {
            const parentRev = Number(parentWin.getHomeworkRevision(ws.assignment_task_id) || 0);
            if (parentRev > effectiveRevision) effectiveRevision = parentRev;
        }
        if (effectiveRevision > 0) {
            res.revision = effectiveRevision;
        }
        if (isEmbedded && isSameTask && parentWin?.virtualFS && typeof parentWin.virtualFS === 'object') {
            res.files = { ...parentWin.virtualFS };
            res.open_tabs = Array.isArray(parentWin.openTabs) ? [...parentWin.openTabs] : ['main.py'];
            res.active_file = parentWin.activeFileName || 'main.py';
        }
        return res;
    }

    function stateFingerprint(state) {
        if (!state) return '';
        return [
            state.version_id || '',
            state.updated_at || '',
            state.code || '',
        ].join('|');
    }

    function socketNamespace() {
        if (typeof io === 'undefined') return null;
        try {
            return io('/task-workspace', { path: '/socket.io', transports: ['websocket', 'polling'] });
        } catch (err) {
            return null;
        }
    }

    function lineInfoAtPosition(source, pos) {
        const text = String(source || '');
        const safePos = Math.max(0, Math.min(text.length, Number(pos) || 0));
        const before = text.slice(0, safePos);
        const line = before.split('\n').length;
        const lineStart = before.lastIndexOf('\n') + 1;
        return {
            line,
            column: safePos - lineStart + 1,
        };
    }

    function codeCharWidth() {
        const style = getComputedStyle(code);
        const font = `${style.fontWeight || '400'} ${style.fontSize || '15px'} ${style.fontFamily || 'monospace'}`;
        const canvas = codeCharWidth._canvas || (codeCharWidth._canvas = document.createElement('canvas'));
        const ctx = canvas.getContext('2d');
        if (!ctx) return 8;
        ctx.font = font;
        return Math.max(7, ctx.measureText('M').width);
    }

    function emitWorkspaceCursor(force = false) {
        if (!workspaceSocketReady || !workspaceSocket || !ws.context_type || !code) return;
        if (!force) {
            if (workspaceCursorTimer) clearTimeout(workspaceCursorTimer);
            workspaceCursorTimer = setTimeout(() => emitWorkspaceCursor(true), 80);
            return;
        }
        workspaceSocket.emit('workspace_cursor_update', {
            context_type: ws.context_type || '',
            context_id: ws.context_id || null,
            assignment_task_id: ws.assignment_task_id || null,
            client_id: workspaceClientId,
            ...localCursorPayload(),
        });
    }

    function localCursorPayload() {
        const start = code.selectionStart || 0;
        const end = code.selectionEnd || 0;
        const info = lineInfoAtPosition(code.value || '', start);
        const activeTab = document.querySelector('.tw-tab.is-active')?.dataset.tab || 'editor';
        return {
            start,
            end,
            line: info.line,
            column: info.column,
            cursor_start: start,
            cursor_end: end,
            cursor_line: info.line,
            cursor_column: info.column,
            cursor_panel: activeTab,
            panel: activeTab,
            active_tab: activeTab,
            scroll_top: code.scrollTop || 0,
            scroll_left: code.scrollLeft || 0,
            playback_index: playback.index || 0,
            playback_speed: playback.speed || 1,
        };
    }

    function localUiState() {
        const focus = lineInfoAtPosition(code.value || '', code.selectionStart || 0);
        return {
            active_tab: document.querySelector('.tw-tab.is-active')?.dataset.tab || 'editor',
            scroll_top: code.scrollTop || 0,
            scroll_left: code.scrollLeft || 0,
            playback_index: playback.index || 0,
            playback_speed: playback.speed || 1,
            cursor_start: code.selectionStart || 0,
            cursor_end: code.selectionEnd || 0,
            cursor_line: focus.line,
            cursor_column: focus.column,
        };
    }

    function presenceLabel(participant) {
        const role = String(participant?.role || '').toLowerCase();
        if (role === 'creator') return 'Создатель';
        if (role === 'admin') return 'Админ';
        if (role === 'teacher') return 'Преподаватель';
        return 'Ученик';
    }

    function normalizeParticipants(participants) {
        const items = Array.isArray(participants) ? participants : [];
        const byUser = new Map();
        items.forEach((item) => {
            if (!item || item.user_id == null) return;
            const userId = Number(item.user_id);
            if (!Number.isFinite(userId)) return;
            const prev = byUser.get(userId);
            const prevTs = Number(prev?.cursor?.ts || prev?.ts || 0) || 0;
            const nextTs = Number(item?.cursor?.ts || item?.ts || 0) || 0;
            if (!prev || nextTs >= prevTs) {
                byUser.set(userId, item);
            }
        });
        return Array.from(byUser.values());
    }

    function hasActiveWorkspaceEdits() {
        if (pendingWorkspaceOps.length > 0) return true;
        if (dirtySinceAutosave) return true;
        if (document.activeElement !== code) return false;
        return (Date.now() - lastLocalEditAt) < 1200;
    }

    function shouldAcceptRemoteWorkspaceText(state) {
        if (!state || typeof state !== 'object') return false;
        if (hasActiveWorkspaceEdits()) return false;
        const remoteVersion = Number(state.version || 0) || 0;
        if (remoteVersion && remoteVersion < workspaceServerVersion) return false;
        return true;
    }

    function renderPresenceBar(participants) {
        if (!presence) return;
        const items = normalizeParticipants(participants);
        if (!items.length) {
            presence.innerHTML = '<span class="tw-presence-empty">Ворскпейс пока открыт только у вас</span>';
            return;
        }
        presence.innerHTML = items.map((item) => {
            const mine = Number(item.user_id || 0) === Number(CURRENT_USER_ID || 0);
            const color = item.color || '#8b5cf6';
            const cursor = item.cursor || {};
            const status = cursor.panel === 'editor' ? `строка ${cursor.line || 0}, столбец ${cursor.column || 0}` : `панель ${cursor.panel || 'editor'}`;
            return `
                <span class="tw-presence-chip${mine ? ' is-self' : ''}" style="--chip-color:${escapeHtml(color)}">
                    <span class="tw-presence-dot"></span>
                    <span class="tw-presence-text">
                        <strong>${escapeHtml(item.display_name || item.username || 'user')}</strong>
                        <small><span class="tw-presence-color" style="background:${escapeHtml(color)}"></span>${escapeHtml(status)}</small>
                    </span>
                </span>
            `;
        }).join('');
    }

    function renderRemoteCursors() {
        if (remoteCursorRenderTimer) {
            if (typeof cancelAnimationFrame === 'function') {
                cancelAnimationFrame(remoteCursorRenderTimer);
            } else {
                clearTimeout(remoteCursorRenderTimer);
            }
        }
        const draw = () => {
            remoteCursorRenderTimer = null;
            if (!remoteLayer) return;
            const participants = Array.from(remoteParticipants.values())
                .filter((item) => Number(item.user_id || 0) !== Number(CURRENT_USER_ID || 0));
            if (!participants.length) {
                remoteLayer.innerHTML = '';
                return;
            }
            const metrics = editorMetrics();
            const lineHeight = metrics.lineHeight || 24;
            const paddingTop = metrics.paddingTop || 16;
            const paddingLeft = metrics.paddingLeft || 18;
            const charWidth = codeCharWidth();
            const layerTop = paddingTop - code.scrollTop;
            remoteLayer.innerHTML = participants.map((item) => {
                const cursor = item.cursor || {};
                const startPos = Math.max(0, Number(cursor.start || 0));
                const endPos = Math.max(startPos, Number(cursor.end || startPos));
                const startInfo = lineInfoAtPosition(code.value || '', startPos);
                const endInfo = lineInfoAtPosition(code.value || '', endPos);
                const startLine = Math.max(1, Number(startInfo.line || cursor.line || 1));
                const startCol = Math.max(1, Number(startInfo.column || cursor.column || 1));
                const top = Math.max(0, (startLine - 1) * lineHeight + layerTop);
                const height = lineHeight;
                const left = paddingLeft + Math.max(0, startCol - 1) * charWidth - code.scrollLeft;
                const visible = top > -lineHeight && top < code.clientHeight + lineHeight * 2 && left > -40 && left < code.clientWidth + 120;
                if (!visible) return '';
                const selectionParts = [];
                if (endPos > startPos) {
                    for (let line = startInfo.line; line <= endInfo.line; line += 1) {
                        const lineText = (code.value || '').split('\n')[line - 1] || '';
                        const colStart = line === startInfo.line ? startInfo.column : 1;
                        const colEnd = line === endInfo.line ? endInfo.column : lineText.length + 1;
                        const width = Math.max(charWidth, (Math.max(colStart, colEnd) - colStart) * charWidth);
                        const selTop = (line - 1) * lineHeight + layerTop;
                        const selLeft = paddingLeft + Math.max(0, colStart - 1) * charWidth - code.scrollLeft;
                        if (selTop > -lineHeight && selTop < code.clientHeight + lineHeight) {
                            selectionParts.push(`<div class="tw-remote-selection" style="--cursor-color:${escapeHtml(item.color || '#8b5cf6')}; top:${selTop}px; left:${selLeft}px; width:${width}px; height:${height}px;"></div>`);
                        }
                    }
                }
                return `
                    ${selectionParts.join('')}
                    <div class="tw-remote-cursor" style="--cursor-color:${escapeHtml(item.color || '#8b5cf6')}; top:${top}px; height:${height}px; left:${left}px;"></div>
                `;
            }).join('');
        };
        if (typeof requestAnimationFrame === 'function') {
            remoteCursorRenderTimer = requestAnimationFrame(draw);
        } else {
            remoteCursorRenderTimer = setTimeout(draw, 0);
        }
    }

    function joinWorkspaceSocket() {
        if (workspaceSocket || workspaceSocketReady) return;
        workspaceSocket = socketNamespace();
        if (!workspaceSocket) return;

        const emitJoin = () => {
            if (!workspaceSocket || !ws.context_type) return;
            workspaceSocket.emit('join_workspace', {
                context_type: ws.context_type || '',
                context_id: ws.context_id || null,
                assignment_task_id: ws.assignment_task_id || null,
            });
        };

        workspaceSocket.on('connect', () => {
            workspaceSocketReady = true;
            emitJoin();
        });
        workspaceSocket.on('disconnect', () => {
            workspaceSocketReady = false;
        });
        workspaceSocket.on('workspace_snapshot', (payload) => {
            const state = payload?.state || {};
            const snapshotTs = Date.now();
            if (payload?.client_id && payload.client_id === workspaceClientId) return;
            workspaceServerVersion = Math.max(workspaceServerVersion, Number(state.version || 0) || 0);
            workspaceRemoteDraftTs = Math.max(workspaceRemoteDraftTs, snapshotTs);
            if (state && typeof state === 'object') {
                if (!shouldAcceptRemoteWorkspaceText(state)) return;
                applyRemoteState({
                    code: state.code || '',
                    versions: state.versions || {},
                    playback: state.playback || {},
                    version_id: state.version_id || null,
                    version: state.version || 0,
                    updated_at: state.updated_at || '',
                }, 'Обновлено мгновенно');
            }
        });
        workspaceSocket.on('workspace_draft_updated', (payload) => {
            if (!payload) return;
            if (payload?.client_id && payload.client_id === workspaceClientId) return;
            const remoteTs = Number(payload.updated_at || Date.now()) || Date.now();
            if (remoteTs < workspaceRemoteDraftTs) return;
            workspaceRemoteDraftTs = remoteTs;
            if (payload.force_code_snapshot) {
                workspaceServerVersion = Math.max(workspaceServerVersion, Number(payload.version || 0) || 0);
            }
            if (answer && typeof payload.answer === 'string' && document.activeElement !== answer) {
                answer.value = payload.answer;
                saveLocal();
            }
            if (codeAnswerInput && typeof payload.answer === 'string' && document.activeElement !== codeAnswerInput) {
                codeAnswerInput.value = payload.answer;
            }
            if (Array.isArray(payload.playback_frames)) {
                playback.frames = payload.playback_frames.map(sanitizeFrame);
                renderPlayback();
            }
        });
        workspaceSocket.on('workspace_patch', (payload) => {
            if (!payload) return;
            const version = Number(payload.version || 0) || 0;
            const opId = String(payload.op_id || '');
            if (payload?.client_id && payload.client_id === workspaceClientId) {
                const idx = pendingWorkspaceOps.findIndex((op) => op.op_id === opId);
                if (idx !== -1) pendingWorkspaceOps.splice(idx, 1);
                if (opId) seenWorkspaceOpIds.add(opId);
                workspaceServerVersion = Math.max(workspaceServerVersion, version);
                setStatus('Правка синхронизирована', 'ok');
                return;
            }
            if (opId && seenWorkspaceOpIds.has(opId)) return;
            if (!opId && version && version <= workspaceServerVersion) return;
            if (opId) seenWorkspaceOpIds.add(opId);
            if (payload.cursor) {
                remoteParticipants.set(Number(payload.user_id), {
                    ...(remoteParticipants.get(Number(payload.user_id)) || {}),
                    user_id: payload.user_id,
                    username: payload.username,
                    display_name: payload.display_name || payload.username,
                    role: payload.role,
                    color: payload.color,
                    cursor: payload.cursor,
                });
                renderPresenceBar(Array.from(remoteParticipants.values()));
            }
            const hasCanonicalText = typeof payload.code_after === 'string';
            const shouldApplyCanonical = hasCanonicalText && !hasActiveWorkspaceEdits();
            if (shouldApplyCanonical) {
                applyCanonicalWorkspaceText(payload.code_after, { rebaseSnapshot: true });
            } else if (hasCanonicalText) {
                return;
            } else if (!hasActiveWorkspaceEdits()) {
                const transformed = transformPatchThroughOps(payload, pendingWorkspaceOps);
                applyCodePatchToEditor(transformed, { preserveSelection: true });
            }
            workspaceServerVersion = Math.max(workspaceServerVersion, version);
            setStatus('Совместная правка обновлена', 'ok');
        });
        workspaceSocket.on('workspace_presence', (payload) => {
            if (!payload) return;
            const participants = normalizeParticipants(payload.participants);
            remoteParticipants.clear();
            participants.forEach((participant) => {
                if (!participant || participant.user_id == null) return;
                remoteParticipants.set(Number(participant.user_id), participant);
            });
            renderPresenceBar(participants);
            renderRemoteCursors();
        });
        workspaceSocket.on('workspace_cursor_update', (payload) => {
            if (!payload || payload.user_id == null) return;
            if (payload?.client_id && payload.client_id === workspaceClientId) return;
            remoteParticipants.set(Number(payload.user_id), {
                ...(remoteParticipants.get(Number(payload.user_id)) || {}),
                ...payload,
            });
            renderPresenceBar(Array.from(remoteParticipants.values()));
            renderRemoteCursors();
        });
    }

    function emitWorkspaceDraft(force = false) {
        if (!workspaceSocketReady || !workspaceSocket || !ws.context_type) return;
        const now = Date.now();
        if (!force) {
            if (workspaceDraftTimer) clearTimeout(workspaceDraftTimer);
            workspaceDraftTimer = setTimeout(() => emitWorkspaceDraft(true), 500);
            return;
        }
        workspaceLocalDraftTs = now;
        workspaceSocket.emit('workspace_draft_update', {
            context_type: ws.context_type || '',
            context_id: ws.context_id || null,
            assignment_task_id: ws.assignment_task_id || null,
            client_id: workspaceClientId,
            answer: answer ? answer.value : '',
            playback_frames: playback.frames,
            updated_at: now,
        });
    }

    function commonPrefix(a, b) {
        const limit = Math.min(a.length, b.length);
        let i = 0;
        while (i < limit && a[i] === b[i]) i += 1;
        return i;
    }

    function commonSuffix(a, b, prefixLimit) {
        let i = 0;
        while (a.length - 1 - i >= prefixLimit && b.length - 1 - i >= prefixLimit && a[a.length - 1 - i] === b[b.length - 1 - i]) {
            i += 1;
        }
        return i;
    }

    function emitWorkspacePatch(prevValue, nextValue) {
        if (!workspaceSocketReady || !workspaceSocket || !ws.context_type) return;
        const before = String(prevValue ?? '');
        const after = String(nextValue ?? '');
        if (before === after) return;
        if (!before.length && !after.length) return;
        const prefix = commonPrefix(before, after);
        const suffix = commonSuffix(before, after, prefix);
        const op = {
            op_id: `${CURRENT_USER_ID || 'u'}:${Date.now()}:${++workspaceOpSeq}`,
            base_version: workspaceServerVersion,
            start: prefix,
            end: Math.max(prefix, before.length - suffix),
            inserted: after.slice(prefix, after.length - suffix),
        };
        pendingWorkspaceOps.push(op);
        workspaceSocket.emit('workspace_patch', {
            context_type: ws.context_type || '',
            context_id: ws.context_id || null,
            assignment_task_id: ws.assignment_task_id || null,
            client_id: workspaceClientId,
            full_code: after,
            op_id: op.op_id,
            base_version: op.base_version,
            start: op.start,
            end: op.end,
            inserted: op.inserted,
            ...localCursorPayload(),
            previous: before,
            next: after,
            updated_at: Date.now(),
        });
    }

    function transformPositionThroughOp(pos, op) {
        const start = Math.max(0, Number(op?.start || 0));
        const end = Math.max(start, Number(op?.end || start));
        const inserted = String(op?.inserted || '');
        const delta = inserted.length - (end - start);
        if (pos <= start) return pos;
        if (pos >= end) return Math.max(0, pos + delta);
        return start + inserted.length;
    }

    function transformPatchThroughOps(patch, ops) {
        const next = {
            ...patch,
            start: Math.max(0, Number(patch.start || 0)),
            end: Math.max(0, Number(patch.end || patch.start || 0)),
        };
        ops.forEach((op) => {
            next.start = transformPositionThroughOp(next.start, op);
            next.end = transformPositionThroughOp(next.end, op);
            if (next.end < next.start) next.end = next.start;
        });
        return next;
    }

    function applyCodePatchToEditor(patch, options = {}) {
        const start = Math.max(0, Number(patch.start || 0));
        const end = Math.max(start, Number(patch.end || start));
        const inserted = String(patch.inserted || '');
        const before = String(code.value || '');
        const boundedStart = Math.min(start, before.length);
        const boundedEnd = Math.min(Math.max(boundedStart, end), before.length);
        const caretStart = code.selectionStart || 0;
        const caretEnd = code.selectionEnd || caretStart;
        const next = before.slice(0, boundedStart) + inserted + before.slice(boundedEnd);
        const delta = inserted.length - (boundedEnd - boundedStart);
        code.value = next;
        if (document.activeElement === code || options.preserveSelection) {
            const mapCaret = (pos) => {
                if (pos > boundedEnd) return Math.max(0, pos + delta);
                if (pos >= boundedStart) return boundedStart + inserted.length;
                return pos;
            };
            code.selectionStart = mapCaret(caretStart);
            code.selectionEnd = mapCaret(caretEnd);
        }
        updateEditorChrome();
        saveLocal();
    }

    function applyCanonicalWorkspaceText(nextValue, options = {}) {
        const value = String(nextValue ?? '');
        code.value = value;
        workspaceLocalCode = value;
        if (options.rebaseSnapshot !== false) {
            inputSnapshot = value;
            pendingInputMeta = null;
            lastLocalEditAt = Date.now();
        }
        updateEditorChrome();
        saveLocal();
        syncCodeAnswerState();
    }

    function applyLocalCodeChange(previous, next, action, detail) {
        const before = String(previous ?? '');
        const after = String(next ?? '');
        if (before === after) return;
        saveLocal();
        updateEditorChrome();
        setStatus('Есть несохраненные изменения', 'run');
        scheduleAutosave();
        emitWorkspacePatch(before, after);
        workspaceLocalCode = after;
        if (!isApplyingPlayback) {
            captureFrame(action || pendingInputMeta?.type || 'input', {
                ...(detail || {}),
                data: pendingInputMeta?.data || '',
                length: after.length,
            });
        }
    }

    const pairs = {
        '(': ')',
        '[': ']',
        '{': '}',
        '"': '"',
        "'": "'"
    };
    const closingPairs = new Set(Object.values(pairs));
    const pyKeywords = new Set([
        'False', 'None', 'True', 'and', 'as', 'assert', 'async', 'await', 'break', 'class',
        'continue', 'def', 'del', 'elif', 'else', 'except', 'finally', 'for', 'from', 'global',
        'if', 'import', 'in', 'is', 'lambda', 'nonlocal', 'not', 'or', 'pass', 'raise', 'return',
        'try', 'while', 'with', 'yield'
    ]);
    const builtins = new Set([
        'abs', 'all', 'any', 'bin', 'bool', 'dict', 'enumerate', 'filter', 'float', 'int', 'len',
        'list', 'map', 'max', 'min', 'open', 'pow', 'print', 'range', 'reversed', 'round', 'set',
        'sorted', 'str', 'sum', 'tuple', 'zip', 'input'
    ]);
    const suggestionBank = [
        { match: /for\s+\w+\s+in\s+range\s*\(/, title: 'Цикл for', text: 'Для перебора обычно нужны двоеточие и новый блок с отступом.', tone: 'accent' },
        { match: /if\s+.*:/, title: 'Условие if', text: 'После if/elif/else нужен блок с 4 пробелами.', tone: 'info' },
        { match: /def\s+\w+\s*\(/, title: 'Функция', text: 'Проверь, закрыты ли скобки и есть ли двоеточие после объявления.', tone: 'ok' },
        { match: /while\s+.*:/, title: 'Цикл while', text: 'После while почти всегда нужен отступ внутри цикла.', tone: 'warn' },
        { match: /print\s*\(/, title: 'print', text: 'Если печатаешь несколько значений, разделяй их запятыми или используй f-string.', tone: 'accent' },
        { match: /\bturtle\b/, title: 'turtle', text: 'Для turtle часто нужен квадратный холст, повороты и аккуратная индентация.', tone: 'info' },
    ];

    function escapeHtml(value) {
        return String(value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;');
    }

    function highlightPython(source, focus) {
        const escaped = escapeHtml(source || ' ');
        const lines = escaped.split('\n');
        const currentLine = focus ? (escaped.slice(0, focus.start).match(/\n/g) || []).length : -1;
        const tokenRe = /("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|#.*|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b|[()[\]{}.,:+\-*/%=<>!]+)/g;

        return lines.map((line, idx) => {
            let prevKeyword = '';
            const highlighted = line.replace(tokenRe, (token) => {
                if (token.startsWith('#')) return '<span class="tok-comment">' + token + '</span>';
                if (token.startsWith('"') || token.startsWith("'")) return '<span class="tok-string">' + token + '</span>';
                if (/^\d/.test(token)) return '<span class="tok-number">' + token + '</span>';
                if (pyKeywords.has(token)) {
                    prevKeyword = token;
                    return '<span class="tok-keyword">' + token + '</span>';
                }
                if (builtins.has(token)) return '<span class="tok-builtin">' + token + '</span>';
                if ((prevKeyword === 'def' || prevKeyword === 'class') && /^[A-Za-z_][A-Za-z0-9_]*$/.test(token)) {
                    prevKeyword = '';
                    return '<span class="tok-func">' + token + '</span>';
                }
                prevKeyword = '';
                if (/^[()[\]{}.,:+\-*/%=<>!]+$/.test(token)) return '<span class="tok-op">' + token + '</span>';
                return token;
            });
            if (idx === currentLine) {
                return '<span class="tok-line">' + highlighted + '</span>';
            }
            return highlighted;
        }).join('\n');
    }
    window.boostudyHighlightPythonSyntax = highlightPython;


    function updateEditorChrome() {
        const value = code.value || '';
        const lines = Math.max(1, value.split('\n').length);
        gutter.innerHTML = Array.from({ length: lines }, (_, idx) => '<span>' + (idx + 1) + '</span>').join('');
        const focus = getCaretFocus();
        highlight.innerHTML = highlightPython(value, focus) + (value.endsWith('\n') ? '\n ' : '');
        highlight.scrollTop = code.scrollTop;
        highlight.scrollLeft = code.scrollLeft;
        gutter.scrollTop = code.scrollTop;
        suggestions.classList.toggle('is-hidden', !suggestionsEnabled);
        renderLineAndPairFocus();
        renderSuggestions();
        renderRemoteCursors();
    }

    function sanitizeFrame(frame) {
        return {
            ts: Number(frame?.ts || Date.now()),
            action: String(frame?.action || 'input'),
            detail: frame?.detail || {},
            code: String(frame?.code || ''),
            caret: Array.isArray(frame?.caret) ? [Number(frame.caret[0] || 0), Number(frame.caret[1] || 0)] : [0, 0],
        };
    }

    function getCaretFocus() {
        const start = code.selectionStart || 0;
        const end = code.selectionEnd || 0;
        const value = code.value || '';
        const lineStart = value.lastIndexOf('\n', Math.max(0, start - 1)) + 1;
        const lineEndIdx = value.indexOf('\n', start);
        const lineEnd = lineEndIdx === -1 ? value.length : lineEndIdx;
        return { start, end, value, lineStart, lineEnd };
    }

    function editorMetrics() {
        const styles = getComputedStyle(code);
        return {
            lineHeight: parseFloat(styles.lineHeight) || 24,
            paddingTop: parseFloat(styles.paddingTop) || 16,
            paddingLeft: parseFloat(styles.paddingLeft) || 18,
        };
    }

    function captureFrame(action, detail) {
        if (isApplyingPlayback) return;
        const frame = sanitizeFrame({
            ts: Date.now(),
            action,
            detail: detail || {},
            code: code.value,
            caret: [code.selectionStart || 0, code.selectionEnd || 0],
        });
        const last = playback.frames[playback.frames.length - 1];
        if (last && last.code === frame.code && last.caret[0] === frame.caret[0] && last.caret[1] === frame.caret[1] && last.action === frame.action) {
            return;
        }
        playback.frames.push(frame);
        playback.index = playback.frames.length - 1;
        renderPlayback();
        scheduleAutosave();
    }

    function setEditorFromFrame(frame) {
        if (!frame) return;
        isApplyingPlayback = true;
        code.value = frame.code || '';
        workspaceLocalCode = code.value || '';
        const caret = Array.isArray(frame.caret) ? frame.caret : [0, 0];
        code.selectionStart = Math.max(0, caret[0] || 0);
        code.selectionEnd = Math.max(0, caret[1] || 0);
        updateEditorChrome();
        renderPlayback();
        isApplyingPlayback = false;
        updateEditorChrome();
    }

    function renderPlayback() {
        const total = playback.frames.length;
        const index = total ? Math.min(playback.index, total - 1) : 0;
        playback.index = index;
        if (playbackRange) {
            playbackRange.max = String(Math.max(0, total - 1));
            playbackRange.value = String(index);
        }
        if (playbackCounter) {
            playbackCounter.textContent = total ? `${index + 1} / ${total}` : '0 / 0';
        }
        const current = total ? playback.frames[index] : null;
        if (playbackAction) {
            playbackAction.textContent = current
                ? `${current.action}${current.detail?.data ? `: ${String(current.detail.data).slice(0, 18)}` : ''}`
                : 'Запись не начата';
        }
        if (playbackPlayBtn) {
            playbackPlayBtn.textContent = playback.playing ? '⏸' : '▶';
        }
        if (playbackList) {
            playbackList.innerHTML = total
                ? playback.frames.map((frame, idx) => {
                    const active = idx === index ? ' is-active' : '';
                    const label = frame.action || 'input';
                    const snippet = (frame.code || '').replace(/\n/g, ' ↵ ').slice(0, 72);
                    return `<button type="button" class="tw-playback-item${active}" data-playback-index="${idx}"><div class="tw-playback-item-top"><span>#${idx + 1} ${escapeHtml(label)}</span><span>${new Date(frame.ts).toLocaleTimeString('ru-RU', {hour:'2-digit', minute:'2-digit', second:'2-digit'})}</span></div><small>${escapeHtml(snippet || '(пусто)')}</small></button>`;
                }).join('')
                : '<div class="tw-empty">Пока нет записанных шагов. Начни печатать код, и здесь появится лента.</div>';
            playbackList.querySelectorAll('[data-playback-index]').forEach((btn) => {
                btn.addEventListener('click', () => {
                    const idx = Number(btn.dataset.playbackIndex || 0);
                    playback.index = idx;
                    setEditorFromFrame(playback.frames[idx]);
                });
            });
        }
    }

    function stopPlayback() {
        playback.playing = false;
        if (playback.timer) clearInterval(playback.timer);
        playback.timer = null;
        renderPlayback();
    }

    function stepPlayback(delta) {
        const total = playback.frames.length;
        if (!total) return;
        playback.index = Math.max(0, Math.min(total - 1, playback.index + delta));
        setEditorFromFrame(playback.frames[playback.index]);
    }

    function playPlayback() {
        if (!playback.frames.length) return;
        if (playback.playing) {
            stopPlayback();
            return;
        }
        playback.playing = true;
        renderPlayback();
        const tick = () => {
            if (!playback.playing) return;
            if (playback.index >= playback.frames.length - 1) {
                stopPlayback();
                return;
            }
            playback.index += 1;
            setEditorFromFrame(playback.frames[playback.index]);
        };
        playback.timer = setInterval(tick, Math.max(120, 900 / playback.speed));
    }

    function setStatus(text, kind) {
        if (statusText) statusText.textContent = text;
        if (statusDot) {
            statusDot.className = 'tw-status-dot';
            if (kind) statusDot.classList.add('is-' + kind);
        }
    }

    function updateCurrentTaskNavStatus(status, data = {}) {
        const navButton = (ws.assignment_task_id ? document.querySelector(`.tw-stepper-btn[data-nav-task-id="${ws.assignment_task_id}"]`) : null) || document.querySelector('.tw-stepper-btn.is-active');
        if (!navButton) return;
        const statusClass = `status-${status}`;
        const iconByStatus = {
            correct: 'ph-check',
            wrong: 'ph-x',
            partial: 'ph-circle-half',
            pending_review: 'ph-clock',
            draft: 'ph-check',
            unanswered: null,
        };
        const statusClasses = ['status-correct', 'status-wrong', 'status-partial', 'status-pending_review', 'status-draft', 'status-completed', 'status-unanswered'];
        navButton.classList.remove(...statusClasses);
        if (statusClasses.includes(statusClass)) navButton.classList.add(statusClass);
        const iconName = iconByStatus[status];
        let icon = navButton.querySelector('i');
        if (iconName) {
            if (!icon) {
                icon = document.createElement('i');
                navButton.prepend(icon);
            }
            icon.className = `ph-bold ${iconName}`;
        } else if (icon) {
            icon.remove();
        }
        const position = Number(ws.task_position || 1);
        const score = data.score;
        const maxScore = data.max_score;
        const descriptions = {
            correct: Number.isFinite(Number(score)) && Number.isFinite(Number(maxScore)) ? ` (${score}/${maxScore} б. — Полный балл)` : ' (Ответ принят)',
            wrong: Number.isFinite(Number(score)) && Number.isFinite(Number(maxScore)) ? ` (${score}/${maxScore} б.)` : ' (Нужна ещё попытка)',
            partial: Number.isFinite(Number(score)) && Number.isFinite(Number(maxScore)) ? ` (${score}/${maxScore} б. — Частичный балл)` : ' (Частичный балл)',
            pending_review: ' (На проверке)',
            draft: ' (Черновик ответа)',
            unanswered: '',
        };
        navButton.title = `Задание ${position}${descriptions[status] || ''}`;
    }

    function scheduleAutosave() {
        if (window.__booSuppressNextCodeAutosave) {
            return;
        }
        if (!ws.can_edit) {
            dirtySinceAutosave = false;
            if (autosaveTimer) {
                clearTimeout(autosaveTimer);
                autosaveTimer = null;
            }
            return;
        }
        const isEmbedded = document.body.classList.contains('tw-embedded-answer');
        if (isEmbedded) {
            const parentWs = window.parent?.boostudyTaskWorkspace;
            if (parentWs && String(parentWs.assignment_task_id) !== String(ws.assignment_task_id)) {
                dirtySinceAutosave = false;
                if (autosaveTimer) {
                    clearTimeout(autosaveTimer);
                    autosaveTimer = null;
                }
                return;
            }
            try {
                const currentAns = answer ? answer.value : '';
                window.parent?.onEmbeddedAnswerChange?.(ws.assignment_task_id, currentAns);
            } catch (_) {}
        }
        dirtySinceAutosave = true;
        // Demo answers are verified by the isolated Demo API.  Once it grades
        // an answer, the ordinary Workspace autosave would correctly reject a
        // later write to that immutable submission with 403.
        if (ws.is_demo) return;
        if (!ws.context_type) return;
        if (autosaveTimer) clearTimeout(autosaveTimer);
        autosaveTimer = setTimeout(() => {
            autosaveTimer = null;
            if (dirtySinceAutosave && ws.can_edit) {
                saveServer(true);
            }
        }, 2500);
    }

    function bindStandardAnswerRenderer() {
        if (!answer) return;

        const multipleChoiceRenderers = document.querySelectorAll('[data-answer-renderer="multiple_choice"]');
        if (multipleChoiceRenderers.length) {
            const parseValues = (raw) => {
                try {
                    const parsed = JSON.parse(raw || '[]');
                    return Array.isArray(parsed) ? parsed.map(String) : [];
                } catch (err) {
                    return [];
                }
            };
            const syncMultipleChoiceViews = (values) => {
                const selected = new Set(values);
                multipleChoiceRenderers.forEach((renderer) => {
                    renderer.querySelectorAll('input[type="checkbox"][name="task-choice-multiple"]').forEach((control) => {
                        control.checked = selected.has(String(control.value));
                    });
                });
            };
            syncMultipleChoiceViews(parseValues(answer.value || codeAnswerInput?.value));
            multipleChoiceRenderers.forEach((renderer) => {
                renderer.querySelectorAll('input[type="checkbox"][name="task-choice-multiple"]').forEach((control) => {
                    control.addEventListener('change', () => {
                        const values = Array.from(renderer.querySelectorAll('input[type="checkbox"][name="task-choice-multiple"]:checked'))
                            .map((item) => String(item.value));
                        const serialized = JSON.stringify(Array.from(new Set(values)).sort((a, b) => a.localeCompare(b)));
                        answer.value = serialized;
                        if (codeAnswerInput) codeAnswerInput.value = serialized;
                        syncMultipleChoiceViews(values);
                        updateWorkspaceProgress();
                        saveLocal();
                        scheduleAutosave();
                        emitWorkspaceDraft(false);
                    });
                });
            });
        }

        // Check if single_choice renderers exist
        const choiceRenderers = document.querySelectorAll('[data-answer-renderer="single_choice"]');
        if (choiceRenderers.length) {
            const allRadios = document.querySelectorAll('input[type="radio"][name="task-choice"]');
            allRadios.forEach((radio) => {
                radio.checked = String(radio.value) === String(answer.value || '');
            });
            allRadios.forEach((control) => {
                control.addEventListener('change', () => {
                    if (!control.checked) return;
                    const val = control.value;
                    answer.value = val;
                    if (codeAnswerInput) codeAnswerInput.value = val;
                    allRadios.forEach((r) => {
                        r.checked = (r.value === val);
                    });
                    updateWorkspaceProgress();
                    saveLocal();
                    scheduleAutosave();
                    emitWorkspaceDraft(false);
                });
            });
        }

        // Check if matching renderers exist
        const matchingRenderers = document.querySelectorAll('[data-answer-renderer="matching"]');
        if (matchingRenderers.length) {
            let saved = {};
            try { saved = JSON.parse(answer.value || '{}'); } catch (err) { saved = {}; }

            const matchingStage = document.querySelector('.tw-matching-stage');
            const matchingLines = matchingStage?.querySelector('.tw-matching-lines');
            function renderMatchingConnections() {
                if (!matchingStage || !matchingLines) return;
                const stageRect = matchingStage.getBoundingClientRect();
                matchingLines.setAttribute('viewBox', `0 0 ${stageRect.width} ${stageRect.height}`);
                matchingLines.replaceChildren();
                let choices = {};
                try { choices = JSON.parse(answer.value || '{}'); } catch (err) { choices = {}; }
                matchingStage.querySelectorAll('.tw-matching-option').forEach(option => {
                    option.classList.toggle('is-linked', Object.values(choices).some(value => String(value) === option.dataset.matchOption));
                });
                matchingStage.querySelectorAll('.tw-match-row').forEach(row => {
                    const trigger = row.querySelector('.tw-custom-select-trigger');
                    const key = row.querySelector('.tw-custom-select')?.dataset.matchKey;
                    const target = Array.from(matchingStage.querySelectorAll('.tw-matching-option'))
                        .find(option => option.dataset.matchOption === String(choices[key] ?? ''));
                    row.classList.toggle('is-linked', Boolean(target));
                    if (!trigger || !target || getComputedStyle(matchingStage).gridTemplateColumns.split(' ').length < 2) return;
                    const start = trigger.getBoundingClientRect();
                    const end = target.getBoundingClientRect();
                    const x1 = start.left + start.width / 2 - stageRect.left;
                    const y1 = start.top + start.height / 2 - stageRect.top;
                    const x2 = end.left - stageRect.left;
                    const y2 = end.top + end.height / 2 - stageRect.top;
                    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
                    path.setAttribute('d', `M ${x1} ${y1} C ${x1 + 28} ${y1}, ${x2 - 28} ${y2}, ${x2} ${y2}`);
                    matchingLines.appendChild(path);
                });
            }
            window.addEventListener('resize', renderMatchingConnections);

            function updateAllMatchingViews(key, val) {
                document.querySelectorAll('.tw-custom-select').forEach((customSelect) => {
                    const k = customSelect.dataset.matchKey || customSelect.querySelector('select')?.dataset.matchKey;
                    if (k === key) {
                        const select = customSelect.querySelector('select.tw-select-native');
                        if (select) select.value = val;
                        const label = customSelect.querySelector('.tw-custom-select-label');
                        const options = customSelect.querySelectorAll('.tw-custom-select-option');
                        let foundLabel = 'Выберите вариант';
                        options.forEach(opt => {
                            const isMatch = (opt.dataset.value || '') === (val || '');
                            opt.classList.toggle('is-selected', isMatch);
                            if (isMatch && opt.dataset.value) {
                                foundLabel = opt.querySelector('span')?.textContent || opt.textContent;
                            }
                        });
                        if (label) label.textContent = foundLabel;
                    }
                });
            }

            // Global click to close custom dropdowns
            document.addEventListener('click', (e) => {
                if (!e.target.closest('.tw-custom-select')) {
                    document.querySelectorAll('.tw-custom-select.is-open').forEach(el => {
                        el.classList.remove('is-open');
                        el.classList.remove('is-open-up');
                        el.closest('.tw-match-row')?.classList.remove('is-open');
                        const m = el.querySelector('.tw-custom-select-menu');
                        if (m) m.hidden = true;
                        const t = el.querySelector('.tw-custom-select-trigger');
                        if (t) t.setAttribute('aria-expanded', 'false');
                    });
                }
            });

            document.querySelectorAll('.tw-custom-select').forEach((customSelect) => {
                const select = customSelect.querySelector('select.tw-select-native');
                const trigger = customSelect.querySelector('.tw-custom-select-trigger');
                const menu = customSelect.querySelector('.tw-custom-select-menu');
                const options = customSelect.querySelectorAll('.tw-custom-select-option');
                const key = customSelect.dataset.matchKey || select?.dataset.matchKey;

                if (key && saved[key] != null) {
                    updateAllMatchingViews(key, String(saved[key]));
                }

                if (trigger && menu) {
                    trigger.addEventListener('click', (e) => {
                        e.stopPropagation();
                        const isOpen = customSelect.classList.contains('is-open');
                        document.querySelectorAll('.tw-custom-select.is-open').forEach(el => {
                            if (el !== customSelect) {
                                el.classList.remove('is-open');
                                el.classList.remove('is-open-up');
                                el.closest('.tw-match-row')?.classList.remove('is-open');
                                const m = el.querySelector('.tw-custom-select-menu');
                                if (m) m.hidden = true;
                                const t = el.querySelector('.tw-custom-select-trigger');
                                if (t) t.setAttribute('aria-expanded', 'false');
                            }
                        });
                        if (isOpen) {
                            customSelect.classList.remove('is-open');
                            customSelect.classList.remove('is-open-up');
                            customSelect.closest('.tw-match-row')?.classList.remove('is-open');
                            menu.hidden = true;
                            trigger.setAttribute('aria-expanded', 'false');
                        } else {
                            const rect = trigger.getBoundingClientRect();
                            const spaceBelow = window.innerHeight - rect.bottom;
                            const spaceAbove = rect.top;
                            const menuHeight = 230;
                            if (spaceBelow < menuHeight && spaceAbove > spaceBelow) {
                                customSelect.classList.add('is-open-up');
                            } else {
                                customSelect.classList.remove('is-open-up');
                            }
                            customSelect.classList.add('is-open');
                            customSelect.closest('.tw-match-row')?.classList.add('is-open');
                            menu.hidden = false;
                            trigger.setAttribute('aria-expanded', 'true');
                        }
                    });
                }

                options.forEach(opt => {
                    opt.addEventListener('click', (e) => {
                        e.stopPropagation();
                        const val = opt.dataset.value || '';
                        if (menu) menu.hidden = true;
                        customSelect.classList.remove('is-open');
                        customSelect.classList.remove('is-open-up');
                        customSelect.closest('.tw-match-row')?.classList.remove('is-open');
                        if (trigger) trigger.setAttribute('aria-expanded', 'false');

                        let current = {};
                        try { current = JSON.parse(answer.value || '{}'); } catch (err) { current = {}; }
                        if (val) {
                            current[key] = val;
                        } else {
                            delete current[key];
                        }
                        const jsonStr = Object.keys(current).length ? JSON.stringify(current) : '';
                        answer.value = jsonStr;
                        if (codeAnswerInput) codeAnswerInput.value = jsonStr;

                        updateAllMatchingViews(key, val);
                        requestAnimationFrame(renderMatchingConnections);
                        updateWorkspaceProgress();
                        saveLocal();
                        scheduleAutosave();
                        emitWorkspaceDraft(false);
                    });
                });
            });

            document.querySelectorAll('select[data-match-key]').forEach((control) => {
                const key = control.dataset.matchKey;
                if (saved[key] != null) control.value = String(saved[key]);
                control.addEventListener('change', () => {
                    const val = control.value || '';
                    let current = {};
                    try { current = JSON.parse(answer.value || '{}'); } catch (err) { current = {}; }
                    if (val) {
                        current[key] = val;
                    } else {
                        delete current[key];
                    }
                    const jsonStr = Object.keys(current).length ? JSON.stringify(current) : '';
                    answer.value = jsonStr;
                    if (codeAnswerInput) codeAnswerInput.value = jsonStr;

                    updateAllMatchingViews(key, val);
                    requestAnimationFrame(renderMatchingConnections);
                    updateWorkspaceProgress();
                    saveLocal();
                    scheduleAutosave();
                    emitWorkspaceDraft(false);
                });
            });
            requestAnimationFrame(renderMatchingConnections);
        }
    }

    function saveLocal() {
        try {
            localStorage.setItem(storageKey, JSON.stringify({
                code: code.value,
                answer: answer ? answer.value : '',
                notes: notes.value,
                playback_frames: playback.frames,
                ui_state: localUiState(),
                updated_at: new Date().toISOString()
            }));
        } catch (err) {
            // localStorage can be disabled; server save still works.
        }
    }

    function restoreUiState(uiState) {
        const state = uiState && typeof uiState === 'object' ? uiState : {};
        const activeTab = String(state.active_tab || 'editor');
        const tab = document.querySelector(`.tw-tab[data-tab="${activeTab}"]`);
        if (tab) tab.click();
        if (typeof state.scroll_top === 'number' || typeof state.scroll_left === 'number') {
            code.scrollTop = Math.max(0, Number(state.scroll_top || 0));
            code.scrollLeft = Math.max(0, Number(state.scroll_left || 0));
            highlight.scrollTop = code.scrollTop;
            highlight.scrollLeft = code.scrollLeft;
            gutter.scrollTop = code.scrollTop;
        }
        if (typeof state.playback_speed === 'number' && playbackSpeedSelect) {
            playback.speed = Math.max(0.25, Number(state.playback_speed || 1));
            playbackSpeedSelect.value = String(playback.speed);
        }
        if (typeof state.playback_index === 'number' && playback.frames.length) {
            playback.index = Math.max(0, Math.min(playback.frames.length - 1, Number(state.playback_index || 0)));
            renderPlayback();
        }
        renderLineAndPairFocus();
    }

    function applyRemoteState(state, reason) {
        if (!state) return false;
        const remoteCode = String(state.code || '');
        const currentCode = String(code.value || '');
        const changed = remoteCode !== currentCode;
        if (!changed) {
            lastAppliedServerVersionId = state.version_id || lastAppliedServerVersionId;
            lastAppliedServerUpdatedAt = state.updated_at || lastAppliedServerUpdatedAt;
            workspaceServerVersion = Math.max(workspaceServerVersion, Number(state.version || 0) || 0);
            return false;
        }

        applyCanonicalWorkspaceText(remoteCode, { rebaseSnapshot: true });
        if (state.versions?.items) {
            versionState.items = state.versions.items.slice();
            renderVersions();
        }
        if (state.playback?.frames) {
            playback.frames = state.playback.frames.map(sanitizeFrame);
            renderPlayback();
        }
        restoreUiState(state.ui_state || {});
        lastAppliedServerVersionId = state.version_id || null;
        lastAppliedServerUpdatedAt = state.updated_at || '';
        workspaceServerVersion = Math.max(workspaceServerVersion, Number(state.version || 0) || 0);
        setStatus(reason || 'Синхронизировано', 'ok');
        return true;
    }

    async function pullServerState(force = false) {
        if (!ws.context_type) return;
        if (workspaceSocketReady && !force) return;
        if (pendingWorkspaceOps.length && !force) return;
        if (liveSyncBusy && !force) return;
        liveSyncBusy = true;
        try {
            const params = new URLSearchParams({
                context_type: ws.context_type || '',
            });
            if (ws.context_id != null) params.set('context_id', String(ws.context_id));
            if (ws.assignment_task_id != null) params.set('assignment_task_id', String(ws.assignment_task_id));
            const resp = await fetch('/task-workspace/api/state?' + params.toString(), {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin',
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || !data.success || !data.state) return;
            const state = data.state;
            const fingerprint = stateFingerprint(state);
            const lastFingerprint = stateFingerprint({
                version_id: lastAppliedServerVersionId,
                updated_at: lastAppliedServerUpdatedAt,
                code: code.value,
            });
            if (fingerprint && fingerprint !== lastFingerprint) {
                const shouldPull = force || document.activeElement !== code || (!dirtySinceAutosave && (Date.now() - lastLocalEditAt > 4500));
                if (shouldPull) {
                    applyRemoteState(state, 'Обновлено у второго участника');
                }
            }
        } catch (err) {
            // transient sync errors are expected on poor connections
        } finally {
            liveSyncBusy = false;
        }
    }

    function restoreLocal() {
        try {
            const raw = localStorage.getItem(storageKey);
            if (!raw) return;
            const data = JSON.parse(raw);
            if (data.code && !code.value) code.value = data.code;
            if (answer && data.answer && !answer.value) answer.value = data.answer;
            if (codeAnswerInput && data.answer && !codeAnswerInput.value) codeAnswerInput.value = data.answer;
            workspaceLocalCode = code.value || '';
            if (data.notes) notes.value = data.notes;
            if (Array.isArray(data.playback_frames) && data.playback_frames.length) {
                playback.frames = data.playback_frames.map(sanitizeFrame);
            }
            syncCodeAnswerState();
            setStatus('Локальный черновик восстановлен', 'ok');
        } catch (err) {}
    }

    async function runCode() {
        setStatus('Запуск...', 'run');
        runBtn.disabled = true;
        output.textContent = 'Код выполняется...';
        turtle.hidden = true;
        turtleEmpty.hidden = false;
        try {
            const resp = await fetch('/task-workspace/api/run', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
                body: JSON.stringify(payload())
            });
            const data = await resp.json();
            if (!resp.ok || !data.success) throw new Error(data.error || 'Не удалось запустить код');
            const chunks = [];
            if (data.stdout) chunks.push(data.stdout);
            if (data.stderr) {
                chunks.push('Ошибка Python:\n' + data.stderr);
                if (data.stderr_explained) chunks.push(data.stderr_explained);
            }
            if (!chunks.length) chunks.push('(код выполнился без вывода)');
            const createdHint = Array.isArray(data.created_files) && data.created_files.length
                ? '\n\nСозданные/обновлённые файлы: ' + data.created_files.map((f) => f.filename || f.name).join(', ')
                : '';
            output.textContent = chunks.join('\n\n') + createdHint + '\n\nВремя: ' + data.elapsed_ms + ' мс';
            if (data.turtle_image_b64) {
                turtle.src = 'data:' + (data.turtle_image_mime || 'image/png') + ';base64,' + data.turtle_image_b64;
                turtle.hidden = false;
                turtleEmpty.hidden = true;
                document.querySelector('[data-tab="canvas"]')?.click();
            }
            if (Array.isArray(data.created_files) && data.created_files.length) {
                loadWorkspaceFiles().catch(() => {});
            }
            if (data.achievement_unlocked && typeof window.showAchievementToast === 'function') {
                window.showAchievementToast(data.achievement_unlocked);
            }
            setStatus(data.status === 'error' ? 'Выполнено с ошибкой' : 'Выполнено', data.status === 'error' ? 'error' : 'ok');
        } catch (err) {
            output.textContent = String(err.message || err);
            setStatus('Ошибка запуска', 'error');
        } finally {
            runBtn.disabled = false;
        }
    }

    async function fetchServerRevision() {
        try {
            const params = new URLSearchParams({ context_type: ws.context_type || '' });
            if (ws.context_id != null) params.set('context_id', String(ws.context_id));
            if (ws.assignment_task_id != null) params.set('assignment_task_id', String(ws.assignment_task_id));
            const resp = await fetch('/task-workspace/api/state?' + params.toString(), {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin',
            });
            const stData = await resp.json().catch(() => ({}));
            return Number(stData?.state?.revision || stData?.state?.version || 0);
        } catch (_) {
            return 0;
        }
    }

    async function saveServer(isAutosave = false, _retried = false) {
        saveLocal();
        if (!ws.can_edit) return false;
        if (!ws.context_type) return false;
        const isEmbedded = document.body.classList.contains('tw-embedded-answer');
        if (isEmbedded) {
            const parentWs = window.parent?.boostudyTaskWorkspace;
            if (parentWs && String(parentWs.assignment_task_id) !== String(ws.assignment_task_id)) {
                return false;
            }
        }
        setStatus(isAutosave ? 'Автосохранение...' : 'Сохранение...', 'run');
        try {
            const resp = await fetch('/task-workspace/api/save', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
                body: JSON.stringify(payload())
            });
            const data = await resp.json().catch(() => ({}));
            if (resp.status === 409) {
                let serverRev = Number(data?.current_revision || data?.revision || data?.workspace_state?.revision || 0);
                if (!(serverRev > 0)) {
                    serverRev = await fetchServerRevision();
                }
                if (serverRev > 0) {
                    workspaceServerVersion = Math.max(workspaceServerVersion, serverRev);
                    if (isEmbedded) {
                        try {
                            window.parent?.syncHomeworkRevision?.(ws.assignment_task_id, serverRev);
                        } catch (_) {}
                    }
                }
                if ((isAutosave || isEmbedded) && !_retried && serverRev > 0) {
                    return await saveServer(isAutosave, true);
                }
                dirtySinceAutosave = false;
                setStatus('Синхронизировано с сервером', 'ok');
                return false;
            }
            if (!resp.ok || !data.success) throw new Error(data.error || 'Не удалось сохранить');
            dirtySinceAutosave = false;
            const savedRev = Number(data.revision || 0);
            if (savedRev > 0) {
                workspaceServerVersion = Math.max(workspaceServerVersion, savedRev);
                if (isEmbedded) {
                    try {
                        window.parent?.syncHomeworkRevision?.(ws.assignment_task_id, savedRev);
                    } catch (_) {}
                }
            }
            if (data.versions?.items) {
                versionState.items = data.versions.items.slice();
                renderVersions();
            }
            if (data.versions?.items?.length) {
                lastAppliedServerVersionId = data.versions.items[0]?.version_id || lastAppliedServerVersionId;
                lastAppliedServerUpdatedAt = data.versions.items[0]?.created_at || lastAppliedServerUpdatedAt;
            }
            setStatus(isAutosave ? 'Автосохранено' : 'Сохранено на сервере', 'ok');
            updateWorkspaceProgress();
            return true;
        } catch (err) {
            setStatus(String(err.message || err), 'error');
            return false;
        }
    }

    function flushWorkspaceBeforeExit() {
        saveLocal();
        if (!ws.can_edit) return;
        // See scheduleAutosave(): a demo answer has its own authoritative
        // verification endpoint and may already be immutable on navigation.
        if (ws.is_demo) return;
        if (!ws.context_type) return;
        const isEmbedded = document.body.classList.contains('tw-embedded-answer');
        if (isEmbedded) {
            const parentWs = window.parent?.boostudyTaskWorkspace;
            if (parentWs && String(parentWs.assignment_task_id) !== String(ws.assignment_task_id)) {
                return;
            }
        }
        try {
            if (workspaceSocketReady && workspaceSocket) {
                emitWorkspaceDraft(true);
                emitWorkspaceCursor(true);
            }
        } catch (err) {}
        try {
            const body = JSON.stringify(payload());
            fetch('/task-workspace/api/save', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
                body,
                credentials: 'same-origin',
                keepalive: body.length < 60000,
            }).catch(() => {});
        } catch (err) {}
    }

    function insertText(text, selectionOffset, action, detail) {
        const start = code.selectionStart;
        const end = code.selectionEnd;
        const previous = code.value;
        code.value = code.value.slice(0, start) + text + code.value.slice(end);
        const pos = start + (typeof selectionOffset === 'number' ? selectionOffset : text.length);
        code.selectionStart = code.selectionEnd = pos;
        applyLocalCodeChange(previous, code.value, action || 'insert', detail || { text, offset: selectionOffset });
    }

    function currentLineBeforeCursor() {
        const before = code.value.slice(0, code.selectionStart);
        return before.slice(before.lastIndexOf('\n') + 1);
    }

    function lineIndent(line) {
        return (line.match(/^\s*/) || [''])[0];
    }

    function repairPythonIndent(source) {
        const lines = String(source || '').replace(/\t/g, '    ').split('\n');
        let level = 0;
        const result = [];
        const dedentRe = /^(elif|else|except|finally)\b/;
        const indentAfterRe = /^(if|for|while|with|try|def|class|elif|else|except|finally)\b.*:\s*$/;
        const closingOnlyRe = /^[)\]}]+[,;]?$/;
        for (const rawLine of lines) {
            const trimmedRight = rawLine.replace(/[ \t]+$/g, '');
            const trimmed = trimmedRight.trim();
            if (!trimmed) {
                result.push('');
                continue;
            }
            if (dedentRe.test(trimmed) || closingOnlyRe.test(trimmed)) {
                level = Math.max(0, level - 1);
            }
            const normalized = normalizeInlineSpacing(trimmed);
            result.push('    '.repeat(level) + normalized);
            if (indentAfterRe.test(normalized)) {
                level += 1;
            }
        }
        return result.join('\n');
    }

    function normalizeInlineSpacing(text) {
        const src = String(text || '').trim();
        let out = '';
        let i = 0;
        let quote = null;
        let triple = false;
        let inComment = false;
        const pushSpaceIfNeeded = () => {
            if (out && !/\s$/.test(out)) out += ' ';
        };
        while (i < src.length) {
            const ch = src[i];
            const next = src.slice(i, i + 3);
            if (inComment) {
                out += src.slice(i);
                break;
            }
            if (quote) {
                out += ch;
                if (triple && next === quote + quote + quote) {
                    out += quote + quote;
                    i += 3;
                    quote = null;
                    triple = false;
                    continue;
                }
                if (!triple && ch === quote && src[i - 1] !== '\\') {
                    quote = null;
                }
                i += 1;
                continue;
            }
            if (ch === '#') {
                inComment = true;
                out += src.slice(i);
                break;
            }
            if ((next === '"""' || next === "'''") && !quote) {
                quote = ch;
                triple = true;
                out += next;
                i += 3;
                continue;
            }
            if (ch === '"' || ch === "'") {
                quote = ch;
                triple = false;
                out += ch;
                i += 1;
                continue;
            }
            if (ch === ',') {
                out = out.replace(/\s+$/g, '');
                out += ', ';
                i += 1;
                while (src[i] === ' ') i += 1;
                continue;
            }
            const op2 = src.slice(i, i + 2);
            const op3 = src.slice(i, i + 3);
            const operators = ['==', '!=', '<=', '>=', '//', '**', ':='];
            if (operators.includes(op2)) {
                out = out.replace(/\s+$/g, '');
                pushSpaceIfNeeded();
                out += op2;
                i += 2;
                while (src[i] === ' ') i += 1;
                if (i < src.length && src[i] !== ':' && src[i] !== ',' && src[i] !== ')' && src[i] !== ']' && src[i] !== '}') out += ' ';
                continue;
            }
            if (ch === '=' || ch === '+' || ch === '-' || ch === '*' || ch === '/' || ch === '%' || ch === '<' || ch === '>') {
                out = out.replace(/\s+$/g, '');
                if (out && !/\s$/.test(out)) out += ' ';
                out += ch;
                out += ' ';
                i += 1;
                while (src[i] === ' ') i += 1;
                continue;
            }
            if (ch === ':') {
                out = out.replace(/\s+$/g, '');
                out += ':';
                i += 1;
                continue;
            }
            if (ch === '(') {
                if (/\b(if|for|while|with|return|print|range|len|list|dict|set|tuple|int|str|float|bool|sum|max|min|sorted|input)\s*$/.test(out)) {
                    out = out.replace(/\s+$/g, '') + ' ';
                }
                out += '(';
                i += 1;
                while (src[i] === ' ') i += 1;
                continue;
            }
            if (ch === ')' || ch === ']' || ch === '}') {
                out = out.replace(/\s+$/g, '');
                out += ch;
                i += 1;
                continue;
            }
            if (ch === ' ') {
                if (out && !/\s$/.test(out)) out += ' ';
                i += 1;
                while (src[i] === ' ') i += 1;
                continue;
            }
            out += ch;
            i += 1;
        }
        return out.replace(/\s+$/g, '');
    }

    function formatCodeSmart(source) {
        const text = String(source || '').replace(/\r\n/g, '\n');
        const lines = text.split('\n');
        let level = 0;
        const result = [];
        const openers = /^(if|for|while|with|try|def|class|elif|else|except|finally)\b.*:\s*$/;
        const dedenters = /^(elif|else|except|finally)\b/;
        const closingOnly = /^[)\]}]+[,;]?$/;
        let inTriple = false;
        let tripleToken = '';
        for (let raw of lines) {
            const trimmedRight = raw.replace(/[ \t]+$/g, '');
            const stripped = trimmedRight.trim();
            if (!stripped) {
                result.push('');
                continue;
            }
            if (!inTriple && (dedenters.test(stripped) || closingOnly.test(stripped))) {
                level = Math.max(0, level - 1);
            }
            let normalized = normalizeInlineSpacing(stripped);
            if (normalized.includes("'''") || normalized.includes('"""')) {
                const token = normalized.includes("'''") ? "'''" : '"""';
                if (!inTriple) {
                    inTriple = true;
                    tripleToken = token;
                } else if (tripleToken === token) {
                    inTriple = false;
                    tripleToken = '';
                }
            }
            result.push('    '.repeat(level) + normalized);
            if (!inTriple && openers.test(normalized)) {
                level += 1;
            }
            if (!inTriple && /^(return|pass|break|continue|raise)\b/.test(normalized) && result.length > 1) {
                level = Math.max(0, level - 1);
            }
        }
        return result.join('\n').replace(/\n{3,}/g, '\n\n');
    }

    function getCurrentLineText() {
        const start = code.selectionStart || 0;
        const value = code.value || '';
        const lineStart = value.lastIndexOf('\n', Math.max(0, start - 1)) + 1;
        const lineEndIdx = value.indexOf('\n', start);
        const lineEnd = lineEndIdx === -1 ? value.length : lineEndIdx;
        return value.slice(lineStart, lineEnd);
    }

    function findMatchingPairAtCaret() {
        const value = code.value || '';
        const pos = code.selectionStart || 0;
        const before = value[pos - 1];
        const after = value[pos];
        const opens = '([{';
        const closes = ')]}';
        const pairMap = { '(': ')', '[': ']', '{': '}' };
        const reverseMap = { ')': '(', ']': '[', '}': '{' };
        const scanFrom = (index, openChar, closeChar, direction) => {
            let depth = 0;
            for (let i = index; i >= 0 && i < value.length; i += direction) {
                const ch = value[i];
                if (ch === openChar) depth += 1;
                if (ch === closeChar) {
                    depth -= 1;
                    if (depth === 0) return i;
                }
            }
            return -1;
        };
        if (opens.includes(before)) {
            return { left: pos - 1, right: scanFrom(pos, before, pairMap[before], 1) };
        }
        if (closes.includes(before)) {
            return { left: scanFrom(pos - 2, reverseMap[before], before, -1), right: pos - 1 };
        }
        if (opens.includes(after)) {
            return { left: pos, right: scanFrom(pos + 1, after, pairMap[after], 1) };
        }
        if (closes.includes(after)) {
            return { left: scanFrom(pos - 1, reverseMap[after], after, -1), right: pos };
        }
        return null;
    }

    function renderLineAndPairFocus() {
        const focus = getCaretFocus();
        const metrics = editorMetrics();
        const lineIndex = (code.value.slice(0, focus.start).match(/\n/g) || []).length;
        const lineTop = metrics.paddingTop + lineIndex * metrics.lineHeight - code.scrollTop;
        activeLine.style.top = lineTop + 'px';
        activeLine.style.height = metrics.lineHeight + 'px';
        activeLine.style.display = lineTop > -metrics.lineHeight && lineTop < code.clientHeight + metrics.lineHeight ? 'block' : 'none';

        const hints = lineContextHints();
        const hasRealHint = suggestionsEnabled && hints.length > 0 && !hints[0][0].includes('Старт') && !hints[0][0].includes('Начни с решения');
        activeLine.classList.toggle('is-hint', hasRealHint);

        const pair = findMatchingPairAtCaret();
        const renderBox = (el, index) => {
            el.style.top = (metrics.paddingTop + index * metrics.lineHeight - code.scrollTop) + 'px';
            el.style.height = metrics.lineHeight + 'px';
            el.style.display = 'block';
        };
        if (pair && pair.left >= 0 && pair.right >= 0) {
            const leftLine = (code.value.slice(0, pair.left).match(/\n/g) || []).length;
            const rightLine = (code.value.slice(0, pair.right).match(/\n/g) || []).length;
            renderBox(pairHl1, leftLine);
            renderBox(pairHl2, rightLine);
            pairHl2.classList.toggle('is-secondary', leftLine !== rightLine);
        } else {
            pairHl1.style.display = 'none';
            pairHl2.style.display = 'none';
            pairHl2.classList.remove('is-secondary');
        }
    }

    function lineContextHints() {
        const current = getCurrentLineText().trim();
        const codeText = code.value || '';
        const hints = [];
        if (!codeText.trim()) {
            hints.push(['Начни с решения', 'Добавь import, цикл или функцию — редактор подскажет отступы и скобки.', 'ok']);
            return hints;
        }
        const lastLine = current || codeText.split('\n').filter(Boolean).slice(-1)[0] || '';
        for (const item of suggestionBank) {
            if (item.match.test(codeText) || item.match.test(lastLine)) {
                hints.push([item.title, item.text, item.tone || 'accent']);
            }
        }
        if (/^for\s+.*range\s*\(\s*\)\s*:?\s*$/.test(lastLine) || /for\s+.*in\s+range\s*\(\s*$/.test(lastLine)) {
            hints.push(['Подсказка по range', 'В range() обычно нужен конец диапазона: range(n) или range(1, n).', 'info']);
        }
        if (/^\s*print\s*\(.*$/.test(lastLine) && !/\)\s*$/.test(lastLine)) {
            hints.push(['Незакрытая скобка', 'Проверь, закрыта ли скобка у print(...).', 'warn']);
        }
        if (/:\s*$/.test(lastLine) && !/\n\s{4}/.test(codeText.split('\n').slice(-1)[0] || '')) {
            hints.push(['Отступ', 'После двоеточия должен начаться новый блок с 4 пробелами.', 'accent']);
        }
        if (!hints.length) {
            hints.push(['Старт', 'Попробуй нажать Enter после двоеточия — редактор сам подставит отступ.', 'ok']);
        }
        return hints.slice(0, 4);
    }

    function renderSuggestions() {
        if (!suggestionsEnabled) {
            suggestions.innerHTML = '';
            return;
        }
        const hints = lineContextHints();
        suggestions.innerHTML = hints.map(([title, text, tone]) => (
            `<button type="button" class="tw-suggestion" data-tone="${escapeHtml(tone || 'accent')}" data-fill-suggestion="${escapeHtml(title)}"><strong>${escapeHtml(title)}</strong><small>${escapeHtml(text)}</small></button>`
        )).join('');
        suggestions.querySelectorAll('[data-fill-suggestion]').forEach((btn) => {
            btn.addEventListener('click', () => {
                const title = btn.dataset.fillSuggestion || '';
                if (title.includes('Старт')) {
                    insertText('import turtle\n\nt = turtle.Turtle()\n', 0, 'suggestion', { title });
                } else if (title.includes('Подсказка по range')) {
                    insertText('range(1, 10)', 'range(1, 10)'.length, 'suggestion', { title });
                } else if (title.includes('Незакрытая скобка')) {
                    insertText(')', 1, 'suggestion', { title });
                } else {
                    const current = getCurrentLineText();
                    const replacement = formatCodeSmart(current || code.value);
                    if (current && current !== replacement) {
                        const start = code.selectionStart;
                        const value = code.value;
                        const previous = code.value;
                        const lineStart = value.lastIndexOf('\n', Math.max(0, start - 1)) + 1;
                        const lineEndIdx = value.indexOf('\n', start);
                        const lineEnd = lineEndIdx === -1 ? value.length : lineEndIdx;
                        code.value = value.slice(0, lineStart) + replacement + value.slice(lineEnd);
                        code.selectionStart = code.selectionEnd = lineStart + replacement.length;
                        applyLocalCodeChange(previous, code.value, 'suggestion', { title });
                    }
                }
            });
        });
    }

    function toggleSuggestions() {
        suggestionsEnabled = !suggestionsEnabled;
        if (suggestionToggle) {
            suggestionToggle.classList.toggle('tw-btn-primary', suggestionsEnabled);
            suggestionToggle.classList.toggle('tw-btn-ghost', !suggestionsEnabled);
            suggestionToggle.innerHTML = suggestionsEnabled ? '<i class="ph-bold ph-lightbulb"></i> Подсказки' : '<i class="ph-bold ph-lightbulb-slash"></i> Подсказки: выкл';
        }
        suggestions.classList.toggle('is-hidden', !suggestionsEnabled);
        updateEditorChrome();
    }

    function toggleImportsMenu(force) {
        if (!importsMenu) return;
        const open = typeof force === 'boolean' ? force : !importsMenu.classList.contains('is-open');
        importsMenu.classList.toggle('is-open', open);
    }

    function insertImportSnippet(snippet) {
        if (!snippet) return;
        const normalized = String(snippet).trim();
        const start = code.selectionStart || 0;
        const end = code.selectionEnd || 0;
        const previous = code.value;
        const before = code.value.slice(0, start);
        const after = code.value.slice(end);
        const needsNewline = before && !before.endsWith('\n') ? '\n' : '';
        const block = normalized + '\n';
        code.value = before + needsNewline + block + after;
        const pos = before.length + needsNewline.length + block.length;
        code.selectionStart = code.selectionEnd = pos;
        applyLocalCodeChange(previous, code.value, 'import-snippet', { snippet: normalized });
    }

    function renderVersions() {
        const items = versionState.items || [];
        if (versionCount) {
            versionCount.textContent = String(items.length);
        }
        if (versionList) {
            versionList.innerHTML = items.length ? items.map((item) => {
                const preview = item.preview || item.code || '';
                return `<div class="tw-version-item">
                    <div class="tw-version-item-top">
                        <div class="tw-version-meta-left">
                            <span class="tw-version-badge"><i class="ph-bold ph-git-commit"></i> #${item.version_id}</span>
                            <span class="tw-version-source-pill">${escapeHtml(item.source || 'autosave')}</span>
                        </div>
                        <span class="tw-version-date">${item.created_at ? new Date(item.created_at).toLocaleString('ru-RU') : ''}</span>
                    </div>
                    <pre class="tw-version-preview">${escapeHtml(preview.slice(0, 360) || '(пусто)')}</pre>
                    <div class="tw-version-actions">
                        <button type="button" class="tw-btn tw-btn-ghost tw-btn-sm" data-restore-version="${item.version_id}">
                            <i class="ph-bold ph-arrow-counter-clockwise"></i> ${ws.can_edit ? 'Восстановить' : 'Открыть'}
                        </button>
                    </div>
                </div>`;
            }).join('') : '<div class="tw-empty"><div class="tw-empty-icon"><i class="ph-bold ph-clock-counter-clockwise"></i></div><div class="tw-empty-title">Нет сохранённых версий</div><div class="tw-empty-desc">Пока нет серверных версий. Нажмите «Сохранить» или дождитесь автосохранения.</div></div>';
            versionList.querySelectorAll('[data-restore-version]').forEach((btn) => {
                btn.addEventListener('click', async () => {
                    const id = Number(btn.dataset.restoreVersion || 0);
                    const item = items.find((x) => Number(x.version_id) === id);
                    if (!item) return;
                    let restored = item;
                    if (ws.can_edit) {
                        const resp = await fetch(`/task-workspace/api/versions/${id}/restore`, {
                            method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() }, body: JSON.stringify(payload())
                        });
                        const data = await resp.json().catch(() => ({}));
                        if (!resp.ok || !data.success) { setStatus(data.error || 'Не удалось восстановить версию', 'error'); return; }
                        restored = { ...item, code: data.code, answer: data.answer };
                        if (data.versions?.items) versionState.items = data.versions.items.slice();
                    }
                    const previous = code.value;
                    code.value = restored.code || '';
                    if (answer) answer.value = restored.answer || '';
                    if (codeAnswerInput) codeAnswerInput.value = restored.answer || '';
                    updateEditorChrome();
                    saveLocal();
                    applyLocalCodeChange(previous, code.value, 'restore-version', { version_id: id });
                    renderVersions();
                    setStatus(ws.can_edit ? 'Версия восстановлена' : 'Версия открыта в редакторе', 'ok');
                });
            });
        }
    }

    function workspaceFileScope() {
        if (!['submission_task', 'lesson_task'].includes(ws.context_type)) return null;
        return { context_type: ws.context_type === 'submission_task' ? `submission_task_${ws.assignment_task_id}` : 'lesson', context_id: ws.context_id, task_id: ws.task_id };
    }

    function formatHumanSize(bytes) {
        const n = Number(bytes || 0);
        if (!n) return '';
        if (n < 1024) return `${n} Б`;
        if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} КБ`;
        return `${(n / (1024 * 1024)).toFixed(2)} МБ`;
    }

    async function loadWorkspaceFiles() {
        const scope = workspaceFileScope();
        if (!scope || !fileList) return;
        const params = new URLSearchParams(scope);
        const resp = await fetch('/workspace/files?' + params.toString());
        const data = await resp.json().catch(() => ({}));
        const items = data.files || data.items || [];
        fileList.innerHTML = items.length ? items.map((item) => {
            const fid = item.id || item.file_id;
            const fname = item.current_filename || item.filename || item.original_filename || 'Файл';
            const sizeLabel = item.size_human || formatHumanSize(item.file_size);
            return `<div class="tw-version-item tw-file-item">
            <div class="tw-version-item-top">
                <div class="tw-version-meta-left">
                    <span class="tw-version-badge tw-file-badge"><i class="ph-bold ph-file-text"></i> ${escapeHtml(fname)}</span>
                    <span class="tw-version-source-pill">${escapeHtml(sizeLabel)}</span>
                </div>
            </div>
            <div class="tw-version-actions">
                <button class="tw-btn tw-btn-ghost tw-btn-sm" type="button" data-file-id="${fid}">
                    <i class="ph-bold ph-arrow-square-out"></i> Открыть
                </button>
                ${ws.can_edit ? `<button class="tw-btn tw-btn-ghost tw-btn-sm" type="button" data-file-delete-id="${fid}" title="Удалить файл"><i class="ph-bold ph-trash"></i></button>` : ''}
            </div>
        </div>`;
        }).join('') : '<div class="tw-empty"><div class="tw-empty-icon"><i class="ph-bold ph-folder-open"></i></div><div class="tw-empty-title">Файлов пока нет</div><div class="tw-empty-desc">Загрузите файл или создайте новый для работы с кодом.</div></div>';
        fileList.querySelectorAll('[data-file-id]').forEach((button) => button.addEventListener('click', () => openWorkspaceFile(Number(button.dataset.fileId))));
        fileList.querySelectorAll('[data-file-delete-id]').forEach((button) => button.addEventListener('click', async () => {
            const fid = Number(button.dataset.fileDeleteId);
            const delResp = await fetch(`/workspace/${fid}`, { method: 'DELETE', headers: { 'X-CSRFToken': csrf() } });
            const delData = await delResp.json().catch(() => ({}));
            if (!delResp.ok || !delData.success) { setStatus(delData.error || 'Не удалось удалить файл', 'error'); return; }
            if (selectedWorkspaceFile === fid && fileContent) { selectedWorkspaceFile = null; fileContent.value = ''; fileContent.readOnly = true; if (fileSave) fileSave.disabled = true; if (fileDownload) fileDownload.hidden = true; }
            await loadWorkspaceFiles();
        }));
    }

    async function openWorkspaceFile(fileId) {
        const resp = await fetch(`/workspace/${fileId}/content`);
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || !data.success) { setStatus(data.error || 'Не удалось открыть файл', 'error'); return; }
        selectedWorkspaceFile = fileId;
        const canText = Boolean(data.is_text || data.type === 'text');
        if (fileContent) { fileContent.value = canText ? (data.content || '') : (data.error || 'Предпросмотр недоступен'); fileContent.readOnly = !ws.can_edit || !canText; }
        if (fileSave) fileSave.disabled = !ws.can_edit || !canText;
        if (fileDownload) { fileDownload.href = data.download_url || `/workspace/${fileId}/download`; fileDownload.hidden = false; }
    }

    async function createWorkspaceFile() {
        const name = await window.BooNotify.prompt({ title: 'Новый файл', message: 'Укажите имя файла для рабочего пространства.', placeholder: 'Например: solution.py', confirmText: 'Создать' });
        if (!name) return;
        const scope = workspaceFileScope();
        const resp = await fetch('/workspace/create', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() }, body: JSON.stringify({ ...scope, filename: name }) });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || !data.success) { setStatus(data.error || 'Не удалось создать файл', 'error'); return; }
        await loadWorkspaceFiles();
    }

    async function saveWorkspaceFile() {
        if (!selectedWorkspaceFile || !fileContent) return;
        const resp = await fetch(`/workspace/${selectedWorkspaceFile}/save-content`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() }, body: JSON.stringify({ content: fileContent.value }) });
        const data = await resp.json().catch(() => ({}));
        setStatus(resp.ok && data.success ? 'Файл сохранён' : (data.error || 'Не удалось сохранить файл'), resp.ok && data.success ? 'ok' : 'error');
    }

    async function uploadWorkspaceFile() {
        const selected = fileUpload?.files?.[0]; const scope = workspaceFileScope(); if (!selected || !scope) return;
        const body = new FormData(); body.append('file', selected); Object.entries(scope).forEach(([k, v]) => body.append(k, v));
        const resp = await fetch('/workspace/upload', { method: 'POST', headers: { 'X-CSRFToken': csrf() }, body });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || !data.success) { setStatus(data.error || 'Не удалось загрузить файл', 'error'); return; }
        fileUpload.value = ''; await loadWorkspaceFiles();
    }

    async function loadComments() {
        if (!commentsList || ws.context_type !== 'submission_task') return;
        const resp = await fetch(`/submissions/${ws.context_id}/comments?assignment_task_id=${ws.assignment_task_id}`);
        const data = await resp.json().catch(() => ({})); const items = data.comments || [];
        commentsList.innerHTML = items.length
            ? items.map((item) => `<div class="tw-version-item"><strong>${escapeHtml(item.author?.name || 'Пользователь')}</strong><div>${escapeHtml(item.text || '')}</div></div>`).join('')
            : '<p class="tw-comments-empty">Пока нет сообщений.</p>';
    }

    async function sendComment() {
        const text = String(commentText?.value || '').trim(); if (!text) return;
        const resp = await fetch(`/submissions/${ws.context_id}/comments`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() }, body: JSON.stringify({ text, assignment_task_id: ws.assignment_task_id }) });
        const data = await resp.json().catch(() => ({})); if (!resp.ok || !data.success) { setStatus(data.error || 'Не удалось отправить комментарий', 'error'); return; }
        commentText.value = ''; await loadComments();
    }

    code.addEventListener('keydown', (event) => {
        if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
            event.preventDefault();
            if (typeof window.triggerAchievement === 'function') {
                window.triggerAchievement('ide_run_shortcut');
            }
            runCode();
            return;
        }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
            event.preventDefault();
            saveServer();
            return;
        }
        if (event.key === 'Tab') {
            event.preventDefault();
            const start = code.selectionStart;
            const end = code.selectionEnd;
            const selected = code.value.slice(start, end);
            const previous = code.value;
            if (event.shiftKey) {
                const lineStart = code.value.lastIndexOf('\n', start - 1) + 1;
                const lineEnd = code.value.indexOf('\n', end);
                const actualEnd = lineEnd === -1 ? code.value.length : lineEnd;
                const block = code.value.slice(lineStart, actualEnd).replace(/^ {1,4}/gm, '');
                code.value = code.value.slice(0, lineStart) + block + code.value.slice(actualEnd);
                code.selectionStart = lineStart;
                code.selectionEnd = lineStart + block.length;
                applyLocalCodeChange(previous, code.value, 'outdent', { selected: selected.length });
            } else if (selected.includes('\n')) {
                const lineStart = code.value.lastIndexOf('\n', start - 1) + 1;
                const lineEnd = code.value.indexOf('\n', end);
                const actualEnd = lineEnd === -1 ? code.value.length : lineEnd;
                const block = code.value.slice(lineStart, actualEnd).replace(/^/gm, '    ');
                code.value = code.value.slice(0, lineStart) + block + code.value.slice(actualEnd);
                code.selectionStart = lineStart;
                code.selectionEnd = lineStart + block.length;
                applyLocalCodeChange(previous, code.value, 'indent', { selected: selected.length });
            } else {
                insertText('    ', 4, 'indent', { selected: 0 });
            }
            return;
        }
        if (event.key === 'Enter') {
            event.preventDefault();
            const line = currentLineBeforeCursor();
            let indent = lineIndent(line);
            if (line.trim().endsWith(':')) indent += '    ';
            insertText('\n' + indent, 1 + indent.length, 'newline', { indent });
            return;
        }
        if (event.key === 'Escape') {
            pairHl1.style.display = 'none';
            pairHl2.style.display = 'none';
        }
        if (pairs[event.key] && !event.ctrlKey && !event.metaKey && !event.altKey) {
            const start = code.selectionStart;
            const end = code.selectionEnd;
            const selected = code.value.slice(start, end);
            if ((event.key === '"' || event.key === "'") && selected === '' && code.value[start] === event.key) {
                event.preventDefault();
                code.selectionStart = code.selectionEnd = start + 1;
                return;
            }
            event.preventDefault();
            insertText(event.key + selected + pairs[event.key], 1 + selected.length, 'pair', { key: event.key, selected });
            return;
        }
        if (closingPairs.has(event.key) && code.value[code.selectionStart] === event.key) {
            event.preventDefault();
            code.selectionStart = code.selectionEnd = code.selectionStart + 1;
            captureFrame('skip-close', { key: event.key });
            updateEditorChrome();
        }
        if (event.key === 'Backspace') {
            const start = code.selectionStart;
            const end = code.selectionEnd;
            if (start === end && start > 0 && pairs[code.value[start - 1]] === code.value[start]) {
                event.preventDefault();
                const previous = code.value;
                code.value = code.value.slice(0, start - 1) + code.value.slice(start + 1);
                code.selectionStart = code.selectionEnd = start - 1;
                applyLocalCodeChange(previous, code.value, 'backspace-pair', {});
            }
        }
    });

    code.addEventListener('input', (event) => {
        const isEmbedded = document.body.classList.contains('tw-embedded-answer');
        // In embedded=answer mode, synthetic input events come from parent's syncAnswerCode()
        // even when the parent tab still runs an older homework-os-room.js; never trigger
        // a duplicate /api/save autosave that races with parent's /api/code.
        if (isEmbedded && (window.__booSuppressNextCodeAutosave || (event && event.isTrusted === false))) {
            workspaceLocalCode = code.value;
            inputSnapshot = code.value;
            pendingInputMeta = null;
            updateEditorChrome();
            saveLocal();
            syncCodeAnswerState();
            return;
        }
        const previous = workspaceLocalCode || inputSnapshot;
        lastLocalEditAt = Date.now();
        applyLocalCodeChange(previous, code.value, pendingInputMeta?.type || 'input', {
            data: pendingInputMeta?.data || '',
            length: code.value.length,
        });
        emitWorkspaceCursor(false);
        pendingInputMeta = null;
        inputSnapshot = code.value;
    });
    code.addEventListener('keyup', () => {
        lastLocalEditAt = Date.now();
        updateEditorChrome();
        emitWorkspaceCursor(false);
    });
    code.addEventListener('mouseup', () => {
        lastLocalEditAt = Date.now();
        updateEditorChrome();
        emitWorkspaceCursor(false);
    });
    code.addEventListener('focus', () => {
        pullServerState(false);
        emitWorkspaceCursor(false);
    });
    code.addEventListener('blur', () => emitWorkspaceCursor(true));
    code.addEventListener('beforeinput', (event) => {
        inputSnapshot = code.value;
        pendingInputMeta = {
            type: event.inputType || 'input',
            data: event.data || '',
        };
    });
    code.addEventListener('scroll', () => {
        highlight.scrollTop = code.scrollTop;
        highlight.scrollLeft = code.scrollLeft;
        gutter.scrollTop = code.scrollTop;
        renderLineAndPairFocus();
        renderRemoteCursors();
        saveLocal();
        emitWorkspaceCursor(false);
    });
    if (codeAnswerInput) {
        codeAnswerInput.addEventListener('input', () => {
            if (answer && answer.value !== codeAnswerInput.value) {
                answer.value = codeAnswerInput.value;
            }
            saveLocal();
            scheduleAutosave();
            emitWorkspaceDraft(false);
        });
    }
    if (answer) {
        answer.addEventListener('input', () => {
            if (codeAnswerInput && codeAnswerInput.value !== answer.value) {
                codeAnswerInput.value = answer.value;
            }
            saveLocal();
            scheduleAutosave();
            emitWorkspaceDraft(false);
        });
    }

    function syncCodeAnswerState() {
        const isCodeType = ws.answer_spec?.type === 'code';
        const currentCode = (code ? code.value : '') || (isCodeType && answer ? answer.value : '') || '';
        const trimmed = currentCode.trim();
        const meaningfulLines = trimmed.split('\n').filter(l => {
            const t = l.trim();
            return t.length > 0 && !t.startsWith('# Решение пока не написано');
        });
        const hasCode = meaningfulLines.length > 0;
        const lineCount = hasCode ? trimmed.split('\n').length : 0;

        const lockedField = document.getElementById('tw-locked-answer-field');
        const lockedIcon = document.getElementById('tw-locked-answer-icon');
        const lockedText = document.getElementById('tw-locked-answer-text');
        const lockedPill = document.getElementById('tw-locked-answer-pill');
        const statusBadge = document.getElementById('tw-code-status-badge');
        const submittedBox = document.getElementById('tw-code-submitted-box');
        const submittedCode = document.getElementById('tw-code-submitted-code');
        const submittedPre = document.getElementById('tw-code-submitted-pre');

        if (hasCode) {
            if (isCodeType && answer) answer.value = currentCode;
            if (isCodeType && codeAnswerInput && !codeAnswerInput.value) codeAnswerInput.value = currentCode;

            if (lockedField) {
                lockedField.classList.add('is-submitted');
                lockedField.setAttribute('title', 'Код решения зафиксирован: ' + lineCount + ' строк');
            }
            if (lockedIcon) {
                lockedIcon.innerHTML = '<i class="ph-bold ph-check-circle"></i>';
                lockedIcon.className = 'tw-locked-answer-icon is-ready';
            }
            if (lockedText) {
                const plural = lineCount === 1 ? 'строка' : (lineCount >= 2 && lineCount <= 4) ? 'строки' : 'строк';
                lockedText.textContent = `Код решения зафиксирован (${lineCount} ${plural})`;
                lockedText.classList.add('is-ready');
            }
            if (lockedPill) {
                lockedPill.textContent = 'Готово';
                lockedPill.className = 'tw-locked-answer-pill is-ready';
            }
            if (statusBadge) {
                const plural = lineCount === 1 ? 'строка' : (lineCount >= 2 && lineCount <= 4) ? 'строки' : 'строк';
                statusBadge.className = 'tw-code-status-badge is-ready';
                statusBadge.innerHTML = `<i class="ph-bold ph-check-circle"></i> <span>Программа сохранена в редакторе (${lineCount} ${plural})</span>`;
            }
            if (submittedBox) {
                submittedBox.classList.remove('is-hidden');
            }
            if (submittedCode) {
                if (typeof highlightPython === 'function') {
                    submittedCode.innerHTML = highlightPython(trimmed);
                } else {
                    submittedCode.textContent = trimmed;
                }
            }
            if (submittedPre) {
                submittedPre.dataset.highlighted = 'true';
            }
        } else {
            if (lockedField) {
                lockedField.classList.remove('is-submitted');
                lockedField.setAttribute('title', 'Поле ввода заблокировано: ответом к заданию является программный код');
            }
            if (lockedIcon) {
                lockedIcon.innerHTML = '<i class="ph-bold ph-lock-key"></i>';
                lockedIcon.className = 'tw-locked-answer-icon';
            }
            if (lockedText) {
                lockedText.textContent = 'Поле ввода заблокировано — ответом является код на Python';
                lockedText.classList.remove('is-ready');
            }
            if (lockedPill) {
                lockedPill.textContent = 'Код';
                lockedPill.className = 'tw-locked-answer-pill';
            }
            if (statusBadge) {
                statusBadge.className = 'tw-code-status-badge is-empty';
                statusBadge.innerHTML = '<i class="ph-bold ph-clock-counter-clockwise"></i> <span>Код решения пока не написан</span>';
            }
            if (submittedBox) {
                submittedBox.classList.add('is-hidden');
            }
        }
    }

    document.querySelectorAll('#tw-btn-submit-code, [data-action="submit-code"]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const currentCode = code ? code.value : '';
            if (!currentCode.trim()) {
                window.BooNotify?.error?.('Сначала напишите код программы в редакторе');
                return;
            }
            const isCodeType = ws.answer_spec?.type === 'code';
            if (isCodeType || (answer && answer.type === 'hidden')) {
                if (answer) {
                    answer.value = currentCode;
                    answer.dispatchEvent(new Event('input', { bubbles: true }));
                }
                if (codeAnswerInput) {
                    codeAnswerInput.value = currentCode;
                    codeAnswerInput.dispatchEvent(new Event('input', { bubbles: true }));
                }
            }
            syncCodeAnswerState();
            const origHtml = btn.innerHTML;
            btn.innerHTML = '<i class="ph-bold ph-check"></i> Код зафиксирован!';
            btn.classList.add('is-success');
            setTimeout(() => {
                btn.innerHTML = origHtml;
                btn.classList.remove('is-success');
            }, 2500);
            saveLocal();
            scheduleAutosave();
            emitWorkspaceDraft(false);
            updateWorkspaceProgress();
            window.BooNotify?.success?.('Текущий код зафиксирован как ответ к задаче');
            applyWorkspaceMode('answer');
        });
    });

    document.querySelectorAll('#tw-btn-insert-output, #tw-standard-insert-output, [data-action="insert-output"]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const outElem = document.getElementById('tw-output');
            let outText = (outElem ? outElem.textContent : '').trim();
            if (outText.includes('Запусти код, и результат появится здесь.')) {
                outText = '';
            }
            if (!outText) {
                window.BooNotify?.info?.('Сначала запустите программу, чтобы получить результат');
                return;
            }
            const cleanOut = outText.trim();
            if (codeAnswerInput) {
                if (codeAnswerInput.tagName === 'TEXTAREA' && codeAnswerInput.value.trim()) {
                    codeAnswerInput.value += '\nВывод программы:\n' + outText;
                } else {
                    codeAnswerInput.value = cleanOut;
                }
                codeAnswerInput.dispatchEvent(new Event('input', { bubbles: true }));
            }
            if (answer) {
                if (answer.tagName === 'TEXTAREA' && answer.value.trim()) {
                    answer.value += '\nВывод программы:\n' + outText;
                } else {
                    answer.value = cleanOut;
                }
                answer.dispatchEvent(new Event('input', { bubbles: true }));
            }
            saveLocal();
            scheduleAutosave();
            emitWorkspaceDraft(false);
            updateWorkspaceProgress();
            window.BooNotify?.success?.('Вывод программы вставлен в поле ответа');
        });
    });

    document.querySelectorAll('#tw-btn-append-code, #tw-standard-insert-code, [data-action="append-code"]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const currentCode = code ? code.value.trim() : '';
            if (!currentCode) {
                window.BooNotify?.error?.('Сначала напишите код программы в редакторе');
                return;
            }
            const snippet = '```python\n' + currentCode + '\n```';
            if (codeAnswerInput) {
                codeAnswerInput.value = codeAnswerInput.value ? (codeAnswerInput.value + '\n\n' + snippet) : snippet;
                codeAnswerInput.dispatchEvent(new Event('input', { bubbles: true }));
            }
            if (answer && answer !== codeAnswerInput) {
                answer.value = answer.value ? (answer.value + '\n\n' + snippet) : snippet;
                answer.dispatchEvent(new Event('input', { bubbles: true }));
            }
            saveLocal();
            scheduleAutosave();
            emitWorkspaceDraft(false);
            updateWorkspaceProgress();
            window.BooNotify?.success?.('Код программы вставлен в ответ');
        });
    });

    document.addEventListener('click', (e) => {
        if (!e.target.closest('.tw-custom-select')) {
            document.querySelectorAll('.tw-custom-select.is-open').forEach((el) => {
                el.classList.remove('is-open');
                el.classList.remove('is-open-up');
                el.closest('.tw-match-row')?.classList.remove('is-open');
                const m = el.querySelector('.tw-custom-select-menu');
                if (m) m.hidden = true;
                const t = el.querySelector('.tw-custom-select-trigger');
                if (t) t.setAttribute('aria-expanded', 'false');
            });
        }
    });

    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            document.querySelectorAll('.tw-custom-select.is-open').forEach((el) => {
                el.classList.remove('is-open');
                el.classList.remove('is-open-up');
                el.closest('.tw-match-row')?.classList.remove('is-open');
                const m = el.querySelector('.tw-custom-select-menu');
                if (m) m.hidden = true;
                const t = el.querySelector('.tw-custom-select-trigger');
                if (t) t.setAttribute('aria-expanded', 'false');
            });
        }
        if ((e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) ||
            (!['INPUT', 'TEXTAREA'].includes(document.activeElement?.tagName) && !document.activeElement?.isContentEditable)) {
            if (e.key === 'ArrowLeft') {
                const prevLink = document.querySelector('.tw-task-navigation a[data-nav-arrow="prev"], .tw-task-navigation a[title*="Предыдущая"]');
                if (prevLink && prevLink.href) {
                    e.preventDefault();
                    flushWorkspaceBeforeExit();
                    window.location.href = prevLink.href;
                }
            } else if (e.key === 'ArrowRight') {
                const nextLink = document.querySelector('.tw-task-navigation a[data-nav-arrow="next"], .tw-task-navigation a[title*="Следующая"]');
                if (nextLink && nextLink.href) {
                    e.preventDefault();
                    flushWorkspaceBeforeExit();
                    window.location.href = nextLink.href;
                }
            }
        }
    });

    if (notes) {
        notes.addEventListener('input', saveLocal);
    }

    document.querySelectorAll('.tw-stepper-btn[href]').forEach((btn) => {
        btn.addEventListener('click', () => {
            flushWorkspaceBeforeExit();
        });
    });

    document.querySelectorAll('.tw-task-navigation a[href]').forEach((btn) => {
        btn.addEventListener('click', () => {
            flushWorkspaceBeforeExit();
        });
    });


    document.querySelectorAll('.tw-tab').forEach((tab) => {
        tab.addEventListener('click', () => {
            document.querySelectorAll('.tw-tab').forEach((item) => item.classList.remove('is-active'));
            document.querySelectorAll('.tw-tab-pane').forEach((item) => item.classList.remove('is-active'));
            tab.classList.add('is-active');
            document.querySelector('[data-pane="' + tab.dataset.tab + '"]')?.classList.add('is-active');
            saveLocal();
            emitWorkspaceCursor(true);
        });
    });

    document.querySelectorAll('[data-action]').forEach((button) => {
        button.addEventListener('click', () => {
            if (button.dataset.action === 'format') {
                if (typeof window.triggerAchievement === 'function') {
                    window.triggerAchievement('ide_format_code');
                }
                const start = code.selectionStart;
                const end = code.selectionEnd;
                const previous = code.value;
                if (start !== end) {
                    const before = code.value.slice(0, start);
                    const selected = code.value.slice(start, end);
                    const after = code.value.slice(end);
                    const fixed = repairPythonIndent(selected);
                    code.value = before + fixed + after;
                    code.selectionStart = start;
                    code.selectionEnd = start + fixed.length;
                } else {
                    code.value = formatCodeSmart(code.value);
                }
                setStatus('Отступы приведены к 4 пробелам', 'ok');
                applyLocalCodeChange(previous, code.value, 'format', { scope: start !== end ? 'selection' : 'document' });
            }
        });
    });

    if (suggestionToggle) {
        suggestionToggle.addEventListener('click', () => {
            if (typeof window.triggerAchievement === 'function') {
                window.triggerAchievement('task_hints_view');
            }
            toggleSuggestions();
        });
    }
    document.querySelectorAll('.tw-hints-card, details.tw-answer-hint').forEach((hintEl) => {
        hintEl.addEventListener('toggle', () => {
            if (hintEl.open && typeof window.triggerAchievement === 'function') {
                window.triggerAchievement('task_hints_view');
            }
        });
    });
    if (importsToggle) {
        importsToggle.addEventListener('click', (event) => {
            event.stopPropagation();
            toggleImportsMenu();
        });
    }
    if (importsMenu) {
        importsMenu.querySelectorAll('[data-import-snippet]').forEach((btn) => {
            btn.addEventListener('click', () => {
                if (typeof window.triggerAchievement === 'function') {
                    window.triggerAchievement('ide_quick_import');
                }
                insertImportSnippet(btn.dataset.importSnippet || '');
                toggleImportsMenu(false);
            });
        });
    }
    document.addEventListener('click', (event) => {
        if (!importsMenu) return;
        if (importsMenu.contains(event.target) || importsToggle?.contains(event.target)) return;
        toggleImportsMenu(false);
    });

    if (playbackStartBtn) {
        playbackStartBtn.addEventListener('click', () => { playback.index = 0; stopPlayback(); setEditorFromFrame(playback.frames[0]); });
    }
    if (playbackStepBackBtn) {
        playbackStepBackBtn.addEventListener('click', () => { stopPlayback(); stepPlayback(-1); });
    }
    if (playbackStepForwardBtn) {
        playbackStepForwardBtn.addEventListener('click', () => { stopPlayback(); stepPlayback(1); });
    }
    if (playbackEndBtn) {
        playbackEndBtn.addEventListener('click', () => {
            stopPlayback();
            if (playback.frames.length) {
                playback.index = playback.frames.length - 1;
                setEditorFromFrame(playback.frames[playback.index]);
            }
        });
    }
    if (playbackPlayBtn) {
        playbackPlayBtn.addEventListener('click', playPlayback);
    }
    if (playbackSpeedSelect) {
        playbackSpeedSelect.addEventListener('change', () => {
            playback.speed = Number(playbackSpeedSelect.value || 1);
            if (playback.playing) {
                stopPlayback();
                playPlayback();
            }
            saveLocal();
            emitWorkspaceCursor(true);
        });
    }
    if (playbackRange) {
        playbackRange.addEventListener('input', () => {
            stopPlayback();
            const idx = Number(playbackRange.value || 0);
            playback.index = idx;
            setEditorFromFrame(playback.frames[idx]);
            saveLocal();
            emitWorkspaceCursor(true);
        });
    }

    document.addEventListener('selectionchange', () => {
        if (document.activeElement === code) {
            emitWorkspaceCursor(false);
        }
    });

    // Таймер выполнения сдачи

    // Общий таймер выполнения сдачи
    const timerContainer = document.getElementById('tw-timer-container');
    const timerClock = document.getElementById('tw-timer-clock');
    let isTimerExpired = false;

    if (timerContainer && timerClock) {
        const initialSecondsLeft = parseInt(timerContainer.dataset.secondsLeft, 10) || 0;
        const startTime = Date.now();
        
        function formatDuration(totalSecs) {
            const hours = Math.floor(totalSecs / 3600);
            const minutes = Math.floor((totalSecs % 3600) / 60);
            const seconds = totalSecs % 60;
            return [hours, minutes, seconds].map(v => String(v).padStart(2, '0')).join(':');
        }
        
        function updateTimer() {
            const elapsed = Math.floor((Date.now() - startTime) / 1000);
            const secondsLeft = Math.max(0, initialSecondsLeft - elapsed);

            if (secondsLeft <= 0) {
                timerClock.textContent = '00:00:00';
                timerClock.style.color = '#ef4444';
                timerClock.classList.remove('tw-timer-blink');
                isTimerExpired = true;
                
                // Блокируем редактор
                code.readOnly = true;
                if (answer) answer.disabled = true;
                if (codeAnswerInput) codeAnswerInput.disabled = true;
                runBtn.disabled = true;
                saveBtn.disabled = true;
                setStatus('Время вышло! Редактор заблокирован.', 'error');
                return;
            }
            timerClock.textContent = formatDuration(secondsLeft);
            if (secondsLeft < 300) { // Меньше 5 минут
                timerClock.style.color = '#ef4444';
                timerClock.classList.add('tw-timer-blink');
            } else if (secondsLeft < 900) { // Меньше 15 минут
                timerClock.style.color = '#f59e0b';
            }
        }
        
        updateTimer();
        setInterval(updateTimer, 1000);
    }

    // Накопление времени выполнения текущего задания в localStorage сдачи
    if (ws.context_type === 'submission_task' && ws.context_id && ws.assignment_task_id) {
        window.lastWorkspaceTimerTick = Date.now();
        const activeTimerTaskId = ws.assignment_task_id;
        
        function updateWorkspaceTaskTimer() {
            if (isTimerExpired) return;
            if (document.visibilityState !== 'visible') return; // Не накапливаем в фоновом режиме, чтобы не перезаписывать
            const key = 'kege_submission_task_timers_' + ws.context_id;
            try {
                const raw = localStorage.getItem(key);
                let data = raw ? JSON.parse(raw) : null;
                if (!data || typeof data !== 'object') {
                    data = { activeTaskId: activeTimerTaskId, savedAt: Date.now(), timers: {} };
                }
                data.activeTaskId = activeTimerTaskId;
                data.savedAt = Date.now();
                if (!data.timers) data.timers = {};
                if (!data.timers[activeTimerTaskId]) {
                    data.timers[activeTimerTaskId] = { elapsedMs: 0, runningSinceMs: null };
                }
                
                const now = Date.now();
                if (window.lastWorkspaceTimerTick) {
                    const delta = now - window.lastWorkspaceTimerTick;
                    data.timers[activeTimerTaskId].elapsedMs = (data.timers[activeTimerTaskId].elapsedMs || 0) + delta;
                }
                window.lastWorkspaceTimerTick = now;
                localStorage.setItem(key, JSON.stringify(data));
            } catch (e) {}
        }
        
        setInterval(updateWorkspaceTaskTimer, 1000);
        window.addEventListener('beforeunload', updateWorkspaceTaskTimer);
        
        document.addEventListener('visibilitychange', () => {
            if (document.visibilityState === 'visible') {
                window.lastWorkspaceTimerTick = Date.now();
            } else {
                updateWorkspaceTaskTimer();
                window.lastWorkspaceTimerTick = null;
            }
        });
        window.addEventListener('focus', () => {
            window.lastWorkspaceTimerTick = Date.now();
        });
        window.addEventListener('blur', () => {
            updateWorkspaceTaskTimer();
            window.lastWorkspaceTimerTick = null;
        });
    }

    if (runBtn) runBtn.addEventListener('click', runCode);
    if (saveBtn) saveBtn.addEventListener('click', saveServer);
    const submitCurrentTaskBtn = document.getElementById('tw-submit-current-task');
    if (submitCurrentTaskBtn) {
        const submitButtonHtml = submitCurrentTaskBtn.innerHTML;
        submitCurrentTaskBtn.addEventListener('click', async () => {
            if (submitCurrentTaskBtn.disabled) return;
            const submissionPayload = payload();
            const answerValue = String(submissionPayload.answer || '');
            const hasCanvasDrawing = Boolean(window.BooCanvasOverlay?.hasContent?.());
            if (!answerValue.trim() && !hasCanvasDrawing) {
                setStatus('Сначала подготовьте ответ или решение на холсте', 'error');
                return;
            }

            submitCurrentTaskBtn.disabled = true;
            submitCurrentTaskBtn.innerHTML = '<i class="ph-bold ph-spinner-gap"></i> Отправляем…';
            try {
                const saved = await saveServer(false);
                if (!saved) throw new Error('Не удалось сохранить ответ перед отправкой');
                const canvasSaved = await window.BooCanvasOverlay?.save?.();
                if (canvasSaved === false) throw new Error('Не удалось сохранить решение на холсте');

                const response = await fetch(`/submissions/${ws.context_id}/submit-task`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
                    body: JSON.stringify({
                        assignment_task_id: ws.assignment_task_id,
                        value: answerValue,
                    }),
                });
                const data = await response.json().catch(() => ({}));
                if (!response.ok || !data.success) throw new Error(data.error || 'Не удалось отправить ответ');

                const status = data.status || (data.is_manual ? 'pending_review' : (data.is_correct ? 'correct' : 'wrong'));
                ws.nav_status = status;
                ws.is_reviewed = ['correct', 'wrong', 'partial'].includes(status);
                ws.task_meta = ws.task_meta || {};
                ws.task_meta.attempts_used = Number(data.attempts_used || 0);
                ws.task_meta.max_attempts = Number(data.max_attempts || ws.task_meta.max_attempts || 1);
                ws.task_meta.score = data.score;
                updateCurrentTaskNavStatus(status, data);

                const attemptsRemain = ws.task_meta.attempts_used < ws.task_meta.max_attempts;
                ws.task_meta.can_submit_separately = attemptsRemain;
                submitCurrentTaskBtn.disabled = !attemptsRemain;
                submitCurrentTaskBtn.innerHTML = attemptsRemain
                    ? submitButtonHtml
                    : '<i class="ph-bold ph-check"></i> Попытки исчерпаны';

                const message = status === 'pending_review'
                    ? 'Ответ отправлен на проверку'
                    : status === 'correct'
                        ? `Ответ принят: ${data.score}/${data.max_score} баллов`
                        : `Ответ проверен. Использовано попыток: ${data.attempts_used}/${data.max_attempts}`;
                setStatus(message, 'ok');
                updateWorkspaceProgress();
            } catch (error) {
                submitCurrentTaskBtn.disabled = false;
                submitCurrentTaskBtn.innerHTML = submitButtonHtml;
                setStatus(String(error.message || error), 'error');
            }
        });
    }
    window.BooTaskWorkspace = {
        save: () => saveServer(false),
        getSubmissionPayload: payload,
    };
    if (fileUpload) fileUpload.addEventListener('change', uploadWorkspaceFile);
    if (fileCreate) fileCreate.addEventListener('click', createWorkspaceFile);
    if (fileSave) fileSave.addEventListener('click', saveWorkspaceFile);
    if (commentSend) commentSend.addEventListener('click', sendComment);
    document.querySelector('.tw-comment-expand')?.addEventListener('click', () => {
        commentsCard?.classList.add('is-composer-open');
        commentText?.focus();
    });
    
    // Инициализация оконного менеджера
    answer?.addEventListener('input', updateWorkspaceProgress);
    codeAnswerInput?.addEventListener('input', updateWorkspaceProgress);
    if (codeAnswerInput && answer) {
        if (!codeAnswerInput.value && answer.value) {
            codeAnswerInput.value = answer.value;
        } else if (codeAnswerInput.value && !answer.value) {
            answer.value = codeAnswerInput.value;
        }
    }
    code?.addEventListener('input', () => {
        updateWorkspaceProgress();
        syncCodeAnswerState();
    });
    updateWorkspaceProgress();
    restoreLocal();
    bindStandardAnswerRenderer();
    syncCodeAnswerState();
    joinWorkspaceSocket();
    // The visual V2 uses a stable Bento grid instead of draggable legacy windows.

    if (!playback.frames.length) {
        playback.frames.push(sanitizeFrame({ ts: Date.now(), action: 'init', code: code.value, caret: [0, 0], detail: {} }));
    }
    workspaceLocalCode = code.value || '';
    renderPlayback();
    renderVersions();
    loadWorkspaceFiles();
    loadComments();
    updateEditorChrome();
    restoreUiState(initialUiState);
    pullServerState(false);
    liveSyncTimer = setInterval(() => pullServerState(false), 15000);
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) {
            flushWorkspaceBeforeExit();
        } else {
            pullServerState(false);
        }
    });
    window.addEventListener('pagehide', flushWorkspaceBeforeExit);
    window.addEventListener('beforeunload', flushWorkspaceBeforeExit);

    // Editor tools: Copy, Download, Fullscreen
    const copyCodeBtn = document.getElementById('tw-btn-copy-code');
    if (copyCodeBtn) {
        copyCodeBtn.addEventListener('click', async () => {
            if (typeof window.triggerAchievement === 'function') {
                window.triggerAchievement('ide_copy_code');
            }
            const val = code ? code.value : '';
            try {
                await navigator.clipboard.writeText(val);
                const originalHtml = copyCodeBtn.innerHTML;
                copyCodeBtn.innerHTML = '<i class="ph-bold ph-check"></i> Скопировано';
                setTimeout(() => { copyCodeBtn.innerHTML = originalHtml; }, 2000);
            } catch (e) {
                if (code) {
                    code.select();
                    document.execCommand('copy');
                }
            }
        });
    }

    const downloadCodeBtn = document.getElementById('tw-btn-download-code');
    if (downloadCodeBtn) {
        downloadCodeBtn.addEventListener('click', () => {
            if (typeof window.triggerAchievement === 'function') {
                window.triggerAchievement('ide_download_py');
            }
            const val = code ? code.value : '';
            const blob = new Blob([val], { type: 'text/x-python;charset=utf-8' });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `solution_task_${ws.task_position || 1}.py`;
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            URL.revokeObjectURL(url);
        });
    }

    const editorExpandBtn = document.getElementById('tw-btn-editor-expand');
    const editorPanel = document.getElementById('tw-editor-panel');
    if (editorExpandBtn && editorPanel) {
        editorExpandBtn.addEventListener('click', () => {
            if (typeof window.triggerAchievement === 'function') {
                window.triggerAchievement('ide_fullscreen');
            }
            editorPanel.classList.toggle('is-editor-fullscreen');
            const isFull = editorPanel.classList.contains('is-editor-fullscreen');
            editorExpandBtn.innerHTML = isFull
                ? '<i class="ph-bold ph-corners-in"></i> Свернуть'
                : '<i class="ph-bold ph-corners-out"></i> Во весь экран';
            requestAnimationFrame(updateEditorChrome);
        });
    }

    const moreToggle = document.getElementById('tw-editor-more-toggle');
    const moreMenu = document.getElementById('tw-editor-more-menu');
    if (moreToggle && moreMenu) {
        moreToggle.addEventListener('click', (e) => {
            e.stopPropagation();
            moreMenu.hidden = !moreMenu.hidden;
        });
        document.addEventListener('click', (e) => {
            if (!moreMenu.contains(e.target) && !moreToggle.contains(e.target)) {
                moreMenu.hidden = true;
            }
        });
        moreMenu.querySelectorAll('[data-import-snippet]').forEach((btn) => {
            btn.addEventListener('click', () => {
                if (typeof window.triggerAchievement === 'function') {
                    window.triggerAchievement('ide_quick_import');
                }
                insertImportSnippet(btn.dataset.importSnippet || '');
                moreMenu.hidden = true;
            });
        });
    }

    // Переключение вкладок вывода (Вывод, Рисунок, Версии, Файлы, Заметки)
    document.querySelectorAll('.tw-tab').forEach((tabBtn) => {
        tabBtn.addEventListener('click', () => {
            const targetTab = tabBtn.dataset.tab;
            if (!targetTab) return;
            document.querySelectorAll('.tw-tab').forEach((t) => {
                t.classList.toggle('is-active', t === tabBtn);
            });
            document.querySelectorAll('.tw-tab-pane').forEach((pane) => {
                pane.classList.toggle('is-active', pane.dataset.pane === targetTab);
            });
        });
    });

    // Отслеживание скачивания материалов к заданию
    document.querySelectorAll('.tw-task-content a, .tw-task-material a, .tw-material-item, .tw-material-list a, [data-download-material]').forEach((link) => {
        link.addEventListener('click', () => {
            if (typeof window.triggerAchievement === 'function') {
                window.triggerAchievement('material_download');
            }
        });
    });

    // Подсветка синтаксиса Python в условиях заданий
    function highlightTaskConditions() {
        document.querySelectorAll('.tw-task-content pre').forEach((pre) => {
            if (pre.dataset.highlighted) return;
            const codeEl = pre.querySelector('code') || pre;
            const raw = codeEl.textContent;
            if (raw && raw.trim()) {
                codeEl.innerHTML = highlightPython(raw);
                pre.dataset.highlighted = 'true';
            }
        });
    }
    highlightTaskConditions();

    // Инициализация холста рисования
    if (window.BooCanvasOverlay && ws.task_id) {
        window.BooCanvasOverlay.setContext(ws.task_id, ws.context_type === 'submission_task' ? `submission_task_${ws.assignment_task_id}` : ws.context_type, ws.context_id);
    }
    window.saveServer = saveServer;
    window.flushWorkspaceBeforeExit = flushWorkspaceBeforeExit;
    window.BooTaskWorkspace = {
        saveServer,
        saveLocal,
        flushWorkspaceBeforeExit,
        payload,
    };
    initializeWorkspaceMode();
})();
