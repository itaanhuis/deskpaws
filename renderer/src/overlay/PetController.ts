/**
 * Behaviour + physics for the desktop pet (framework-free, deterministic given
 * Math.random). The overlay calls update(now) every animation frame and renders
 * the returned PetFrame with <Pet/>.
 *
 * Idle behaviour: wander, sit, look at the cursor, hop onto the active window's
 * title bar, and fall asleep after a configurable idle time. Backend activity
 * (listening / thinking / speaking / task) overrides idling: the pet stops,
 * faces the user and shows the matching pose.
 */
import type { Mode, PetFrame, Pose } from '../avatar/Pet';

export interface PetConfig {
  walkSpeed: number;     // px/s
  scale: number;
  sleepAfterMs: number;
  roam: boolean;
  walkOnWindows: boolean;
}

export interface LocalRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface Platform {
  id: 'floor' | 'window';
  x1: number;
  x2: number;
  y: number;
}

type BehaviorKind = 'stand' | 'walk' | 'sit' | 'sleep';

interface Behavior {
  kind: BehaviorKind;
  until: number;
  targetX?: number;
}

interface Jump {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  t0: number;
  dur: number;
  height: number;
  platform: Platform;
}

const GRAVITY = 2600;
const BASE_SIZE = 130;
const rand = (a: number, b: number) => a + Math.random() * (b - a);
const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));

export class PetController {
  private w = 1280;
  private h = 720;
  private cfg: PetConfig = { walkSpeed: 55, scale: 1, sleepAfterMs: 5 * 60_000, roam: true, walkOnWindows: true };

  x = 240;
  y = 0;
  private vx = 0;
  private vy = 0;
  facing: 1 | -1 = 1;
  pose: Pose = 'fall';
  mode: Mode = 'idle';

  private platform: Platform | null = null;
  private windowPlatform: Platform | null = null;
  private windowRect: LocalRect | null = null;
  private behavior: Behavior = { kind: 'stand', until: 0 };
  private lastInteraction = performance.now();
  private forcedSleep = false;
  private cursor: { x: number; y: number } | null = null;
  private cursorMovedAt = 0;
  private lip: { env: number[]; frameMs: number; start: number } | null = null;
  private mouth = 0;
  private blinkUntil = 0;
  private nextBlink = performance.now() + 2500;
  private jump: Jump | null = null;
  private drag: { dx: number; dy: number; lastX: number; lastY: number; lastT: number; vx: number; vy: number } | null = null;
  private walkPhase = 0;
  private excitement = 0.3;
  private readonly t0 = performance.now();
  private lastUpdate = performance.now();

  get size(): number {
    return Math.round(BASE_SIZE * this.cfg.scale);
  }

  // ------------------------------------------------------------------ inputs
  setWorld(w: number, h: number): void {
    this.w = Math.max(200, w);
    this.h = Math.max(200, h);
    this.x = clamp(this.x, this.size / 2, this.w - this.size / 2);
    if (this.platform?.id === 'floor') this.platform = this.floor();
  }

  configure(cfg: Partial<PetConfig>): void {
    this.cfg = { ...this.cfg, ...cfg };
    if (!this.cfg.walkOnWindows && this.platform?.id === 'window') this.startFall();
  }

  setMode(mode: Mode): void {
    if (mode === this.mode) return;
    this.mode = mode;
    if (mode !== 'idle') {
      this.wake();
      this.excitement = mode === 'speaking' ? 0.9 : 0.6;
    } else {
      this.excitement = 0.3;
      this.behavior = { kind: 'stand', until: performance.now() + rand(1500, 3500) };
    }
  }

  setCursor(x: number, y: number): void {
    const now = performance.now();
    if (this.cursor && Math.hypot(x - this.cursor.x, y - this.cursor.y) > 3) {
      this.cursorMovedAt = now;
      // A wiggle right next to a sleeping pet wakes it up (unless sent to bed on purpose).
      if (this.behavior.kind === 'sleep' && !this.forcedSleep && Math.hypot(x - this.x, y - (this.y - this.size / 3)) < this.size * 0.6) {
        this.wake();
      }
    }
    this.cursor = { x, y };
  }

