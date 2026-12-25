  (() => {
    const config = (() => {
      try { return JSON.parse(document.getElementById('trainer-os-config')?.textContent || '{}'); }
      catch (error) { return {}; }
    })();
    const lessonId = Number(config.lesson_id || 0);
    if (!config.room_mode || !lessonId) return;

    const isTeacher = Boolean(config.is_studio_teacher);
    const $ = (selector) => document.querySelector(selector);
    const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
    const taskWindow = $('#task-window');
    const taskPanel = $('#task-authoring-panel');
    const bankPanel = $('#task-bank-panel');
    const composePanel = $('#task-compose-panel');
    let tasks = [];
    let activeTaskId = null;
    let socketBound = false;

    function prepareTaskImages(content) {
      content?.querySelectorAll('img').forEach((image) => {
        image.dataset.zoomable = 'true';
        image.tabIndex = 0;
        image.setAttribute('role', 'button');
        image.setAttribute('aria-label', `Открыть изображение крупно: ${image.alt || 'рисунок задания'}`);
      });
    }

    function openTaskImage(source) {
      let dialog = document.getElementById('lesson-task-image-dialog');
      if (!dialog) {
        dialog = document.createElement('dialog');
        dialog.id = 'lesson-task-image-dialog';
        dialog.className = 'lesson-task-image-dialog';
        dialog.innerHTML = '<div class="lesson-task-image-dialog-header"><span class="lesson-task-image-dialog-title"></span><button type="button" data-action="fit" aria-pressed="false">Вписать</button><button type="button" data-action="close" aria-label="Закрыть изображение">Закрыть</button></div><div class="lesson-task-image-dialog-view"><img alt=""><p role="alert" hidden>Изображение недоступно</p></div>';
        document.body.appendChild(dialog);
        dialog.querySelector('[data-action="close"]').addEventListener('click', () => dialog.close());
        dialog.querySelector('[data-action="fit"]').addEventListener('click', (event) => {
          const fit = dialog.dataset.fit !== 'true';
          dialog.dataset.fit = String(fit);
          event.currentTarget.setAttribute('aria-pressed', String(fit));
          event.currentTarget.textContent = fit ? '100%' : 'Вписать';
        });
        dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });
      }
      const image = dialog.querySelector('img');
      const error = dialog.querySelector('[role="alert"]');
      dialog.querySelector('.lesson-task-image-dialog-title').textContent = source.alt || 'Рисунок задания';
      image.alt = source.alt || 'Рисунок задания';
      image.onload = () => { error.hidden = true; image.hidden = false; };
      image.onerror = () => { error.hidden = false; image.hidden = true; };
      image.src = source.currentSrc || source.src;
      dialog.dataset.fit = 'false';
      const fitButton = dialog.querySelector('[data-action="fit"]');
      fitButton.setAttribute('aria-pressed', 'false');
      fitButton.textContent = 'Вписать';
      dialog.showModal();
      dialog.addEventListener('close', () => { if (source.isConnected) source.focus(); }, { once: true });
    }

    try {
      const rawTasks = typeof config.classwork_tasks === 'string' ? JSON.parse(config.classwork_tasks || '[]') : config.classwork_tasks;
      tasks = Array.isArray(rawTasks) ? rawTasks : [];
    } catch (error) {
      tasks = [];
    }

    function taskTitle(task) {
      return task?.title || (task?.task_number ? `Задание №${task.task_number}` : 'Задание');
    }

    function normalizeTaskRoleHeading(content, task) {
      const heading = content?.querySelector('h1, h2, h3, h4, h5, h6');
      if (!heading) return;
      const match = heading.textContent.trim().match(/^(?:Классная|Домашняя)\s+·\s*(.+)$/u);
      if (!match) return;
      const role = task?.assignment_type === 'homework' ? 'Домашняя' : 'Классная';
      heading.textContent = `${role} · ${match[1]}`;
    }

    function setAuthoringStatus(text, tone = 'muted') {
      const target = $('#task-authoring-status');
      if (!target) return;
      target.textContent = text;
      target.className = `shrink-0 text-[10px] font-bold ${tone === 'error' ? 'text-rose-500' : tone === 'saving' ? 'text-amber-600' : 'text-slate-400'}`;
    }

    function updateVisibilityControl(task) {
      const button = $('#task-visibility-toggle');
      if (!button || !isTeacher || !task) return;
      const visible = task.visible_to_student !== false;
      button.classList.remove('hidden');
      button.dataset.visible = String(visible);
      button.innerHTML = `<i class="ph-bold ${visible ? 'ph-eye-slash' : 'ph-eye'} mr-1"></i><span>${visible ? 'Скрыть у ученика' : 'Показать ученику'}</span>`;
      button.title = visible ? 'Скрыть это задание у ученика' : 'Показать это задание ученику';
      button.setAttribute('aria-label', button.title);
    }

    function updateAnswerVisibilityControl(task) {
      const button = $('#task-answer-visibility-toggle');
      if (!button || !isTeacher || !task) return;
      const answer = String(task.answer || '').trim();
      if (!answer) {
        button.classList.add('hidden');
        return;
      }
      const visible = task.answer_visible_to_student === true;
      button.classList.remove('hidden');
      button.dataset.visible = String(visible);
      button.innerHTML = `<i class="ph-bold ${visible ? 'ph-eye-slash' : 'ph-eye'} mr-1"></i><span>${visible ? 'Скрыть ответ' : 'Показать ответ'}</span>`;
      button.title = visible ? 'Скрыть эталонный ответ у ученика' : 'Показать эталонный ответ ученику';
      button.setAttribute('aria-label', button.title);
    }

    function renderTaskAnswer(task) {
      const panel = $('#task-current-answer');
      const value = $('#task-current-answer-value');
      const answer = String(task?.answer || '').trim();
      const shouldShow = Boolean(answer) && (isTeacher || task?.answer_visible_to_student === true);
      if (!panel || !value) return;
      panel.classList.toggle('hidden', !shouldShow);
      if (shouldShow) value.textContent = answer;
      else value.textContent = '';
    }

    function renderClassworkSubmission(task) {
      const studentForm = $('#student-classwork-submit-form');
      if (studentForm) {
        if (!task) {
          studentForm.classList.add('hidden');
        } else {
          const answer = $('#student-classwork-answer');
          const button = $('#student-classwork-submit-button');
          const status = $('#student-classwork-submit-status');
          const enabled = task.submission_enabled === true;
          const canSubmit = task.can_submit === true;
          const submitted = ['submitted', 'graded'].includes(String(task.status || '').toLowerCase());
          const correct = task.submission_correct;
          studentForm.classList.remove('hidden');
          studentForm.action = `/lesson/${lessonId}/task/${task.lesson_task_id}/student-submit`;
          if (answer) {
            answer.name = `submission_${task.lesson_task_id}`;
            answer.value = String(task.student_submission || '');
            answer.disabled = !canSubmit;
          }
          if (button) {
            button.disabled = !canSubmit;
            button.textContent = submitted ? (canSubmit ? 'Сдать ещё раз' : 'Ответ сдан') : 'Сдать ответ';
          }
          if (status) {
            if (!enabled) status.textContent = 'Преподаватель пока не включил отправку ответов.';
            else if (!canSubmit && submitted && correct === null) status.textContent = 'Ответ сохранён и ожидает ручной проверки.';
            else if (!canSubmit && submitted && typeof correct === 'boolean') status.textContent = correct ? 'Ответ сохранён и совпал с эталоном.' : 'Ответ сохранён; точная сверка с эталоном не совпала.';
            else if (!canSubmit) status.textContent = 'Попытки использованы. Обратитесь к преподавателю.';
            else if (submitted && correct === null) status.textContent = 'Предыдущий ответ сохранён; для него нужна ручная проверка.';
            else if (submitted && typeof correct === 'boolean') status.textContent = correct ? 'Предыдущий ответ совпал с эталоном.' : 'Предыдущий ответ не совпал с эталоном.';
            else status.textContent = `Доступно попыток: ${Math.max(0, Number(task.max_attempts || 1) - Number(task.attempts_used || 0))}.`;
          }
        }
      }

      const teacherPanel = $('#teacher-classwork-response');
      if (!teacherPanel) return;
      if (!task) {
        teacherPanel.classList.add('hidden');
        return;
      }
      teacherPanel.classList.remove('hidden');
      const empty = $('#teacher-classwork-response-empty');
      const content = $('#teacher-classwork-response-content');
      const value = $('#teacher-classwork-response-value');
      const check = $('#teacher-classwork-response-check');
      const submission = String(task.student_submission || '').trim();
      const submitted = ['submitted', 'graded'].includes(String(task.status || '').toLowerCase());
      if (empty) empty.classList.toggle('hidden', Boolean(submission));
      if (content) content.classList.toggle('hidden', !submission);
      if (value) value.textContent = submission;
      if (check) {
        if (!submission) check.textContent = '';
        else if (typeof task.submission_correct === 'boolean') check.textContent = task.submission_correct ? 'Точная сверка с эталоном: совпадает.' : 'Точная сверка с эталоном: не совпадает.';
        else if (submitted) check.textContent = 'Нужна ручная проверка: эталонного ответа для точной сверки нет.';
        else check.textContent = 'Результат проверки пока не сохранён.';
      }
    }

    function renderTaskList() {
      const list = $('#task-attached-list');
      if (!list) return;
      list.innerHTML = tasks.map((task, index) => {
        const selected = Number(task.lesson_task_id ?? task.task_id) === Number(activeTaskId);
        const stateClass = selected ? 'border-indigo-300 bg-indigo-50 text-indigo-700' : task.visible_to_student === false && isTeacher ? 'border-dashed border-amber-300 bg-amber-50 text-amber-700 hover:border-amber-400' : 'border-slate-200 bg-white text-slate-500 hover:border-indigo-200 hover:text-indigo-600';
        return `
        <button type="button" data-task-index="${index}" aria-current="${selected ? 'true' : 'false'}" title="${escapeHtml(taskTitle(task))}" class="shrink-0 rounded-lg border px-2.5 py-1.5 text-left text-[10px] font-bold transition-colors ${stateClass}" aria-label="Открыть ${escapeHtml(taskTitle(task))}">
          <span class="block max-w-[170px] truncate">Задание ${index + 1} из ${tasks.length}</span>
          ${isTeacher ? `<span class="mt-0.5 flex items-center gap-1 text-[9px] font-bold ${task.visible_to_student === false ? 'text-amber-600' : 'text-emerald-600'}"><i class="ph-bold ${task.visible_to_student === false ? 'ph-eye-slash' : 'ph-eye'}"></i>${task.visible_to_student === false ? 'Скрыто' : 'Видно'}</span>` : ''}
        </button>`;
      }).join('');
    }

    function renderEmptyTask() {
      activeTaskId = null;
      const title = $('#task-current-title');
      const content = $('#task-current-content');
      const status = $('#task-current-status');
      if (title) title.textContent = 'Свободная работа';
      if (content) content.innerHTML = '<p>Преподаватель пока не открыл задание для ученика.</p>';
      if (status) status.textContent = 'Нет задания, доступного ученику';
      $('#task-visibility-toggle')?.classList.add('hidden');
      $('#task-answer-visibility-toggle')?.classList.add('hidden');
      $('#task-current-answer')?.classList.add('hidden');
      renderClassworkSubmission(null);
      renderTaskList();
    }

    function highlightTaskCodeBlocks() {
      const content = $('#task-current-content');
      const highlight = window.boostudyHighlightPythonSyntax;
      if (!content || typeof highlight !== 'function') return;
      content.querySelectorAll('pre code, pre').forEach((block) => {
        // innerText preserves line breaks from rich-text editors that store them as <br>.
        const code = block.innerText || block.textContent || '';
        if (!code.trim()) return;
        block.innerHTML = highlight(code).replace(/\n$/, '');
        if (block.tagName === 'PRE') block.classList.add('task-python-code');
      });
    }

    function renderTask(task) {
      if (!task || (!isTeacher && task.visible_to_student === false)) {
        renderEmptyTask();
        return;
      }
      activeTaskId = task.lesson_task_id ?? task.task_id;
      const title = $('#task-current-title');
      const content = $('#task-current-content');
      const status = $('#task-current-status');
      if (title) title.textContent = taskTitle(task);
      if (content) {
        content.innerHTML = (task.description || '<p>Условие задания пока не заполнено.</p>').replace(/\u00a0/g, ' ');
        normalizeTaskRoleHeading(content, task);
        if (typeof window.formatTaskCondition === 'function') {
          window.formatTaskCondition(content);
        } else if (typeof renderMathInElement === 'function') {
          renderMathInElement(content, {
            delimiters: [
              { left: '$$', right: '$$', display: true },
              { left: '$', right: '$', display: false },
              { left: '\\(', right: '\\)', display: false },
              { left: '\\[', right: '\\]', display: true }
            ],
            throwOnError: false,
            strict: (errorCode) => errorCode === 'unicodeTextInMathMode' ? 'ignore' : 'warn',
            preProcess: (mathText) => (mathText || '').replace(/\u00a0/g, ' ')
          });
        }
      }
      highlightTaskCodeBlocks();
      prepareTaskImages(content);
      if (window.BooCanvasOverlay && activeTaskId) {
        const taskId = task.task_id || task.lesson_task_id;
        const ctxId = task.lesson_task_id || (config.lesson_id ? Number(config.lesson_id) : null);
        window.BooCanvasOverlay.setContext(Number(taskId), 'lesson_task', ctxId ? Number(ctxId) : null);
      }
      if (status) status.textContent = `${taskTitle(task)} · ${task.visible_to_student === false ? 'скрыто от ученика' : 'показывается ученику'}`;
      updateVisibilityControl(task);
      updateAnswerVisibilityControl(task);
      renderTaskAnswer(task);
      renderClassworkSubmission(task);
      renderTaskList();
    }

    function renderInitialTask() {
      if (tasks.length) {
        const requestedTaskId = /^#task-(\d+)$/.exec(window.location.hash || '')?.[1];
        const requestedTask = requestedTaskId
          ? tasks.find((task) => Number(task.lesson_task_id ?? task.task_id) === Number(requestedTaskId))
          : null;
        renderTask(requestedTask || tasks[0]);
        if (requestedTask) {
          requestAnimationFrame(() => window.openWindow?.('task-window', { remote: true }));
        }
      } else {
        renderEmptyTask();
        if (isTeacher) {
          const status = $('#task-current-status');
          if (status) status.textContent = 'В уроке пока нет заданий';
        }
      }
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
      if (!response.ok || result.success === false) throw new Error(result.error || 'Не удалось сохранить задание');
      return result;
    }

    function updateTasks(task) {
      if (!task) return;
      const taskKey = Number(task.lesson_task_id || task.task_id);
      tasks = tasks.filter((item) => Number(item.lesson_task_id || item.task_id) !== taskKey);
      if (!isTeacher && task.visible_to_student === false) {
        if (Number(activeTaskId) === taskKey) {
          const nextTask = tasks[0];
          nextTask ? renderTask(nextTask) : renderEmptyTask();
        } else {
          renderTaskList();
        }
        return;
      }
      tasks.unshift(task);
      renderTask(task);
    }

    async function toggleTaskVisibility() {
      if (!isTeacher || !activeTaskId) return;
      const task = tasks.find((item) => Number(item.lesson_task_id || item.task_id) === Number(activeTaskId));
      if (!task) return;
      const visible = task.visible_to_student !== false;
      setAuthoringStatus(visible ? 'Скрываем...' : 'Показываем...', 'saving');
      try {
        const result = await postJson(`/lesson/${lessonId}/task/${activeTaskId}/visibility`, { visible: !visible });
        updateTasks(result.task);
        setAuthoringStatus(!visible ? 'Задание показано ученику' : 'Задание скрыто');
      } catch (error) {
        setAuthoringStatus(error.message, 'error');
      }
    }

    async function toggleTaskAnswerVisibility() {
      if (!isTeacher || !activeTaskId) return;
      const task = tasks.find((item) => Number(item.lesson_task_id || item.task_id) === Number(activeTaskId));
      if (!task || !String(task.answer || '').trim()) return;
      const visible = task.answer_visible_to_student === true;
      setAuthoringStatus(visible ? 'Скрываем ответ...' : 'Показываем ответ...', 'saving');
      try {
        const result = await postJson(`/lesson/${lessonId}/task/${activeTaskId}/answer-visibility`, { visible: !visible });
        updateTasks(result.task);
        setAuthoringStatus(!visible ? 'Ответ показан ученику' : 'Ответ скрыт');
      } catch (error) {
        setAuthoringStatus(error.message, 'error');
      }
    }

    function toggleAuthoring(mode) {
      if (!isTeacher || !taskPanel) return;
      const bankActive = mode !== 'compose';
      const isOpen = !taskPanel.classList.contains('hidden');
      const currentBankActive = !bankPanel?.classList.contains('hidden');
      if (isOpen && currentBankActive === bankActive) {
        closeAuthoring();
        return;
      }
      taskPanel.classList.remove('hidden');
      taskWindow?.classList.add('task-authoring-expanded');
      bankPanel?.classList.toggle('hidden', !bankActive);
      composePanel?.classList.toggle('hidden', bankActive);
      $('#task-bank-tab')?.classList.toggle('is-active', bankActive);
      $('#task-compose-tab')?.classList.toggle('is-active', !bankActive);
      if (bankActive) $('#task-bank-search')?.focus();
      else $('#task-compose-title')?.focus();
    }

    function closeAuthoring() {
      taskPanel?.classList.add('hidden');
      taskWindow?.classList.remove('task-authoring-expanded');
    }

    async function searchBank() {
      const results = $('#task-bank-results');
      if (!results) return;
      const query = $('#task-bank-search')?.value.trim() || '';
      const number = $('#task-bank-number')?.value.trim() || '';
      if (!query && !number) {
        results.innerHTML = '<div class="rounded-lg border border-dashed border-slate-200 px-3 py-3 text-[10px] font-semibold text-slate-400">Введи запрос или номер задания.</div>';
        return;
      }
      results.innerHTML = '<div class="rounded-lg bg-white px-3 py-3 text-[10px] font-semibold text-slate-400">Ищу задания...</div>';
      try {
        const params = new URLSearchParams({ q: query, number });
        const response = await fetch(`/lesson/${lessonId}/search-tasks?${params.toString()}`);
        const result = await response.json();
        if (!response.ok || result.success === false) throw new Error(result.error || 'Не удалось выполнить поиск');
        const bankTasks = Array.isArray(result.tasks) ? result.tasks : [];
        results.innerHTML = bankTasks.length ? bankTasks.map((task) => `
          <article class="task-bank-result flex items-center gap-2 p-2">
            <div class="min-w-0 flex-1">
              <div class="truncate text-[10px] font-black text-slate-800">${escapeHtml(task.title || `Задание №${task.task_number || '—'}`)}</div>
              <div class="mt-0.5 line-clamp-2 text-[10px] leading-relaxed text-slate-500">${escapeHtml(task.snippet || 'Без описания')}</div>
            </div>
            <button type="button" data-bank-task="${task.task_id}" class="task-authoring-tab is-active shrink-0 px-2.5" aria-label="Добавить задание" title="Добавить задание"><i class="ph-bold ph-plus"></i></button>
          </article>`).join('') : '<div class="rounded-lg border border-dashed border-slate-200 px-3 py-3 text-[10px] font-semibold text-slate-400">Ничего не найдено. Попробуй другой запрос.</div>';
      } catch (error) {
        results.innerHTML = `<div class="rounded-lg bg-rose-50 px-3 py-3 text-[10px] font-semibold text-rose-600">${escapeHtml(error.message)}</div>`;
      }
    }

    async function addBankTask(taskId) {
      if (!isTeacher || !taskId) return;
      setAuthoringStatus('Добавляем...', 'saving');
      try {
        const result = await postJson(`/lesson/${lessonId}/quick-add-task`, { task_id: Number(taskId) });
        updateTasks(result.task);
        setAuthoringStatus('Задание добавлено');
        closeAuthoring();
      } catch (error) {
        setAuthoringStatus(error.message, 'error');
      }
    }

    function execFormat(command, value = null) {
      const editor = $('#task-compose-content');
      if (!editor) return;
      editor.focus();
      document.execCommand(command, false, value);
    }

    function insertCodeBlock() {
      const editor = $('#task-compose-content');
      if (!editor) return;
      editor.focus();
      const selection = window.getSelection();
      const hasEditorSelection = Boolean(
        selection?.rangeCount
        && editor.contains(selection.anchorNode)
        && editor.contains(selection.focusNode)
      );
      const range = hasEditorSelection
        ? selection.getRangeAt(0)
        : document.createRange();
      if (!hasEditorSelection) {
        range.selectNodeContents(editor);
        range.collapse(false);
      }

      const selectedText = range.toString();
      const pre = document.createElement('pre');
      const code = document.createElement('code');
      code.textContent = selectedText || 'Напиши код здесь';
      pre.appendChild(code);
      range.deleteContents();
      range.insertNode(pre);

      const caret = document.createRange();
      caret.selectNodeContents(code);
      caret.collapse(false);
      selection?.removeAllRanges();
      selection?.addRange(caret);
      editor.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertHTML' }));
    }

    async function publishComposedTask() {
      if (!isTeacher) return;
      const editor = $('#task-compose-content');
      const content = editor?.innerHTML.trim() || '';
      if (!editor || !editor.innerText.trim() || content === '<br>') {
        setAuthoringStatus('Добавь текст условия', 'error');
        editor?.focus();
        return;
      }
      setAuthoringStatus('Публикуем...', 'saving');
      try {
        const result = await postJson(`/lesson/${lessonId}/quick-add-task`, {
          task_number: Number($('#task-compose-number')?.value || 1),
          title: $('#task-compose-title')?.value.trim() || '',
          content,
          answer: $('#task-compose-answer')?.value.trim() || '',
          starter_code: $('#task-compose-starter')?.value || '',
          assignment_type: $('#task-compose-assignment-type')?.value || 'classwork',
          course_criterion_selection: $('#task-compose-course-criterion')?.value || '',
        });
        if (result.assignment_type === 'classwork') updateTasks(result.task);
        setAuthoringStatus(result.course_binding_status === 'synthetic_draft'
          ? `Synthetic draft добавлен: ${result.assignment_type === 'homework' ? 'домашняя работа' : 'классная работа'}`
          : 'Задание добавлено');
        $('#task-compose-title').value = '';
        $('#task-compose-content').innerHTML = '';
        $('#task-compose-answer').value = '';
        $('#task-compose-starter').value = '';
        if ($('#task-compose-course-criterion')) $('#task-compose-course-criterion').value = '';
        if (result.assignment_type === 'classwork') closeAuthoring();
      } catch (error) {
        setAuthoringStatus(error.message, 'error');
      }
    }

    function handleTasksUpdated(payload) {
      if (Number(payload?.lesson_id) !== lessonId || payload.assignment_type !== 'classwork' || !payload.task) return;
      updateTasks(payload.task);
    }

    window.addEventListener('boostudy:tasks-updated', (event) => handleTasksUpdated(event.detail || {}));

    function bindSocket() {
      const socket = window.boostudyLessonSocket;
      if (!socket || socketBound) return Boolean(socket);
      socketBound = true;
      socket.on('lesson_tasks_updated', (payload) => {
        handleTasksUpdated(payload);
      });
      return true;
    }

    function bindTaskWindow() {
      renderInitialTask();
      const taskContent = $('#task-current-content');
      prepareTaskImages(taskContent);
      taskContent?.addEventListener('click', (event) => {
        const image = event.target.closest('img[data-zoomable]');
        if (image) openTaskImage(image);
      });
      taskContent?.addEventListener('keydown', (event) => {
        if ((event.key === 'Enter' || event.key === ' ') && event.target.matches('img[data-zoomable]')) {
          event.preventDefault();
          openTaskImage(event.target);
        }
      });
      $('#classwork-submission-toggle')?.addEventListener('change', async (event) => {
        const toggle = event.currentTarget;
        const status = $('#classwork-submission-setting-status');
        const requested = toggle.checked;
        toggle.disabled = true;
        if (status) status.textContent = 'Сохраняем настройку…';
        try {
          const result = await postJson(`/lesson/${lessonId}/classwork/submission-settings`, { enabled: requested });
          tasks.forEach((task) => {
            task.submission_enabled = result.enabled;
            task.can_submit = Boolean(result.enabled) && Number(task.attempts_used || 0) < Number(task.max_attempts || result.max_attempts || 1) && String(task.status || '').toLowerCase() !== 'graded';
          });
          if (status) status.textContent = result.enabled ? `Приём ответов включён · до ${result.max_attempts} попытки` : 'Приём ответов выключен';
          const activeTask = tasks.find((task) => Number(task.lesson_task_id || task.task_id) === Number(activeTaskId));
          if (activeTask) renderTask(activeTask);
        } catch (error) {
          toggle.checked = !requested;
          if (status) status.textContent = `Не удалось сохранить настройку: ${error.message}`;
        } finally {
          toggle.disabled = false;
        }
      });
      $('#task-attached-list')?.addEventListener('click', (event) => {
        const button = event.target.closest('[data-task-index]');
        if (button) {
          renderTask(tasks[Number(button.dataset.taskIndex)]);
          if (isTeacher) closeAuthoring();
        }
      });
      if (!isTeacher) return;
      $('#task-bank-tab')?.addEventListener('click', () => toggleAuthoring('bank'));
      $('#task-compose-tab')?.addEventListener('click', () => toggleAuthoring('compose'));
      $('#task-bank-search-btn')?.addEventListener('click', searchBank);
      $('#task-bank-search')?.addEventListener('keydown', (event) => { if (event.key === 'Enter') searchBank(); });
      $('#task-bank-number')?.addEventListener('keydown', (event) => { if (event.key === 'Enter') searchBank(); });
      $('#task-bank-results')?.addEventListener('click', (event) => {
        const button = event.target.closest('[data-bank-task]');
        if (button) addBankTask(button.dataset.bankTask);
      });
      document.querySelectorAll('[data-task-format]').forEach((button) => button.addEventListener('click', () => {
        execFormat(button.dataset.taskFormat, button.dataset.taskFormatValue || null);
      }));
      $('#task-insert-code-btn')?.addEventListener('click', insertCodeBlock);
      $('#task-compose-publish')?.addEventListener('click', publishComposedTask);
      $('#task-visibility-toggle')?.addEventListener('click', toggleTaskVisibility);
      $('#task-answer-visibility-toggle')?.addEventListener('click', toggleTaskAnswerVisibility);
    }

    bindSocket();
    const socketPoll = window.setInterval(() => {
      if (bindSocket()) window.clearInterval(socketPoll);
    }, 500);
    window.lessonTasksController = {
      getActiveTaskId: () => activeTaskId,
      selectTask: (id) => {
        if (!id) {
          activeTaskId = null;
          renderEmptyTask();
          return;
        }
        const task = tasks.find(t => Number(t.lesson_task_id || t.task_id) === Number(id));
        if (task) renderTask(task);
        else renderEmptyTask();
      },
      selectTaskById: (id) => {
        if (!id) {
          activeTaskId = null;
          renderEmptyTask();
          return;
        }
        const task = tasks.find(t => Number(t.lesson_task_id || t.task_id) === Number(id));
        if (task) renderTask(task);
        else renderEmptyTask();
      }
    };

    runWhenDomReady(bindTaskWindow);
  })();

  // ----------------------------------------------------------------------
  // TEACHER TASK BANK CONTROLLER (Private, never synced)
  // ----------------------------------------------------------------------
  (() => {
    const config = (() => {
      try { return JSON.parse(document.getElementById('trainer-os-config')?.textContent || '{}'); }
      catch (error) { return {}; }
    })();
    const lessonId = Number(config.lesson_id || 0);
    const isTeacher = Boolean(config.is_studio_teacher);
    if (!config.room_mode || !lessonId || !isTeacher) return;

    const categorySelect = document.getElementById('teacher-bank-category-select');
    const courseSelect = document.getElementById('teacher-bank-course-select');
    const diffSelect = document.getElementById('teacher-bank-diff-select');
    const numInput = document.getElementById('teacher-bank-number-input');
    const searchInput = document.getElementById('teacher-bank-search-input');
    const searchBtn = document.getElementById('teacher-bank-search-btn');
    const resetBtn = document.getElementById('teacher-bank-reset-btn');
    const container = document.getElementById('teacher-bank-tasks-container');
    const prevPageBtn = document.getElementById('teacher-bank-prev-page');
    const nextPageBtn = document.getElementById('teacher-bank-next-page');
    const pageInfo = document.getElementById('teacher-bank-page-info');

    if (!container) return;

    let coursesLoaded = false;
    let categoriesLoaded = false;
    let currentBankPage = 1;
    let totalBankPages = 1;

    async function loadTeacherBankTasks(page = 1) {
      currentBankPage = typeof page === 'number' ? page : 1;
      const q = searchInput?.value.trim() || '';
      const number = numInput?.value.trim() || '';
      const courseId = courseSelect?.value || 'all';
      const difficulty = diffSelect?.value || 'all';
      const category = categorySelect?.value || 'all';

      container.innerHTML = '<div class="flex items-center justify-center py-12 text-slate-400 text-xs font-semibold"><i class="ph-bold ph-spinner animate-spin text-lg mr-2 text-amber-500"></i> Загрузка заданий...</div>';
      if (pageInfo) pageInfo.textContent = 'Загрузка...';

      try {
        const params = new URLSearchParams();
        if (q) params.set('q', q);
        if (number) params.set('number', number);
        if (courseId && courseId !== 'all') params.set('course_id', courseId);
        if (difficulty && difficulty !== 'all') params.set('difficulty', difficulty);
        if (category && category !== 'all') params.set('bank_category', category);
        params.set('page', String(currentBankPage));
        params.set('per_page', '30');

        const res = await fetch(`/lesson/${lessonId}/search-tasks?${params.toString()}`);
        const data = await res.json();
        if (!res.ok || data.success === false) throw new Error(data.error || 'Ошибка загрузки заданий');

        if (!coursesLoaded && Array.isArray(data.courses) && courseSelect) {
          const selected = courseSelect.value;
          courseSelect.innerHTML = '<option value="all">Все курсы</option>';
          data.courses.forEach(c => {
            const cid = c.course_id || c.id;
            const opt = document.createElement('option');
            opt.value = cid;
            opt.textContent = c.title || `Курс #${cid}`;
            courseSelect.appendChild(opt);
          });
          if (selected) courseSelect.value = selected;
          coursesLoaded = true;
        }

        if (!categoriesLoaded && Array.isArray(data.categories) && categorySelect) {
          const selectedCat = categorySelect.value;
          categorySelect.innerHTML = '<option value="all">Все банки</option>';
          data.categories.forEach(cat => {
            const opt = document.createElement('option');
            opt.value = cat.id;
            opt.textContent = cat.title || cat.id;
            categorySelect.appendChild(opt);
          });
          if (selectedCat) categorySelect.value = selectedCat;
          categoriesLoaded = true;
        }

        currentBankPage = data.page || 1;
        totalBankPages = data.pages || 1;

        if (prevPageBtn) prevPageBtn.disabled = currentBankPage <= 1;
        if (nextPageBtn) nextPageBtn.disabled = currentBankPage >= totalBankPages;
        if (pageInfo) {
          pageInfo.textContent = `Стр. ${currentBankPage} из ${totalBankPages} (${data.total || 0} заданий)`;
        }

        const tasks = Array.isArray(data.tasks) ? data.tasks : [];
        if (!tasks.length) {
          container.innerHTML = '<div class="text-center py-12 text-slate-400 text-xs font-semibold border-2 border-dashed border-slate-200 rounded-2xl p-6">По заданным фильтрам ничего не найдено. Попробуйте изменить запрос или фильтры.</div>';
          return;
        }

        container.innerHTML = tasks.map(task => {
          const diffLevel = Number(task.difficulty_level || task.difficulty || 2);
          const diffBadge = diffLevel === 1
            ? '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">Базовый (1)</span>'
            : diffLevel === 3
            ? '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-50 text-rose-700 border border-rose-200">Сложный (3)</span>'
            : '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-50 text-amber-700 border border-amber-200">Средний (2)</span>';

          const filesHtml = Array.isArray(task.attached_files) && task.attached_files.length
            ? `<div class="mt-2.5 pt-2 border-t border-slate-100 flex flex-wrap gap-2">
                ${task.attached_files.map(f => `
                  <a href="${f.url}" download target="_blank" class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-50 hover:bg-slate-100 text-slate-700 text-[11px] font-bold border border-slate-200/80 transition-colors">
                    <i class="ph-bold ph-file-arrow-down text-indigo-500"></i>
                    <span>${f.name}</span>
                  </a>
                `).join('')}
              </div>`
            : '';

          const answerText = task.answer ? String(task.answer) : '';
          const hasAnswer = Boolean(answerText);

          return `
            <article class="p-3.5 rounded-2xl bg-white border border-slate-200/90 shadow-2xs hover:border-amber-300 transition-all space-y-2.5">
              <div class="flex items-center justify-between gap-2">
                <div class="flex items-center gap-2 flex-wrap">
                  <span class="text-xs font-black text-slate-900">${task.task_number ? `Задание №${task.task_number}` : (task.title || 'Задание')}</span>
                  <span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-50 text-indigo-700 border border-indigo-200">${escapeHtml(task.course_name || 'Банк')}</span>
                  ${diffBadge}
                  ${task.usage ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-50 text-amber-900 border border-amber-200" title="${escapeHtml(task.usage.date ? new Date(task.usage.date).toLocaleDateString('ru-RU') : 'Дата неизвестна')}">${escapeHtml(task.usage.source)}${task.usage.date ? ` · ${escapeHtml(new Date(task.usage.date).toLocaleDateString('ru-RU'))}` : ''}</span>` : '<span class="text-[10px] text-emerald-700">Ещё не выдавалось</span>'}
                </div>
                <div class="flex items-center gap-1.5 shrink-0">
                  ${hasAnswer ? `
                    <button type="button" class="btn-toggle-answer px-2.5 py-1 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold text-xs flex items-center gap-1 transition-all cursor-pointer">
                      <i class="ph-bold ph-key text-xs"></i>
                      <span>Ответ</span>
                    </button>
                  ` : ''}
                  <button type="button" class="btn-add-to-work px-3 py-1 rounded-xl bg-amber-500 hover:bg-amber-600 text-white font-bold text-xs flex items-center gap-1.5 shadow-xs transition-all cursor-pointer" data-task-id="${task.task_id}" ${task.usage?.blocked ? 'disabled title="Задание уже выдавалось этому ученику"' : ''}>
                    <i class="ph-bold ph-plus-circle text-xs"></i>
                    <span>${task.usage?.blocked ? 'Уже выдавалось' : 'В работу'}</span>
                  </button>
                </div>
              </div>

              <div class="task-content-preview text-xs text-slate-700 leading-relaxed max-h-56 overflow-y-auto no-scrollbar font-normal">
                ${task.content_html || task.snippet || 'Без условия'}
              </div>

              ${filesHtml}

              ${hasAnswer ? `
                <div class="task-answer-box hidden mt-2 p-2.5 rounded-xl bg-emerald-50 border border-emerald-200 text-xs font-bold text-emerald-800 flex items-center justify-between">
                  <div><span>Эталонный ответ:</span> <span class="font-mono ml-1 font-black">${escapeHtml(answerText)}</span></div>
                </div>
              ` : ''}
            </article>
          `;
        }).join('');

        if (typeof window.boostudyHighlightPythonSyntax === 'function') {
          container.querySelectorAll('.task-content-preview pre').forEach((pre) => {
            const rawCode = pre.innerText || pre.textContent || '';
            if (rawCode.trim()) {
              pre.innerHTML = `<code>${window.boostudyHighlightPythonSyntax(rawCode).replace(/\n$/, '')}</code>`;
            }
          });
        }

        if (typeof renderMathInElement === 'function') {
          renderMathInElement(container, {
            delimiters: [
              { left: '$$', right: '$$', display: true },
              { left: '$', right: '$', display: false },
              { left: '\\(', right: '\\)', display: false },
              { left: '\\[', right: '\\]', display: true }
            ],
            throwOnError: false,
            strict: (errorCode) => errorCode === 'unicodeTextInMathMode' ? 'ignore' : 'warn',
            preProcess: (mathText) => (mathText || '').replace(/\u00a0/g, ' ')
          });
        }
      } catch (err) {
        container.innerHTML = `<div class="text-center py-8 text-rose-500 text-xs font-bold">${err.message}</div>`;
      }
    }

    container.addEventListener('click', async (e) => {
      const toggleAnswerBtn = e.target.closest('.btn-toggle-answer');
      if (toggleAnswerBtn) {
        const card = toggleAnswerBtn.closest('article');
        const box = card?.querySelector('.task-answer-box');
        if (box) box.classList.toggle('hidden');
        return;
      }

      const addBtn = e.target.closest('.btn-add-to-work');
      if (addBtn) {
        const taskId = addBtn.dataset.taskId;
        if (!taskId) return;
        const origHtml = addBtn.innerHTML;
        addBtn.disabled = true;
        addBtn.innerHTML = '<i class="ph-bold ph-spinner animate-spin"></i> Добавляем...';

        try {
          const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
          const res = await fetch(`/lesson/${lessonId}/quick-add-task`, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', ...(csrf ? { 'X-CSRFToken': csrf } : {}) },
            body: JSON.stringify({ task_id: Number(taskId) }),
          });
          const data = await res.json();
          if (!res.ok || !data.success) throw new Error(data.error || 'Не удалось добавить задание');

          addBtn.classList.remove('bg-amber-500', 'hover:bg-amber-600');
          addBtn.classList.add('bg-emerald-600');
          addBtn.innerHTML = '<i class="ph-bold ph-check"></i> Добавлено';

          openWindow('task-window');
        } catch (err) {
          showGlassAlert({ title: 'Ошибка добавления', message: 'Не удалось добавить задание: ' + err.message });
          addBtn.disabled = false;
          addBtn.innerHTML = origHtml;
        }
      }
    });

    searchBtn?.addEventListener('click', () => loadTeacherBankTasks(1));
    resetBtn?.addEventListener('click', () => {
      if (searchInput) searchInput.value = '';
      if (numInput) numInput.value = '';
      if (courseSelect) courseSelect.value = 'all';
      if (diffSelect) diffSelect.value = 'all';
      if (categorySelect) categorySelect.value = 'all';
      loadTeacherBankTasks(1);
    });
    searchInput?.addEventListener('keydown', (e) => { if (e.key === 'Enter') loadTeacherBankTasks(1); });
    numInput?.addEventListener('keydown', (e) => { if (e.key === 'Enter') loadTeacherBankTasks(1); });
    categorySelect?.addEventListener('change', () => loadTeacherBankTasks(1));
    courseSelect?.addEventListener('change', () => loadTeacherBankTasks(1));
    diffSelect?.addEventListener('change', () => loadTeacherBankTasks(1));

    prevPageBtn?.addEventListener('click', () => {
      if (currentBankPage > 1) loadTeacherBankTasks(currentBankPage - 1);
    });
    nextPageBtn?.addEventListener('click', () => {
      if (currentBankPage < totalBankPages) loadTeacherBankTasks(currentBankPage + 1);
    });

    // Initial search
    loadTeacherBankTasks(1);
  })();
