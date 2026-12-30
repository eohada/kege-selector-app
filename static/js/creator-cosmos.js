/* ==========================================================================
   BooStudy Creator Edition — Light Ice Cosmos Foreground Snow (v3.36.1)
   Canvas renders ABOVE all cards/modules (pointer-events: none), BELOW modals.
   Zero native alert/confirm/prompt.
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

    // ---------------- Snow Preference ----------------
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
        fxLabel.textContent = fxEnabled ? 'Снег: Вкл' : 'Снег: Выкл';
      }
    }

    // ---------------- Foreground Ice Snow & Stardust Canvas ----------------
    const ctx = canvas ? canvas.getContext('2d') : null;
    let width = 0;
    let height = 0;
    let dpr = 1;
    let particles = [];

    const PALETTE = [
      { stroke: '#38bdf8', fill: '#38bdf8', glow: 'rgba(56, 189, 248, 0.45)' },
      { stroke: '#818cf8', fill: '#818cf8', glow: 'rgba(129, 140, 248, 0.42)' },
      { stroke: '#94a3b8', fill: '#94a3b8', glow: 'rgba(148, 163, 184, 0.35)' },
      { stroke: '#0ea5e9', fill: '#7dd3fc', glow: 'rgba(14, 165, 233, 0.42)' },
    ];

    function seedParticles() {
      const area = width * height;
      const target = Math.min(60, Math.max(28, Math.round(area / 19500)));
      particles = Array.from({ length: target }, (_, idx) => {
        const roll = Math.random();
        const kind = roll < 0.24 ? 'crystal' : roll < 0.52 ? 'spark' : 'dust';
        const color = PALETTE[idx % PALETTE.length];
        return {
          kind,
          x: Math.random() * width,
          y: Math.random() * height,
          r: kind === 'crystal' ? Math.random() * 3.8 + 4.8 : kind === 'spark' ? Math.random() * 2.1 + 1.8 : Math.random() * 1.9 + 1.1,
          vx: Math.random() * 0.32 + 0.08, // gentle diagonal drift
          vy: kind === 'crystal' ? Math.random() * 0.42 + 0.26 : Math.random() * 0.56 + 0.22,
          swayPhase: Math.random() * Math.PI * 2,
          swaySpeed: Math.random() * 0.016 + 0.007,
          rot: Math.random() * Math.PI * 2,
          rotSpeed: (Math.random() - 0.5) * 0.014,
          alpha: Math.random() * 0.36 + 0.36, // 0.36 - 0.72: crisp on light cards
          depth: Math.random() * 0.75 + 0.35,
          color,
        };
      });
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

    function drawCrystalSnowflake(x, y, radius, rotation, color, alpha) {
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(rotation);
      ctx.globalAlpha = alpha;
      ctx.strokeStyle = color.stroke;
      ctx.lineWidth = Math.max(1.05, radius * 0.16);
      ctx.lineCap = 'round';

      for (let arm = 0; arm < 6; arm += 1) {
        ctx.rotate(Math.PI / 3);
        ctx.beginPath();
        ctx.moveTo(0, 0);
        ctx.lineTo(0, -radius);
        // tiny icy chevron branches
        const bPos = -radius * 0.6;
        const bLen = radius * 0.28;
        ctx.moveTo(0, bPos);
        ctx.lineTo(-bLen, bPos - bLen * 0.7);
        ctx.moveTo(0, bPos);
        ctx.lineTo(bLen, bPos - bLen * 0.7);
        ctx.stroke();
      }
      // soft white luminous center
      ctx.fillStyle = '#ffffff';
      ctx.beginPath();
      ctx.arc(0, 0, Math.max(1.1, radius * 0.2), 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    function drawStarSpark(x, y, r, color, alpha) {
      ctx.save();
      ctx.translate(x, y);
      ctx.globalAlpha = alpha;
      ctx.fillStyle = color.fill;
      ctx.beginPath();
      const inner = r * 0.34;
      for (let i = 0; i < 8; i += 1) {
        const angle = (Math.PI / 4) * i;
        const rad = i % 2 === 0 ? r * 1.45 : inner;
        const px = Math.cos(angle) * rad;
        const py = Math.sin(angle) * rad;
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      ctx.fill();
      ctx.fillStyle = '#ffffff';
      ctx.beginPath();
      ctx.arc(0, 0, Math.max(0.8, r * 0.35), 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    function drawFrame() {
      if (!ctx) return;
      ctx.clearRect(0, 0, width, height);

      const driftX = (pointerX - 0.5) * 0.42;
      const shiftX = (pointerX - 0.5) * 18;
      const shiftY = (pointerY - 0.5) * 10;

      for (let i = 0; i < particles.length; i += 1) {
        const p = particles[i];
        p.swayPhase += p.swaySpeed;
        p.rot += p.rotSpeed;
        p.y += p.vy;
        p.x += p.vx + Math.sin(p.swayPhase) * 0.24 + driftX * p.depth;

        if (p.y > height + 14) {
          p.y = -12;
          p.x = Math.random() * width;
        }
        if (p.x > width + 14) p.x = -12;
        if (p.x < -14) p.x = width + 12;

        const px = p.x - shiftX * p.depth * 0.4;
        const py = p.y - shiftY * p.depth * 0.25;

        if (p.kind === 'crystal') {
          drawCrystalSnowflake(px, py, p.r, p.rot, p.color, p.alpha);
        } else if (p.kind === 'spark') {
          drawStarSpark(px, py, p.r, p.color, p.alpha * 0.92);
        } else {
          ctx.globalAlpha = p.alpha * 0.85;
          const grad = ctx.createRadialGradient(px, py, 0, px, py, p.r * 1.9);
          grad.addColorStop(0, '#ffffff');
          grad.addColorStop(0.42, p.color.fill);
          grad.addColorStop(1, 'rgba(255, 255, 255, 0)');
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.arc(px, py, p.r * 1.9, 0, Math.PI * 2);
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

    // ---------------- Subtle 3D Holographic Tilt + Frost Glare ----------------
    if (!prefersReducedMotion) {
      const tiltCards = universe.querySelectorAll('.cc-tilt-card');
      tiltCards.forEach((card) => {
        card.addEventListener('pointermove', (ev) => {
          if (!fxEnabled) return;
          const rect = card.getBoundingClientRect();
          if (!rect.width || !rect.height) return;
          const x = (ev.clientX - rect.left) / rect.width;
          const y = (ev.clientY - rect.top) / rect.height;
          const ry = (x - 0.5) * 6.5;
          const rx = (0.5 - y) * 6.5;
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
      const colors = ['#0ea5e9', '#38bdf8', '#4f46e5', '#818cf8', '#a855f7'];
      const count = 24;

      for (let i = 0; i < count; i += 1) {
        const spark = document.createElement('span');
        spark.className = 'cc-spark';
        const size = Math.random() * 4.5 + 3.5;
        const angle = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.25;
        const dist = 54 + Math.random() * 82;
        const tx = Math.cos(angle) * dist;
        const ty = Math.sin(angle) * dist - 12;
        const color = colors[i % colors.length];

        spark.style.width = `${size}px`;
        spark.style.height = `${size}px`;
        spark.style.left = `${cx - size / 2}px`;
        spark.style.top = `${cy - size / 2}px`;
        spark.style.background = color;
        spark.style.boxShadow = `0 0 8px ${color}`;
        if (i % 3 === 0) spark.style.borderRadius = '2px';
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
              duration: 680 + Math.random() * 260,
              easing: 'cubic-bezier(0.16, 1, 0.3, 1)',
              fill: 'forwards',
            }
          ).onfinish = () => spark.remove();
        } else {
          spark.remove();
        }
      }
    }

    if (lvlTrigger) lvlTrigger.addEventListener('click', () => burstIceSparks(lvlTrigger));
    if (mascot) mascot.addEventListener('click', () => burstIceSparks(mascot));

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

      const accent = card.dataset.accent || 'sky';
      modalDialog.className = `cc-modal-dialog cc-accent-${accent}`;

      if (modalIconStage) {
        const iconSrc = card.querySelector('.cc-ach-icon-box svg');
        modalIconStage.className = 'cc-modal-icon-stage cc-ach-icon-box';
        modalIconStage.innerHTML = '';
        if (iconSrc) {
          const clone = iconSrc.cloneNode(true);
          clone.setAttribute('width', '28');
          clone.setAttribute('height', '28');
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

    universe.querySelectorAll('.cc-ach-tile').forEach((card) => {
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
