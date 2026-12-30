/* ==========================================================================
   BooStudy Creator Edition — Interactive Snow-Cosmic Engine (v3.36.0)
   Loaded EXCLUSIVELY on the Creator's profile. Zero native alert/confirm/prompt.
   ========================================================================== */
(() => {
  'use strict';

  const FX_STORAGE_KEY = 'bs_creator_cosmos_fx';
  const prefersReducedMotion =
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function initCreatorCosmos() {
    const universe = document.getElementById('creator-cosmos-universe');
    if (!universe) return;

    const canvas = document.getElementById('creator-cosmos-canvas');
    const fxBtn = document.getElementById('cc-fx-toggle');
    const fxLabel = document.getElementById('cc-fx-toggle-label');
    const lvlTrigger = document.getElementById('cc-lvl777-trigger');
    const mascot = document.getElementById('cc-cosmic-mascot');

    // ---------------- FX Preference ----------------
    let savedFx = null;
    try {
      savedFx = window.localStorage.getItem(FX_STORAGE_KEY);
    } catch (_) {
      savedFx = null;
    }
    let fxEnabled = savedFx === null ? !prefersReducedMotion : savedFx !== 'off';

    let animFrameId = null;
    let isVisible = !document.hidden;
    let pointerX = 0.5;
    let pointerY = 0.35;

    function syncFxUi() {
      universe.classList.toggle('cc-fx-off', !fxEnabled);
      if (fxBtn) {
        fxBtn.setAttribute('aria-pressed', fxEnabled ? 'true' : 'false');
      }
      if (fxLabel) {
        fxLabel.textContent = fxEnabled ? 'Эффекты: Вкл' : 'Эффекты: Выкл';
      }
    }

    // ---------------- 2-Layer Snow & Starfield Canvas ----------------
    const ctx = canvas ? canvas.getContext('2d') : null;
    let width = 0;
    let height = 0;
    let dpr = 1;
    let stars = [];
    let flakes = [];

    function seedParticles() {
      const starCount = Math.min(115, Math.max(42, Math.round((width * height) / 14000)));
      const flakeCount = Math.min(72, Math.max(26, Math.round((width * height) / 22000)));

      stars = Array.from({ length: starCount }, () => ({
        x: Math.random() * width,
        y: Math.random() * height,
        r: Math.random() * 1.45 + 0.35,
        phase: Math.random() * Math.PI * 2,
        speed: Math.random() * 0.018 + 0.006,
        hue: Math.random() < 0.25 ? '#c4b5fd' : Math.random() < 0.55 ? '#bae6fd' : '#f8fafc',
        depth: Math.random() * 0.65 + 0.2,
      }));

      flakes = Array.from({ length: flakeCount }, () => ({
        x: Math.random() * width,
        y: Math.random() * height,
        r: Math.random() * 2.4 + 0.7,
        vy: Math.random() * 0.55 + 0.18,
        vx: (Math.random() - 0.5) * 0.26,
        swayPhase: Math.random() * Math.PI * 2,
        swaySpeed: Math.random() * 0.015 + 0.006,
        alpha: Math.random() * 0.52 + 0.18,
        depth: Math.random() * 0.8 + 0.35,
      }));
    }

    function resizeCanvas() {
      if (!canvas || !ctx) return;
      const rect = universe.getBoundingClientRect();
      width = Math.max(1, Math.round(rect.width));
      height = Math.max(1, Math.round(rect.height));
      dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      seedParticles();
    }

    function drawFrame() {
      if (!ctx) return;
      ctx.clearRect(0, 0, width, height);

      const offsetX = (pointerX - 0.5) * 26;
      const offsetY = (pointerY - 0.5) * 16;

      // Layer 1: Twinkling nebula stars
      for (let i = 0; i < stars.length; i += 1) {
        const s = stars[i];
        s.phase += s.speed;
        const twinkle = 0.32 + 0.68 * (0.5 + 0.5 * Math.sin(s.phase));
        const px = s.x - offsetX * s.depth * 0.45;
        const py = s.y - offsetY * s.depth * 0.45;

        ctx.globalAlpha = twinkle;
        ctx.fillStyle = s.hue;
        ctx.beginPath();
        ctx.arc(px, py, s.r, 0, Math.PI * 2);
        ctx.fill();
      }

      // Layer 2: Softly drifting translucent snowflakes & icy stardust
      for (let i = 0; i < flakes.length; i += 1) {
        const f = flakes[i];
        f.swayPhase += f.swaySpeed;
        f.y += f.vy;
        f.x += f.vx + Math.sin(f.swayPhase) * 0.22 + (pointerX - 0.5) * 0.16 * f.depth;

        if (f.y > height + 8) {
          f.y = -8;
          f.x = Math.random() * width;
        }
        if (f.x > width + 8) f.x = -8;
        if (f.x < -8) f.x = width + 8;

        const fx = f.x - offsetX * f.depth * 0.6;
        const fy = f.y - offsetY * f.depth * 0.35;

        ctx.globalAlpha = f.alpha;
        if (f.r > 2.0) {
          const grad = ctx.createRadialGradient(fx, fy, 0, fx, fy, f.r * 1.9);
          grad.addColorStop(0, 'rgba(240, 249, 255, 0.95)');
          grad.addColorStop(0.5, 'rgba(186, 230, 253, 0.42)');
          grad.addColorStop(1, 'rgba(125, 211, 252, 0)');
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.arc(fx, fy, f.r * 1.9, 0, Math.PI * 2);
          ctx.fill();
        } else {
          ctx.fillStyle = '#e0f2fe';
          ctx.beginPath();
          ctx.arc(fx, fy, f.r, 0, Math.PI * 2);
          ctx.fill();
        }
      }
      ctx.globalAlpha = 1;
    }

    function loop() {
      if (!fxEnabled || !isVisible || !ctx) {
        animFrameId = null;
        return;
      }
      drawFrame();
      animFrameId = window.requestAnimationFrame(loop);
    }

    function startOrStopCanvas() {
      if (animFrameId !== null) {
        window.cancelAnimationFrame(animFrameId);
        animFrameId = null;
      }
      if (fxEnabled && isVisible && ctx) {
        resizeCanvas();
        loop();
      } else if (ctx) {
        ctx.clearRect(0, 0, width, height);
      }
    }

    syncFxUi();
    startOrStopCanvas();

    if (fxBtn) {
      fxBtn.addEventListener('click', () => {
        fxEnabled = !fxEnabled;
        try {
          window.localStorage.setItem(FX_STORAGE_KEY, fxEnabled ? 'on' : 'off');
        } catch (_) {
          // ignore storage errors
        }
        syncFxUi();
        startOrStopCanvas();
      });
    }

    document.addEventListener('visibilitychange', () => {
      isVisible = !document.hidden;
      startOrStopCanvas();
    });

    if (typeof ResizeObserver === 'function') {
      const ro = new ResizeObserver(() => {
        if (fxEnabled) resizeCanvas();
      });
      ro.observe(universe);
    } else {
      window.addEventListener('resize', () => {
        if (fxEnabled) resizeCanvas();
      }, { passive: true });
    }

    universe.addEventListener('pointermove', (ev) => {
      const rect = universe.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      pointerX = (ev.clientX - rect.left) / rect.width;
      pointerY = (ev.clientY - rect.top) / rect.height;
    }, { passive: true });

    // ---------------- Live Asia/Tomsk Clock ----------------
    const clockEl = document.getElementById('cc-tomsk-clock');
    if (clockEl) {
      const tz = clockEl.dataset.timezone || 'Asia/Tomsk';
      let formatter = null;
      try {
        formatter = new Intl.DateTimeFormat('ru-RU', {
          timeZone: tz,
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
          hour12: false,
        });
      } catch (_) {
        formatter = null;
      }
      const tick = () => {
        if (formatter) {
          clockEl.textContent = formatter.format(new Date());
        }
      };
      tick();
      window.setInterval(tick, 1000);
    }

    // ---------------- 3D Holographic Tilt + Frost Glare ----------------
    if (!prefersReducedMotion) {
      const tiltCards = universe.querySelectorAll('.cc-tilt-card');
      tiltCards.forEach((card) => {
        card.addEventListener('pointermove', (ev) => {
          if (!fxEnabled) return;
          const rect = card.getBoundingClientRect();
          if (!rect.width || !rect.height) return;
          const x = (ev.clientX - rect.left) / rect.width;
          const y = (ev.clientY - rect.top) / rect.height;
          const ry = (x - 0.5) * 9;
          const rx = (0.5 - y) * 9;
          card.style.setProperty('--cc-rx', `${rx.toFixed(2)}deg`);
          card.style.setProperty('--cc-ry', `${ry.toFixed(2)}deg`);
          card.style.setProperty('--cc-gx', `${(x * 100).toFixed(1)}%`);
          card.style.setProperty('--cc-gy', `${(y * 100).toFixed(1)}%`);
          card.style.setProperty('--cc-glare-opacity', '1');
        });
        card.addEventListener('pointerleave', () => {
          card.style.setProperty('--cc-rx', '0deg');
          card.style.setProperty('--cc-ry', '0deg');
          card.style.setProperty('--cc-glare-opacity', '0');
        });
      });
    }

    // ---------------- Easter Egg: 24 Ice Sparks from 777 Badge ----------------
    function burstIceSparks(anchorEl) {
      if (!anchorEl || prefersReducedMotion) return;
      const rect = anchorEl.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const colors = ['#f0f9ff', '#7dd3fc', '#38bdf8', '#c084fc', '#a5b4fc'];
      const count = 24;

      for (let i = 0; i < count; i += 1) {
        const spark = document.createElement('span');
        spark.className = 'cc-spark';
        const size = Math.random() * 5 + 3.5;
        const angle = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.25;
        const dist = 58 + Math.random() * 88;
        const tx = Math.cos(angle) * dist;
        const ty = Math.sin(angle) * dist - 14;
        const color = colors[i % colors.length];

        spark.style.width = `${size}px`;
        spark.style.height = `${size}px`;
        spark.style.left = `${cx - size / 2}px`;
        spark.style.top = `${cy - size / 2}px`;
        spark.style.background = color;
        spark.style.boxShadow = `0 0 10px ${color}`;
        if (i % 3 === 0) {
          spark.style.borderRadius = '2px';
        }
        document.body.appendChild(spark);

        if (typeof spark.animate === 'function') {
          spark.animate(
            [
              { transform: 'translate3d(0, 0, 0) scale(1) rotate(0deg)', opacity: 1 },
              {
                transform: `translate3d(${tx.toFixed(1)}px, ${ty.toFixed(1)}px, 0) scale(0.15) rotate(${i % 2 ? 180 : -180}deg)`,
                opacity: 0,
              },
            ],
            {
              duration: 720 + Math.random() * 280,
              easing: 'cubic-bezier(0.16, 1, 0.3, 1)',
              fill: 'forwards',
            }
          ).onfinish = () => spark.remove();
        } else {
          spark.remove();
        }
      }
    }

    if (lvlTrigger) {
      lvlTrigger.addEventListener('click', () => burstIceSparks(lvlTrigger));
    }
    if (mascot) {
      mascot.addEventListener('click', () => burstIceSparks(mascot));
    }

    // ---------------- Achievement Detail Modal ----------------
    const modal = document.getElementById('cc-ach-modal');
    const modalDialog = modal ? modal.querySelector('.cc-modal-dialog') : null;
    const modalClose = document.getElementById('cc-ach-modal-close');
    const modalDone = document.getElementById('cc-ach-modal-done');
    const modalIconStage = document.getElementById('cc-ach-modal-icon');
    const modalRarity = document.getElementById('cc-ach-modal-rarity');
    const modalTitle = document.getElementById('cc-ach-modal-title');
    const modalShort = document.getElementById('cc-ach-modal-short');
    const modalLore = document.getElementById('cc-ach-modal-lore');
    const modalDate = document.getElementById('cc-ach-modal-date');
    let lastFocusedCard = null;

    function openAchievementModal(card) {
      if (!modal || !modalDialog) return;
      lastFocusedCard = card;

      const accent = card.dataset.accent || 'cyan';
      modalDialog.className = `cc-modal-dialog cc-accent-${accent}`;

      if (modalIconStage) {
        const iconSrc = card.querySelector('.cc-ach-icon-box svg');
        modalIconStage.className = 'cc-modal-icon-stage cc-ach-icon-box';
        modalIconStage.innerHTML = '';
        if (iconSrc) {
          const clone = iconSrc.cloneNode(true);
          clone.setAttribute('width', '34');
          clone.setAttribute('height', '34');
          modalIconStage.appendChild(clone);
        }
      }
      if (modalRarity) modalRarity.textContent = card.dataset.rarity || '';
      if (modalTitle) modalTitle.textContent = card.dataset.title || '';
      if (modalShort) modalShort.textContent = card.dataset.short || '';
      if (modalLore) modalLore.textContent = card.dataset.lore || '';
      if (modalDate) modalDate.textContent = card.dataset.date || '';

      modal.classList.add('is-open');
      modal.setAttribute('aria-hidden', 'false');
      if (modalClose) modalClose.focus();
    }

    function closeAchievementModal() {
      if (!modal) return;
      modal.classList.remove('is-open');
      modal.setAttribute('aria-hidden', 'true');
      if (lastFocusedCard && typeof lastFocusedCard.focus === 'function') {
        lastFocusedCard.focus();
      }
      lastFocusedCard = null;
    }

    universe.querySelectorAll('.cc-ach-card').forEach((card) => {
      card.addEventListener('click', () => openAchievementModal(card));
    });

    if (modalClose) modalClose.addEventListener('click', closeAchievementModal);
    if (modalDone) modalDone.addEventListener('click', closeAchievementModal);
    if (modal) {
      modal.addEventListener('click', (ev) => {
        if (ev.target === modal) closeAchievementModal();
      });
    }
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape' && modal && modal.classList.contains('is-open')) {
        closeAchievementModal();
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initCreatorCosmos);
  } else {
    initCreatorCosmos();
  }
})();
