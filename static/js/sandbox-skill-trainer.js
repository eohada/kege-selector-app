(() => {
  'use strict';

  const root = document.getElementById('skill-trainer-window');
  if (!root || !window.trainerOsConfig?.sandbox_mode) return;

  const endpoints = {
    catalog: '/sandbox/api/skill-trainer',
    history: '/sandbox/api/skill-trainer/history',
    sessions: '/sandbox/api/skill-trainer/sessions',
  };
  const dom = {
    status: document.getElementById('skill-trainer-status'),
    practice: document.getElementById('skill-trainer-practice'),
    progress: document.getElementById('skill-trainer-progress'),
    history: document.getElementById('skill-trainer-history'),
    saveState: document.getElementById('skill-trainer-save-state'),
  };
  let catalog = null;
  let session = null;
  let activeTab = 'practice';
  let loading = null;
  let submitting = false;

  const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (character) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[character]);

  function pluralizeRu(value, one, few, many) {
    const number = Math.abs(Number(value) || 0);
    const lastTwo = number % 100;
    const last = number % 10;
    if (lastTwo >= 11 && lastTwo <= 14) return many;
    if (last === 1) return one;
    if (last >= 2 && last <= 4) return few;
    return many;
  }

  const csrfHeaders = () => {
    const token = document.querySelector('meta[name="csrf-token"]')?.content;
    return token ? { 'X-CSRFToken': token } : {};
  };

  async function api(url, options = {}) {
    const response = await fetch(url, {
      credentials: 'same-origin',
      ...options,
      headers: {
        ...(options.body ? { 'Content-Type': 'application/json' } : {}),
        ...csrfHeaders(),
        ...(options.headers || {}),
      },
    });
    let body;
    try { body = await response.json(); } catch (_) { body = {}; }
    if (!response.ok || body.success === false) throw new Error(body.error || 'Не удалось выполнить запрос.');
    return body;
  }

  function setStatus(message = '', kind = 'info') {
    dom.status.textContent = message;
    dom.status.dataset.kind = kind;
  }

  function setTab(name) {
    activeTab = name;
    root.querySelectorAll('[data-skill-tab]').forEach((button) => {
      const active = button.dataset.skillTab === name;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-selected', String(active));
    });
    root.querySelectorAll('[data-skill-panel]').forEach((panel) => {
      panel.hidden = panel.dataset.skillPanel !== name;
    });
    if (name === 'history') loadHistory();
    if (name === 'progress') renderProgress();
  }

  function renderEmptyCatalog() {
    dom.practice.innerHTML = `
      <div class="sandbox-skill-empty">
        <i class="ph-bold ph-target" aria-hidden="true"></i>
        <h2 class="sandbox-skill-section-title">Проверенные задания появятся здесь</h2>
        <p class="sandbox-skill-muted">Сейчас для самостоятельной практики нет заданий с подтверждённой связью с навыком и доступной серверной проверкой. История попыток останется личной; неподтверждённые задания не будут подбираться автоматически.</p>
      </div>`;
  }

  function renderSkillList() {
    const skills = catalog?.skills || [];
    if (!skills.length) {
      renderEmptyCatalog();
      return;
    }
    const cards = skills.map((skill) => {
      const active = skill.active_session;
      const incorrect = Math.max(0, Number(skill.attempts || 0) - Number(skill.correct || 0));
      return `
        <div class="sandbox-skill-row">
          <button class="sandbox-skill-card" type="button" data-start-skill="${Number(skill.skill_id)}" data-mode="practice">
            <span class="sandbox-skill-card-copy"><strong>${escapeHtml(skill.title)}</strong><span>${escapeHtml(skill.subject || 'Навык')} · ${Number(skill.task_count)} ${pluralizeRu(skill.task_count, 'проверенное задание', 'проверенных задания', 'проверенных заданий')} · ${Number(skill.attempts)} ${pluralizeRu(skill.attempts, 'попытка', 'попытки', 'попыток')}</span></span>
            <span class="sandbox-skill-card-action">${active ? 'Продолжить' : 'Начать'} <i class="ph-bold ph-arrow-right" aria-hidden="true"></i></span>
          </button>
          ${incorrect ? `<button class="sandbox-skill-review-errors" type="button" data-start-skill="${Number(skill.skill_id)}" data-mode="review_errors">Повторить ошибки · ${incorrect}</button>` : ''}
        </div>`;
    }).join('');
    dom.practice.innerHTML = `
      <div class="sandbox-skill-intro"><h2 class="sandbox-skill-section-title">Выберите навык</h2><p class="sandbox-skill-muted">Тренировки и результаты сохраняются в вашем аккаунте и не привязаны к странице холста.</p></div>
      <div class="sandbox-skill-list">${cards}</div>`;
    dom.practice.querySelectorAll('[data-start-skill]').forEach((button) => button.addEventListener('click', () => startSession(Number(button.dataset.startSkill), button.dataset.mode)));
  }

  function renderAttemptResult(attempt, feedback) {
    if (!attempt) return '';
    const correct = Boolean(attempt.is_correct);
    return `<div class="sandbox-skill-result ${correct ? 'is-correct' : 'is-incorrect'}" role="status"><strong>${correct ? 'Ответ верный' : 'В этом ответе есть ошибка'}</strong><p>${correct ? 'Результат проверен сервером.' : 'Попробуйте ещё раз или перейдите к следующему заданию.'}${attempt.independent_evidence ? '' : ' Это повторная работа с ранее встречавшимся заданием и не считается независимым свидетельством.'}</p>${feedback ? `<p>${escapeHtml(feedback)}</p>` : ''}</div>`;
  }

  function renderTask() {
    const task = session?.current_task;
    if (!task) {
      if (session?.status === 'completed') {
        dom.practice.innerHTML = `<div class="sandbox-skill-empty"><i class="ph-bold ph-check-circle" aria-hidden="true"></i><h2 class="sandbox-skill-section-title">На сегодня всё</h2><p class="sandbox-skill-muted">В этой серии больше нет доступных заданий. Результаты уже сохранены.</p><button class="sandbox-skill-button secondary" type="button" data-back-skills>К списку навыков</button></div>`;
        dom.practice.querySelector('[data-back-skills]')?.addEventListener('click', () => { session = null; renderSkillList(); setStatus(''); });
        return;
      }
      renderSkillList();
      return;
    }
    const prior = session.latest_attempt;
    const choices = Array.isArray(task.options) && task.options.length
      ? `<div class="sandbox-skill-options">${task.options.map((option, index) => {
        const value = typeof option === 'object' ? (option.value ?? option.text ?? option.label ?? '') : option;
        const label = typeof option === 'object' ? (option.label ?? option.text ?? value) : option;
        return `<label class="sandbox-skill-option"><input type="radio" name="skill-trainer-answer" value="${escapeHtml(value)}"><span>${escapeHtml(label)}</span></label>`;
      }).join('')}</div>`
      : `<label>${task.answer_type === 'code' ? 'Ваш код' : 'Ваш ответ'}<textarea id="skill-trainer-answer" maxlength="65536" ${prior ? 'disabled' : ''} placeholder="Введите ответ"></textarea></label>`;

    dom.practice.innerHTML = `
      <div class="sandbox-skill-current-head"><div><p class="sandbox-skill-muted">${escapeHtml(session.skill_title)} · ${session.mode === 'review_errors' ? 'Повторение ошибок' : 'Самостоятельная практика'}</p><h2 class="sandbox-skill-section-title">Задание</h2></div><button class="sandbox-skill-text-button" type="button" data-back-skills>Сменить навык</button></div>
      <div class="sandbox-skill-task">${task.content_html || '<p>Откройте условие задания.</p>'}${task.prompt ? `<p><strong>${escapeHtml(task.prompt)}</strong></p>` : ''}</div>
      <form class="sandbox-skill-answer" id="skill-trainer-answer-form">${choices}
        ${prior ? renderAttemptResult(prior, session.feedback) : ''}
        ${prior ? `<div class="sandbox-skill-actions"><button class="sandbox-skill-button secondary" type="button" data-retry-answer>Попробовать ещё раз</button><button class="sandbox-skill-button" type="button" data-next-task>Следующее задание</button></div>` : `<button class="sandbox-skill-button" type="submit">Проверить ответ</button>`}
      </form>`;
    dom.practice.querySelector('[data-back-skills]')?.addEventListener('click', () => { session = null; renderSkillList(); setStatus(''); });
    if (prior) {
      dom.practice.querySelector('[data-retry-answer]')?.addEventListener('click', () => {
        session.latest_attempt = null;
        renderTask();
      });
      dom.practice.querySelector('[data-next-task]')?.addEventListener('click', advance);
      return;
    }
    dom.practice.querySelector('#skill-trainer-answer-form')?.addEventListener('submit', submitCurrentAnswer);
  }

  async function loadCatalog({ preserveSession = true } = {}) {
    if (loading) return loading;
    loading = (async () => {
      setStatus('Загружаем навыки и ваши тренировки…');
      try {
        catalog = await api(endpoints.catalog);
        if (!preserveSession || !session) renderSkillList();
        renderProgress();
        setStatus('');
      } catch (error) {
        setStatus(error.message || 'Не удалось загрузить тренировки.', 'error');
        if (!catalog) renderEmptyCatalog();
      } finally {
        loading = null;
      }
    })();
    return loading;
  }

  async function startSession(skillId, mode) {
    setStatus('Открываем тренировку…');
    try {
      const result = await api(endpoints.sessions, { method: 'POST', body: JSON.stringify({ skill_id: skillId, mode }) });
      session = result.session;
      setStatus('');
      renderTask();
    } catch (error) {
      setStatus(error.message || 'Не удалось начать тренировку.', 'error');
    }
  }

  async function submitCurrentAnswer(event) {
    event.preventDefault();
    if (submitting || !session?.session_id) return;
    const selected = dom.practice.querySelector('input[name="skill-trainer-answer"]:checked');
    const textarea = dom.practice.querySelector('#skill-trainer-answer');
    const raw = selected ? selected.value : textarea?.value;
    if (!String(raw || '').trim()) {
      setStatus('Сначала введите ответ.', 'error');
      return;
    }
    const answer = session.current_task?.answer_type === 'code' ? { code: raw } : { value: raw };
    submitting = true;
    dom.saveState.textContent = 'Отправляем ответ…';
    const button = dom.practice.querySelector('button[type="submit"]');
    if (button) button.disabled = true;
    try {
      const result = await api(`${endpoints.sessions}/${encodeURIComponent(session.session_id)}/attempts`, {
        method: 'POST',
        body: JSON.stringify({ answer, idempotency_key: crypto.randomUUID?.() || `sandbox-attempt-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`, hints_used: 0 }),
      });
      session.latest_attempt = result.attempt;
      session.feedback = result.feedback;
      dom.saveState.textContent = 'Попытка сохранена';
      setStatus('');
      renderTask();
      await loadCatalog({ preserveSession: true });
    } catch (error) {
      if (button) button.disabled = false;
      dom.saveState.textContent = 'Не сохранено';
      setStatus(`${error.message || 'Ответ не сохранён.'} Отправьте его повторно после восстановления связи.`, 'error');
    } finally {
      submitting = false;
    }
  }

  async function advance() {
    if (!session?.session_id) return;
    setStatus('Загружаем следующее задание…');
    try {
      const result = await api(`${endpoints.sessions}/${encodeURIComponent(session.session_id)}/next`, { method: 'POST', body: '{}' });
      session = result.session;
      setStatus('');
      renderTask();
      await loadCatalog({ preserveSession: true });
    } catch (error) {
      setStatus(error.message || 'Не удалось открыть следующее задание.', 'error');
    }
  }

  function renderProgress() {
    if (!catalog) return;
    const summary = catalog.summary || {};
    const skills = catalog.skills || [];
    dom.progress.innerHTML = `
      <h2 class="sandbox-skill-section-title">Ваши результаты</h2>
      <p class="sandbox-skill-muted">Здесь показана статистика проверенных ответов. Она не является подтверждённой оценкой освоения навыка или рекомендацией Tutor Core.</p>
      <div class="sandbox-skill-metrics"><div class="sandbox-skill-metric"><strong>${Number(summary.attempts || 0)}</strong><span>попыток сохранено</span></div><div class="sandbox-skill-metric"><strong>${summary.attempts ? Math.round(100 * Number(summary.correct || 0) / Number(summary.attempts)) + '%' : '—'}</strong><span>верных ответов</span></div></div>
      <div class="sandbox-skill-list">${skills.length ? skills.map((skill) => `<div class="sandbox-skill-progress-row"><strong>${escapeHtml(skill.title)}</strong><span>${Number(skill.correct)}/${Number(skill.attempts)} верно${skill.accuracy_percent === null ? '' : ` · ${Number(skill.accuracy_percent)}%`}</span></div>`).join('') : '<div class="sandbox-skill-empty"><p class="sandbox-skill-muted">По проверенным навыкам пока нет статистики.</p></div>'}</div>`;
  }

  async function loadHistory() {
    dom.history.innerHTML = '<p class="sandbox-skill-muted">Загружаем историю…</p>';
    try {
      const result = await api(endpoints.history);
      const attempts = result.attempts || [];
      if (!attempts.length) {
        dom.history.innerHTML = '<div class="sandbox-skill-empty"><p class="sandbox-skill-muted">Сохранённых попыток пока нет.</p></div>';
        return;
      }
      dom.history.innerHTML = `<div class="sandbox-skill-history">${attempts.map((attempt) => {
        const date = attempt.created_at ? new Date(attempt.created_at).toLocaleString('ru-RU', { dateStyle: 'medium', timeStyle: 'short' }) : 'Дата неизвестна';
        return `<article><div><strong>${escapeHtml(attempt.skill_title)}</strong><br><span>${escapeHtml(date)} · задание ${Number(attempt.task_id)} · попытка ${Number(attempt.attempt_number)}</span><br><span>Ваш ответ: ${escapeHtml(attempt.submitted_answer).slice(0, 180)}</span></div><strong class="${attempt.is_correct ? 'is-correct' : 'is-incorrect'}">${attempt.is_correct ? 'Верно' : 'Ошибка'}</strong></article>`;
      }).join('')}</div>`;
    } catch (error) {
      dom.history.innerHTML = `<p class="sandbox-skill-muted">${escapeHtml(error.message || 'Не удалось загрузить историю.')}</p>`;
    }
  }

  root.querySelectorAll('[data-skill-tab]').forEach((button) => button.addEventListener('click', () => setTab(button.dataset.skillTab)));
  window.addEventListener('online', () => loadCatalog());
  root.addEventListener('focusin', () => { if (!catalog) loadCatalog(); }, { once: true });
  loadCatalog();
})();
