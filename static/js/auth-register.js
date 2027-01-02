/* ==========================================================================
   BooStudy Register & Invite Interactions (v3.49.0)
   - Live future cabinet preview card (name/login, initials, role, timezone)
   - Browser IANA timezone auto-detection + example local lesson time
   - Tactile role pill-selector synced to <input name="role">
   - 4-segment password strength meter + live confirm match check
   - Password visibility toggles & double-submit protection
   ========================================================================== */
(function () {
  'use strict';

  var ROLE_META = {
    student: {
      badge: 'Кабинет ученика',
      badgeClass: 'ls-badge ls-badge--indigo',
      hintClass: 'ls-role-hint-box ls-role-hint-box--warn',
      hintIcon: 'ph-bold ph-info',
      hint: 'Если вы занимаетесь с преподавателем, удобнее всего подключиться по его персональной ссылке-приглашению.',
      perks: [
        { icon: 'ph-bold ph-target', text: 'Личная траектория и прогресс по темам ОГЭ и ЕГЭ' },
        { icon: 'ph-bold ph-lightning', text: 'Интерактивный тренажёр с автопроверкой и подсказками' },
        { icon: 'ph-bold ph-video-camera', text: 'Живые видеоуроки и совместная доска в браузере' }
      ]
    },
    parent: {
      badge: 'Кабинет родителя',
      badgeClass: 'ls-badge ls-badge--success',
      hintClass: 'ls-role-hint-box ls-role-hint-box--warn',
      hintIcon: 'ph-bold ph-users-three',
      hint: 'После регистрации привяжите профиль ребёнка по 6-значному коду из его кабинета или по ссылке-приглашению.',
      perks: [
        { icon: 'ph-bold ph-check-circle', text: 'Посещаемость, сданные ДЗ и остаток занятий' },
        { icon: 'ph-bold ph-trend-up', text: 'Наглядная динамика баллов по пробным вариантам' },
        { icon: 'ph-bold ph-paper-plane-tilt', text: 'Уведомления о результатах и переносах в Telegram' }
      ]
    },
    tutor: {
      badge: 'Кабинет преподавателя',
      badgeClass: 'ls-badge ls-badge--warn',
      hintClass: 'ls-role-hint-box',
      hintIcon: 'ph-bold ph-chalkboard-teacher',
      hint: 'Единое пространство для TimeSpace-расписания, сгруппированных ДЗ, живых уроков и работы с семьями.',
      perks: [
        { icon: 'ph-bold ph-calendar-blank', text: 'Расписание TimeSpace со слотами и автопереносами' },
        { icon: 'ph-bold ph-stack', text: 'Выдача сгруппированных ДЗ по номерам экзамена' },
        { icon: 'ph-bold ph-tray', text: 'Единый центр обращений учеников и родителей' }
      ]
    }
  };

  function computeInitials(name, username) {
    var src = (name || username || '').trim();
    if (!src) return 'BS';
    var parts = src.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return (parts[0].charAt(0) + parts[1].charAt(0)).toUpperCase();
    }
    return src.slice(0, 2).toUpperCase();
  }

  function formatLessonTimeInTz(tz) {
    try {
      // Base example: 18:00 Moscow time (15:00 UTC)
      var sampleUtc = new Date(Date.UTC(2027, 0, 14, 15, 0, 0));
      return new Intl.DateTimeFormat('ru-RU', {
        timeZone: tz,
        hour: '2-digit',
        minute: '2-digit'
      }).format(sampleUtc);
    } catch (e) {
      return '18:00';
    }
  }

  function evaluatePassword(pw) {
    if (!pw) return { score: 0, label: 'Введите пароль', color: '#E2E8F0' };
    var score = 0;
    if (pw.length >= 8) score += 1;
    if (/[a-zа-яё]/i.test(pw) && /\d/.test(pw)) score += 1;
    if (/[A-ZА-ЯЁ]/.test(pw) && /[a-zа-яё]/.test(pw)) score += 1;
    if (pw.length >= 12 || /[^a-zA-Zа-яА-ЯёЁ0-9]/.test(pw)) score += 1;
    if (score < 1) score = 1;

    var palette = {
      1: { label: 'Слабый', color: '#E11D48' },
      2: { label: 'Средний', color: '#D97706' },
      3: { label: 'Хороший', color: '#4F46E5' },
      4: { label: 'Надёжный', color: '#059669' }
    };
    return {
      score: score,
      label: palette[score].label,
      color: palette[score].color
    };
  }

  function initPasswordToggles() {
    var toggles = Array.prototype.slice.call(document.querySelectorAll('[data-pw-toggle]'));
    toggles.forEach(function (btn) {
      var targetId = btn.getAttribute('data-pw-toggle');
      var input = document.getElementById(targetId);
      var icon = btn.querySelector('i');
      if (!input) return;

      btn.addEventListener('click', function () {
        var isHidden = input.type === 'password';
        input.type = isHidden ? 'text' : 'password';
        btn.setAttribute('aria-pressed', isHidden ? 'true' : 'false');
        btn.setAttribute('aria-label', isHidden ? 'Скрыть пароль' : 'Показать пароль');
        if (icon) {
          icon.className = isHidden ? 'ph-bold ph-eye-slash' : 'ph-bold ph-eye';
        }
        input.focus();
      });
    });
  }

  function initPasswordStrength() {
    var pwInput = document.getElementById('password');
    var meter = document.querySelector('[data-pw-meter]');
    if (!pwInput) return;

    var confirmInput = document.getElementById('password_confirm') || document.getElementById('password2');
    var matchEl = document.querySelector('[data-pw-match]');
    var segs = meter ? Array.prototype.slice.call(meter.querySelectorAll('[data-pw-seg]')) : [];
    var labelEl = meter ? meter.querySelector('[data-pw-label]') : null;

    function updateStrength() {
      var val = pwInput.value || '';
      var info = evaluatePassword(val);
      segs.forEach(function (seg, idx) {
        seg.style.backgroundColor = idx < info.score ? info.color : '#E2E8F0';
      });
      if (labelEl) {
        labelEl.textContent = val ? ('Надёжность: ' + info.label) : 'Минимум 8 символов';
        labelEl.style.color = val ? info.color : '';
      }
      updateMatch();
    }

    function updateMatch() {
      if (!confirmInput || !matchEl) return;
      var p1 = pwInput.value || '';
      var p2 = confirmInput.value || '';
      matchEl.classList.remove('is-ok', 'is-bad');
      if (!p2) {
        matchEl.textContent = '';
        return;
      }
      if (p1 === p2) {
        matchEl.textContent = 'Пароли совпадают';
        matchEl.classList.add('is-ok');
      } else {
        matchEl.textContent = 'Пароли не совпадают';
        matchEl.classList.add('is-bad');
      }
    }

    pwInput.addEventListener('input', updateStrength);
    if (confirmInput) {
      confirmInput.addEventListener('input', updateMatch);
    }
    updateStrength();
  }

  function initLivePreviewAndTimezone() {
    var nameInput = document.getElementById('full_name');
    var userInput = document.getElementById('username');
    var tzSelect = document.getElementById('timezone');
    var roleInput = document.getElementById('role');

    var avatarEl = document.querySelector('[data-preview-avatar]');
    var nameEl = document.querySelector('[data-preview-name]');
    var handleEl = document.querySelector('[data-preview-handle]');
    var badgeEl = document.querySelector('[data-preview-role-badge]');
    var perksEl = document.querySelector('[data-preview-perks]');
    var tzLabelEl = document.querySelector('[data-preview-tz]');
    var tzTimeEl = document.querySelector('[data-preview-tz-time]');
    var hintBox = document.querySelector('[data-role-hint-box]');

    var roleButtons = Array.prototype.slice.call(document.querySelectorAll('[data-role-pick]'));

    // Auto-detect browser timezone if select has no explicit server value
    if (tzSelect && !tzSelect.getAttribute('data-tz-locked')) {
      try {
        var browserTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
        if (browserTz) {
          var hasOption = Array.prototype.some.call(tzSelect.options, function (opt) {
            return opt.value === browserTz;
          });
          if (hasOption) {
            tzSelect.value = browserTz;
          }
        }
      } catch (e) {
        // Ignore if Intl unavailable
      }
    }

    function updateIdentity() {
      var fullName = nameInput ? nameInput.value.trim() : '';
      var uname = userInput ? userInput.value.trim() : '';
      if (avatarEl) {
        avatarEl.textContent = computeInitials(fullName, uname);
      }
      if (nameEl) {
        nameEl.textContent = fullName || uname || 'Ваше имя';
      }
      if (handleEl) {
        handleEl.textContent = uname ? ('@' + uname.replace(/^@+/, '')) : '@ваш_логин';
      }
    }

    function updateTimezone() {
      if (!tzSelect) return;
      var tz = tzSelect.value || 'Europe/Moscow';
      var selectedOpt = tzSelect.options[tzSelect.selectedIndex];
      var shortLabel = selectedOpt ? selectedOpt.textContent : tz;
      if (tzLabelEl) {
        tzLabelEl.textContent = shortLabel;
      }
      if (tzTimeEl) {
        tzTimeEl.textContent = 'Урок 18:00 МСК → ' + formatLessonTimeInTz(tz);
      }
    }

    function applyRole(roleKey) {
      var meta = ROLE_META[roleKey] || ROLE_META.student;
      if (roleInput && roleButtons.length) {
        roleInput.value = roleKey;
      }
      roleButtons.forEach(function (btn) {
        var active = btn.getAttribute('data-role-pick') === roleKey;
        btn.classList.toggle('is-selected', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
      if (badgeEl) {
        badgeEl.className = meta.badgeClass;
        badgeEl.textContent = meta.badge;
      }
      if (perksEl) {
        perksEl.innerHTML = meta.perks.map(function (p) {
          return '<li><i class="' + p.icon + '" aria-hidden="true"></i><span>' + p.text + '</span></li>';
        }).join('');
      }
      if (hintBox) {
        hintBox.className = meta.hintClass;
        hintBox.innerHTML = '<i class="' + meta.hintIcon + '" aria-hidden="true"></i><span>' + meta.hint + '</span>';
      }
    }

    if (nameInput) nameInput.addEventListener('input', updateIdentity);
    if (userInput) userInput.addEventListener('input', updateIdentity);
    if (tzSelect) tzSelect.addEventListener('change', updateTimezone);

    roleButtons.forEach(function (btn) {
      btn.addEventListener('click', function () {
        applyRole(btn.getAttribute('data-role-pick'));
      });
    });

    updateIdentity();
    updateTimezone();
    if (roleInput && roleButtons.length) {
      applyRole(roleInput.value || 'student');
    } else if (roleInput) {
      var lockedRole = roleInput.value || 'student';
      var meta = ROLE_META[lockedRole];
      if (meta && badgeEl) {
        badgeEl.className = meta.badgeClass;
        badgeEl.textContent = meta.badge;
      }
    }
  }

  function initSubmitGuard() {
    var form = document.querySelector('[data-auth-submit-form]');
    var btn = document.querySelector('[data-auth-submit-btn]');
    if (!form || !btn) return;

    form.addEventListener('submit', function () {
      if (btn.disabled) return;
      if (typeof form.checkValidity === 'function' && !form.checkValidity()) {
        return;
      }
      btn.disabled = true;
      btn.classList.add('is-loading');
      var label = btn.querySelector('[data-auth-submit-label]');
      if (label) {
        label.textContent = 'Отправляем...';
      }
    });
  }

  function boot() {
    initPasswordToggles();
    initPasswordStrength();
    initLivePreviewAndTimezone();
    initSubmitGuard();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
