(function () {
  const root = document.querySelector('[data-skill-bindings-page]');
  if (!root || root.dataset.initialized === 'true') return;
  root.dataset.initialized = 'true';

  const selected = { skill: null, task: null };
  const csrf = root.querySelector('[data-csrf]').value;
  const status = root.querySelector('[data-status]');
  const submit = root.querySelector('[data-submit-binding]');

  function setStatus(message, type) {
    status.textContent = message;
    status.classList.toggle('is-error', type === 'error');
    status.classList.toggle('is-success', type === 'success');
  }

  function emptyMessage(container, message) {
    const paragraph = document.createElement('p');
    paragraph.className = 'skill-bindings-empty';
    paragraph.textContent = message;
    container.replaceChildren(paragraph);
  }

  async function requestJson(url, options) {
    const requestOptions = options || {};
    const response = await fetch(url, {
      ...requestOptions,
      credentials: 'same-origin',
      headers: { Accept: 'application/json', ...(requestOptions.headers || {}) },
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok || payload.success === false) {
      throw new Error(payload.error || 'Не удалось выполнить запрос. Попробуйте ещё раз.');
    }
    return payload;
  }

  function syncSelection() {
    root.querySelector('[data-skill-id]').value = selected.skill ? selected.skill.id : '';
    root.querySelector('[data-task-id]').value = selected.task ? selected.task.id : '';
    const skillLabel = root.querySelector('[data-selected-skill]');
    const taskLabel = root.querySelector('[data-selected-task]');
    skillLabel.textContent = selected.skill
      ? `Выбран навык: ${selected.skill.title} · ID ${selected.skill.id}`
      : 'Навык не выбран';
    taskLabel.textContent = selected.task
      ? `Выбрано задание: №${selected.task.task_number} · ID ${selected.task.id}`
      : 'Задание не выбрано';
    skillLabel.classList.toggle('is-selected', Boolean(selected.skill));
    taskLabel.classList.toggle('is-selected', Boolean(selected.task));
    submit.disabled = !(selected.skill && selected.task);
    if (!submit.disabled) setStatus('Проверьте пару и укажите источник соответствия.', '');
  }

  function choose(kind, item, row, button) {
    selected[kind === 'skills' ? 'skill' : 'task'] = item;
    root.querySelectorAll(`[data-results="${kind}"] .skill-bindings-result`).forEach((candidate) => {
      candidate.classList.remove('is-selected');
      const candidateButton = candidate.querySelector('button');
      if (candidateButton) candidateButton.setAttribute('aria-pressed', 'false');
    });
    row.classList.add('is-selected');
    button.setAttribute('aria-pressed', 'true');
    syncSelection();
  }

  function makeResult(item, kind) {
    const row = document.createElement('article');
    row.className = 'skill-bindings-result';
    const copy = document.createElement('div');
    copy.className = 'skill-bindings-result-copy';
    const title = document.createElement('h3');
    title.className = 'skill-bindings-result-title';
    const meta = document.createElement('p');
    meta.className = 'skill-bindings-result-meta';
    const button = document.createElement('button');
    button.className = 'bs-button bs-button-soft';
    button.type = 'button';
    button.textContent = 'Выбрать';
    button.setAttribute('aria-pressed', 'false');

    if (kind === 'skills') {
      title.textContent = item.title;
      meta.textContent = [item.subject, item.topic, `ID ${item.id}`].filter(Boolean).join(' · ');
      button.addEventListener('click', () => {
        choose(kind, item, row, button);
      });
    } else {
      title.textContent = `Задание №${item.task_number} · ID ${item.id}`;
      meta.textContent = [item.source_name, item.source_year, `Проверка: ${item.answer_type}`].filter(Boolean).join(' · ');
      if (item.content_text) {
        const preview = document.createElement('p');
        preview.className = 'skill-bindings-result-preview';
        preview.textContent = item.content_text;
        copy.append(title, meta, preview);
      } else {
        copy.append(title, meta);
      }
      button.addEventListener('click', () => {
        choose(kind, item, row, button);
      });
    }

    if (kind === 'skills') copy.append(title, meta);
    row.append(copy, button);
    return row;
  }

  async function search(kind, query) {
    const container = root.querySelector(`[data-results="${kind}"]`);
    emptyMessage(container, 'Ищем…');
    try {
      const payload = await requestJson(`/sandbox/api/admin/skill-bindings/catalog?kind=${kind}&q=${encodeURIComponent(query)}`);
      if (!payload.items.length) {
        emptyMessage(container, kind === 'skills'
          ? 'Активные навыки не найдены.'
          : 'Нет активных заданий с доступной штатной проверкой.');
        return;
      }
      container.replaceChildren(...payload.items.map((item) => makeResult(item, kind)));
    } catch (error) {
      emptyMessage(container, error.message);
    }
  }

  async function loadBindings() {
    const container = root.querySelector('[data-bindings-list]');
    emptyMessage(container, 'Загружаем связи…');
    try {
      const payload = await requestJson('/sandbox/api/admin/skill-bindings/catalog?kind=bindings');
      if (!payload.items.length) {
        emptyMessage(container, 'Связей пока нет. Опубликованные пары появятся здесь.');
        return;
      }
      const items = payload.items.map((item) => {
        const row = document.createElement('article');
        row.className = 'skill-bindings-binding';
        const details = document.createElement('div');
        const title = document.createElement('h3');
        title.textContent = `${item.skill_title} · задание №${item.task_number ?? '—'} (ID ${item.task_id})`;
        const source = document.createElement('p');
        source.textContent = `Основание: ${item.source_reference || 'не указано'}`;
        const badge = document.createElement('span');
        badge.className = `skill-bindings-binding-status${item.is_current ? '' : ' is-stale'}`;
        badge.textContent = item.is_current ? 'Доступно ученикам' : (item.is_active ? 'Требует повторной проверки' : 'Отключено');
        details.append(title, source, badge);
        row.append(details);
        if (item.is_active) {
          const deactivate = document.createElement('button');
          deactivate.className = 'bs-button bs-button-secondary';
          deactivate.type = 'button';
          deactivate.textContent = 'Отключить';
          deactivate.setAttribute('aria-label', `Отключить связь для ${item.skill_title}, задание ${item.task_id}`);
          deactivate.addEventListener('click', async () => {
            const ok = window.AdminUI
              ? await window.AdminUI.confirm({
                  title: 'Отключить связь',
                  message: 'Отключить эту пару? Она перестанет выдаваться в новых тренировках.',
                  confirmText: 'Отключить',
                  danger: true,
                })
              : (window.booConfirm ? await window.booConfirm({ title: 'Отключить связь', message: 'Отключить эту пару? Она перестанет выдаваться в новых тренировках.', confirmText: 'Отключить', danger: true }) : false);
            if (!ok) return;
            deactivate.disabled = true;
            try {
              await requestJson(`/sandbox/api/admin/skill-bindings/${item.id}/deactivate`, {
                method: 'POST',
                headers: { 'X-CSRFToken': csrf },
              });
              window.AdminUI?.toast?.('Связь отключена', 'success');
              await loadBindings();
            } catch (error) {
              deactivate.disabled = false;
              (window.AdminUI?.toast || window.booToast)?.(error.message, 'error');
            }
          });
          row.append(deactivate);
        }
        return row;
      });
      container.replaceChildren(...items);
    } catch (error) {
      emptyMessage(container, error.message);
    }
  }

  root.querySelectorAll('[data-search-form]').forEach((form) => {
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const kind = form.dataset.searchForm;
      const query = String(new FormData(form).get('q') || '').trim();
      if (query.length < 2) return;
      search(kind, query);
    });
  });

  root.querySelector('[data-binding-form]').addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!selected.skill || !selected.task) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    submit.disabled = true;
    setStatus('Сохраняем подтверждённую связь…', '');
    try {
      await requestJson('/sandbox/api/admin/skill-bindings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
        body: JSON.stringify({
          skill_id: selected.skill.id,
          task_id: selected.task.id,
          source_reference: data.get('source_reference'),
          feedback_text: data.get('feedback_text'),
        }),
      });
      setStatus('Связь подтверждена и опубликована.', 'success');
      form.querySelector('[name="source_reference"]').value = '';
      form.querySelector('[name="feedback_text"]').value = '';
      await loadBindings();
    } catch (error) {
      setStatus(error.message, 'error');
    } finally {
      submit.disabled = !(selected.skill && selected.task);
    }
  });

  root.querySelector('[data-refresh-bindings]').addEventListener('click', loadBindings);
  loadBindings();
}());
