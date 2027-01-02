  (() => {
    const config = (() => {
      try { return JSON.parse(document.getElementById('trainer-os-config')?.textContent || '{}'); }
      catch (error) { return {}; }
    })();
    const lessonId = Number(config.lesson_id || 0);
    if (!lessonId) return;

    const isTeacher = Boolean(config.is_studio_teacher);
    const role = config.room_role || (isTeacher ? 'teacher' : 'student');
    const studioApi = `/lesson/${lessonId}/studio`;
    const phaseLabels = { preparation: 'Подготовка', practice: 'Практика', reflection: 'Рефлексия' };
    const statusLabels = { planned: 'Запланирован', in_progress: 'Идёт сейчас', completed: 'Завершён' };
    const $ = (selector) => document.querySelector(selector);
    const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
    const clone = (value) => JSON.parse(JSON.stringify(value));

    const defaultStudio = {
      info: { goals: [], teacher_intro: '', updated_at: null },
      phase: 'preparation',
      active_task_id: null,
      active_pane: 'work',
      timer: { mode: 'phase', seconds: 900, running: false, updated_at: null },
      phase_timers: { preparation: 900, practice: 1800, reflection: 900 },
      phase_durations: { preparation: 900, practice: 1800, reflection: 900 },
      agenda: [],
      student_signal: null,
      teacher_private_note: '',
      guidance: { next_step: '', hints: [], updated_at: null },
      outcome: { completed: [], repeat: [], homework: '', published: false },
      room_work_closed: false,
    };

    function normalizeStudio(raw) {
      const source = raw && typeof raw === 'object' ? raw : {};
      const next = { ...clone(defaultStudio), ...source };
      next.info = { ...defaultStudio.info, ...(source.info || {}) };
      next.info.goals = Array.isArray(next.info.goals) ? next.info.goals.filter(Boolean).map(String).slice(0, 20) : [];
      next.timer = { ...defaultStudio.timer, ...(source.timer || {}) };
      next.phase_timers = { ...defaultStudio.phase_timers, ...(source.phase_timers || {}) };
      next.phase_durations = { ...defaultStudio.phase_durations, ...(source.phase_durations || {}) };
      next.guidance = { ...defaultStudio.guidance, ...(source.guidance || {}) };
      next.outcome = { ...defaultStudio.outcome, ...(source.outcome || {}) };
      next.agenda = Array.isArray(source.agenda) ? source.agenda : [];
      return next;
    }

    const studio = {
      data: normalizeStudio(config.studio_state),
      status: config.lesson_status || 'planned',
      balanceDeducted: Boolean(config.balance_deducted),
      studentNotes: String(config.student_notes || ''),
      notesRevision: null,
      notesServerRevision: null,
      notesDirty: false,
      notesSaving: false,
      notesConflict: false,
      notesPreviewClientId: crypto.randomUUID?.() || `${Date.now()}-${Math.random()}`,
      notesPreviewSeq: 0,
      notesPreviewText: String(config.student_notes || ''),
      notesPreviewTimer: null,
      remotePreview: null,
      saving: false,
      noteTimer: null,
      teacherNoteTimer: null,
      timerInterval: null,
    };

    function setStatus(text, tone = 'muted') {
      const target = $('#lesson-info-save-status');
      if (target) {
        target.textContent = text;
        target.className = `text-[10px] font-bold ${tone === 'error' ? 'text-rose-500' : tone === 'saving' ? 'text-amber-600' : 'text-slate-400'}`;
      }
    }

    function timerSeconds() {
      const timer = studio.data.timer || {};
      let seconds = Math.max(0, Number(timer.seconds) || 0);
      if (timer.running && timer.updated_at) {
        const startedAt = Date.parse(timer.updated_at);
        if (Number.isFinite(startedAt)) seconds -= Math.max(0, Math.floor((Date.now() - startedAt) / 1000));
      }
      return Math.max(0, seconds);
    }

    function formatTime(seconds) {
      const value = Math.max(0, Math.floor(Number(seconds) || 0));
      return `${String(Math.floor(value / 60)).padStart(2, '0')}:${String(value % 60).padStart(2, '0')}`;
    }

    function renderInfo() {
      const info = studio.data.info || {};
      const meta = $('#lesson-info-meta');
      if (meta) {
        const date = config.lesson_date ? new Date(config.lesson_date).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' }) : 'Дата не указана';
        meta.textContent = `${config.lesson_student_name || 'Ученик'} · ${config.lesson_duration || 60} мин · ${date} · ${statusLabels[studio.status] || studio.status}`;
      }
      const introView = $('#lesson-info-intro-view');
      if (introView) {
        introView.textContent = info.teacher_intro || (isTeacher
          ? 'Добавь короткий фокус занятия, чтобы он был виден ученику.'
          : 'Преподаватель ещё не добавил фокус занятия.');
      }
      const introInput = $('#lesson-info-intro');
      if (introInput && document.activeElement !== introInput) introInput.value = info.teacher_intro || '';

      const goalsList = $('#lesson-goals-list');
      if (goalsList) {
        goalsList.innerHTML = info.goals.length
          ? info.goals.map((goal, index) => `<li class="flex items-start gap-2 rounded-lg bg-slate-50 px-2.5 py-2 text-[11px] font-semibold text-slate-700"><i class="ph-bold ph-target text-indigo-500 mt-0.5"></i><span class="min-w-0 flex-1">${escapeHtml(goal)}</span>${isTeacher ? `<button type="button" class="text-slate-400 hover:text-rose-500" data-remove-goal="${index}" aria-label="Удалить цель"><i class="ph-bold ph-x"></i></button>` : ''}</li>`).join('')
          : `<li class="rounded-lg border border-dashed border-slate-200 px-2.5 py-2 text-[10px] font-semibold text-slate-400">${isTeacher ? 'Добавь первую цель урока.' : 'Преподаватель ещё не добавил цели урока.'}</li>`;
      }

      const phase = studio.data.phase || 'preparation';
      const phaseLabel = $('#lesson-phase-label');
      if (phaseLabel) phaseLabel.textContent = phaseLabels[phase] || phase;
      document.querySelectorAll('[data-studio-phase]').forEach((button) => {
        const active = button.dataset.studioPhase === phase;
        button.classList.toggle('is-active', active);
        button.disabled = !isTeacher;
      });

      const agenda = $('#lesson-agenda-list');
      if (agenda) {
        agenda.innerHTML = studio.data.agenda.length
          ? studio.data.agenda.map((item, index) => `<button type="button" class="w-full flex items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[10px] font-bold ${item.done ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-50 text-slate-600'}" data-agenda-index="${index}" ${isTeacher ? '' : 'disabled'}><i class="ph-bold ${item.done ? 'ph-check-circle' : 'ph-circle'}"></i><span class="min-w-0 flex-1">${escapeHtml(item.title || 'Этап урока')}</span></button>`).join('')
          : '<div class="text-[10px] font-semibold text-slate-400">План урока пока не задан.</div>';
      }

      const timer = $('#lesson-studio-timer');
      if (timer) timer.textContent = formatTime(timerSeconds());
      const timerToggle = $('#lesson-timer-toggle');
      if (timerToggle) timerToggle.textContent = studio.data.timer?.running ? 'Пауза' : 'Запустить';

      const guidance = $('#lesson-guidance-view');
      if (guidance) {
        const nextStep = studio.data.guidance?.next_step || '';
        const hints = Array.isArray(studio.data.guidance?.hints) ? studio.data.guidance.hints : [];
        guidance.innerHTML = nextStep || hints.length
          ? `${nextStep ? `<strong class="text-slate-800">${escapeHtml(nextStep)}</strong>` : ''}${hints.length ? `<div class="mt-1 text-slate-500">${hints.map(escapeHtml).join(' · ')}</div>` : ''}`
          : (isTeacher ? 'Фокус пока не задан.' : 'Преподаватель пока не задал текущий фокус.');
      }
      const focusInput = $('#lesson-focus-input');
      if (focusInput && document.activeElement !== focusInput) {
        focusInput.value = studio.data.guidance?.next_step || '';
      }
      const signal = $('#lesson-student-signal');
      if (signal) {
        const signalLabels = { need_hint: 'Ученик просит подсказку', need_pause: 'Ученик просит паузу', ready: 'Ученик готов продолжать' };
        const label = signalLabels[studio.data.student_signal];
        signal.textContent = label || '';
        signal.classList.toggle('hidden', !label);
      }

      const outcome = studio.data.outcome || {};
      const outcomeGuidance = $('#lesson-outcome-guidance');
      if (outcomeGuidance) {
        outcomeGuidance.textContent = studio.status === 'completed'
          ? 'Проведение уже подтверждено. Итог можно сохранить отдельно; это не изменит статус и не повторит списание.'
          : studio.status === 'cancelled'
            ? 'Занятие отменено. Педагогический итог не меняет статус отмены и не создаёт списание.'
            : 'Педагогический итог можно оставить пустым. Его сохранение не закрывает комнату и не подтверждает проведение. Подтверждение доступно после закрытия комнаты; отметьте факт проведения и укажите основание; таймер сам по себе ничего не подтверждает.';
      }
      const outcomeStatus = $('#lesson-outcome-status');
      if (outcomeStatus) outcomeStatus.textContent = outcome.published
        ? 'Итог сохранён'
        : studio.status === 'completed' ? 'Итог не записан' : 'Не сохранён';
      const roomWorkState = $('#lesson-room-work-state');
      if (roomWorkState) {
        if (studio.status === 'completed') {
          roomWorkState.textContent = studio.balanceDeducted
            ? 'Проведение подтверждено. Списано одно занятие.'
            : 'Проведение подтверждено. Списание не зарегистрировано.';
        } else if (studio.status === 'cancelled') {
          roomWorkState.textContent = 'Урок отменён. Проведение не подтверждалось; списания нет.';
        } else if (studio.data.room_work_closed) {
          roomWorkState.textContent = 'Работа в комнате закрыта. Факт проведения не подтверждён; списания нет.';
        } else {
          roomWorkState.textContent = 'Работа в комнате не закрыта. Факт проведения не подтверждён; списания нет.';
        }
      }
      const closeRoomButton = $('#lesson-room-close-btn');
      if (closeRoomButton) {
        closeRoomButton.disabled = Boolean(studio.data.room_work_closed) || studio.status === 'completed';
        if (studio.data.room_work_closed) closeRoomButton.textContent = 'Работа в комнате закрыта';
      }
      const confirmButton = $('#lesson-conducted-confirm-btn');
      if (confirmButton) {
        const reasonLength = String($('#lesson-conducted-confirm-reason')?.value || '').trim().length;
        confirmButton.disabled = !studio.data.room_work_closed
          || ['completed', 'cancelled'].includes(studio.status)
          || !$('#lesson-conducted-confirm-check')?.checked
          || reasonLength < 8
          || reasonLength > 200;
      }
      const fields = {
        '#lesson-outcome-completed': outcome.completed,
        '#lesson-outcome-repeat': outcome.repeat,
        '#lesson-outcome-homework': outcome.homework,
        '#lesson-outcome-next-action': outcome.next_action,
        '#lesson-outcome-mastery': outcome.mastery,
        '#lesson-outcome-score': outcome.comprehension_score || '',
        '#lesson-outcome-private-note': studio.data.teacher_private_note || '',
      };
      Object.entries(fields).forEach(([selector, value]) => {
        const field = $(selector);
        if (field && document.activeElement !== field) field.value = Array.isArray(value) ? value.join('\n') : (value || '');
      });
      const mVal = $('#lesson-outcome-mastery')?.value || '';
      const sVal = $('#lesson-outcome-score')?.value || '';
      document.querySelectorAll('[data-info-mastery]').forEach((b) => b.classList.toggle('is-active', b.dataset.infoMastery === mVal));
      document.querySelectorAll('[data-info-score]').forEach((b) => b.classList.toggle('is-active', sVal && Number(b.dataset.infoScore) === Number(sVal)));
      const outcomeView = $('#lesson-outcome-view');
      if (outcomeView) {
        outcomeView.innerHTML = outcome.published
          ? `<strong>Освоено:</strong> ${escapeHtml((outcome.completed || []).join(', ') || '—')}<br><strong>Повторить:</strong> ${escapeHtml((outcome.repeat || []).join(', ') || '—')}<br><strong>Домашнее задание:</strong> ${escapeHtml(outcome.homework || '—')}`
          : studio.status === 'completed'
            ? 'Занятие завершено; педагогический итог не записан.'
            : 'Педагогический итог ещё не сохранён.';
      }
      const startButton = $('#lesson-start-btn');
      if (startButton) {
        const canStart = studio.status === 'planned';
        startButton.disabled = !canStart;
        startButton.classList.toggle('hidden', !canStart);
        startButton.hidden = !canStart;
        startButton.style.display = canStart ? '' : 'none';
        startButton.textContent = 'Начать урок';
        if (canStart) startButton.setAttribute('title', 'Начать урок');
        else startButton.removeAttribute('title');
      }
      window.updateLessonLifecycleHeader?.(studio.status);
    }

    async function postJson(url, payload) {
      const response = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Requested-With': 'XMLHttpRequest',
          'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '',
        },
        body: JSON.stringify(payload || {}),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || result.success === false) throw new Error(result.error || 'Не удалось сохранить изменения');
      return result;
    }

    async function saveStudio(patch) {
      if (!isTeacher) return;
      studio.saving = true;
      setStatus('Сохранение...', 'saving');
      try {
        const result = await postJson(`${studioApi}/state`, patch);
        studio.data = normalizeStudio(result.state);
        setStatus('Синхронизировано');
        renderInfo();
      } catch (error) {
        setStatus(error.message, 'error');
      } finally {
        studio.saving = false;
      }
    }

    async function startLesson() {
      if (!isTeacher || studio.status !== 'planned') return;
      try {
        setStatus('Запускаем...', 'saving');
        const result = await postJson(`/lesson/${lessonId}/start?format=json`, { student_late: false });
        studio.status = result.status || 'in_progress';
        await saveStudio({ phase: studio.data.phase || 'preparation' });
        renderInfo();
      } catch (error) {
        setStatus(error.message, 'error');
      }
    }

    function queueStudentNotes(value) {
      studio.studentNotes = String(value || '');
      studio.notesDirty = true;
      clearTimeout(studio.notesPreviewTimer);
      studio.notesPreviewTimer = setTimeout(sendStudentNotesPreview, 45);
      if (studio.notesConflict) {
        localStorage.setItem(`boostudy:lesson:${lessonId}:notes-recovery`, studio.studentNotes);
        const status = $('#notes-status-text');
        if (status) status.textContent = 'Черновик обновлён локально. Подтвердите итоговый текст ниже.';
        return;
      }
      const status = $('#notes-status-text');
      if (status) status.textContent = 'Сохранение...';
      clearTimeout(studio.noteTimer);
      studio.noteTimer = setTimeout(saveStudentNotes, 420);
    }

    function sendStudentNotesPreview(forceSnapshot = false) {
      if (isTeacher || role !== 'student' || !window.boostudyLessonSocket?.connected) return;
      const current = studio.studentNotes;
      const previous = studio.notesPreviewText;
      if (!forceSnapshot && current === previous) return;
      let start = 0;
      let deleteCount = previous.length;
      let insert = current;
      if (!forceSnapshot) {
        while (start < previous.length && start < current.length && previous[start] === current[start]) start++;
        let tail = 0;
        while (tail < previous.length - start && tail < current.length - start
          && previous[previous.length - 1 - tail] === current[current.length - 1 - tail]) tail++;
        deleteCount = previous.length - start - tail;
        insert = current.slice(start, current.length - tail);
      }
      studio.notesPreviewSeq++;
      window.boostudyLessonSocket.emit('lesson_room_ui', {
        lesson_id: lessonId, kind: 'notes_preview', client_id: studio.notesPreviewClientId,
        seq: studio.notesPreviewSeq, start, delete_count: deleteCount, insert,
        snapshot: forceSnapshot, sent_at: Date.now(),
      });
      studio.notesPreviewText = current;
    }

    function requestStudentNotesPreview() {
      if (!isTeacher || !window.boostudyLessonSocket?.connected) return;
      if (studio.notesPreviewRequestedAt && Date.now() - studio.notesPreviewRequestedAt < 1500) return;
      studio.notesPreviewRequestedAt = Date.now();
      window.boostudyLessonControl?.sendUi?.({ kind: 'notes_preview_request' });
    }

    async function saveStudentNotes() {
      if (!studio.notesDirty || studio.notesSaving || studio.notesConflict) return;
      if (!studio.notesRevision) {
        await loadStudentNotes();
        if (!studio.notesRevision) return;
      }
      studio.notesSaving = true;
      const submitted = studio.studentNotes;
      const status = $('#notes-status-text');
      try {
        const response = await fetch(`${studioApi}/student-notes`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Requested-With': 'XMLHttpRequest',
            'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || '',
          },
          body: JSON.stringify({ notes: submitted, revision: studio.notesRevision }),
        });
        const result = await response.json().catch(() => ({}));
        if (response.status === 409) {
          studio.notesConflict = true;
          studio.notesServerRevision = result.revision;
          localStorage.setItem(`boostudy:lesson:${lessonId}:notes-recovery`, studio.studentNotes);
          if (status) status.textContent = 'Конфликт: ваш текст сохранён в этом браузере. Обновите страницу для сверки.';
          showNotesConflict(result.notes);
          return;
        }
        if (!response.ok || !result.success) throw new Error(result.error || 'Не удалось сохранить заметку');
        studio.notesRevision = result.revision;
        localStorage.removeItem(`boostudy:lesson:${lessonId}:notes-recovery`);
        studio.notesDirty = studio.studentNotes !== submitted;
        if (status && !studio.notesDirty) status.textContent = `Сохранено ${new Date().toTimeString().slice(0, 5)}`;
      } catch (error) {
        if (status) status.textContent = error.message;
        studio.notesDirty = true;
      } finally {
        studio.notesSaving = false;
        if (studio.notesDirty && !studio.notesConflict) {
          clearTimeout(studio.noteTimer);
          studio.noteTimer = setTimeout(saveStudentNotes, 300);
        }
      }
    }

    function showNotesConflict(serverText) {
      const panel = $('#notes-conflict-panel');
      const saved = $('#notes-conflict-server-text');
      if (saved) saved.textContent = String(serverText || '');
      panel?.classList.remove('hidden');
    }

    function queueTeacherNote(value) {
      if (!isTeacher) return;
      const note = String(value || '');
      const status = $('#teacher-notes-status-text');
      if (status) status.textContent = 'Сохранение...';
      clearTimeout(studio.teacherNoteTimer);
      studio.teacherNoteTimer = setTimeout(async () => {
        try {
          await saveStudio({ teacher_private_note: note });
          if (status) status.textContent = `Сохранено ${new Date().toTimeString().slice(0, 5)}`;
        } catch (error) {
          if (status) status.textContent = error.message;
        }
      }, 550);
    }

    async function loadStudentNotes() {
      try {
        const response = await fetch(`${studioApi}/student-notes`);
        if (!response.ok) return;
        const result = await response.json();
        studio.notesRevision = result.revision;
        if (studio.notesDirty) return;
        studio.studentNotes = String(result.notes || '');
        studio.notesPreviewText = studio.studentNotes;
        const field = $('#notes-textarea');
        if (field && document.activeElement !== field) field.value = studio.studentNotes;
        const recovery = localStorage.getItem(`boostudy:lesson:${lessonId}:notes-recovery`);
        if (recovery !== null && recovery !== studio.studentNotes) {
          if (field) field.value = recovery;
          studio.studentNotes = recovery;
          studio.notesDirty = true;
          studio.notesConflict = true;
          studio.notesServerRevision = result.revision;
          showNotesConflict(result.notes);
          const status = $('#notes-status-text');
          if (status) status.textContent = 'Найден локальный черновик после конфликта. Скопируйте нужный текст перед продолжением.';
        }
        if (!isTeacher) sendStudentNotesPreview(true);
      } catch (error) { /* локальное содержимое из шаблона остаётся доступным */ }
    }

    async function finishLesson() {
      if (!isTeacher) return;
      const splitLines = (selector) => ($(selector)?.value || '').split('\n').map((item) => item.trim()).filter(Boolean);
      try {
        setStatus('Сохраняем педагогический итог...', 'saving');
        const result = await postJson(`${studioApi}/finish`, {
          action: 'save_outcome',
          outcome: {
            completed: splitLines('#lesson-outcome-completed'),
            repeat: splitLines('#lesson-outcome-repeat'),
            homework: $('#lesson-outcome-homework')?.value || '',
            next_action: $('#lesson-outcome-next-action')?.value || '',
            mastery: $('#lesson-outcome-mastery')?.value || '',
            comprehension_score: $('#lesson-outcome-score')?.value || '',
            private_note: $('#lesson-outcome-private-note')?.value || $('#teacher-notes-textarea')?.value || '',
          },
        });
        studio.data = normalizeStudio(result.state);
        studio.status = result.status || studio.status;
        renderInfo();
        setStatus('Педагогический итог сохранён. Статус урока не изменён; факт проведения подтверждается отдельно в Lesson Room.');
      } catch (error) {
        setStatus(error.message, 'error');
      }
    }

    async function closeLessonRoom() {
      if (!isTeacher || studio.status === 'completed') return;
      const button = $('#lesson-room-close-btn');
      if (button) button.disabled = true;
      setStatus('Закрываем работу в комнате...', 'saving');
      try {
        const result = await postJson(`${studioApi}/finish`, { action: 'close_room' });
        studio.data = normalizeStudio(result.state);
        renderInfo();
        setStatus('Комната закрыта. Статус урока и баланс не изменились.');
        requestAnimationFrame(() => document.getElementById('lesson-conducted-confirm-check')?.scrollIntoView({ block: 'center' }));
      } catch (error) {
        setStatus(error.message, 'error');
        if (button) button.disabled = false;
      }
    }

    async function confirmConductedLesson() {
      if (!isTeacher || studio.status === 'completed') return;
      const check = $('#lesson-conducted-confirm-check');
      const reason = String($('#lesson-conducted-confirm-reason')?.value || '').trim();
      if (!studio.data.room_work_closed) {
        setStatus('Сначала завершите работу в комнате.', 'error');
        return;
      }
      if (!check?.checked) {
        setStatus('Отметьте подтверждение факта проведения занятия.', 'error');
        return;
      }
      if (reason.length < 8 || reason.length > 200) {
        setStatus('Укажите основание подтверждения длиной от 8 до 200 символов.', 'error');
        return;
      }
      const button = $('#lesson-conducted-confirm-btn');
      if (button) button.disabled = true;
      setStatus('Подтверждаем проведение...', 'saving');
      try {
        const result = await postJson(`/lesson/${lessonId}/complete`, {
          confirm_conducted: true,
          confirmation_reason: reason,
        });
        studio.status = result.status || 'completed';
        studio.balanceDeducted = Boolean(studio.balanceDeducted || result.balance_charged);
        renderInfo();
        setStatus(result.balance_charged
          ? 'Проведение подтверждено. Списано одно занятие за 60 минут.'
          : 'Урок уже завершён; повторного списания нет.');
        if (result.redirect_url) window.location.assign(result.redirect_url);
      } catch (error) {
        setStatus(error.message, 'error');
        if (button) button.disabled = false;
      }
    }

    function toggleTimer() {
      if (!isTeacher) return;
      const seconds = timerSeconds();
      saveStudio({ timer: { mode: 'phase', seconds, running: !studio.data.timer?.running } });
    }

    function resetTimer() {
      if (!isTeacher) return;
      const phase = studio.data.phase || 'preparation';
      saveStudio({ timer: { mode: 'phase', seconds: Number(studio.data.phase_timers?.[phase]) || 900, running: false } });
    }

    function appendTeacherNotePrefix(prefix) {
      const field = $('#teacher-notes-textarea');
      if (!field) return;
      const start = field.selectionStart ?? field.value.length;
      const before = field.value.slice(0, start);
      const after = field.value.slice(start);
      const separator = before && !before.endsWith('\n') ? '\n' : '';
      const next = `${before}${separator}${prefix}${after}`;
      field.value = next;
      field.focus();
      field.selectionStart = field.selectionEnd = next.length;
      queueTeacherNote(next);
    }

    function bindStudio() {
      const studentNotes = $('#notes-textarea');
      if (studentNotes) {
        studentNotes.readOnly = !(!isTeacher && role === 'student');
        studentNotes.classList.toggle('cursor-not-allowed', studentNotes.readOnly);
      }
      const teacherNote = $('#teacher-notes-textarea');
      if (teacherNote && isTeacher) teacherNote.value = studio.data.teacher_private_note || '';
      $('#lesson-start-btn')?.addEventListener('click', startLesson);
      $('#lesson-goal-add-btn')?.addEventListener('click', () => $('#lesson-goal-editor')?.classList.toggle('hidden'));
      $('#lesson-goal-save-btn')?.addEventListener('click', () => {
        const input = $('#lesson-goal-input');
        const value = input?.value.trim();
        if (!value) return;
        const currentGoals = Array.isArray(studio.data.info?.goals) ? studio.data.info.goals : [];
        saveStudio({ info: { ...studio.data.info, goals: [...currentGoals, value] } });
        input.value = '';
        $('#lesson-goal-editor')?.classList.add('hidden');
      });
      $('#lesson-goal-input')?.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); $('#lesson-goal-save-btn')?.click(); } });
      $('#lesson-focus-save-btn')?.addEventListener('click', () => {
        const input = $('#lesson-focus-input');
        const val = input?.value.trim() || '';
        saveStudio({ guidance: { ...studio.data.guidance, next_step: val } });
      });
      $('#lesson-focus-input')?.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          $('#lesson-focus-save-btn')?.click();
        }
      });
      ['#lesson-outcome-completed', '#lesson-outcome-repeat', '#lesson-outcome-homework', '#lesson-outcome-next-action', '#lesson-outcome-private-note'].forEach((selector) => {
        $(selector)?.addEventListener('input', () => {
          if (!isTeacher) return;
          clearTimeout(studio.outcomeTimer);
          studio.outcomeTimer = setTimeout(() => {
            const splitLines = (sel) => ($(sel)?.value || '').split('\n').map((item) => item.trim()).filter(Boolean);
            saveStudio({
              outcome: {
                ...studio.data.outcome,
                completed: splitLines('#lesson-outcome-completed'),
                repeat: splitLines('#lesson-outcome-repeat'),
                homework: $('#lesson-outcome-homework')?.value || '',
                next_action: $('#lesson-outcome-next-action')?.value || '',
                mastery: $('#lesson-outcome-mastery')?.value || '',
                comprehension_score: $('#lesson-outcome-score')?.value || null,
                private_note: $('#lesson-outcome-private-note')?.value || $('#teacher-notes-textarea')?.value || '',
              }
            });
          }, 650);
        });
      });
      document.querySelectorAll('[data-info-mastery]').forEach((btn) => btn.addEventListener('click', () => {
        if (!isTeacher) return;
        const inp = $('#lesson-outcome-mastery');
        if (!inp) return;
        inp.value = inp.value === btn.dataset.infoMastery ? '' : btn.dataset.infoMastery;
        document.querySelectorAll('[data-info-mastery]').forEach((b) => b.classList.toggle('is-active', b.dataset.infoMastery === inp.value));
      }));
      document.querySelectorAll('[data-info-score]').forEach((btn) => btn.addEventListener('click', () => {
        if (!isTeacher) return;
        const inp = $('#lesson-outcome-score');
        if (!inp) return;
        inp.value = inp.value === btn.dataset.infoScore ? '' : btn.dataset.infoScore;
        document.querySelectorAll('[data-info-score]').forEach((b) => b.classList.toggle('is-active', inp.value && Number(b.dataset.infoScore) === Number(inp.value)));
      }));
      $('#lesson-info-intro')?.addEventListener('input', (event) => {
        clearTimeout(studio.teacherNoteTimer);
        studio.teacherNoteTimer = setTimeout(() => saveStudio({ info: { ...studio.data.info, teacher_intro: event.target.value } }), 550);
      });
      $('#lesson-goals-list')?.addEventListener('click', (event) => {
        const button = event.target.closest('[data-remove-goal]');
        if (!button || !isTeacher) return;
        const currentGoals = Array.isArray(studio.data.info?.goals) ? studio.data.info.goals : [];
        const goals = currentGoals.filter((_, index) => index !== Number(button.dataset.removeGoal));
        saveStudio({ info: { ...studio.data.info, goals } });
      });
      document.querySelectorAll('[data-studio-phase]').forEach((button) => button.addEventListener('click', () => {
        if (!isTeacher) return;
        const phase = button.dataset.studioPhase;
        saveStudio({ phase, timer: { mode: 'phase', seconds: Number(studio.data.phase_timers?.[phase]) || 900, running: false } });
      }));
      $('#lesson-agenda-list')?.addEventListener('click', (event) => {
        const button = event.target.closest('[data-agenda-index]');
        if (!button || !isTeacher) return;
        const agenda = studio.data.agenda.map((item, index) => index === Number(button.dataset.agendaIndex) ? { ...item, done: !item.done } : item);
        saveStudio({ agenda });
      });
      $('#lesson-timer-toggle')?.addEventListener('click', toggleTimer);
      $('#lesson-timer-reset')?.addEventListener('click', resetTimer);
      $('#lesson-outcome-save-btn')?.addEventListener('click', finishLesson);
      $('#lesson-room-close-btn')?.addEventListener('click', closeLessonRoom);
      $('#lesson-conducted-confirm-check')?.addEventListener('change', renderInfo);
      $('#lesson-conducted-confirm-reason')?.addEventListener('input', renderInfo);
      $('#lesson-conducted-confirm-btn')?.addEventListener('click', confirmConductedLesson);
      document.querySelectorAll('[data-teacher-note-prefix]').forEach((button) => button.addEventListener('click', () => appendTeacherNotePrefix(button.dataset.teacherNotePrefix || '')));
      window.setInterval(() => {
        if (studio.data?.timer?.running) renderInfo();
      }, 1000);
      loadStudentNotes();
      if (isTeacher) window.setTimeout(() => {
        requestStudentNotesPreview();
      }, 800);
      renderInfo();
    }

    window.boostudyLessonStudio = {
      queueStudentNotes,
      setLifecycleStatus(status) {
        if (!Object.prototype.hasOwnProperty.call(statusLabels, status)) return;
        studio.status = status;
        renderInfo();
      },
    };
    window.onTeacherNoteInput = queueTeacherNote;
    window.addEventListener('boostudy:studio-updated', (event) => {
      const payload = event.detail || {};
      if (Number(payload.lesson_id) !== lessonId || !payload.state) return;
      studio.data = normalizeStudio(payload.state);
      if (payload.status) {
        studio.status = payload.status;
        const statusEl = document.getElementById('lesson-os-status');
        if (statusEl && payload.status === 'in_progress') {
          statusEl.classList.add('is-live');
          const dot = document.createElement('span');
          dot.className = 'lesson-os-status-dot';
          dot.setAttribute('aria-hidden', 'true');
          statusEl.replaceChildren(dot, document.createTextNode('Урок в процессе'));
        }
      }
      renderInfo();
    });
    window.addEventListener('boostudy:student-notes-updated', (event) => {
      const payload = event.detail || {};
      if (Number(payload.lesson_id) !== lessonId || typeof payload.notes !== 'string') return;
      if (studio.notesDirty || studio.notesSaving) return;
      studio.studentNotes = payload.notes;
      studio.notesRevision = payload.revision || studio.notesRevision;
      if (studio.remotePreview && studio.remotePreview.text !== payload.notes) return;
      studio.remotePreview = null;
      const field = $('#notes-textarea');
      if (field && document.activeElement !== field) field.value = payload.notes;
    });
    window.addEventListener('boostudy:notes-reconnect', () => {
      if (!isTeacher && role === 'student') sendStudentNotesPreview(true);
      if (isTeacher) requestStudentNotesPreview();
    });
    window.addEventListener('boostudy:notes-preview-request', (event) => {
      if (!isTeacher && role === 'student' && Number(event.detail?.lesson_id) === lessonId) sendStudentNotesPreview(true);
    });
    window.addEventListener('boostudy:student-notes-preview', (event) => {
      const payload = event.detail || {};
      if (!isTeacher || Number(payload.lesson_id) !== lessonId || !Number.isInteger(payload.seq)) return;
      const previous = studio.remotePreview;
      let text;
      if (payload.snapshot) {
        text = String(payload.insert || '');
      } else {
        if (!previous || previous.clientId !== payload.client_id || payload.seq !== previous.seq + 1) {
          requestStudentNotesPreview();
          return;
        }
        const start = Number(payload.start);
        const count = Number(payload.delete_count);
        if (!Number.isInteger(start) || !Number.isInteger(count) || start < 0 || count < 0 || start + count > previous.text.length) return;
        text = previous.text.slice(0, start) + String(payload.insert || '') + previous.text.slice(start + count);
      }
      studio.remotePreview = { clientId: payload.client_id, seq: payload.seq, text };
      const field = $('#notes-textarea');
      if (!field || field.value === text) return;
      const scrollTop = field.scrollTop;
      const start = field.selectionStart;
      const end = field.selectionEnd;
      field.value = text;
      field.setSelectionRange(Math.min(start, text.length), Math.min(end, text.length));
      field.scrollTop = scrollTop;
    });
    document.getElementById('notes-conflict-save')?.addEventListener('click', () => {
      if (!studio.notesConflict || !studio.notesServerRevision) return;
      studio.studentNotes = $('#notes-textarea')?.value || '';
      studio.notesRevision = studio.notesServerRevision;
      studio.notesConflict = false;
      studio.notesDirty = true;
      $('#notes-conflict-panel')?.classList.add('hidden');
      saveStudentNotes();
    });
    window.addEventListener('boostudy:private-note-updated', (event) => {
      const payload = event.detail || {};
      const field = $('#teacher-notes-textarea');
      if (isTeacher && Number(payload.lesson_id) === lessonId && field && document.activeElement !== field) field.value = payload.note || '';
    });
    document.addEventListener('DOMContentLoaded', bindStudio, { once: true });
  })();

  window.toggleHomeworkTaskPreview = function(taskId) {
    const el = document.getElementById(`hw-task-preview-${taskId}`);
    if (!el) return;
    const isOpening = el.classList.contains('hidden');
    el.classList.toggle('hidden');
    if (isOpening) {
      if (typeof renderMathInElement === 'function') {
        try {
          renderMathInElement(el, {
            delimiters: [
              { left: '$$', right: '$$', display: true },
              { left: '$', right: '$', display: false },
              { left: '\\(', right: '\\)', display: false },
              { left: '\\[', right: '\\]', display: true }
            ],
            throwOnError: false
          });
        } catch (err) {
          console.warn('KaTeX render error in preview:', err);
        }
      }
    }
  };

  window.insertToLessonFromHomework = async function(assignmentId, submissionId, assignmentTaskId, taskId) {
    const config = (() => {
      try { return JSON.parse(document.getElementById('trainer-os-config')?.textContent || '{}'); }
      catch (e) { return {}; }
    })();
    const lessonId = Number(config.lesson_id || 0);
    if (!lessonId) return;
    try {
      const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
      const res = await fetch(`/lesson/${encodeURIComponent(lessonId)}/tasks/insert`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(csrf ? { 'X-CSRFToken': csrf } : {})
        },
        body: JSON.stringify({
          source_assignment_id: assignmentId,
          source_submission_id: submissionId,
          source_assignment_task_id: assignmentTaskId,
          task_id: taskId,
          assignment_type: 'classwork'
        })
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || 'Ошибка вставки задания в урок');
      }
      if (typeof showGlassAlert === 'function') {
        showGlassAlert({
          title: 'Задание добавлено',
          message: 'Задание успешно добавлено в классную работу урока.'
        });
      } else if (typeof window.showNotification === 'function') {
        window.showNotification('Задание добавлено в классную работу урока');
      }
    } catch (err) {
      if (typeof showGlassAlert === 'function') {
        showGlassAlert({
          title: 'Ошибка',
          message: err.message || 'Ошибка добавления задания'
        });
      } else {
        console.error(err);
      }
    }
  };

  window.insertAllTasksToLessonFromHomework = async function(assignmentId, submissionId, taskIds) {
    const config = (() => {
      try { return JSON.parse(document.getElementById('trainer-os-config')?.textContent || '{}'); }
      catch (e) { return {}; }
    })();
    const lessonId = Number(config.lesson_id || 0);
    if (!lessonId || !Array.isArray(taskIds) || !taskIds.length) return;
    try {
      const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
      const res = await fetch(`/lesson/${encodeURIComponent(lessonId)}/tasks/insert`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(csrf ? { 'X-CSRFToken': csrf } : {})
        },
        body: JSON.stringify({
          source_assignment_id: assignmentId,
          source_submission_id: submissionId,
          task_ids: taskIds,
          assignment_type: 'classwork'
        })
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || 'Ошибка вставки заданий в урок');
      }
      if (typeof showGlassAlert === 'function') {
        showGlassAlert({
          title: 'Работа добавлена',
          message: `Все задания (${taskIds.length}) успешно добавлены в классную работу урока для совместного разбора.`
        });
      } else if (typeof window.showNotification === 'function') {
        window.showNotification(`В урок добавлено ${taskIds.length} заданий`);
      }
    } catch (err) {
      if (typeof showGlassAlert === 'function') {
        showGlassAlert({
          title: 'Ошибка',
          message: err.message || 'Ошибка добавления заданий'
        });
      } else {
        console.error(err);
      }
    }
  };
