/* ==========================================================================
   BooStudy Login Landing & Showcase Interactions (v3.48.1)
   - Role pill-tabs with keyboard navigation (ARIA tablist)
   - Interactive mini-trainer micro-widget (client-side only)
   - Smooth scroll-to-login & focus helpers
   - Password visibility toggle & double-submit protection
   ========================================================================== */
(function () {
  'use strict';

  function initRoleTabs() {
    var tablist = document.querySelector('[data-ls-tablist]');
    if (!tablist) return;

    var tabs = Array.prototype.slice.call(tablist.querySelectorAll('[role="tab"]'));
    var panels = Array.prototype.slice.call(document.querySelectorAll('[data-ls-panel]'));
    if (!tabs.length || !panels.length) return;

    function activateTab(tab, shouldFocus) {
      var target = tab.getAttribute('data-role-tab');
      tabs.forEach(function (t) {
        var selected = t === tab;
        t.setAttribute('aria-selected', selected ? 'true' : 'false');
        t.setAttribute('tabindex', selected ? '0' : '-1');
      });

      panels.forEach(function (panel) {
        var match = panel.getAttribute('data-ls-panel') === target;
        if (match) {
          panel.removeAttribute('hidden');
        } else {
          panel.setAttribute('hidden', '');
        }
      });

      if (shouldFocus) {
        tab.focus();
      }
    }

    tabs.forEach(function (tab, index) {
      tab.addEventListener('click', function () {
        activateTab(tab, false);
      });

      tab.addEventListener('keydown', function (e) {
        var nextIndex = null;
        if (e.key === 'ArrowRight') {
          nextIndex = (index + 1) % tabs.length;
        } else if (e.key === 'ArrowLeft') {
          nextIndex = (index - 1 + tabs.length) % tabs.length;
        } else if (e.key === 'Home') {
          nextIndex = 0;
        } else if (e.key === 'End') {
          nextIndex = tabs.length - 1;
        }

        if (nextIndex !== null) {
          e.preventDefault();
          activateTab(tabs[nextIndex], true);
        }
      });
    });
  }

  function initMiniTrainer() {
    var container = document.querySelector('[data-ls-trainer]');
    if (!container) return;

    var chips = Array.prototype.slice.call(container.querySelectorAll('[data-ls-answer]'));
    var hintBtn = container.querySelector('[data-ls-hint]');
    var feedback = container.querySelector('[data-ls-feedback]');
    if (!chips.length || !feedback) return;

    var correctValue = container.getAttribute('data-correct') || '3';

    function clearChipStates() {
      chips.forEach(function (chip) {
        chip.classList.remove('is-correct', 'is-wrong');
        chip.setAttribute('aria-pressed', 'false');
      });
    }

    chips.forEach(function (chip) {
      chip.addEventListener('click', function () {
        clearChipStates();
        var val = chip.getAttribute('data-ls-answer');
        chip.setAttribute('aria-pressed', 'true');
        feedback.classList.remove('is-success', 'is-wrong', 'is-hint');

        if (val === correctValue) {
          chip.classList.add('is-correct');
          feedback.classList.add('is-success');
          feedback.textContent = 'Верно! 19 = 16 + 2 + 1 = 10011₂ — ровно 3 единицы.';
        } else {
          chip.classList.add('is-wrong');
          feedback.classList.add('is-wrong');
          feedback.textContent = 'Не совсем. Разложи 19 на степени двойки: 16 + 2 + 1.';
        }
      });
    });

    if (hintBtn) {
      hintBtn.addEventListener('click', function () {
        feedback.classList.remove('is-success', 'is-wrong');
        feedback.classList.add('is-hint');
        feedback.textContent = 'Подсказка: 19 = 2⁴ + 2¹ + 2⁰ — посчитай количество слагаемых.';
      });
    }
  }

  function initFocusLoginButtons() {
    var triggers = Array.prototype.slice.call(document.querySelectorAll('[data-ls-focus-login]'));
    var loginCard = document.getElementById('login-card');
    var usernameInput = document.getElementById('username');
    if (!triggers.length || !loginCard) return;

    var prefersReduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    triggers.forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        loginCard.scrollIntoView({
          behavior: prefersReduced ? 'auto' : 'smooth',
          block: 'center'
        });
        if (usernameInput) {
          window.setTimeout(function () {
            usernameInput.focus({ preventScroll: true });
          }, prefersReduced ? 0 : 280);
        }
      });
    });
  }

  function initAuthForm() {
    var passwordInput = document.getElementById('password');
    var toggleBtn = document.getElementById('lsPasswordToggle');
    var toggleIcon = document.getElementById('lsPasswordToggleIcon');
    var form = document.getElementById('lsLoginForm');
    var submitBtn = document.getElementById('lsSubmitBtn');

    var passwordVisible = false;

    if (toggleBtn && passwordInput) {
      toggleBtn.addEventListener('click', function () {
        passwordVisible = !passwordVisible;
        passwordInput.type = passwordVisible ? 'text' : 'password';
        toggleBtn.setAttribute('aria-pressed', passwordVisible ? 'true' : 'false');
        toggleBtn.setAttribute(
          'aria-label',
          passwordVisible ? 'Скрыть пароль' : 'Показать пароль'
        );
        if (toggleIcon) {
          toggleIcon.className = passwordVisible ? 'ph-bold ph-eye-slash' : 'ph-bold ph-eye';
        }
        passwordInput.focus();
      });
    }

    if (form && submitBtn) {
      form.addEventListener('submit', function () {
        if (submitBtn.disabled) return;
        if (typeof form.checkValidity === 'function' && !form.checkValidity()) {
          return;
        }
        submitBtn.disabled = true;
        submitBtn.classList.add('is-loading');
        var labelEl = submitBtn.querySelector('[data-ls-submit-label]');
        if (labelEl) {
          labelEl.textContent = 'Входим...';
        }
      });
    }
  }

  function boot() {
    initRoleTabs();
    initMiniTrainer();
    initFocusLoginButtons();
    initAuthForm();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
