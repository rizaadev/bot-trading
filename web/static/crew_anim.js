/* ============================================================================
   Octaviq v8.2 — Living Multi-Strategy Crew Kinetic Units
   9 bespoke horological/cybernetic SVG operatives with real-time telemetry mood,
   WebSocket tick heartbeats, cycle scan ripples, and tactile click inspection.
   ============================================================================ */

(function (global) {
  "use strict";

  const UNIT_META = {
    TREND_RIDER: { code: "TRD-01", accent: "var(--pos)" },
    DIP_HUNTER: { code: "DIP-02", accent: "var(--tech)" },
    BREAKOUT_MOMENTUM: { code: "BRK-03", accent: "var(--accent)" },
    DERIVATIVES_CONTRARIAN: { code: "DRV-04", accent: "var(--neg)" },
    COMPRESSION_BREAKOUT: { code: "SQZ-05", accent: "var(--accent)" },
    MTF_CONFLUENCE: { code: "MTF-06", accent: "var(--pos)" },
    RELATIVE_ALPHA: { code: "REL-07", accent: "var(--tech)" },
    ORDERFLOW_OBI: { code: "OBI-08", accent: "var(--pos)" },
    POST_MACRO_DRIFT: { code: "MAC-09", accent: "var(--accent)" },
  };

  function _svgFrame(id, inner, unitClass) {
    const gradId = `crewCoreGlow_${id}`;
    return `
      <svg class="crew-unit-svg ${unitClass}" viewBox="0 0 64 64" width="54" height="54" aria-hidden="true">
        <defs>
          <radialGradient id="${gradId}" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stop-color="currentColor" stop-opacity="0.32" />
            <stop offset="100%" stop-color="currentColor" stop-opacity="0" />
          </radialGradient>
        </defs>
        <g class="cu-grid" stroke="currentColor" stroke-opacity="0.14" stroke-width="0.7">
          <line x1="32" y1="4" x2="32" y2="60" />
          <line x1="4" y1="32" x2="60" y2="32" />
          <circle cx="32" cy="32" r="25" fill="none" stroke-dasharray="2 3" />
        </g>
        <circle class="cu-aura" cx="32" cy="32" r="22" fill="url(#${gradId})" />
        ${inner}
        <g class="cu-sleep-badge" opacity="0">
          <text x="45" y="16" class="cu-zzz" font-size="8" font-family="monospace" font-weight="700" fill="currentColor">Z</text>
          <text x="51" y="11" class="cu-zzz cu-zzz-2" font-size="6.5" font-family="monospace" font-weight="700" fill="currentColor">z</text>
        </g>
      </svg>
    `;
  }

  function renderUnitSvg(strategyId) {
    const id = String(strategyId || "TREND_RIDER").toUpperCase();
    switch (id) {
      case "TREND_RIDER":
        return _svgFrame(
          id,
          `
          <g class="cu-body cu-trend-craft">
            <path class="cu-thruster" d="M19 42 L11 50 L17 48 L15 54 L23 45 Z" fill="currentColor" opacity="0.75" />
            <polygon points="32,12 48,40 36,36 32,45 28,36 16,40" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" />
            <polygon points="32,18 39,34 32,31 25,34" fill="currentColor" fill-opacity="0.28" />
            <polyline class="cu-chev cu-chev-1" points="25,14 32,7 39,14" fill="none" stroke="currentColor" stroke-width="1.8" />
            <polyline class="cu-chev cu-chev-2" points="27,20 32,14 37,20" fill="none" stroke="currentColor" stroke-width="1.5" opacity="0.65" />
          </g>
          `,
          "cu-type-trend"
        );

      case "DIP_HUNTER":
        return _svgFrame(
          id,
          `
          <circle class="cu-sonar-ring" cx="32" cy="40" r="10" fill="none" stroke="currentColor" stroke-width="1.3" />
          <g class="cu-dip-arm">
            <line x1="32" y1="10" x2="32" y2="28" stroke="currentColor" stroke-width="1.8" stroke-dasharray="3 2" />
            <path d="M23 30 L32 26 L41 30 L38 39 L34 35 L32 41 L30 35 L26 39 Z" fill="currentColor" fill-opacity="0.22" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
            <circle cx="32" cy="43" r="3" fill="currentColor" />
          </g>
          <path d="M12 48 Q22 54 32 49 T52 46" fill="none" stroke="currentColor" stroke-width="1.3" stroke-opacity="0.5" />
          `,
          "cu-type-dip"
        );

      case "BREAKOUT_MOMENTUM":
        return _svgFrame(
          id,
          `
          <g class="cu-brk-gates">
            <path class="cu-gate-l" d="M22 14 L15 20 L15 44 L22 50" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="square" />
            <path class="cu-gate-r" d="M42 14 L49 20 L49 44 L42 50" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="square" />
          </g>
          <g class="cu-brk-bolt">
            <polygon points="34,13 23,34 32,34 29,51 42,29 33,29" fill="currentColor" fill-opacity="0.34" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" />
          </g>
          <circle class="cu-shock-ring" cx="32" cy="32" r="14" fill="none" stroke="currentColor" stroke-width="1.2" />
          `,
          "cu-type-breakout"
        );

      case "DERIVATIVES_CONTRARIAN":
        return _svgFrame(
          id,
          `
          <g class="cu-contra-pistons">
            <path class="cu-piston-t" d="M24 10 L40 10 M32 10 L32 18 M26 18 L38 18" stroke="currentColor" stroke-width="2" stroke-linecap="square" />
            <path class="cu-piston-b" d="M24 54 L40 54 M32 54 L32 46 M26 46 L38 46" stroke="currentColor" stroke-width="2" stroke-linecap="square" />
          </g>
          <g class="cu-contra-prism">
            <polygon points="32,21 43,32 32,43 21,32" fill="currentColor" fill-opacity="0.25" stroke="currentColor" stroke-width="1.9" />
            <circle cx="32" cy="32" r="3.2" fill="currentColor" />
          </g>
          <circle class="cu-flux-arc" cx="32" cy="32" r="19" fill="none" stroke="currentColor" stroke-width="1.4" stroke-dasharray="10 14" />
          `,
          "cu-type-contrarian"
        );

      case "COMPRESSION_BREAKOUT":
        return _svgFrame(
          id,
          `
          <g class="cu-sqz-iris">
            <polygon points="32,12 49,22 49,42 32,52 15,42 15,22" fill="none" stroke="currentColor" stroke-width="1.8" />
            <polygon class="cu-sqz-inner" points="32,19 43,25 43,39 32,45 21,39 21,25" fill="currentColor" fill-opacity="0.22" stroke="currentColor" stroke-width="1.6" />
          </g>
          <circle class="cu-sqz-core" cx="32" cy="32" r="5" fill="currentColor" />
          <g class="cu-sqz-sparks" stroke="currentColor" stroke-width="1.6">
            <line x1="32" y1="6" x2="32" y2="11" />
            <line x1="32" y1="53" x2="32" y2="58" />
            <line x1="6" y1="32" x2="11" y2="32" />
            <line x1="53" y1="32" x2="58" y2="32" />
          </g>
          `,
          "cu-type-squeeze"
        );

      case "MTF_CONFLUENCE":
        return _svgFrame(
          id,
          `
          <g class="cu-mtf-ring-1">
            <circle cx="32" cy="32" r="22" fill="none" stroke="currentColor" stroke-width="1.6" stroke-dasharray="18 8 6 8" />
            <line x1="32" y1="8" x2="32" y2="13" stroke="currentColor" stroke-width="2" />
          </g>
          <g class="cu-mtf-ring-2">
            <circle cx="32" cy="32" r="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-dasharray="14 7" />
            <line x1="32" y1="15" x2="32" y2="20" stroke="currentColor" stroke-width="2" />
          </g>
          <g class="cu-mtf-ring-3">
            <circle cx="32" cy="32" r="8.5" fill="currentColor" fill-opacity="0.2" stroke="currentColor" stroke-width="1.6" />
          </g>
          <circle class="cu-mtf-laser" cx="32" cy="32" r="2.8" fill="currentColor" />
          `,
          "cu-type-mtf"
        );

      case "RELATIVE_ALPHA":
        return _svgFrame(
          id,
          `
          <ellipse cx="32" cy="32" rx="22" ry="11" transform="rotate(-24 32 32)" fill="none" stroke="currentColor" stroke-width="1.3" stroke-opacity="0.45" />
          <circle class="cu-rel-anchor" cx="32" cy="32" r="6.5" fill="currentColor" fill-opacity="0.25" stroke="currentColor" stroke-width="1.7" />
          <circle cx="32" cy="32" r="2.2" fill="currentColor" />
          <g class="cu-rel-sat">
            <circle cx="52" cy="24" r="4" fill="currentColor" />
            <circle cx="52" cy="24" r="7" fill="none" stroke="currentColor" stroke-width="1.1" stroke-opacity="0.6" />
          </g>
          <g class="cu-rel-sat-slow">
            <circle cx="15" cy="40" r="2.4" fill="currentColor" opacity="0.6" />
          </g>
          `,
          "cu-type-relative"
        );

      case "ORDERFLOW_OBI":
        return _svgFrame(
          id,
          `
          <g class="cu-obi-bars">
            <rect class="cu-obi-b1" x="13" y="28" width="5" height="22" rx="1" fill="var(--pos)" opacity="0.88" />
            <rect class="cu-obi-b2" x="20" y="20" width="5" height="30" rx="1" fill="var(--pos)" opacity="0.72" />
            <rect class="cu-obi-a1" x="39" y="22" width="5" height="28" rx="1" fill="var(--neg)" opacity="0.72" />
            <rect class="cu-obi-a2" x="46" y="30" width="5" height="20" rx="1" fill="var(--neg)" opacity="0.88" />
          </g>
          <line x1="12" y1="51" x2="52" y2="51" stroke="currentColor" stroke-width="1.4" stroke-opacity="0.55" />
          <g class="cu-obi-needle">
            <line x1="32" y1="49" x2="32" y2="15" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
            <circle cx="32" cy="14" r="2.6" fill="currentColor" />
          </g>
          `,
          "cu-type-obi"
        );

      case "POST_MACRO_DRIFT":
        return _svgFrame(
          id,
          `
          <circle cx="32" cy="32" r="20" fill="none" stroke="currentColor" stroke-width="1.7" />
          <circle cx="32" cy="32" r="15" fill="none" stroke="currentColor" stroke-width="1" stroke-dasharray="1.5 3.4" />
          <circle class="cu-macro-pulse" cx="32" cy="32" r="11" fill="none" stroke="currentColor" stroke-width="1.2" />
          <g class="cu-macro-hand">
            <line x1="32" y1="32" x2="32" y2="14" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
          </g>
          <circle cx="32" cy="32" r="3" fill="currentColor" />
          <path class="cu-macro-wave" d="M11 16 Q16 11 21 16 M43 16 Q48 11 53 16" fill="none" stroke="currentColor" stroke-width="1.5" />
          `,
          "cu-type-macro"
        );

      default:
        return renderUnitSvg("TREND_RIDER");
    }
  }

  class CrewAnimationManager {
    constructor() {
      this._bursts = new Map();
      this._lastTickFlash = new Map();
      this._crewSnapshot = new Map();
      this._sweepTimer = null;
    }

    deriveMood(crew) {
      if (!crew) return "idle";
      if (crew.status === "PAUSED") return "paused";
      if (crew.status === "THROTTLED") return "throttled";
      if (Number(crew.open_positions || 0) > 0) return "holding";
      if (Array.isArray(crew.watching_symbols) && crew.watching_symbols.length > 0) return "watching";
      return "idle";
    }

    moodLabel(crew, mood) {
      if (mood === "holding") {
        const syms = (crew.holding_symbols || []).slice(0, 2).join(",");
        return `LIVE · ${syms || "HOLD"}`;
      }
      if (mood === "paused") return "SLEEP · PAUSED";
      if (mood === "throttled") return "CAUTION · 0.5×";
      if (mood === "watching") {
        const syms = (crew.watching_symbols || []).slice(0, 2).join(",");
        return `TARGET · ${syms}`;
      }
      return "PATROL · READY";
    }

    getUnitAccent(strategyId, mood) {
      if (mood === "paused") return "var(--neg)";
      if (mood === "throttled") return "var(--accent)";
      if (mood === "holding") return "var(--pos)";
      return (UNIT_META[strategyId] && UNIT_META[strategyId].accent) || "var(--tech)";
    }

    _activeBurst(strategyId) {
      const b = this._bursts.get(strategyId);
      if (!b) return null;
      if (Date.now() > b.expiresAt) {
        this._bursts.delete(strategyId);
        return null;
      }
      return b;
    }

    triggerReaction(strategyId, kind = "scan", note = "", durationMs = 3200) {
      const id = String(strategyId || "").toUpperCase();
      if (!id) return;
      const expiresAt = Date.now() + durationMs;
      this._bursts.set(id, { kind, note: String(note || ""), expiresAt });

      const card = document.querySelector(`.crew-card[data-crew-id="${CSS.escape(id)}"]`);
      if (card) {
        this._applyBurstToCard(card, id);
        setTimeout(() => {
          const cur = this._bursts.get(id);
          if (!cur || Date.now() >= cur.expiresAt) {
            this._bursts.delete(id);
            const liveCard = document.querySelector(`.crew-card[data-crew-id="${CSS.escape(id)}"]`);
            if (liveCard) this._clearBurstOnCard(liveCard);
          }
        }, durationMs + 60);
      }
    }

    _applyBurstToCard(card, strategyId) {
      const b = this._activeBurst(strategyId);
      if (!b) {
        this._clearBurstOnCard(card);
        return;
      }
      card.classList.remove("is-burst-pos", "is-burst-neg", "is-burst-scan", "is-burst-tick");
      // Force reflow only on explicit burst change so animation replays cleanly
      void card.offsetWidth;
      const cls =
        b.kind === "pos"
          ? "is-burst-pos"
          : b.kind === "neg"
          ? "is-burst-neg"
          : b.kind === "tick"
          ? "is-burst-tick"
          : "is-burst-scan";
      card.classList.add(cls);
      const pill = card.querySelector(".crew-callout");
      if (pill) {
        if (b.note) {
          pill.textContent = b.note;
          pill.classList.remove("hidden");
        } else {
          pill.classList.add("hidden");
        }
      }
    }

    _clearBurstOnCard(card) {
      card.classList.remove("is-burst-pos", "is-burst-neg", "is-burst-scan", "is-burst-tick");
      const pill = card.querySelector(".crew-callout");
      if (pill) pill.classList.add("hidden");
    }

    triggerCycleSweep() {
      const grid = document.getElementById("strategyCrewGrid");
      if (!grid) return;
      const cards = Array.from(grid.querySelectorAll(".crew-card"));
      if (this._sweepTimer) {
        clearTimeout(this._sweepTimer);
        this._sweepTimer = null;
      }
      cards.forEach((card, idx) => {
        setTimeout(() => {
          card.classList.remove("is-sweeping");
          void card.offsetWidth;
          card.classList.add("is-sweeping");
        }, idx * 75);
      });
      this._sweepTimer = setTimeout(() => {
        cards.forEach((card) => card.classList.remove("is-sweeping"));
      }, cards.length * 75 + 950);
    }

    pulseForTick(symbol, dir) {
      if (!symbol || dir === 0) return;
      const symU = String(symbol).toUpperCase();
      const now = Date.now();
      this._crewSnapshot.forEach((crew, id) => {
        const holds = Array.isArray(crew.holding_symbols) && crew.holding_symbols.some((s) => String(s).toUpperCase() === symU);
        const watches = Array.isArray(crew.watching_symbols) && crew.watching_symbols.some((s) => String(s).toUpperCase() === symU);
        if (!holds && !watches) return;
        const last = this._lastTickFlash.get(id) || 0;
        if (now - last < 1400) return;
        this._lastTickFlash.set(id, now);
        const card = document.querySelector(`.crew-card[data-crew-id="${CSS.escape(id)}"]`);
        if (!card) return;
        card.classList.remove("is-tick-up", "is-tick-down");
        void card.offsetWidth;
        card.classList.add(dir > 0 ? "is-tick-up" : "is-tick-down");
        setTimeout(() => card.classList.remove("is-tick-up", "is-tick-down"), 650);
      });
    }

    renderInto(container, crewList, helpers) {
      if (!container || !Array.isArray(crewList)) return;
      const { escapeHtml, fmtUsd, onInspect } = helpers;

      this._crewSnapshot.clear();
      crewList.forEach((c) => this._crewSnapshot.set(c.id, c));

      const existingIds = Array.from(container.querySelectorAll(".crew-card")).map((el) => el.dataset.crewId);
      const nextIds = crewList.map((c) => c.id);
      const canPatchInPlace =
        existingIds.length === nextIds.length && existingIds.every((id, i) => id === nextIds[i]);

      if (!canPatchInPlace) {
        container.innerHTML = crewList
          .map((c) => {
            const code = (UNIT_META[c.id] && UNIT_META[c.id].code) || "CREW";
            return `
              <div class="crew-card" data-crew-id="${escapeHtml(c.id)}" data-crew-mood="idle" tabindex="0" role="button" title="Klik untuk inspeksi unit ${escapeHtml(c.name)}">
                <div class="crew-scan-sweep" aria-hidden="true"></div>
                <div class="crew-callout mono hidden" aria-live="polite"></div>
                <div class="crew-card-top">
                  <div class="crew-avatar-wrap">
                    <div class="crew-unit-stage" style="color:var(--tech);">
                      ${renderUnitSvg(c.id)}
                    </div>
                  </div>
                  <div class="crew-id-col">
                    <div class="crew-title-row">
                      <span class="crew-code mono">${code}</span>
                      <span class="crew-name mono">${escapeHtml(c.name)}</span>
                    </div>
                    <div class="crew-role">${escapeHtml(c.role)}</div>
                    <div class="crew-mood-line mono">
                      <i class="crew-live-led" aria-hidden="true"></i>
                      <span class="crew-mood-text">PATROL · READY</span>
                    </div>
                  </div>
                  <span class="crew-status-stamp stamp stamp-pos">ACTIVE</span>
                </div>
                <div class="crew-stats mono">
                  <div class="crew-stat-cell"><span>SLEEVE</span><strong class="crew-v-sleeve">--</strong></div>
                  <div class="crew-stat-cell"><span>WIN RATE</span><strong class="crew-v-wr">--</strong></div>
                  <div class="crew-stat-cell"><span>REALIZED</span><strong class="crew-v-pnl">--</strong></div>
                </div>
                <div class="crew-foot mono">
                  <span class="crew-v-meta">--</span>
                  <span class="crew-v-tags text-accent">SCANNING</span>
                </div>
              </div>
            `;
          })
          .join("");

        container.querySelectorAll(".crew-card").forEach((card) => {
          const cid = card.dataset.crewId;
          const handleInspect = () => {
            const crewObj = this._crewSnapshot.get(cid);
            if (!crewObj) return;
            this.triggerReaction(
              cid,
              crewObj.status === "PAUSED" ? "neg" : "scan",
              `${UNIT_META[cid]?.code || cid} · SL×${crewObj.sl_mult_factor} TP×${crewObj.tp_mult_factor}`,
              2600
            );
            if (typeof onInspect === "function") onInspect(crewObj);
          };
          card.addEventListener("click", handleInspect);
          card.addEventListener("keydown", (ev) => {
            if (ev.key === "Enter" || ev.key === " ") {
              ev.preventDefault();
              handleInspect();
            }
          });
        });
      }

      // Smooth in-place patch: keeps running SVG animations unbroken!
      crewList.forEach((c) => {
        const card = container.querySelector(`.crew-card[data-crew-id="${CSS.escape(c.id)}"]`);
        if (!card) return;
        const mood = this.deriveMood(c);
        const accent = this.getUnitAccent(c.id, mood);
        const stCls = c.status === "ACTIVE" ? "stamp-pos" : c.status === "THROTTLED" ? "stamp-warn" : "stamp-neg";
        const pnl = Number(c.total_pnl || 0);
        const pnlCls = pnl >= 0 ? "text-pos" : "text-neg";
        const isHolding = Number(c.open_positions || 0) > 0;
        const isWatching = !isHolding && Array.isArray(c.watching_symbols) && c.watching_symbols.length > 0;

        card.setAttribute("data-crew-mood", mood);
        card.classList.toggle("is-holding", isHolding);
        card.classList.toggle("is-watching", isWatching);
        card.classList.toggle("is-paused", c.status === "PAUSED");
        card.classList.toggle("is-throttled", c.status === "THROTTLED");

        const stage = card.querySelector(".crew-unit-stage");
        if (stage) stage.style.color = accent;

        const moodTxt = card.querySelector(".crew-mood-text");
        if (moodTxt) moodTxt.textContent = this.moodLabel(c, mood);

        const badge = card.querySelector(".crew-status-stamp");
        if (badge) {
          badge.className = `crew-status-stamp stamp ${stCls}`;
          badge.textContent = c.status;
        }

        const slEl = card.querySelector(".crew-v-sleeve");
        if (slEl) slEl.textContent = `${c.sleeve_weight_pct}%`;

        const wrEl = card.querySelector(".crew-v-wr");
        if (wrEl) wrEl.textContent = `${Number(c.win_rate_pct || 0).toFixed(0)}%`;

        const pnlEl = card.querySelector(".crew-v-pnl");
        if (pnlEl) {
          pnlEl.className = `crew-v-pnl ${pnlCls}`;
          pnlEl.textContent = `${pnl >= 0 ? "+" : ""}${fmtUsd(pnl)}`;
        }

        const metaEl = card.querySelector(".crew-v-meta");
        if (metaEl) metaEl.textContent = `${c.trades} TRADES · SL×${c.sl_mult_factor ?? 1} TP×${c.tp_mult_factor ?? 1}`;

        const tagsEl = card.querySelector(".crew-v-tags");
        if (tagsEl) {
          const tags =
            c.holding_symbols && c.holding_symbols.length
              ? `HOLD: ${c.holding_symbols.join(", ")}`
              : c.watching_symbols && c.watching_symbols.length
              ? `WATCH: ${c.watching_symbols.join(", ")}`
              : c.health_note || "SCANNING";
          tagsEl.textContent = tags;
        }

        this._applyBurstToCard(card, c.id);
      });
    }
  }

  global.OctaviqCrewAnim = new CrewAnimationManager();
})(window);
