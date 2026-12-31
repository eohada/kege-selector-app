/*! BooStudy Live — единый клиентский слой реального времени, тостов и плавных действий */
(function (window, document) {
  'use strict';

  if (window.BooLive && window.BooLive.__initialized) {
    return;
  }

  const MAX_TOASTS = 3;
  const DEDUPE_LIMIT = 240;
  const DEFAULT_TOAST_MS = 4800;

  let boot = null;
  let socket = null;
  let bc = null;
  let offlinePillEl = null;
  let offlineTimer = null;
  let toastStackEl = null;
  let tokenRefreshTimer = null;
  let wasConnectedOnce = false;
  let currentToken = null;
  let isConnected = false;
  let forceLogoutInProgress = false;

  const listeners = new Map(); // pattern -> Set<fn>
  const seenIds = [];
  const seenSet = new Set();

  function readBootConfig() {
    if (boot) return boot;
    try {
      const el = document.getElementById('boo-live-boot');
      if (el && el.textContent) {
        boot = JSON.parse(el.textContent);
        if (boot && boot.token) {
          currentToken = boot.token;
        }
      }
    } catch (_) {
      boot = null;
    }
    return boot;
  }

  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') || '' : '';
  }

  function getEnv() {
    const cfg = readBootConfig();
    return (cfg && cfg.env) || 'prod';
  }

  function getUserId() {
    const cfg = readBootConfig();
    return cfg && cfg.user_id ? Number(cfg.user_id) : 0;
  }

  function getRole() {
    const cfg = readBootConfig();
    return (cfg && cfg.role) || '';
  }

  function isSelfEvent(evt) {
    const uid = getUserId();
    return !!(uid && evt && evt.actor_id && Number(evt.actor_id) === uid);
  }

  function markSeen(id) {
    if (!id) return true;
    if (seenSet.has(id)) return false;
    seenSet.add(id);
    seenIds.push(id);
    if (seenIds.length > DEDUPE_LIMIT) {
      const old = seenIds.shift();
      if (old) seenSet.delete(old);
    }
    return true;
  }

  function patternMatches(pattern, eventType) {
    if (pattern === '*' || pattern === eventType) return true;
    if (pattern.endsWith('.*')) {
      const prefix = pattern.slice(0, -1);
      return eventType.startsWith(prefix);
    }
    return false;
  }

  function emitLocal(eventType, evt) {
    listeners.forEach((set, pattern) => {
      if (!patternMatches(pattern, eventType)) return;
      set.forEach((fn) => {
        try {
          fn(evt);
        } catch (err) {
          if (window.console && console.warn) {
            console.warn('[BooLive] listener error for', eventType, err);
          }
        }
      });
    });
  }

  function handleIncomingEvent(evt, fromBroadcast) {
    if (!evt || typeof evt !== 'object' || !evt.type) return;
    if (evt.env && evt.env !== getEnv()) return;
    if (evt.id && !markSeen(evt.id)) return;

    if (!fromBroadcast && bc) {
      try {
        bc.postMessage({ kind: 'live_event', event: evt });
      } catch (_) {}
    }

    // Встроенная обработка уведомлений и баланса
    try {
      handleBuiltinSideEffects(evt);
    } catch (_) {}

    emitLocal(evt.type, evt);
  }

  function formatRuDateShort(iso) {
    if (!iso) return '';
    try {
      const d = new Date(iso);
      if (isNaN(d.getTime())) return '';
      const tzMeta = document.querySelector('meta[name="user-timezone-effective"]');
      const tz =
        (window.BooTimezone && typeof window.BooTimezone.getViewerTz === 'function' && window.BooTimezone.getViewerTz()) ||
        (tzMeta && tzMeta.getAttribute('content')) ||
        'Europe/Moscow';
      return new Intl.DateTimeFormat('ru-RU', {
        timeZone: tz,
        day: 'numeric',
        month: 'short',
        hour: '2-digit',
        minute: '2-digit',
      }).format(d);
    } catch (_) {
      return '';
    }
  }

  function triggerForceLogout(opts) {
    if (forceLogoutInProgress) return;
    forceLogoutInProgress = true;
    const cfg = opts || {};
    const msg = String(cfg.message || 'Доступ к аккаунту приостановлен').trim();
    const reason = String(cfg.reason || 'banned').trim();
    if (!cfg.fromBroadcast && bc) {
      try {
        bc.postMessage({ kind: 'force_logout', message: msg, reason, ts: Date.now() });
      } catch (_) {}
    }
    try {
      if (tokenRefreshTimer) clearTimeout(tokenRefreshTimer);
      tokenRefreshTimer = null;
      if (socket) {
        socket.io && (socket.io.opts.reconnection = false);
        socket.disconnect();
      }
    } catch (_) {}
    isConnected = false;
    try {
      showOfflinePill(false);
      // Аккуратный баннер поверх страницы + тост
      if (document.body && !document.getElementById('boo-live-force-logout-banner')) {
        const banner = document.createElement('div');
        banner.id = 'boo-live-force-logout-banner';
        banner.className = 'boo-live-force-logout-banner';
        banner.setAttribute('role', 'alert');
        banner.textContent = msg + ' — переходим на страницу входа…';
        document.body.appendChild(banner);
        requestAnimationFrame(() => banner.classList.add('is-visible'));
      }
      toast({ title: msg, body: 'Вы будете перенаправлены на страницу входа.', kind: 'error', duration: 2500 });
    } catch (_) {}
    emitLocal('auth.force_logout', { reason, message: msg });
    const target = '/login?reason=' + encodeURIComponent(reason);
    setTimeout(() => {
      window.location.replace(target);
    }, 800);
  }

  function handleBuiltinSideEffects(evt) {
    const type = evt.type;
    const payload = evt.payload || {};
    const self = isSelfEvent(evt);

    // 0. Мгновенный бан / отзыв сессии и смена роли (Stage 4: v3.40.0)
    if (type === 'auth.force_logout') {
      triggerForceLogout({ reason: payload.reason || 'banned', message: payload.message || 'Доступ к аккаунту приостановлен' });
      return;
    }

    if (type === 'auth.role_changed') {
      toast({
        title: payload.message || 'Права доступа обновлены',
        body: payload.new_role ? `Новая роль: ${payload.new_role}` : 'Обновляем интерфейс…',
        kind: 'info',
        duration: 3200,
      });
      fetchFreshToken()
        .then((fresh) => {
          if (fresh && socket && socket.connected) {
            socket.emit('live:refresh_token', { token: fresh.token });
          }
        })
        .catch(() => {});
      return;
    }

    // 0b. Тосты QA Center (не-актору, без спама на обычных страницах — показываем только если открыт /admin/testers или /qa)
    if (!self && type.startsWith('qa.')) {
      const onQaPage = window.location.pathname.startsWith('/admin/testers') || window.location.pathname.startsWith('/qa');
      if (type === 'qa.bug_created') {
        toast({
          title: `Новый баг #${payload.bug_id || ''}`,
          body: `${payload.severity ? '[' + payload.severity + '] ' : ''}${payload.title || ''}`.slice(0, 140),
          kind: 'warning',
          href: onQaPage ? null : '/admin/testers?tab=dev',
        });
      } else if (type === 'qa.block_created') {
        toast({
          title: 'Зафиксирован BLOCK в прогоне',
          body: payload.test_case_title || payload.reason || '',
          kind: 'error',
          href: onQaPage ? null : '/admin/testers?tab=dev',
        });
      } else if (type === 'qa.bug_updated') {
        if (payload.status === 'RETEST') {
          toast({
            title: `На ретест: баг #${payload.bug_id || ''}`,
            body: payload.fix_note || payload.title || 'Готово к проверке',
            kind: 'info',
            href: onQaPage ? null : '/admin/testers?tab=retest',
          });
        } else if (payload.status === 'VERIFIED') {
          toast({
            title: `Фикс подтверждён: #${payload.bug_id || ''}`,
            body: payload.title || '',
            kind: 'success',
            href: onQaPage ? null : '/admin/testers?tab=dev',
          });
        } else if (payload.status === 'REOPENED') {
          toast({
            title: `Возвращено в доработку: #${payload.bug_id || ''}`,
            body: payload.title || '',
            kind: 'warning',
            href: onQaPage ? null : '/admin/testers?tab=dev',
          });
        }
      } else if (type === 'qa.block_updated' && payload.verdict === 'PENDING') {
        toast({
          title: `Блок снят и отправлен на ретест`,
          body: payload.fix_note || '',
          kind: 'info',
          href: onQaPage ? null : '/admin/testers?tab=retest',
        });
      }
      return;
    }

    // 0c. Деликатные тосты Админки (только на страницах /admin/* и строго не-актору)
    if (!self && type.startsWith('admin.')) {
      if (!window.location.pathname.startsWith('/admin/')) return;
      if (type === 'admin.user_banned') {
        toast({ title: 'Пользователь заблокирован', body: payload.username ? `@${payload.username}` : '', kind: 'warning' });
      } else if (type === 'admin.user_created') {
        toast({ title: 'Создан пользователь', body: payload.username ? `@${payload.username}` : '', kind: 'success' });
      } else if (type === 'admin.application_updated') {
        toast({
          title: payload.decision === 'approved' ? 'Заявка одобрена' : 'Заявка отклонена',
          body: payload.username ? `@${payload.username}` : '',
          kind: payload.decision === 'approved' ? 'success' : 'info',
        });
      } else if (type === 'admin.maintenance_toggled') {
        toast({
          title: payload.is_enabled ? 'Режим техработ включён' : 'Режим техработ выключен',
          body: '',
          kind: payload.is_enabled ? 'warning' : 'success',
        });
      }
      return;
    }

    // 1. Обновление счётчика уведомлений (колокольчик)
    if (type === 'notification.created') {
      document.querySelectorAll('[data-boo-live-notif-badge], .notif-badge, .notification-badge').forEach((el) => {
        const cur = parseInt((el.textContent || '0').replace(/\D+/g, ''), 10) || 0;
        const next = cur + 1;
        el.textContent = next > 99 ? '99+' : String(next);
        el.classList.remove('hidden', 'd-none');
        el.style.display = '';
        pulseEl(el, 'success');
      });
      // Не дублируем тост для событий расписания/баланса/работ — для них уже пришёл специализированный живой тост
      const kind = String(payload.kind || '').toLowerCase();
      const dedupedKinds = new Set([
        'lesson_scheduled',
        'lesson_rescheduled',
        'lesson_cancelled',
        'lesson_balance_changed',
        'balance_changed',
        'lesson_comment',
        'family_learning_comment',
      ]);
      const isWorkKind =
        dedupedKinds.has(kind) ||
        kind.startsWith('homework_') ||
        kind.startsWith('assignment_') ||
        kind.startsWith('submission_') ||
        kind.startsWith('material_') ||
        kind.startsWith('file_') ||
        kind.startsWith('theory_');
      if (!self && !isWorkKind) {
        toast({
          title: payload.title || 'Новое уведомление',
          body: payload.body || '',
          kind: 'info',
          href: payload.link_url || null,
        });
      }
      return;
    }

    // 2. Автоматическое обновление баланса уроков на любых страницах
    if (type === 'balance.updated') {
      const sid = String(payload.student_id || '');
      const suid = String(payload.student_user_id || '');
      const afterVal = payload.after;
      if (afterVal !== undefined && afterVal !== null) {
        document.querySelectorAll('[data-boo-balance-student-id], [data-boo-balance-user-id]').forEach((el) => {
          const matchS = sid && el.getAttribute('data-boo-balance-student-id') === sid;
          const matchU = suid && el.getAttribute('data-boo-balance-user-id') === suid;
          if (!matchS && !matchU) return;
          el.textContent = String(afterVal);
          pulseEl(el, Number(payload.delta || 0) >= 0 ? 'success' : 'accent');
        });
      }
      if (!self && getRole() !== 'admin') {
        const delta = Number(payload.delta || 0);
        const sign = delta > 0 ? `+${delta}` : String(delta);
        toast({
          title: 'Баланс уроков обновлён',
          body: `Осталось: ${afterVal} (${sign})`,
          kind: delta >= 0 ? 'success' : 'info',
          href: '/schedule',
        });
      }
      return;
    }

    // 3. Деликатные тосты для расписания только для ДРУГОЙ роли/пользователя (без двойного спама актору)
    if (!self && type.startsWith('schedule.')) {
      const topic = payload.topic || 'Урок';
      const when = formatRuDateShort(payload.lesson_date);
      const isSchedulePage = window.location.pathname.startsWith('/schedule');
      const href = isSchedulePage ? null : '/schedule';
      if (type === 'schedule.lesson_created') {
        toast({
          title: `Добавлен урок: ${topic}`,
          body: when ? when : (payload.teacher_name || ''),
          kind: 'success',
          href,
        });
      } else if (type === 'schedule.lesson_updated') {
        toast({
          title: `Обновлён урок: ${topic}`,
          body: when ? `Новое время: ${when}` : 'Детали урока изменились',
          kind: 'info',
          href,
        });
      } else if (type === 'schedule.lesson_status_changed') {
        const statusMap = {
          planned: 'Запланирован',
          in_progress: 'Идёт сейчас',
          completed: 'Проведён',
          cancelled: 'Отменён',
        };
        const stLabel = statusMap[payload.status] || payload.status || 'Обновлён';
        toast({
          title: `${topic}: ${stLabel}`,
          body: when || '',
          kind: payload.status === 'cancelled' ? 'warning' : (payload.status === 'completed' ? 'success' : 'info'),
          href,
        });
      } else if (type === 'schedule.lesson_deleted') {
        toast({
          title: `Урок удалён: ${topic}`,
          body: when || '',
          kind: 'warning',
          href,
        });
      }
      return;
    }

    // 4. Живые тосты для контура работ (Stage 2: v3.38.0) — строго не-актору и 1 тост на событие
    if (!self && (type.startsWith('assignment.') || type.startsWith('submission.'))) {
      const role = getRole();
      const title = payload.assignment_title || payload.title || 'Работа';
      const subId = payload.submission_id;
      const isTeacher = ['tutor', 'teacher', 'creator', 'admin', 'chief_admin'].includes(role);
      const isParent = role === 'parent';
      const subHref = subId
        ? (isTeacher ? `/submissions/${subId}/grade` : `/submissions/${subId}`)
        : (isTeacher ? '/assignments' : (isParent ? '/parents/dashboard' : '/submissions'));

      if (type === 'assignment.assigned') {
        toast({
          title: `Новая работа: ${title}`,
          body: payload.deadline ? `Срок: ${formatRuDateShort(payload.deadline)}` : 'Добавлена в список заданий',
          kind: 'info',
          href: isParent ? '/parents/dashboard' : (isTeacher ? '/assignments' : '/submissions'),
        });
      } else if (type === 'assignment.created') {
        // Не дублируем тост: рядом приходит адресное assignment.assigned
        return;
      } else if (type === 'assignment.updated') {
        toast({
          title: `Обновлена работа: ${title}`,
          body: payload.deadline ? `Актуальный срок: ${formatRuDateShort(payload.deadline)}` : 'Параметры работы изменены',
          kind: 'info',
          href: subHref,
        });
      } else if (type === 'assignment.archived' || type === 'assignment.deleted') {
        toast({
          title: type === 'assignment.archived' ? `Работа в архиве: ${title}` : `Работа отозвана: ${title}`,
          body: '',
          kind: 'warning',
          href: isTeacher ? '/assignments' : (isParent ? '/parents/dashboard' : '/submissions'),
        });
      } else if (type === 'submission.started' && isTeacher) {
        toast({
          title: 'Ученик приступил к работе',
          body: `${payload.student_name ? payload.student_name + ' · ' : ''}${title}`,
          kind: 'info',
          href: subHref,
        });
      } else if ((type === 'submission.submitted' || type === 'submission.resubmitted') && isTeacher) {
        toast({
          title: type === 'submission.resubmitted' ? 'Работа пересдана на проверку' : 'Сдана работа на проверку',
          body: `${payload.student_name ? payload.student_name + ' · ' : ''}${title}`,
          kind: 'success',
          href: subHref,
        });
      } else if (type === 'submission.returned') {
        toast({
          title: `Возвращена на доработку: ${title}`,
          body: payload.teacher_feedback || 'Можно внести правки и сдать повторно',
          kind: 'warning',
          href: subHref,
        });
      } else if (type === 'submission.graded') {
        const hasScore = payload.total_score !== null && payload.total_score !== undefined;
        const scoreText = hasScore && payload.max_score ? `${payload.total_score}/${payload.max_score}` : (hasScore ? String(payload.total_score) : '');
        toast({
          title: `Проверено: ${title}`,
          body: scoreText ? `Итог: ${scoreText}` : (payload.teacher_feedback || 'Результаты доступны'),
          kind: 'success',
          href: subHref,
        });
      } else if (type === 'submission.comment_added') {
        toast({
          title: payload.is_family ? 'Комментарий для семьи' : 'Новый комментарий к работе',
          body: `${payload.author_name ? payload.author_name + ': ' : ''}${payload.text_preview || ''}`.slice(0, 140),
          kind: 'info',
          href: payload.is_family
            ? (isParent ? '/parents/dashboard' : `/family/learning-comments${payload.student_id ? '?student_id=' + payload.student_id : ''}`)
            : subHref,
        });
      }
      return;
    }

    // 5. Живые тосты Этапа 3 (v3.39.0): файлы, теория, семья, ученики — строго 1 светлый тост не-актору
    if (!self && type.startsWith('file.')) {
      const title = payload.title || 'Материал';
      const role = getRole();
      const isParent = role === 'parent';
      if (type === 'file.shared_to_student' || (type === 'file.uploaded' && payload.is_visible_to_students)) {
        toast({
          title: type === 'file.shared_to_student' ? 'Вам открыт новый файл' : 'Добавлен новый материал',
          body: title,
          kind: 'success',
          href: isParent ? '/parents/dashboard' : '/library',
        });
      } else if (type === 'file.updated' && payload.is_visible_to_students) {
        toast({
          title: 'Обновлён материал',
          body: title,
          kind: 'info',
          href: isParent ? '/parents/dashboard' : '/library',
        });
      }
      return;
    }

    if (!self && type.startsWith('theory.')) {
      const title = payload.title || 'Курс теории';
      const role = getRole();
      const isStudent = role === 'student';
      if (type === 'theory.access_changed') {
        const opened = payload.is_active !== false && payload.status !== 'none' && payload.can_view !== false;
        toast({
          title: opened ? 'Открыт доступ к теории' : 'Доступ к теории обновлён',
          body: title,
          kind: opened ? 'success' : 'info',
          href: isStudent ? '/theory' : null,
        });
      } else if (type === 'theory.course_updated' && payload.is_active === true) {
        toast({
          title: 'Обновлён курс теории',
          body: title,
          kind: 'info',
          href: isStudent ? '/theory' : null,
        });
      }
      return;
    }

    if (!self && type.startsWith('family.')) {
      if (type === 'family.tie_created') {
        toast({
          title: 'Обновлена семейная связка',
          body: payload.student_name ? `Привязан профиль: ${payload.student_name}` : 'Добавлена связь с семьёй',
          kind: 'success',
          href: getRole() === 'parent' ? '/parents/dashboard' : '/workspace/profile',
        });
      } else if (type === 'family.tie_removed') {
        toast({
          title: 'Семейная связка снята',
          body: payload.student_name || '',
          kind: 'warning',
          href: getRole() === 'parent' ? '/parents/dashboard' : '/workspace/profile',
        });
      }
      return;
    }
  }

  function ensureToastStack() {
    if (toastStackEl && document.body && document.body.contains(toastStackEl)) {
      return toastStackEl;
    }
    toastStackEl = document.createElement('div');
    toastStackEl.className = 'boo-live-toast-stack';
    toastStackEl.setAttribute('aria-live', 'polite');
    toastStackEl.setAttribute('aria-atomic', 'false');
    (document.body || document.documentElement).appendChild(toastStackEl);
    return toastStackEl;
  }

  function iconSvgForKind(kind) {
    if (kind === 'success') {
      return '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>';
    }
    if (kind === 'warning') {
      return '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 9v4"/><path d="M12 17h.01"/><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/></svg>';
    }
    if (kind === 'error') {
      return '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/></svg>';
    }
    return '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>';
  }

  const recentToastKeys = new Map();
  function toast(opts) {
    if (!opts) return null;
    const cfg = typeof opts === 'string' ? { title: opts } : opts;
    const title = String(cfg.title || '').trim();
    const body = String(cfg.body || '').trim();
    if (!title && !body) return null;

    const dedupeKey = `${title}|${body}`;
    const nowTs = Date.now();
    const prevTs = recentToastKeys.get(dedupeKey);
    if (prevTs && nowTs - prevTs < 2500) {
      return null;
    }
    recentToastKeys.set(dedupeKey, nowTs);
    if (recentToastKeys.size > 40) {
      for (const [k, ts] of recentToastKeys) {
        if (nowTs - ts > 5000) recentToastKeys.delete(k);
      }
    }

    const kind = cfg.kind || 'info';
    const duration = typeof cfg.duration === 'number' ? cfg.duration : DEFAULT_TOAST_MS;
    const stack = ensureToastStack();

    while (stack.children.length >= MAX_TOASTS) {
      stack.firstElementChild.remove();
    }

    const el = document.createElement('div');
    el.className = 'boo-live-toast' + (cfg.href ? ' is-clickable' : '');
    el.setAttribute('data-kind', kind);
    el.setAttribute('role', kind === 'error' ? 'alert' : 'status');

    const iconWrap = document.createElement('div');
    iconWrap.className = 'boo-live-toast-icon';
    iconWrap.innerHTML = iconSvgForKind(kind);

    const content = document.createElement('div');
    content.className = 'boo-live-toast-content';
    if (title) {
      const tEl = document.createElement('div');
      tEl.className = 'boo-live-toast-title';
      tEl.textContent = title;
      content.appendChild(tEl);
    }
    if (body) {
      const bEl = document.createElement('div');
      bEl.className = 'boo-live-toast-body';
      bEl.textContent = body;
      content.appendChild(bEl);
    }

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'boo-live-toast-close';
    closeBtn.setAttribute('aria-label', 'Закрыть уведомление');
    closeBtn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>';

    let closed = false;
    let timer = null;
    function dismiss() {
      if (closed) return;
      closed = true;
      if (timer) clearTimeout(timer);
      el.classList.remove('is-visible');
      el.classList.add('is-leaving');
      setTimeout(() => el.remove(), 220);
    }

    closeBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      dismiss();
    });

    if (cfg.href) {
      el.addEventListener('click', () => {
        dismiss();
        window.location.href = cfg.href;
      });
    } else if (typeof cfg.onClick === 'function') {
      el.classList.add('is-clickable');
      el.addEventListener('click', () => {
        dismiss();
        cfg.onClick();
      });
    }

    el.appendChild(iconWrap);
    el.appendChild(content);
    el.appendChild(closeBtn);

    if (duration > 0) {
      const bar = document.createElement('div');
      bar.className = 'boo-live-toast-progress';
      bar.style.animationDuration = `${duration}ms`;
      el.appendChild(bar);
      timer = setTimeout(dismiss, duration);
    }

    stack.appendChild(el);
    requestAnimationFrame(() => el.classList.add('is-visible'));
    emitLocal('toast', { title, body, kind });
    return { dismiss, el };
  }

  function showOfflinePill(show) {
    if (!show) {
      if (offlineTimer) {
        clearTimeout(offlineTimer);
        offlineTimer = null;
      }
      if (offlinePillEl) {
        offlinePillEl.classList.remove('is-visible');
      }
      return;
    }
    if (offlineTimer) return;
    offlineTimer = setTimeout(() => {
      if (isConnected) return;
      if (!offlinePillEl) {
        offlinePillEl = document.createElement('div');
        offlinePillEl.className = 'boo-live-offline-pill';
        offlinePillEl.setAttribute('role', 'status');
        offlinePillEl.innerHTML = '<span class="boo-live-offline-dot" aria-hidden="true"></span><span>Восстанавливаем связь…</span>';
        (document.body || document.documentElement).appendChild(offlinePillEl);
      }
      requestAnimationFrame(() => offlinePillEl.classList.add('is-visible'));
    }, 1800);
  }

  function pulseEl(el, variant) {
    if (!el || !el.classList) return;
    const cls = variant === 'success' ? 'boo-live-pulse-success' : 'boo-live-pulse';
    el.classList.remove('boo-live-pulse', 'boo-live-pulse-success');
    void el.offsetWidth;
    el.classList.add(cls);
    setTimeout(() => el.classList.remove(cls), 1300);
  }

  function enterEl(el) {
    if (!el || !el.classList) return;
    el.classList.add('boo-live-enter');
    setTimeout(() => el.classList.remove('boo-live-enter'), 450);
  }

  function exitEl(el, onDone) {
    if (!el || !el.classList) {
      if (typeof onDone === 'function') onDone();
      return;
    }
    el.classList.add('boo-live-exit');
    setTimeout(() => {
      if (typeof onDone === 'function') onDone();
      else el.remove();
    }, 280);
  }

  async function action(url, options) {
    const opts = options || {};
    const btn = opts.button || null;
    if (btn && btn.dataset && btn.dataset.booBusy === '1') {
      return { ok: false, skipped: true };
    }
    if (btn) {
      btn.dataset.booBusy = '1';
      btn.disabled = true;
      btn.classList.add('boo-btn-busy');
    }
    const headers = Object.assign(
      {
        Accept: 'application/json',
        'X-Requested-With': 'XMLHttpRequest',
        'X-CSRFToken': getCsrfToken(),
      },
      opts.headers || {}
    );
    const fetchOpts = {
      method: opts.method || 'POST',
      credentials: 'same-origin',
      headers,
    };
    if (opts.body !== undefined) {
      if (opts.body instanceof FormData) {
        fetchOpts.body = opts.body;
      } else {
        headers['Content-Type'] = 'application/json';
        fetchOpts.body = typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body);
      }
    }
    try {
      const resp = await fetch(url, fetchOpts);
      const isJson = (resp.headers.get('content-type') || '').includes('application/json');
      const data = isJson ? await resp.json() : await resp.text();
      if (!resp.ok || (isJson && data && data.success === false) || (isJson && data && data.ok === false)) {
        const msg =
          (isJson && data && (data.error || data.message)) ||
          opts.errorMessage ||
          `Не удалось выполнить действие (${resp.status})`;
        if (typeof opts.onRollback === 'function') opts.onRollback(data, resp);
        if (opts.silentError !== true) {
          toast({ title: 'Ошибка', body: String(msg), kind: 'error' });
        }
        return { ok: false, status: resp.status, data, error: String(msg) };
      }
      if (opts.successMessage) {
        toast({ title: opts.successMessage, kind: 'success' });
      }
      return { ok: true, status: resp.status, data };
    } catch (err) {
      if (typeof opts.onRollback === 'function') opts.onRollback(null, null);
      const msg = opts.errorMessage || 'Нет связи с сервером. Попробуйте ещё раз.';
      if (opts.silentError !== true) {
        toast({ title: 'Ошибка сети', body: msg, kind: 'error' });
      }
      return { ok: false, status: 0, error: msg };
    } finally {
      if (btn) {
        delete btn.dataset.booBusy;
        btn.disabled = false;
        btn.classList.remove('boo-btn-busy');
      }
    }
  }

  async function fetchFreshToken() {
    const resp = await fetch('/api/live/token', {
      credentials: 'same-origin',
      headers: { Accept: 'application/json', 'Cache-Control': 'no-cache' },
    });
    if (!resp.ok) return null;
    const data = await resp.json();
    if (data && data.ok && data.token) {
      currentToken = data.token;
      boot = Object.assign(boot || {}, {
        env: data.env,
        user_id: data.user_id,
        role: data.role,
        is_impersonating: data.is_impersonating,
        token: data.token,
      });
      return data;
    }
    return null;
  }

  function scheduleTokenRefresh(ttlSeconds) {
    if (tokenRefreshTimer) clearTimeout(tokenRefreshTimer);
    const ms = Math.max(60000, ((Number(ttlSeconds) || 900) - 90) * 1000);
    tokenRefreshTimer = setTimeout(async () => {
      try {
        const data = await fetchFreshToken();
        if (data && socket && socket.connected) {
          socket.emit('live:refresh_token', { token: data.token });
        }
        if (data) scheduleTokenRefresh(data.ttl_seconds);
      } catch (_) {}
    }, ms);
  }

  function setupBroadcastChannel() {
    if (typeof window.BroadcastChannel !== 'function') return;
    const uid = getUserId();
    if (!uid) return;
    const chName = `boostudy_live_${getEnv()}_${uid}`;
    try {
      bc = new BroadcastChannel(chName);
      bc.onmessage = (msg) => {
        const data = msg && msg.data;
        if (!data || typeof data !== 'object') return;
        if (data.kind === 'live_event' && data.event) {
          handleIncomingEvent(data.event, true);
        } else if (data.kind === 'impersonation_changed') {
          emitLocal('auth.impersonation_changed', data);
          window.location.reload();
        } else if (data.kind === 'logout') {
          window.location.href = '/login';
        } else if (data.kind === 'force_logout') {
          triggerForceLogout({ fromBroadcast: true, reason: data.reason, message: data.message });
        }
      };
    } catch (_) {
      bc = null;
    }
  }

  function loadSocketIoClientPromise() {
    if (typeof window.io === 'function') {
      return Promise.resolve();
    }
    return new Promise((resolve) => {
      const existing = document.querySelector('script[data-boo-live-sio="1"]');
      if (existing) {
        existing.addEventListener('load', () => resolve(), { once: true });
        existing.addEventListener('error', () => resolve(), { once: true });
        return;
      }
      const s = document.createElement('script');
      s.src = '/static/js/socket.io.min.js?v=4.7.2';
      s.async = true;
      s.dataset.booLiveSio = '1';
      s.onload = () => resolve();
      s.onerror = () => resolve();
      (document.head || document.documentElement).appendChild(s);
    });
  }

  function connect() {
    const cfg = readBootConfig();
    if (!cfg || !cfg.user_id) return;

    setupBroadcastChannel();

    const tokenPromise = currentToken
      ? Promise.resolve({ token: currentToken })
      : fetchFreshToken().catch(() => null);

    Promise.all([loadSocketIoClientPromise(), tokenPromise]).then(([, fresh]) => {
      if (typeof window.io !== 'function') return;
      if (!currentToken && !fresh) return;

      socket = window.io('/live', {
        path: '/socket.io',
        transports: ['websocket', 'polling'],
        timeout: 4000,
        reconnection: true,
        reconnectionDelay: 1000,
        reconnectionDelayMax: 15000,
        randomizationFactor: 0.4,
        auth: (cb) => cb({ token: currentToken }),
      });

      socket.on('connect', () => {
        isConnected = true;
        showOfflinePill(false);
        if (wasConnectedOnce) {
          emitLocal('reconnect', { env: getEnv(), ts: Date.now() });
        }
        wasConnectedOnce = true;
      });

      socket.on('live:ready', (meta) => {
        isConnected = true;
        showOfflinePill(false);
        emitLocal('ready', meta || {});
      });

      socket.on('live:event', (evt) => {
        handleIncomingEvent(evt, false);
      });

      socket.on('disconnect', () => {
        if (forceLogoutInProgress) return;
        isConnected = false;
        showOfflinePill(true);
      });

      socket.on('connect_error', async () => {
        if (forceLogoutInProgress) return;
        isConnected = false;
        showOfflinePill(true);
        // Токен мог истечь — тихо обновим перед следующим переподключением
        try {
          const freshTok = await fetchFreshToken();
          if (freshTok) currentToken = freshTok.token;
        } catch (_) {}
      });

      scheduleTokenRefresh(900);
    });
  }

  async function notifyImpersonationChanged() {
    try {
      const fresh = await fetchFreshToken();
      if (fresh && socket && socket.connected) {
        socket.emit('live:refresh_token', { token: fresh.token });
      }
      if (bc) bc.postMessage({ kind: 'impersonation_changed', ts: Date.now() });
    } catch (_) {}
  }

  function notifyLogout() {
    try {
      if (bc) bc.postMessage({ kind: 'logout', ts: Date.now() });
    } catch (_) {}
  }

  function confirmDialog(opts) {
    const cfg = typeof opts === 'string' ? { message: opts } : (opts || {});
    return new Promise((resolve) => {
      const backdrop = document.createElement('div');
      backdrop.className = 'boo-live-confirm-backdrop';
      backdrop.setAttribute('role', 'dialog');
      backdrop.setAttribute('aria-modal', 'true');

      const card = document.createElement('div');
      card.className = 'boo-live-confirm-card';

      const title = document.createElement('h3');
      title.className = 'boo-live-confirm-title';
      title.textContent = cfg.title || 'Подтвердите действие';

      const msg = document.createElement('p');
      msg.className = 'boo-live-confirm-message';
      msg.textContent = cfg.message || '';

      const actions = document.createElement('div');
      actions.className = 'boo-live-confirm-actions';

      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'boo-live-confirm-btn';
      cancelBtn.textContent = cfg.cancelText || 'Отмена';

      const okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'boo-live-confirm-btn ' + (cfg.danger ? 'is-danger' : 'is-primary');
      okBtn.textContent = cfg.confirmText || 'Подтвердить';

      let settled = false;
      function close(result) {
        if (settled) return;
        settled = true;
        document.removeEventListener('keydown', onKey);
        backdrop.classList.remove('is-visible');
        setTimeout(() => backdrop.remove(), 170);
        resolve(result);
      }
      function onKey(e) {
        if (e.key === 'Escape') close(false);
        else if (e.key === 'Enter') close(true);
      }
      cancelBtn.addEventListener('click', () => close(false));
      okBtn.addEventListener('click', () => close(true));
      backdrop.addEventListener('click', (e) => {
        if (e.target === backdrop) close(false);
      });
      document.addEventListener('keydown', onKey);

      actions.appendChild(cancelBtn);
      actions.appendChild(okBtn);
      card.appendChild(title);
      card.appendChild(msg);
      card.appendChild(actions);
      backdrop.appendChild(card);
      (document.body || document.documentElement).appendChild(backdrop);
      requestAnimationFrame(() => {
        backdrop.classList.add('is-visible');
        okBtn.focus({ preventScroll: true });
      });
    });
  }

  function promptDialog(opts) {
    const cfg = typeof opts === 'string' ? { message: opts } : (opts || {});
    return new Promise((resolve) => {
      const backdrop = document.createElement('div');
      backdrop.className = 'boo-live-confirm-backdrop';
      backdrop.setAttribute('role', 'dialog');
      backdrop.setAttribute('aria-modal', 'true');

      const card = document.createElement('div');
      card.className = 'boo-live-confirm-card';

      const title = document.createElement('h3');
      title.className = 'boo-live-confirm-title';
      title.textContent = cfg.title || 'Введите значение';

      const msg = document.createElement('p');
      msg.className = 'boo-live-confirm-message';
      msg.textContent = cfg.message || '';

      const input = document.createElement('input');
      input.type = 'text';
      input.value = cfg.defaultValue || '';
      input.placeholder = cfg.placeholder || '';
      input.style.cssText = 'width:100%;box-sizing:border-box;padding:10px 12px;margin:0 0 14px;border-radius:10px;border:1px solid #cbd5e1;font:inherit;font-size:14px;outline:none;';

      const actions = document.createElement('div');
      actions.className = 'boo-live-confirm-actions';

      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'boo-live-confirm-btn';
      cancelBtn.textContent = cfg.cancelText || 'Отмена';

      const okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'boo-live-confirm-btn is-primary';
      okBtn.textContent = cfg.confirmText || 'OK';

      let settled = false;
      function close(result) {
        if (settled) return;
        settled = true;
        document.removeEventListener('keydown', onKey);
        backdrop.classList.remove('is-visible');
        setTimeout(() => backdrop.remove(), 170);
        resolve(result);
      }
      function onKey(e) {
        if (e.key === 'Escape') close(null);
        else if (e.key === 'Enter') close(input.value);
      }
      cancelBtn.addEventListener('click', () => close(null));
      okBtn.addEventListener('click', () => close(input.value));
      backdrop.addEventListener('click', (e) => { if (e.target === backdrop) close(null); });
      document.addEventListener('keydown', onKey);

      actions.appendChild(cancelBtn);
      actions.appendChild(okBtn);
      card.appendChild(title);
      card.appendChild(msg);
      card.appendChild(input);
      card.appendChild(actions);
      backdrop.appendChild(card);
      (document.body || document.documentElement).appendChild(backdrop);
      requestAnimationFrame(() => {
        backdrop.classList.add('is-visible');
        input.focus({ preventScroll: true });
      });
    });
  }

  const BooLive = {
    __initialized: true,
    on(pattern, handler) {
      if (!pattern || typeof handler !== 'function') return () => {};
      let set = listeners.get(pattern);
      if (!set) {
        set = new Set();
        listeners.set(pattern, set);
      }
      set.add(handler);
      return () => set.delete(handler);
    },
    off(pattern, handler) {
      const set = listeners.get(pattern);
      if (set) set.delete(handler);
    },
    toast,
    confirm: confirmDialog,
    prompt: promptDialog,
    action,
    pulse: pulseEl,
    enter: enterEl,
    exit: exitEl,
    isSelfEvent,
    isConnected: () => isConnected,
    getEnv,
    getUserId,
    getRole,
    refreshToken: fetchFreshToken,
    notifyImpersonationChanged,
    notifyLogout,
    _handleIncomingEvent: (evt) => handleIncomingEvent(evt, false),
  };

  window.BooLive = BooLive;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', connect, { once: true });
  } else {
    connect();
  }
})(window, document);