  setLipsync(env: number[], frameMs: number): void {
    this.lip = env.length ? { env, frameMs, start: performance.now() } : null;
  }

  /** Active window rect in overlay-local coordinates (or null). */
  setActiveWindow(rect: LocalRect | null): void {
    const prev = this.windowRect;
    this.windowRect = rect;
    const usable = rect && rect.w >= this.size * 1.6 && rect.y > this.size + 8 && rect.y < this.h - 60 && rect.x + rect.w > 0 && rect.x < this.w;
    this.windowPlatform = usable
      ? { id: 'window', x1: Math.max(rect.x + 12, 0), x2: Math.min(rect.x + rect.w - 12, this.w), y: rect.y }
      : null;
    if (this.platform?.id === 'window') {
      const sameWindow = prev && rect && Math.abs(prev.w - rect.w) < 3 && Math.abs(prev.h - rect.h) < 3;
      if (sameWindow && this.windowPlatform && prev) {
        // window was dragged: ride along
        this.x += rect.x - prev.x;
        this.y = this.windowPlatform.y;
        this.platform = this.windowPlatform;
      } else {
        this.startFall();
      }
    }
  }

  poke(): void {
    this.lastInteraction = performance.now();
    if (this.behavior.kind === 'sleep') this.wake();
    this.excitement = 1;
  }

  sleep(): void {
    this.forcedSleep = true;
    this.behavior = { kind: 'sleep', until: Infinity };
  }

  wake(): void {
    this.forcedSleep = false;
    this.lastInteraction = performance.now();
    if (this.behavior.kind === 'sleep') this.behavior = { kind: 'stand', until: performance.now() + 2000 };
  }

  comeHere(): void {
    this.wake();
    const target = this.cursor ? this.cursor.x : this.w / 2;
    if (this.platform && this.platform.id !== 'floor') {
      this.jumpTo(this.floor(), clamp(target, this.size, this.w - this.size));
      return;
    }
    this.behavior = { kind: 'walk', until: performance.now() + 20_000, targetX: clamp(target, this.size / 2, this.w - this.size / 2) };
  }

  startDrag(px: number, py: number): void {
    this.drag = { dx: this.x - px, dy: this.y - py, lastX: px, lastY: py, lastT: performance.now(), vx: 0, vy: 0 };
    this.jump = null;
    this.platform = null;
    this.poke();
  }

  dragTo(px: number, py: number): void {
    if (!this.drag) return;
    const now = performance.now();
    const dt = Math.max(1, now - this.drag.lastT) / 1000;
    this.drag.vx = 0.7 * this.drag.vx + 0.3 * ((px - this.drag.lastX) / dt);
    this.drag.vy = 0.7 * this.drag.vy + 0.3 * ((py - this.drag.lastY) / dt);
    this.drag.lastX = px;
    this.drag.lastY = py;
    this.drag.lastT = now;
    this.x = clamp(px + this.drag.dx, this.size / 2, this.w - this.size / 2);
    this.y = clamp(py + this.drag.dy, this.size, this.h);
    if (Math.abs(this.drag.vx) > 20) this.facing = this.drag.vx > 0 ? 1 : -1;
  }

  endDrag(): void {
    if (!this.drag) return;
    this.vx = clamp(this.drag.vx, -900, 900) * 0.5;
    this.vy = clamp(this.drag.vy, -900, 900) * 0.3;
    this.drag = null;
    this.platform = null;
    this.pose = 'fall';
  }

  isDragging(): boolean {
    return this.drag !== null;
  }

