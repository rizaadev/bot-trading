/* ============================================================================
   Octaviq v7.1 — Octaviq Sentinel MK-VIII: Precision Horological Kinetic Automaton
   Conforms strictly to docs/UI_DESIGN_SYSTEM.md (Obsidian Graphite & Titanium Signal)
   - High-contrast bi-metallic chassis (#050608 outline, #2D3445 armor, #A2ACC2 bevel)
   - Asymmetric 8-leg 2-link IK with sculpted femur armor polygons & servo bearings
   - Split-plate cephalothorax, gaze-tracking 6-optic visor & dual pedipalps
   - 3-tier chevron abdomen + horological Tourbillon Tick Reactor (real WS telemetry)
   - Zero-collision 45-degree callout pill, negative-space waypoints & dblclick summon
   ============================================================================ */

(function (global) {
  "use strict";

  const TOKENS = {
    outline: "#050608",
    voidBg: "#08090B",
    paneBg: "#0D0E12",
    recess: "#11141B",
    surface: "#1B202C",
    armorMid: "#2D3445",
    titaniumDim: "#5A647B",
    titanium: "#768199",
    titaniumBright: "#A2ACC2",
    chromeEdge: "#CFD6E6",
    hairline: "#1C1E24",
    ink: "#F2F3F5",
    inkSec: "#C9CFDC",
    inkMuted: "#6A7080",
    accent: "#E5A93C",
    pos: "#16C784",
    neg: "#EA4359",
    tech: "#5B9BF8",
  };

  /* -------------------- Subtle Tactical Audio Feedback (Default OFF) -------------------- */
  class TacticalAudio {
    constructor() {
      this.ctx = null;
      try {
        const v = localStorage.getItem("octaviq_audio_enabled") ?? localStorage.getItem("aegis_audio_enabled");
        this.enabled = v === "1";
      } catch {
        this.enabled = false;
      }
    }

    _ensureCtx() {
      if (!this.enabled) return null;
      const Ctx = global.AudioContext || global.webkitAudioContext;
      if (!Ctx) return null;
      if (!this.ctx) this.ctx = new Ctx();
      if (this.ctx.state === "suspended") this.ctx.resume().catch(() => {});
      return this.ctx;
    }

    toggle() {
      this.enabled = !this.enabled;
      try {
        localStorage.setItem("octaviq_audio_enabled", this.enabled ? "1" : "0");
      } catch {
        // ignore storage errors
      }
      if (this.enabled) this.play("ping");
      return this.enabled;
    }

    play(kind) {
      const ctx = this._ensureCtx();
      if (!ctx) return;
      const now = ctx.currentTime;
      const tone = (freq, start, dur, vol, type = "sine") => {
        try {
          const osc = ctx.createOscillator();
          const gain = ctx.createGain();
          osc.type = type;
          osc.frequency.setValueAtTime(freq, start);
          gain.gain.setValueAtTime(0.0001, start);
          gain.gain.linearRampToValueAtTime(vol, start + 0.01);
          gain.gain.exponentialRampToValueAtTime(0.0001, start + dur);
          osc.connect(gain);
          gain.connect(ctx.destination);
          osc.start(start);
          osc.stop(start + dur + 0.02);
        } catch {
          // ignore audio errors
        }
      };

      if (kind === "ping") {
        tone(780, now, 0.075, 0.022, "triangle");
      } else if (kind === "scan") {
        tone(540, now, 0.055, 0.018, "sine");
        tone(720, now + 0.055, 0.065, 0.018, "sine");
      } else if (kind === "approve") {
        tone(660, now, 0.085, 0.028, "sine");
        tone(990, now + 0.075, 0.13, 0.03, "sine");
      } else if (kind === "alert") {
        tone(310, now, 0.11, 0.032, "triangle");
        tone(220, now + 0.1, 0.16, 0.03, "sawtooth");
      }
    }
  }

  /* -------------------- Math Utilities -------------------- */
  function clamp(v, lo, hi) {
    return v < lo ? lo : v > hi ? hi : v;
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function wrapAngle(a) {
    while (a > Math.PI) a -= Math.PI * 2;
    while (a < -Math.PI) a += Math.PI * 2;
    return a;
  }

  function lerpAngle(a, b, t) {
    return a + wrapAngle(b - a) * t;
  }

  function dist(x1, y1, x2, y2) {
    return Math.hypot(x2 - x1, y2 - y1);
  }

  function hexToRgba(hex, alpha) {
    const clean = String(hex || "#E5A93C").replace("#", "");
    const full = clean.length === 3 ? clean.split("").map((c) => c + c).join("") : clean;
    const r = parseInt(full.slice(0, 2), 16) || 229;
    const g = parseInt(full.slice(2, 4), 16) || 169;
    const b = parseInt(full.slice(4, 6), 16) || 60;
    return `rgba(${r}, ${g}, ${b}, ${clamp(alpha, 0, 1).toFixed(3)})`;
  }

  /* -------------------- Octaviq Sentinel MK-VIII Arachnid Spec (~1.4x Sweep) -------------------- */
  // Left front->rear: 0..3 | Right front->rear: 4..7 (asymmetric predatory proportions)
  const LEG_SPECS = [
    { side: -1, socketAngle: -0.58, restAngle: -0.78, radius: 54, femur: 25, tibia: 34, group: 0 }, // L0 front sweep
    { side: -1, socketAngle: -1.16, restAngle: -1.32, radius: 50, femur: 23, tibia: 31, group: 1 }, // L1
    { side: -1, socketAngle: -1.86, restAngle: -1.96, radius: 48, femur: 22, tibia: 30, group: 0 }, // L2
    { side: -1, socketAngle: -2.46, restAngle: -2.50, radius: 55, femur: 25, tibia: 34, group: 1 }, // L3 rear anchor
    { side: +1, socketAngle: +0.58, restAngle: +0.78, radius: 54, femur: 25, tibia: 34, group: 1 }, // R0 front sweep
    { side: +1, socketAngle: +1.16, restAngle: +1.32, radius: 50, femur: 23, tibia: 31, group: 0 }, // R1
    { side: +1, socketAngle: +1.86, restAngle: +1.96, radius: 48, femur: 22, tibia: 30, group: 1 }, // R2
    { side: +1, socketAngle: +2.46, restAngle: +2.50, radius: 55, femur: 25, tibia: 34, group: 0 }, // R3 rear anchor
  ];

  class OctaviqSentinel {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.ctx = canvas ? canvas.getContext("2d") : null;
      this.onInspectChange = typeof opts.onInspectChange === "function" ? opts.onInspectChange : null;

      try {
        const stored =
          localStorage.getItem("octaviq_roam_enabled") ?? localStorage.getItem("aegis_roam_enabled");
        this.roamEnabled = stored === null ? true : stored === "1";
      } catch {
        this.roamEnabled = true;
      }

      this.reducedMotion =
        document.documentElement.getAttribute("data-motion") === "reduced" ||
        (typeof global.matchMedia === "function" &&
          global.matchMedia("(prefers-reduced-motion: reduce)").matches);

      this.width = global.innerWidth || 1280;
      this.height = global.innerHeight || 800;
      this.dpr = 1;

      // Modes: STANDBY | PATROL | SCANNING | AI_VALIDATING | EXECUTING | LOCKDOWN
      this.baseMode = "STANDBY";
      this.mode = "STANDBY";
      this.activityUntil = 0;
      this.activitySentiment = "accent";
      this.activityNote = "";
      this.inspectedLabel = "--";

      // Strictly grounded real-state telemetry context (zero fake metrics)
      this.telemetryContext = {
        symbol: "",
        price: 0,
        signal: "",
        probUp: null,
        regime: "",
        crew: "",
        evNetPct: null,
      };

      this.watchlist = ["BTC/USDT", "ETH/USDT", "SOL/USDT"];
      this.scansMap = {};
      this.quotesMap = {};
      this.tickTimestamps = [];
      this.tickPulse = 0;
      this.reactorAngle = 0;
      this.counterRotorAngle = 0;

      // Kinematics
      this.pos = { x: Math.max(260, this.width - 455), y: 245 };
      this.vel = { x: 0, y: 0 };
      this.heading = Math.PI * 0.78;
      this.abdomenAngle = this.heading + Math.PI;
      this.abdomenAngVel = 0;
      this.chassisBob = 0;
      this.palpPhase = 0;
      this.scanBeamAlpha = 0;
      this.eyeGazeAngle = 0;

      // Waypoints & intelligent anti-blocking
      this.waypoints = [];
      this.waypointIdx = 0;
      this.target = { x: this.pos.x, y: this.pos.y, label: "CHART" };
      this.pauseUntil = 0;
      this.summonUntil = 0;
      this.cursor = { x: -999, y: -999 };
      this.hoverObstructing = false;
      this.globalOpacity = 1;

      this.legs = [];
      this.ripples = [];
      this.microSparks = [];

      this._rafId = null;
      this._running = false;
      this._lastTime = performance.now();
      this._lastWaypointsCollect = 0;

      this._initLegs();

      this._onResize = () => this._handleResize();
      this._onPointerMove = (e) => {
        this.cursor.x = e.clientX;
        this.cursor.y = e.clientY;
        this._evaluateHoverClearance(e.target);
      };
      this._onDblClick = (e) => {
        if (!this.roamEnabled) return;
        const el = e.target;
        if (el && typeof el.closest === "function") {
          if (el.closest("input, select, textarea, button, a, .modal-card, .auth-panel")) return;
        }
        this.summonTo(e.clientX, e.clientY, this.telemetryContext.symbol || "INSPECT", 3800);
        this.triggerActivity("SCANNING", { symbol: this.telemetryContext.symbol || "INSPECT" });
      };
      this._onVisibilityChange = () => {
        if (document.hidden) {
          this._pauseLoop();
        } else if (this.roamEnabled && !this._running) {
          this._startLoop();
        }
      };

      global.addEventListener("resize", this._onResize);
      global.addEventListener("pointermove", this._onPointerMove, { passive: true });
      global.addEventListener("dblclick", this._onDblClick, { passive: true });
      document.addEventListener("visibilitychange", this._onVisibilityChange);

      this._handleResize();
      this._collectWaypoints();
      this.setRoamEnabled(this.roamEnabled);
    }

    _initLegs() {
      this.legs = LEG_SPECS.map((spec, idx) => {
        const angle = this.heading + spec.restAngle;
        const fx = this.pos.x + Math.cos(angle) * spec.radius;
        const fy = this.pos.y + Math.sin(angle) * spec.radius;
        return {
          idx,
          spec,
          footX: fx,
          footY: fy,
          startX: fx,
          startY: fy,
          goalX: fx,
          goalY: fy,
          stepping: false,
          stepProgress: 1,
          stepHeight: 0,
        };
      });
    }

    _handleResize() {
      if (!this.canvas) return;
      this.width = global.innerWidth || 1280;
      this.height = global.innerHeight || 800;
      this.dpr = clamp(global.devicePixelRatio || 1, 1, 2);
      this.canvas.width = Math.min(3840, Math.floor(this.width * this.dpr));
      this.canvas.height = Math.min(2160, Math.floor(this.height * this.dpr));
      if (this.ctx) {
        this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      }
      this.pos.x = clamp(this.pos.x, 60, this.width - 60);
      this.pos.y = clamp(this.pos.y, 56, this.height - 56);
      this._collectWaypoints();
    }

    _evaluateHoverClearance(el) {
      if (!el || typeof el.closest !== "function") {
        this.hoverObstructing = false;
        return;
      }
      const overSensitive = Boolean(
        el.closest("#mainChart, #paperEquityChart, .data-table, form, .modal-card, .auth-panel")
      );
      const nearSpider = dist(this.cursor.x, this.cursor.y, this.pos.x, this.pos.y) < 88;
      this.hoverObstructing = overSensitive || nearSpider;
    }

    setRoamEnabled(enabled) {
      this.roamEnabled = Boolean(enabled);
      try {
        localStorage.setItem("octaviq_roam_enabled", this.roamEnabled ? "1" : "0");
      } catch {
        // ignore storage errors
      }
      if (!this.canvas) return this.roamEnabled;

      if (this.roamEnabled) {
        this.canvas.classList.remove("hidden");
        this._handleResize();
        this._collectWaypoints();
        if (!document.hidden) this._startLoop();
      } else {
        this.canvas.classList.add("hidden");
        this.stop();
      }
      return this.roamEnabled;
    }

    toggleRoam() {
      return this.setRoamEnabled(!this.roamEnabled);
    }

    _startLoop() {
      if (this._running || !this.canvas || !this.ctx || !this.roamEnabled) return;
      this._running = true;
      this._lastTime = performance.now();
      const tick = (now) => {
        if (!this._running) return;
        const dt = clamp((now - this._lastTime) / 1000, 0.004, 0.05);
        this._lastTime = now;
        this._update(dt, now);
        this._render(now);
        this._rafId = global.requestAnimationFrame(tick);
      };
      this._rafId = global.requestAnimationFrame(tick);
    }

    _pauseLoop() {
      this._running = false;
      if (this._rafId !== null) {
        global.cancelAnimationFrame(this._rafId);
        this._rafId = null;
      }
    }

    stop() {
      this._pauseLoop();
    }

    destroy() {
      this.stop();
      global.removeEventListener("resize", this._onResize);
      global.removeEventListener("pointermove", this._onPointerMove);
      global.removeEventListener("dblclick", this._onDblClick);
      document.removeEventListener("visibilitychange", this._onVisibilityChange);
    }

    setWatchlist(watchlist = [], scans = [], quotesMap = {}) {
      if (Array.isArray(watchlist) && watchlist.length) {
        this.watchlist = watchlist.slice(0, 10);
      }
      this.scansMap = {};
      for (const s of scans || []) {
        if (s && s.symbol) this.scansMap[s.symbol] = s;
      }
      this.quotesMap = quotesMap || {};
    }

    setBaseMode(mode) {
      const m = String(mode || "STANDBY").toUpperCase();
      this.baseMode = m;
      if (performance.now() >= this.activityUntil) {
        this.mode = m;
      }
    }

    setTelemetryContext(ctx = {}) {
      if (!ctx || typeof ctx !== "object") return;
      this.telemetryContext = {
        symbol: ctx.symbol != null ? String(ctx.symbol) : this.telemetryContext.symbol,
        price: Number.isFinite(Number(ctx.price)) ? Number(ctx.price) : this.telemetryContext.price,
        signal: ctx.signal != null ? String(ctx.signal) : this.telemetryContext.signal,
        probUp:
          ctx.probUp != null && Number.isFinite(Number(ctx.probUp))
            ? Number(ctx.probUp)
            : this.telemetryContext.probUp,
        regime: ctx.regime != null ? String(ctx.regime) : this.telemetryContext.regime,
        crew: ctx.crew != null ? String(ctx.crew) : (this.telemetryContext.crew || ""),
        evNetPct:
          ctx.evNetPct != null && Number.isFinite(Number(ctx.evNetPct))
            ? Number(ctx.evNetPct)
            : (this.telemetryContext.evNetPct ?? null),
      };
    }

    setReducedMotion(flag) {
      this.reducedMotion = Boolean(flag);
      if (this.reducedMotion) {
        this.microSparks = [];
      }
    }

    triggerActivity(mode, info = {}) {
      const m = String(mode || "SCANNING").toUpperCase();
      this.mode = m;
      this.activityUntil = performance.now() + (m === "EXECUTING" ? 4400 : 3400);
      this.activitySentiment =
        info.sentiment || (m === "LOCKDOWN" ? "neg" : m === "AI_VALIDATING" ? "tech" : "accent");
      this.activityNote = info.note ? String(info.note).slice(0, 42) : "";

      if (info.symbol) this._setInspected(String(info.symbol));
      this.tickPulse = clamp(this.tickPulse + 0.65, 0, 1.5);

      if (this.roamEnabled) {
        let steered = false;
        if (info.targetSelector) {
          const el = document.querySelector(info.targetSelector);
          if (el) {
            const r = el.getBoundingClientRect();
            if (r.width > 0 && r.height > 0 && r.bottom > 70 && r.top < this.height - 50) {
              const tx = clamp(r.right - 74, 72, this.width - 72);
              const ty = clamp(r.top + Math.min(46, r.height * 0.4), 76, this.height - 64);
              this.target = { x: tx, y: ty, label: info.symbol || m };
              this.pauseUntil = performance.now() + 1050;
              steered = true;
            }
          }
        }
        if (!steered && info.symbol) {
          const wp = this.waypoints.find(
            (w) => w.label === info.symbol || w.label.includes(info.symbol)
          );
          if (wp) {
            this.target = { x: wp.x, y: wp.y, label: wp.label };
            this.pauseUntil = performance.now() + 950;
          }
        }
      }
      if (!this.reducedMotion) {
        this._emitMicroSparks(this.pos.x, this.pos.y, this._modeColor(), 6);
      }
    }

    onTick(symbol, price, dir = 0) {
      const now = performance.now();
      this.tickTimestamps.push(now);
      const cutoff = now - 60_000;
      while (this.tickTimestamps.length && this.tickTimestamps[0] < cutoff) {
        this.tickTimestamps.shift();
      }
      this.tickPulse = clamp(this.tickPulse + 0.34, 0, 1.3);
      if (symbol && price) {
        this.quotesMap[symbol] = {
          ...(this.quotesMap[symbol] || {}),
          price: Number(price),
        };
        if (symbol === this.telemetryContext.symbol || !this.telemetryContext.symbol) {
          this.telemetryContext.symbol = symbol;
          this.telemetryContext.price = Number(price);
        }
      }
      if (dir !== 0 && !this.reducedMotion) {
        const col = dir > 0 ? TOKENS.pos : TOKENS.neg;
        this._emitMicroSparks(this.pos.x, this.pos.y, col, 3);
      }
    }

    getTicksPerMinute() {
      const cutoff = performance.now() - 60_000;
      while (this.tickTimestamps.length && this.tickTimestamps[0] < cutoff) {
        this.tickTimestamps.shift();
      }
      return this.tickTimestamps.length;
    }

    summonTo(x, y, label = "INSPECT", durationMs = 3800) {
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      const clampedX = clamp(x, 62, this.width - 62);
      const clampedY = clamp(y, 64, this.height - 58);
      this.target = { x: clampedX, y: clampedY, label };
      this.pauseUntil = performance.now() + 300;
      this.summonUntil = performance.now() + durationMs;
      this._setInspected(label);
    }

    _setInspected(label) {
      const next = label || "--";
      if (this.inspectedLabel !== next) {
        this.inspectedLabel = next;
        if (this.onInspectChange) this.onInspectChange(next);
      }
    }

    _modeColor() {
      if (this.mode === "LOCKDOWN") return TOKENS.neg;
      if (this.mode === "EXECUTING") {
        if (this.activitySentiment === "neg") return TOKENS.neg;
        if (this.activitySentiment === "pos") return TOKENS.pos;
        return TOKENS.accent;
      }
      if (this.mode === "AI_VALIDATING") return TOKENS.tech;
      if (this.mode === "PATROL") return TOKENS.pos;
      return TOKENS.accent;
    }

    _emitMicroSparks(x, y, color, count = 4) {
      for (let i = 0; i < count; i++) {
        const a = Math.random() * Math.PI * 2;
        const spd = 22 + Math.random() * 40;
        this.microSparks.push({
          x,
          y,
          vx: Math.cos(a) * spd,
          vy: Math.sin(a) * spd,
          life: 1,
          decay: 1.7 + Math.random() * 1.4,
          color,
        });
      }
      if (this.microSparks.length > 42) {
        this.microSparks.splice(0, this.microSparks.length - 42);
      }
    }

    _collectWaypoints() {
      const pts = [];
      const w = this.width;
      const h = this.height;
      const safeAdd = (x, y, label) => {
        if (!Number.isFinite(x) || !Number.isFinite(y)) return;
        if (x < 60 || x > w - 60 || y < 60 || y > h - 56) return;
        pts.push({ x, y, label });
      };
      const isHiddenOrZero = (el) => {
        if (!el) return true;
        const r = el.getBoundingClientRect();
        return r.width <= 0 || r.height <= 0;
      };

      // Priority 1: Clean negative-space chart inset corners (well below chart-bar controls)
      const mainChart = document.querySelector("#mainChart");
      if (!isHiddenOrZero(mainChart)) {
        const r = mainChart.getBoundingClientRect();
        safeAdd(r.right - 165, r.top + 108, this.telemetryContext.symbol || "CHART");
        safeAdd(r.left + 110, r.top + 108, "EMA GRID");
        const obPane = document.querySelector("#miniOrderBookPane");
        if (!isHiddenOrZero(obPane)) {
          const ro = obPane.getBoundingClientRect();
          safeAdd(ro.right - 56, ro.top + 48, "ORDER BOOK");
        }
        const funnelPane = document.querySelector("#decisionFunnelPane");
        if (!isHiddenOrZero(funnelPane)) {
          const rf = funnelPane.getBoundingClientRect();
          safeAdd(rf.right - 68, rf.top + 38, "FUNNEL");
        }
        const crewPane = document.querySelector("#crewPipelinePane");
        if (!isHiddenOrZero(crewPane)) {
          const rc = crewPane.getBoundingClientRect();
          safeAdd(rc.right - 68, rc.top + 44, this.telemetryContext.crew || "CREW");
        }
        document.querySelectorAll("#sidebarWatchlist .watch-row").forEach((row) => {
          if (isHiddenOrZero(row)) return;
          const rw = row.getBoundingClientRect();
          const sym = row.dataset.watchSym || row.dataset.symbol || "PAIR";
          safeAdd(rw.right + 14, rw.top + rw.height * 0.5, sym);
        });
      } else {
        // Non-chart workspaces (Settings / Portfolio / Models): patrol right-hand margin without crossing form text
        safeAdd(w - 92, 210, "GUARD NE");
        safeAdd(w - 92, h * 0.52, "GUARD E");
        safeAdd(w - 92, h - 92, "GUARD SE");
      }

      this.waypoints = pts;
      if (this.waypointIdx >= pts.length) this.waypointIdx = 0;
    }

    _pickNextWaypoint(now) {
      if (!this.waypoints.length) this._collectWaypoints();
      if (!this.waypoints.length) return;
      this.waypointIdx = (this.waypointIdx + 1) % this.waypoints.length;
      const wp = this.waypoints[this.waypointIdx];
      this.target = { x: wp.x, y: wp.y, label: wp.label };
      this._setInspected(wp.label);
      this.pauseUntil = now + (this.mode === "STANDBY" ? 3800 : 2100);
    }

    _update(dt, now) {
      if (now >= this.activityUntil && this.mode !== this.baseMode) {
        this.mode = this.baseMode;
      }

      if (now - this._lastWaypointsCollect > 3500) {
        this._lastWaypointsCollect = now;
        this._collectWaypoints();
      }

      const nearCursor = dist(this.cursor.x, this.cursor.y, this.pos.x, this.pos.y) < 88;
      const targetAlpha = this.hoverObstructing || nearCursor ? 0.24 : 0.96;
      this.globalOpacity = lerp(this.globalOpacity, targetAlpha, clamp(dt * 8, 0, 1));

      this.tickPulse = Math.max(0, this.tickPulse - dt * 0.85);
      const tpm = this.getTicksPerMinute();
      const baseSpin = this.mode === "LOCKDOWN" ? 0.35 : this.mode === "PATROL" ? 1.65 : 0.65;
      const spinVel = baseSpin + Math.min(4.2, tpm * 0.05) + this.tickPulse * 2.8;
      this.reactorAngle = (this.reactorAngle + dt * spinVel) % (Math.PI * 2);
      this.counterRotorAngle = (this.counterRotorAngle - dt * spinVel * 0.72) % (Math.PI * 2);
      this.palpPhase += dt * (this.mode === "SCANNING" || this.mode === "AI_VALIDATING" ? 10.5 : 3.4);
      this.scanBeamAlpha = lerp(
        this.scanBeamAlpha,
        this.mode === "SCANNING" || this.mode === "AI_VALIDATING" ? 1.0 : 0.14,
        clamp(dt * 5, 0, 1)
      );

      // Smoothly converge ocular gaze toward active target or cursor
      const lookTargetX = this.cursor.x > 0 && dist(this.pos.x, this.pos.y, this.cursor.x, this.cursor.y) < 320 ? this.cursor.x : this.target.x;
      const lookTargetY = this.cursor.x > 0 && dist(this.pos.x, this.pos.y, this.cursor.x, this.cursor.y) < 320 ? this.cursor.y : this.target.y;
      const desiredGaze = wrapAngle(Math.atan2(lookTargetY - this.pos.y, lookTargetX - this.pos.x) - this.heading);
      this.eyeGazeAngle = lerp(this.eyeGazeAngle, clamp(desiredGaze, -0.45, 0.45), clamp(dt * 7, 0, 1));

      for (let i = this.ripples.length - 1; i >= 0; i--) {
        const rp = this.ripples[i];
        rp.r += dt * 26;
        rp.alpha -= dt * 1.5;
        if (rp.alpha <= 0) this.ripples.splice(i, 1);
      }

      for (let i = this.microSparks.length - 1; i >= 0; i--) {
        const sp = this.microSparks[i];
        sp.x += sp.vx * dt;
        sp.y += sp.vy * dt;
        sp.vx *= 0.94;
        sp.vy *= 0.94;
        sp.life -= dt * sp.decay;
        if (sp.life <= 0) this.microSparks.splice(i, 1);
      }

      if (this.reducedMotion) {
        this._updateLegs(0, 0);
        return;
      }

      const d = dist(this.pos.x, this.pos.y, this.target.x, this.target.y);
      const speedCap =
        this.mode === "EXECUTING"
          ? 140
          : this.mode === "SCANNING" || this.mode === "AI_VALIDATING"
          ? 96
          : this.mode === "PATROL"
          ? 70
          : this.mode === "LOCKDOWN"
          ? 24
          : 38;

      if (d > 6) {
        const dirAngle = Math.atan2(this.target.y - this.pos.y, this.target.x - this.pos.x);
        this.heading = lerpAngle(this.heading, dirAngle, clamp(dt * 5.2, 0, 1));
        const ramp = clamp(d / 48, 0.25, 1);
        const targetVx = Math.cos(this.heading) * speedCap * ramp;
        const targetVy = Math.sin(this.heading) * speedCap * ramp;
        this.vel.x = lerp(this.vel.x, targetVx, clamp(dt * 6, 0, 1));
        this.vel.y = lerp(this.vel.y, targetVy, clamp(dt * 6, 0, 1));
      } else {
        this.vel.x = lerp(this.vel.x, 0, clamp(dt * 10, 0, 1));
        this.vel.y = lerp(this.vel.y, 0, clamp(dt * 10, 0, 1));
        if (now >= this.pauseUntil && now >= this.summonUntil) {
          this._pickNextWaypoint(now);
        }
      }

      this.pos.x = clamp(this.pos.x + this.vel.x * dt, 60, this.width - 60);
      this.pos.y = clamp(this.pos.y + this.vel.y * dt, 58, this.height - 58);

      const speed = Math.hypot(this.vel.x, this.vel.y);
      this.chassisBob = Math.sin(now * 0.0085) * (speed > 8 ? 1.4 : 0.45);

      const desiredAbdomen = wrapAngle(this.heading + Math.PI);
      const diff = wrapAngle(desiredAbdomen - this.abdomenAngle);
      this.abdomenAngVel += diff * 34 * dt;
      this.abdomenAngVel *= Math.exp(-8.5 * dt);
      this.abdomenAngle = wrapAngle(this.abdomenAngle + this.abdomenAngVel * dt);

      this._updateLegs(dt, speed);
    }

    _updateLegs(dt, speed) {
      let group0Stepping = false;
      let group1Stepping = false;
      for (const leg of this.legs) {
        if (leg.stepping) {
          if (leg.spec.group === 0) group0Stepping = true;
          else group1Stepping = true;
        }
      }

      const lookAhead = clamp(speed * 0.19, 0, 14);
      const stepDuration = speed > 85 ? 0.13 : speed > 40 ? 0.17 : 0.22;

      for (const leg of this.legs) {
        const restAngle = this.heading + leg.spec.restAngle;
        const idealX =
          this.pos.x +
          Math.cos(restAngle) * leg.spec.radius +
          Math.cos(this.heading) * lookAhead;
        const idealY =
          this.pos.y +
          Math.sin(restAngle) * leg.spec.radius +
          Math.sin(this.heading) * lookAhead;

        if (leg.stepping) {
          leg.stepProgress = Math.min(1, leg.stepProgress + (dt > 0 ? dt / stepDuration : 1));
          const ease =
            leg.stepProgress < 0.5
              ? 2 * leg.stepProgress * leg.stepProgress
              : 1 - Math.pow(-2 * leg.stepProgress + 2, 2) / 2;
          leg.footX = lerp(leg.startX, leg.goalX, ease);
          leg.footY = lerp(leg.startY, leg.goalY, ease);
          leg.stepHeight = Math.sin(leg.stepProgress * Math.PI) * 7.2;
          if (leg.stepProgress >= 1) {
            leg.stepping = false;
            leg.stepHeight = 0;
            this.ripples.push({ x: leg.footX, y: leg.footY, r: 2.5, alpha: 0.34 });
            if (this.ripples.length > 18) this.ripples.shift();
          }
        } else {
          const err = dist(leg.footX, leg.footY, idealX, idealY);
          const oppBusy = leg.spec.group === 0 ? group1Stepping : group0Stepping;
          const threshold = speed > 10 ? 15 : 19;
          if (err > threshold && !oppBusy) {
            leg.stepping = true;
            leg.stepProgress = 0;
            leg.startX = leg.footX;
            leg.startY = leg.footY;
            leg.goalX = idealX;
            leg.goalY = idealY;
            if (leg.spec.group === 0) group0Stepping = true;
            else group1Stepping = true;
          }
        }
      }
    }

    _solve2LinkIK(sx, sy, tx, ty, l1, l2, bendSign) {
      const dx = tx - sx;
      const dy = ty - sy;
      const rawDist = Math.hypot(dx, dy);
      const maxReach = l1 + l2 - 1.2;
      const minReach = Math.abs(l1 - l2) + 1.2;
      const d = clamp(rawDist, minReach, maxReach);
      const baseAngle = Math.atan2(dy, dx);
      const cosA = clamp((d * d + l1 * l1 - l2 * l2) / (2 * d * l1), -1, 1);
      const angleA = Math.acos(cosA);
      const jointAngle = baseAngle + bendSign * angleA;
      return {
        kx: sx + Math.cos(jointAngle) * l1,
        ky: sy + Math.sin(jointAngle) * l1,
        fx: sx + (dx / Math.max(0.001, rawDist)) * d,
        fy: sy + (dy / Math.max(0.001, rawDist)) * d,
      };
    }

    _render(now) {
      const ctx = this.ctx;
      if (!ctx) return;
      ctx.clearRect(0, 0, this.width, this.height);

      const accent = this._modeColor();
      ctx.save();
      ctx.globalAlpha = this.globalOpacity;

      // 1. Footfall contact ripples
      for (const rp of this.ripples) {
        ctx.beginPath();
        ctx.arc(rp.x, rp.y, rp.r, 0, Math.PI * 2);
        ctx.strokeStyle = hexToRgba(accent, rp.alpha * 0.72);
        ctx.lineWidth = 1.05;
        ctx.stroke();
      }

      // 2. Price-tick micro sparks
      for (const sp of this.microSparks) {
        ctx.fillStyle = hexToRgba(sp.color, sp.life * 0.9);
        ctx.fillRect(sp.x - 1, sp.y - 1, 2.2, 2.2);
      }

      // 3. Subtle optical lock reticle when actively scanning/inspecting a target away from spider
      if (this.scanBeamAlpha > 0.2 && dist(this.pos.x, this.pos.y, this.target.x, this.target.y) > 28 && dist(this.pos.x, this.pos.y, this.target.x, this.target.y) < 190) {
        this._drawOpticalTether(ctx, accent, now);
      }

      // 4. Sculpted ambient cast shadow & subtle state rim bounce (lifts chassis cleanly off #0D0E12)
      ctx.save();
      ctx.translate(this.pos.x + 4, this.pos.y + 7);
      ctx.rotate(this.heading);
      const shGrad = ctx.createRadialGradient(0, 0, 4, 0, 0, 32);
      shGrad.addColorStop(0, "rgba(0, 0, 0, 0.72)");
      shGrad.addColorStop(0.65, "rgba(0, 0, 0, 0.34)");
      shGrad.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = shGrad;
      ctx.beginPath();
      ctx.ellipse(-4, 0, 32, 22, 0, 0, Math.PI * 2);
      ctx.fill();

      const rimGlow = ctx.createRadialGradient(-4, -3, 2, -4, -3, 28);
      rimGlow.addColorStop(0, hexToRgba(accent, 0.16));
      rimGlow.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = rimGlow;
      ctx.beginPath();
      ctx.arc(-4, -3, 28, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      // 5. Render 8 sculpted 2-link bi-metallic IK legs (back pair -> front pair)
      const legDrawOrder = [3, 7, 2, 6, 1, 5, 0, 4];
      for (const li of legDrawOrder) {
        this._drawLeg(ctx, this.legs[li], accent);
      }

      // 6. 3-Tier Overlapping Chevron Abdomen + Horological Tourbillon Tick Reactor
      this._drawAbdomen(ctx, accent, now);

      // 7. Split-Plate Titanium Cephalothorax + 6-Optic Binocular Visor + Pedipalps
      this._drawCephalothorax(ctx, accent);

      // 8. Zero-Collision 45-degree Telemetry Callout Pill
      this._drawTelemetryCallout(ctx, accent);

      ctx.restore();
    }

    _drawOpticalTether(ctx, accent, now) {
      const fx = this.pos.x + Math.cos(this.heading) * 18;
      const fy = this.pos.y + Math.sin(this.heading) * 18;
      ctx.save();
      ctx.setLineDash([3, 4]);
      ctx.lineDashOffset = -(now * 0.025);
      ctx.strokeStyle = hexToRgba(accent, 0.34 * this.scanBeamAlpha);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(fx, fy);
      ctx.lineTo(this.target.x, this.target.y);
      ctx.stroke();
      ctx.setLineDash([]);

      const rx = this.target.x;
      const ry = this.target.y;
      const s = 6.5;
      ctx.strokeStyle = hexToRgba(accent, 0.56 * this.scanBeamAlpha);
      ctx.beginPath();
      ctx.moveTo(rx - s, ry - 2);
      ctx.lineTo(rx - s, ry - s);
      ctx.lineTo(rx - 2, ry - s);
      ctx.moveTo(rx + 2, ry - s);
      ctx.lineTo(rx + s, ry - s);
      ctx.lineTo(rx + s, ry - 2);
      ctx.moveTo(rx - s, ry + 2);
      ctx.lineTo(rx - s, ry + s);
      ctx.lineTo(rx - 2, ry + s);
      ctx.moveTo(rx + 2, ry + s);
      ctx.lineTo(rx + s, ry + s);
      ctx.lineTo(rx + s, ry + 2);
      ctx.stroke();
      ctx.restore();
    }

    _drawTaperedArmorPoly(ctx, x1, y1, x2, y2, w1, w2, fillStyle, edgeHighlight, outlineColor) {
      const dx = x2 - x1;
      const dy = y2 - y1;
      const len = Math.max(0.001, Math.hypot(dx, dy));
      const nx = -dy / len;
      const ny = dx / len;

      ctx.beginPath();
      ctx.moveTo(x1 + nx * w1, y1 + ny * w1);
      ctx.lineTo(x2 + nx * w2, y2 + ny * w2);
      ctx.lineTo(x2 - nx * w2, y2 - ny * w2);
      ctx.lineTo(x1 - nx * w1, y1 - ny * w1);
      ctx.closePath();

      ctx.fillStyle = fillStyle;
      ctx.fill();
      ctx.strokeStyle = outlineColor;
      ctx.lineWidth = 1.1;
      ctx.stroke();

      // Brushed top specular bevel ridge
      ctx.strokeStyle = edgeHighlight;
      ctx.lineWidth = 0.9;
      ctx.beginPath();
      ctx.moveTo(x1 + nx * (w1 * 0.45), y1 + ny * (w1 * 0.45));
      ctx.lineTo(x2 + nx * (w2 * 0.45), y2 + ny * (w2 * 0.45));
      ctx.stroke();
    }

    _drawLeg(ctx, leg, accent) {
      const spec = leg.spec;
      const socketAngle = this.heading + spec.socketAngle;
      const sx = this.pos.x + Math.cos(socketAngle) * 10.5;
      const sy = this.pos.y + Math.sin(socketAngle) * 10.5 + this.chassisBob * 0.45;

      // 3D lifted foot coordinate (shadow remains grounded at footX, footY)
      const fyLifted = leg.footY - leg.stepHeight * 1.65;
      const fx = leg.footX;

      const bendSign = spec.side * (leg.idx % 4 < 2 ? -1 : 1);
      const ik = this._solve2LinkIK(sx, sy, fx, fyLifted, spec.femur, spec.tibia, bendSign);
      const kx = ik.kx;
      const ky = ik.ky - leg.stepHeight * 0.7;

      // Grounded foot shadow when lifted
      ctx.fillStyle = leg.stepping ? "rgba(0, 0, 0, 0.56)" : "rgba(0, 0, 0, 0.36)";
      ctx.beginPath();
      ctx.arc(leg.footX + 1.5, leg.footY + 2.2, leg.stepping ? 2.8 : 2.1, 0, Math.PI * 2);
      ctx.fill();

      // Pneumatic inner piston link across coxa->knee->tibia
      const p1x = lerp(sx, kx, 0.46);
      const p1y = lerp(sy, ky, 0.46);
      const p2x = lerp(kx, ik.fx, 0.34);
      const p2y = lerp(ky, ik.fy, 0.34);
      ctx.strokeStyle = TOKENS.titanium;
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      ctx.moveTo(p1x, p1y);
      ctx.lineTo(p2x, p2y);
      ctx.stroke();

      // Femur: sculpted bi-metallic armored chevron polygon (wide shoulder -> patella)
      const femurGrad = ctx.createLinearGradient(sx, sy, kx, ky);
      femurGrad.addColorStop(0, TOKENS.armorMid);
      femurGrad.addColorStop(0.65, TOKENS.surface);
      femurGrad.addColorStop(1, TOKENS.titaniumDim);
      this._drawTaperedArmorPoly(
        ctx,
        sx,
        sy,
        kx,
        ky,
        3.2,
        2.1,
        femurGrad,
        TOKENS.titaniumBright,
        TOKENS.outline
      );

      // Tibia: tapered brushed titanium needle blade down to tarsus claw
      const tibiaGrad = ctx.createLinearGradient(kx, ky, ik.fx, ik.fy);
      tibiaGrad.addColorStop(0, TOKENS.armorMid);
      tibiaGrad.addColorStop(0.55, TOKENS.surface);
      tibiaGrad.addColorStop(1, TOKENS.titaniumDim);
      this._drawTaperedArmorPoly(
        ctx,
        kx,
        ky,
        ik.fx,
        ik.fy,
        2.15,
        0.7,
        tibiaGrad,
        TOKENS.chromeEdge,
        TOKENS.outline
      );

      // Coxa socket ball collar
      ctx.fillStyle = TOKENS.armorMid;
      ctx.strokeStyle = TOKENS.outline;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(sx, sy, 2.6, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();

      // Patella Knee: 3-ring machined servo bearing (titanium collar, dark housing, accent core)
      ctx.fillStyle = TOKENS.titaniumBright;
      ctx.strokeStyle = TOKENS.outline;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(kx, ky, 3.4, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = TOKENS.paneBg;
      ctx.beginPath();
      ctx.arc(kx, ky, 2.2, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = leg.stepping ? TOKENS.ink : accent;
      ctx.beginPath();
      ctx.arc(kx, ky, leg.stepping ? 1.45 : 1.15, 0, Math.PI * 2);
      ctx.fill();

      // Tarsal Claw Micro-Tip
      ctx.fillStyle = leg.stepping ? accent : TOKENS.chromeEdge;
      ctx.beginPath();
      ctx.arc(ik.fx, ik.fy, leg.stepping ? 1.9 : 1.45, 0, Math.PI * 2);
      ctx.fill();
    }

    _drawAbdomen(ctx, accent, now) {
      const neckX = this.pos.x - Math.cos(this.heading) * 9.5;
      const neckY = this.pos.y - Math.sin(this.heading) * 9.5 + this.chassisBob * 0.5;
      const cx = neckX + Math.cos(this.abdomenAngle) * 19.5;
      const cy = neckY + Math.sin(this.abdomenAngle) * 19.5;

      // Pedicel articulated torsion neck
      ctx.strokeStyle = TOKENS.outline;
      ctx.lineWidth = 5.4;
      ctx.beginPath();
      ctx.moveTo(neckX, neckY);
      ctx.lineTo(cx, cy);
      ctx.stroke();
      ctx.strokeStyle = TOKENS.titaniumDim;
      ctx.lineWidth = 2.8;
      ctx.beginPath();
      ctx.moveTo(neckX, neckY);
      ctx.lineTo(cx, cy);
      ctx.stroke();

      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(this.abdomenAngle);

      // Outer sculpted octagonal carapace underbody
      ctx.beginPath();
      ctx.moveTo(-14.5, -6.0);
      ctx.lineTo(-4.0, -13.5);
      ctx.lineTo(10.5, -11.5);
      ctx.lineTo(19.0, 0);
      ctx.lineTo(10.5, 11.5);
      ctx.lineTo(-4.0, 13.5);
      ctx.lineTo(-14.5, 6.0);
      ctx.closePath();

      const underGrad = ctx.createLinearGradient(-14, -13, 19, 13);
      underGrad.addColorStop(0, TOKENS.armorMid);
      underGrad.addColorStop(0.55, TOKENS.surface);
      underGrad.addColorStop(1, TOKENS.recess);
      ctx.fillStyle = underGrad;
      ctx.fill();
      ctx.strokeStyle = TOKENS.outline;
      ctx.lineWidth = 1.4;
      ctx.stroke();

      // 3 Overlapping Titanium Chevron Armor Scales (back -> front)
      const chevrons = [
        { x0: 4.5, x1: 15.5, w: 9.0, fill: TOKENS.surface, hi: TOKENS.titanium },
        { x0: -4.5, x1: 6.5, w: 11.5, fill: TOKENS.armorMid, hi: TOKENS.titaniumBright },
        { x0: -12.5, x1: -2.0, w: 10.0, fill: TOKENS.armorMid, hi: TOKENS.chromeEdge },
      ];
      for (const ch of chevrons) {
        ctx.beginPath();
        ctx.moveTo(ch.x0, -ch.w * 0.52);
        ctx.lineTo(ch.x0 + 4.5, -ch.w);
        ctx.lineTo(ch.x1, 0);
        ctx.lineTo(ch.x0 + 4.5, ch.w);
        ctx.lineTo(ch.x0, ch.w * 0.52);
        ctx.lineTo(ch.x0 + 3.2, 0);
        ctx.closePath();
        ctx.fillStyle = ch.fill;
        ctx.fill();
        ctx.strokeStyle = TOKENS.outline;
        ctx.lineWidth = 1.1;
        ctx.stroke();

        // Crisp upper metallic edge bevel
        ctx.strokeStyle = ch.hi;
        ctx.lineWidth = 0.9;
        ctx.beginPath();
        ctx.moveTo(ch.x0 + 4.5, -ch.w);
        ctx.lineTo(ch.x1, 0);
        ctx.lineTo(ch.x0 + 4.5, ch.w);
        ctx.stroke();
      }

      // Horological Tourbillon Tick Reactor Core (center of abdomen)
      const tpm = this.getTicksPerMinute();
      const pulse = 0.62 + Math.min(0.38, this.tickPulse * 0.35) + 0.08 * Math.sin(now * 0.006);

      ctx.fillStyle = TOKENS.voidBg;
      ctx.strokeStyle = TOKENS.titaniumBright;
      ctx.lineWidth = 1.15;
      ctx.beginPath();
      ctx.arc(1.5, 0, 6.8, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();

      // 4 real-telemetry LED segments flanking reactor bezel (0 fake CPU metrics)
      const actNorm = clamp(Math.max(this.tickPulse, Math.min(1, tpm / 36)), 0.2, 1.0);
      const ledYs = [-5.4, -1.8, 1.8, 5.4];
      for (let li = 0; li < 4; li++) {
        const lit = (li + 1) / 4 <= actNorm + 0.15;
        ctx.fillStyle = lit ? hexToRgba(accent, 0.92) : hexToRgba(TOKENS.inkMuted, 0.28);
        ctx.fillRect(10.8, ledYs[li] - 0.75, 2.2, 1.5);
      }

      // Outer notched escapement rotor
      ctx.save();
      ctx.translate(1.5, 0);
      ctx.rotate(this.reactorAngle);
      ctx.strokeStyle = hexToRgba(accent, 0.92 * pulse);
      ctx.lineWidth = 1.5;
      for (let a = 0; a < 3; a++) {
        const sA = a * ((Math.PI * 2) / 3) + 0.18;
        ctx.beginPath();
        ctx.arc(0, 0, 5.0, sA, sA + 1.25);
        ctx.stroke();
      }
      ctx.restore();

      // Counter-rotating inner balance bridge
      ctx.save();
      ctx.translate(1.5, 0);
      ctx.rotate(this.counterRotorAngle);
      ctx.strokeStyle = TOKENS.chromeEdge;
      ctx.lineWidth = 1.05;
      ctx.beginPath();
      ctx.moveTo(-3.2, 0);
      ctx.lineTo(3.2, 0);
      ctx.moveTo(0, -3.2);
      ctx.lineTo(0, 3.2);
      ctx.stroke();
      ctx.restore();

      // Glowing Tourbillon jewel core
      ctx.fillStyle = hexToRgba(accent, 0.98);
      ctx.beginPath();
      ctx.arc(1.5, 0, 2.1, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = TOKENS.ink;
      ctx.beginPath();
      ctx.arc(1.9, -0.4, 0.65, 0, Math.PI * 2);
      ctx.fill();

      ctx.restore();
    }

    _drawCephalothorax(ctx, accent) {
      ctx.save();
      ctx.translate(this.pos.x, this.pos.y + this.chassisBob);
      ctx.rotate(this.heading);

      // Dual 2-segment articulated front sensor pedipalps
      const palpSwing = Math.sin(this.palpPhase) * 0.19;
      for (const side of [-1, 1]) {
        ctx.save();
        ctx.translate(11.5, side * 5.6);
        ctx.rotate(side * (0.26 + palpSwing));
        ctx.strokeStyle = TOKENS.outline;
        ctx.lineWidth = 3.4;
        ctx.beginPath();
        ctx.moveTo(0, 0);
        ctx.lineTo(5.8, side * 1.8);
        ctx.lineTo(9.2, -side * 1.4);
        ctx.stroke();

        ctx.strokeStyle = TOKENS.titaniumBright;
        ctx.lineWidth = 1.65;
        ctx.beginPath();
        ctx.moveTo(0, 0);
        ctx.lineTo(5.8, side * 1.8);
        ctx.lineTo(9.2, -side * 1.4);
        ctx.stroke();

        ctx.fillStyle = accent;
        ctx.beginPath();
        ctx.arc(9.2, -side * 1.4, 1.35, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      // Main Sculpted Octagonal Cephalothorax Chassis
      ctx.beginPath();
      ctx.moveTo(14.5, -5.2);
      ctx.lineTo(16.2, 0);
      ctx.lineTo(14.5, 5.2);
      ctx.lineTo(5.0, 12.2);
      ctx.lineTo(-7.5, 10.6);
      ctx.lineTo(-11.4, 0);
      ctx.lineTo(-7.5, -10.6);
      ctx.lineTo(5.0, -12.2);
      ctx.closePath();

      const headGrad = ctx.createLinearGradient(-11, -12, 16, 12);
      headGrad.addColorStop(0, TOKENS.armorMid);
      headGrad.addColorStop(0.45, TOKENS.surface);
      headGrad.addColorStop(1, TOKENS.recess);
      ctx.fillStyle = headGrad;
      ctx.fill();
      ctx.strokeStyle = TOKENS.outline;
      ctx.lineWidth = 1.45;
      ctx.stroke();

      // Split Left/Right Brushed Titanium Cheek Plates
      for (const side of [-1, 1]) {
        ctx.beginPath();
        ctx.moveTo(-6.2, side * 2.2);
        ctx.lineTo(4.2, side * 3.0);
        ctx.lineTo(9.5, side * 5.2);
        ctx.lineTo(4.5, side * 10.2);
        ctx.lineTo(-5.8, side * 8.6);
        ctx.closePath();
        ctx.fillStyle = TOKENS.armorMid;
        ctx.fill();
        ctx.strokeStyle = TOKENS.titaniumBright;
        ctx.lineWidth = 0.85;
        ctx.stroke();
      }

      // Recessed Obsidian Central Visor Bridge
      ctx.fillStyle = TOKENS.voidBg;
      ctx.strokeStyle = TOKENS.titaniumDim;
      ctx.lineWidth = 0.8;
      ctx.beginPath();
      ctx.moveTo(-7.2, -2.0);
      ctx.lineTo(12.2, -3.5);
      ctx.lineTo(13.5, 0);
      ctx.lineTo(12.2, 3.5);
      ctx.lineTo(-7.2, 2.0);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();

      // 6 Sapphire-Bezel Precision Sensor Optics with subtle Gaze Tracking
      const gx = Math.cos(this.eyeGazeAngle) * 0.55;
      const gy = Math.sin(this.eyeGazeAngle) * 0.55;
      const optics = [
        { x: 11.4, y: -2.9, r: 2.25, primary: true },
        { x: 11.4, y: +2.9, r: 2.25, primary: true },
        { x: 8.6, y: -6.1, r: 1.25, primary: false },
        { x: 8.6, y: +6.1, r: 1.25, primary: false },
        { x: 6.0, y: -8.4, r: 1.0, primary: false },
        { x: 6.0, y: +8.4, r: 1.0, primary: false },
      ];
      for (const eye of optics) {
        if (eye.primary) {
          ctx.fillStyle = hexToRgba(accent, 0.34);
          ctx.beginPath();
          ctx.arc(eye.x, eye.y, eye.r + 2.1, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.fillStyle = TOKENS.outline;
        ctx.beginPath();
        ctx.arc(eye.x, eye.y, eye.r + 0.5, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = eye.primary ? accent : hexToRgba(accent, 0.88);
        ctx.beginPath();
        ctx.arc(eye.x + gx * 0.45, eye.y + gy * 0.45, eye.r, 0, Math.PI * 2);
        ctx.fill();

        if (eye.primary) {
          ctx.fillStyle = "rgba(255, 255, 255, 0.95)";
          ctx.beginPath();
          ctx.arc(eye.x + 0.65 + gx * 0.35, eye.y - 0.55 + gy * 0.35, 0.6, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      ctx.restore();
    }

    _drawTelemetryCallout(ctx, accent) {
      let tagText = this.mode;
      const ctxInfo = this.telemetryContext;
      const now = performance.now();
      if (this.activityNote && now < this.activityUntil) {
        tagText = `${this.mode} · ${this.activityNote}`;
      } else {
        const sym = ctxInfo.symbol || (this.inspectedLabel !== "--" ? this.inspectedLabel : "");
        if (sym && ctxInfo.symbol && sym === ctxInfo.symbol && ctxInfo.price > 0) {
          const pxStr =
            ctxInfo.price >= 1000
              ? `$${ctxInfo.price.toLocaleString("en-US", { maximumFractionDigits: 2 })}`
              : `$${ctxInfo.price.toFixed(ctxInfo.price >= 1 ? 4 : 6)}`;
          const extra =
            ctxInfo.evNetPct != null
              ? ` · EV ${ctxInfo.evNetPct >= 0 ? "+" : ""}${ctxInfo.evNetPct.toFixed(2)}%`
              : ctxInfo.crew
              ? ` · ${ctxInfo.crew}`
              : "";
          tagText = `${this.mode} · ${sym} ${pxStr}${extra}`;
        } else if (sym) {
          tagText = `${this.mode} · ${sym}`;
        }
      }

      ctx.save();
      ctx.font = '600 9.5px "IBM Plex Mono", Consolas, monospace';
      const padX = 7;
      const tw = Math.ceil(ctx.measureText(tagText).width + padX * 2 + 2);
      const boxH = 18;

      // Auto-flip downward below top KPI ribbon (pos.y < 145) & leftward near right viewport border
      const flipLeft = this.pos.x > this.width - tw - 76;
      const flipDown = this.pos.y < 145;

      const elbowStartX = this.pos.x + (flipLeft ? -26 : 26);
      const elbowStartY = this.pos.y + (flipDown ? 26 : -26);
      const elbowEndX = elbowStartX + (flipLeft ? -12 : 12);
      const elbowEndY = elbowStartY + (flipDown ? 12 : -12);

      const bx = clamp(flipLeft ? elbowEndX - tw : elbowEndX, 10, this.width - tw - 10);
      const by = clamp(flipDown ? elbowEndY - 2 : elbowEndY - boxH + 2, 10, this.height - boxH - 10);

      // 45-degree technical leader line
      ctx.strokeStyle = hexToRgba(accent, 0.72);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(elbowStartX, elbowStartY);
      ctx.lineTo(elbowEndX, elbowEndY);
      ctx.lineTo(flipLeft ? bx + tw : bx, by + boxH * 0.5);
      ctx.stroke();

      const isLight = document.documentElement.getAttribute("data-theme") === "light";
      ctx.fillStyle = isLight ? "rgba(255, 255, 255, 0.95)" : "rgba(8, 9, 11, 0.92)";
      ctx.fillRect(bx, by, tw, boxH);
      ctx.strokeStyle = hexToRgba(accent, isLight ? 0.55 : 0.65);
      ctx.lineWidth = 1;
      ctx.strokeRect(bx + 0.5, by + 0.5, tw - 1, boxH - 1);

      ctx.fillStyle = accent;
      ctx.fillRect(bx + 0.5, by + 0.5, 2.5, boxH - 1);

      ctx.fillStyle = isLight ? "#0F172A" : TOKENS.ink;
      ctx.textBaseline = "middle";
      ctx.fillText(tagText, bx + padX + 1.5, by + boxH / 2 + 0.5);
      ctx.restore();
    }
  }

  const audio = new TacticalAudio();
  global.OctaviqAudio = audio;
  global.OctaviqSentinel = OctaviqSentinel;
  // Backward compatibility aliases
  global.AegisAudio = audio;
  global.AegisSentinel = OctaviqSentinel;
})(window);
