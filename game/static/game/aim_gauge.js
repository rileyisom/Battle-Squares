// Oscillating-marker aim minigame — the first real AimMinigame behind the
// accuracy seam. A marker sweeps across a meter whose left edge is the worst
// shot (accuracy 0) and right edge the best (1.0); the player stops it. The
// rightmost slice is the crit zone, drawn to the shot's actual crit window so
// what the player aims at is exactly what the server scores. Tactics decide
// how wide that zone is and how punishing the left end feels (via the band);
// this minigame only decides where in [0,1] the shot lands.

const SWEEP_MS = 650; // one left->right traversal; a full back-and-forth is ~1.3s

function clamp01(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return 0.5;
  return Math.min(Math.max(n, 0), 1);
}

export const oscillatingAim = {
  name: 'oscillating-gauge',
  run(context = {}) {
    return new Promise((resolve) => {
      const forecast = context.forecast || {};
      const critWindow = clamp01(forecast.crit_window ?? 0.1);
      const dmgLine =
        forecast.min != null
          ? `<div class="aim-forecast">Damage ${forecast.min}–${forecast.max}` +
            (forecast.crit_damage != null ? ` · crit ${forecast.crit_damage}` : '') +
            `</div>`
          : '';

      const overlay = document.createElement('div');
      overlay.className = 'aim-overlay';
      overlay.innerHTML = `
        <div class="aim-box" role="dialog" aria-label="Aim your shot">
          <div class="aim-title">Take the shot</div>
          <div class="aim-meter">
            <div class="aim-crit" style="width: ${(critWindow * 100).toFixed(1)}%"></div>
            <div class="aim-marker"></div>
          </div>
          ${dmgLine}
          <button type="button" class="aim-fire">Fire</button>
          <button type="button" class="aim-auto">Auto-aim (50%)</button>
          <div class="aim-hint">
            <b>Space</b> or <b>Fire</b> to shoot — stop farther right for more damage,
            in the gold zone for a crit. <b>Esc</b> to auto-aim.
          </div>
        </div>
      `;
      document.body.appendChild(overlay);

      const marker = overlay.querySelector('.aim-marker');
      let rafId = null;
      let done = false;
      const start = performance.now();

      function frame(now) {
        // Triangle wave in [0,1]: 0 -> 1 -> 0 over 2*SWEEP_MS.
        const phase = ((now - start) % (2 * SWEEP_MS)) / SWEEP_MS;
        const pos = phase <= 1 ? phase : 2 - phase;
        marker.style.left = `${(pos * 100).toFixed(2)}%`;
        marker.dataset.pos = pos;
        if (!done) rafId = requestAnimationFrame(frame);
      }
      rafId = requestAnimationFrame(frame);

      function finish(accuracy) {
        if (done) return;
        done = true;
        if (rafId) cancelAnimationFrame(rafId);
        window.removeEventListener('keydown', onKey, true);
        overlay.remove();
        resolve(clamp01(accuracy));
      }

      const fire = () => finish(parseFloat(marker.dataset.pos || '0.5'));
      const auto = () => finish(0.5);

      function onKey(e) {
        if (e.code === 'Space') {
          e.preventDefault();
          e.stopPropagation();
          fire();
        } else if (e.code === 'Escape') {
          e.preventDefault();
          e.stopPropagation();
          auto();
        }
      }

      // Capture phase so the game's board listeners never see these clicks/keys.
      window.addEventListener('keydown', onKey, true);
      overlay.querySelector('.aim-fire').addEventListener('click', (e) => {
        e.stopPropagation();
        fire();
      });
      overlay.querySelector('.aim-auto').addEventListener('click', (e) => {
        e.stopPropagation();
        auto();
      });
      overlay.querySelector('.aim-meter').addEventListener('click', (e) => {
        e.stopPropagation();
        fire();
      });
      // Clicking the dimmed backdrop is a lenient auto-aim.
      overlay.addEventListener('click', (e) => {
        if (e.target === overlay) auto();
      });
    });
  },
};