  /** Clickable area in overlay coordinates. */
  hitRect(): LocalRect {
    const s = this.size;
    if (this.pose === 'sleep') return { x: this.x - s * 0.4, y: this.y - s * 0.55, w: s * 0.8, h: s * 0.55 };
    return { x: this.x - s * 0.38, y: this.y - s * 0.86, w: s * 0.76, h: s * 0.86 };
  }

  // ---------------------------------------------------------------- internals
  private floor(): Platform {
    return { id: 'floor', x1: 0, x2: this.w, y: this.h - 2 };
  }

  private startFall(): void {
    this.platform = null;
    this.vy = 0;
    this.vx = 0;
    this.behavior = { kind: 'stand', until: 0 };
  }

  private jumpTo(p: Platform, targetX: number): void {
    const x1 = clamp(targetX, p.x1 + this.size / 2, p.x2 - this.size / 2);
    const rise = Math.max(0, this.y - p.y);
    this.jump = {
      x0: this.x, y0: this.y, x1, y1: p.y, t0: performance.now(),
      dur: 550 + Math.min(500, Math.abs(this.y - p.y) * 0.6) + Math.min(300, Math.abs(x1 - this.x) * 0.3),
      height: 70 + rise * 0.25, platform: p,
    };
    this.facing = x1 >= this.x ? 1 : -1;
    this.platform = null;
  }

  private chooseNext(now: number): void {
    const p = this.platform!;
    const r = Math.random();
    const s = this.size;
    if (this.cfg.roam && this.cfg.walkOnWindows && p.id === 'floor' && this.windowPlatform && r < 0.12) {
      const wp = this.windowPlatform;
      this.jumpTo(wp, rand(wp.x1 + s, wp.x2 - s));
      return;
    }
    if (this.cfg.roam && p.id === 'window' && r < 0.22) {
      this.jumpTo(this.floor(), clamp(this.x + rand(-160, 160), s, this.w - s));
      return;
    }
    if (this.cfg.roam && r < 0.55) {
      const lo = p.x1 + s / 2;
      const hi = p.x2 - s / 2;
      let target = rand(lo, hi);
      if (Math.abs(target - this.x) < 80) target = clamp(this.x + (Math.random() < 0.5 ? -1 : 1) * rand(80, 260), lo, hi);
      this.behavior = { kind: 'walk', until: now + 25_000, targetX: target };
    } else if (r < 0.8) {
      this.behavior = { kind: 'sit', until: now + rand(4000, 11000) };
    } else {
      this.behavior = { kind: 'stand', until: now + rand(2000, 5000) };
    }
  }

  private faceCursor(): void {
    if (this.cursor && Math.abs(this.cursor.x - this.x) > 12) this.facing = this.cursor.x > this.x ? 1 : -1;
  }

