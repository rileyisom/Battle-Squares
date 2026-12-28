// Oscillating-marker aim minigame: the first real AimMinigame behind the
// accuracy seam. A marker sweeps across a meter and the player stops it.
//
// v2 (anti-rhythm): the first version anchored the crit zone at the right
// edge, where the marker turns around, at a fixed speed with no time limit.
// Players learned to crit every shot. Now:
//   - The sweet spot sits at a random point on each shot, so there's no
//     rhythm to memorize.
//   - Accuracy is closeness to the sweet spot's center (1.0 dead center,
//     falling to 0 half a meter away), so the edges are no longer "best".
//   - Each shot gets ~1.5 sweeps, then fires wherever the marker is.
//   - Sweep speed comes from the shot's tactical quality: a good position
//     gives a slower, easier marker; a bad one a faster marker. A little
//     random jitter stops any two shots feeling identical.
//
// The gold zone's width is the server's crit window, centered on the sweet
// spot. With accuracy = 1 - 2·|pos − center|, the server's crit rule
// (accuracy ≥ 1 − crit_zone) fires exactly when the marker is inside the
// drawn zone, so the player aims at precisely what the server scores.

const READY_MS = 350; // pause before the marker moves, to locate the sweet spot
const SWEEPS_ALLOWED = 1.5; // then the shot goes off on its own
const SLOWEST_SWEEP_MS = 800; // one edge-to-edge pass on a perfect-quality shot
const FASTEST_SWEEP_MS = 480; // ... and on the worst-quality shot
const SPEED_JITTER = 0.1; // ±10% per shot
const CENTER_MIN = 0.2; // sweet spot center stays clear of the edges
const CENTER_MAX = 0.8;

function clamp01(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return 0.5;
  return Math.min(Math.max(n, 0), 1);
}

// --- Pure helpers (exported for testing) ---------------------------------

/** Accuracy for a marker stopped at `pos` when the sweet spot is at `center`. */
export function accuracyAt(pos, center) {
  return clamp01(1 - 2 * Math.abs(pos - center));
}

/** One edge-to-edge sweep duration in ms. `rand` is a value in [0, 1). */
export function sweepDuration(quality, rand) {
  const base = SLOWEST_SWEEP_MS - (SLOWEST_SWEEP_MS - FASTEST_SWEEP_MS) * (1 - clamp01(quality));
  return base * (1 - SPEED_JITTER + 2 * SPEED_JITTER * rand);
}

/** Sweet spot center for a shot. `rand` is a value in [0, 1). */
export function pickCenter(rand) {
  return CENTER_MIN + (CENTER_MAX - CENTER_MIN) * rand;
}

/**
 * Marker position in [0, 1] after travelling `sweeps` edge-to-edge passes
 * from `offset`, a point on the triangle wave's 0..2 cycle (0→1 is a
 * left-to-right pass, 1→2 the way back).
 */
export function markerPos(offset, sweeps) {
  const p = (((offset + sweeps) % 2) + 2) % 2;
  return p <= 1 ? p : 2 - p;
}

/**
 * Starting point on the triangle wave's 0..2 cycle, kept at least
 * START_CLEARANCE away from the sweet spot so the marker never begins on (or
 * right next to) the zone. `rand` is a function returning values in [0, 1).
 */
const START_CLEARANCE = 0.25;
export function pickOffset(center, rand) {
  for (let i = 0; i < 20; i++) {
    const offset = rand() * 2;
    if (Math.abs(markerPos(offset, 0) - center) >= START_CLEARANCE) return offset;
  }
  // Fallback: start at whichever edge is farther away, heading inward.
  return center < 0.5 ? 1 : 0;
}

/** CSS gradient that is greenest at the sweet spot and reddens with distance. */
function meterGradient(center) {
  const pct = (v) => `${(v * 100).toFixed(1)}%`;
  return (
    'linear-gradient(to right, ' +
    `#6b2f2f ${pct(center - 0.5)}, #b08a2e ${pct(center - 0.25)}, ` +
    `#3f9f3f ${pct(center)}, ` +
    `#b08a2e ${pct(center + 0.25)}, #6b2f2f ${pct(center + 0.5)})`
  );
}

// --- Minigame ------------------------------------------------------------

export const oscillatingAim = {
  name: 'oscillating-gauge',
  run(context = {}) {
    return new Promise((resolve) => {
      const forecast = context.forecast || {};
      const critWindow = clamp01(forecast.crit_window ?? 0.1);
      const quality = clamp01(forecast.quality ?? 0.5);

      const center = pickCenter(Math.random());
      const sweepMs = sweepDuration(quality, Math.random());
      const offset = pickOffset(center, Math.random);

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
          <div class="aim-meter" style="background: ${meterGradient(center)}">
            <div class="aim-crit"
                 style="left: ${((center - critWindow / 2) * 100).toFixed(1)}%;
                        width: ${(critWindow * 100).toFixed(1)}%"></div>
            <div class="aim-marker"></div>
          </div>
          <div class="aim-timer"><div class="aim-timer-fill"></div></div>
          ${dmgLine}
          <button type="button" class="aim-fire">Fire</button>
          <button type="button" class="aim-auto">Auto-aim (50%)</button>
          <div class="aim-hint">
            <b>Space</b> or <b>Fire</b> to shoot. Stop near the green for more damage,
            in the gold for a crit. It fires on its own when the timer runs out.
            <b>Esc</b> to auto-aim.
          </div>
        </div>
      `;
      document.body.appendChild(overlay);

      const marker = overlay.querySelector('.aim-marker');
      const timerFill = overlay.querySelector('.aim-timer-fill');
      const totalMs = SWEEPS_ALLOWED * sweepMs;
      let rafId = null;
      let done = false;
      let pos = markerPos(offset, 0);
      const start = performance.now();

      function render() {
        marker.style.left = `${(pos * 100).toFixed(2)}%`;
      }
      render();

      function frame(now) {
        if (done) return;
        const moving = Math.max(0, now - start - READY_MS);
        const sweeps = Math.min(moving / sweepMs, SWEEPS_ALLOWED);
        pos = markerPos(offset, sweeps);
        render();
        timerFill.style.width = `${(100 * (1 - moving / totalMs)).toFixed(1)}%`;
        if (moving >= totalMs) {
          fire(); // out of time: the shot goes off wherever the marker is
          return;
        }
        rafId = requestAnimationFrame(frame);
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

      // Input during the ready pause is ignored, so a reflexive press can't
      // fire before the marker has moved off its (random) starting point.
      const ready = () => performance.now() - start >= READY_MS;
      const fire = () => finish(accuracyAt(pos, center));
      const tryFire = () => {
        if (ready()) fire();
      };
      const auto = () => finish(0.5);

      function onKey(e) {
        if (e.code === 'Space') {
          e.preventDefault();
          e.stopPropagation();
          tryFire();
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
        tryFire();
      });
      overlay.querySelector('.aim-auto').addEventListener('click', (e) => {
        e.stopPropagation();
        auto();
      });
      overlay.querySelector('.aim-meter').addEventListener('click', (e) => {
        e.stopPropagation();
        tryFire();
      });
      // Clicking the dimmed backdrop is a lenient auto-aim.
      overlay.addEventListener('click', (e) => {
        if (e.target === overlay) auto();
      });
    });
  },
};