  // ------------------------------------------------------------------ update
  update(now = performance.now()): PetFrame {
    const dt = Math.min(0.05, Math.max(0, (now - this.lastUpdate) / 1000));
    this.lastUpdate = now;
    const t = (now - this.t0) / 1000;

    // blink & mouth
    if (now > this.nextBlink) {
      this.blinkUntil = now + 140;
      this.nextBlink = now + rand(2200, 6500);
    }
    let mouthTarget = 0;
    if (this.lip) {
      const idx = Math.floor((now - this.lip.start) / this.lip.frameMs);
      if (idx >= this.lip.env.length) this.lip = null;
      else mouthTarget = this.lip.env[idx] ?? 0;
    }
    this.mouth += (mouthTarget - this.mouth) * Math.min(1, dt * 28);
    this.excitement += (0.3 - this.excitement) * dt * 0.3;

    if (this.drag) {
      this.pose = 'drag';
    } else if (this.jump) {
      const j = this.jump;
      const k = Math.min(1, (now - j.t0) / j.dur);
      this.x = j.x0 + (j.x1 - j.x0) * k;
      this.y = j.y0 + (j.y1 - j.y0) * k - j.height * 4 * k * (1 - k);
      this.pose = 'jump';
      if (k >= 1) {
        this.platform = j.platform.id === 'window' && this.windowPlatform ? this.windowPlatform : j.platform;
        this.y = this.platform.y;
        this.jump = null;
        this.pose = 'stand';
        this.behavior = { kind: 'stand', until: now + rand(800, 2000) };
      }
    } else if (!this.platform) {
      // falling
      const prevY = this.y;
      this.vy += GRAVITY * dt;
      this.y += this.vy * dt;
      this.x = clamp(this.x + this.vx * dt, this.size / 2, this.w - this.size / 2);
      this.vx *= 0.985;
      this.pose = 'fall';
      const candidates: Platform[] = [this.floor()];
      if (this.windowPlatform && this.cfg.walkOnWindows) candidates.push(this.windowPlatform);
      for (const p of candidates) {
        if (this.x >= p.x1 && this.x <= p.x2 && prevY <= p.y && this.y >= p.y) {
          this.y = p.y;
          this.platform = p;
          this.vy = 0;
          this.vx = 0;
          this.pose = 'stand';
          this.behavior = { kind: 'stand', until: now + rand(600, 1500) };
          break;
        }
      }
      if (!this.platform && this.y >= this.h - 2) {
        this.platform = this.floor();
        this.y = this.platform.y;
      }
    } else if (this.mode !== 'idle') {
      // attentive: stop and turn towards the user
      this.pose = this.mode === 'listening' || this.mode === 'thinking' ? 'sit' : 'stand';
      this.faceCursor();
    } else {
      if (this.behavior.kind !== 'sleep' && (this.forcedSleep || now - this.lastInteraction > this.cfg.sleepAfterMs)) {
        this.behavior = { kind: 'sleep', until: Infinity };
      }
      switch (this.behavior.kind) {
        case 'sleep':
          this.pose = 'sleep';
          break;
        case 'walk': {
          const target = this.behavior.targetX ?? this.x;
          const dir = Math.sign(target - this.x) || 1;
          const step = this.cfg.walkSpeed * this.cfg.scale * dt;
          this.x += dir * Math.min(step, Math.abs(target - this.x));
          this.facing = dir > 0 ? 1 : -1;
          this.walkPhase += dt * (this.cfg.walkSpeed / 9);
          this.pose = 'walk';
          if (this.platform.id === 'window' && (this.x < this.platform.x1 || this.x > this.platform.x2)) this.startFall();
          if (Math.abs(target - this.x) < 1.5) this.behavior = { kind: 'stand', until: now + rand(1200, 3500) };
          break;
        }
        case 'sit':
          this.pose = 'sit';
          if (now - this.cursorMovedAt < 1500) this.faceCursor();
          break;
        default:
          this.pose = 'stand';
          if (now - this.cursorMovedAt < 2500) this.faceCursor();
      }
      if (now > this.behavior.until && this.behavior.kind !== 'sleep' && this.platform) this.chooseNext(now);
    }

    // gaze
    let lookX = 0;
    let lookY = 0;
    if (this.mode === 'thinking') {
      lookX = 0.4;
      lookY = -0.9;
    } else if (this.cursor) {
      const hx = this.x + this.facing * this.size * 0.2;
      const hy = this.y - this.size * 0.58;
      lookX = clamp((this.cursor.x - hx) / 260, -1, 1) * this.facing;
      lookY = clamp((this.cursor.y - hy) / 260, -1, 1);
    }

    return {
      pose: this.pose,
      mode: this.mode,
      facing: this.facing,
      walkPhase: this.walkPhase,
      lookX,
      lookY,
      blink: now < this.blinkUntil ? 1 : 0,
      mouth: this.mouth,
      t,
      excitement: this.excitement,
    };
  }

  /** How often the overlay should re-render (adaptive frame rate). */
  desiredFps(): number {
    if (this.drag || this.jump || !this.platform || this.pose === 'walk' || this.lip || this.mode === 'speaking') return 60;
    if (this.pose === 'sleep') return 8;
    if (this.mode !== 'idle') return 30;
    return 20;
  }
}
