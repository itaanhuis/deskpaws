/**
 * The desktop overlay: a full-work-area transparent window containing only the
 * pet, its speech bubble, confirmation bubble and context menu.
 *
 * Click-through: the main process makes the window ignore the mouse except over
 * the "hit regions" reported here (pet + bubbles), so the rest of the desktop
 * stays fully usable. Region 0 is always the pet (used to place the drawer).
 */
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import type { OverlayGeometry, Rect } from '../../../shared/ipc';
import { Pet, STATIC_FRAME, type Mode, type PetFrame } from '../avatar/Pet';
import { bridge } from '../shared/bridge';
import { captureWebcamDataUrl } from '../shared/media';
import { setupNeeded, useAppState, useStore, type AppState } from '../shared/store';
import { errorText, personaName, plainText, tail, toolLabel } from '../shared/text';
import type { ConfirmRequest } from '../shared/types';
import { PetController } from './PetController';

/** Feet line inside the 200×200 SVG viewBox. */
const GROUND = 186 / 200;
const BUBBLE_W = 300;
const DRAG_THRESHOLD = 5;

interface BubbleModel {
  key: string;
  text: string;
  tool?: string;
  tone: 'reply' | 'status' | 'error' | 'hint';
  pending?: boolean;
  openTab?: 'chat' | 'setup' | 'settings';
}

function modeFor(s: AppState): Mode {
  if (!s.conn.connected) return 'idle';
  if (s.confirms.some((c) => c.voice)) return 'listening';
  return s.petState;
}

function bubbleFor(s: AppState, now: number, dismissed: Set<string>, bootAt: number): BubbleModel | null {
  const last = [...s.messages].reverse().find((m) => m.role === 'assistant');
  if (last) {
    const shown = last.pending || (last.endedAt !== undefined && now - last.endedAt < Math.min(16000, Math.max(5000, 4000 + last.text.length * 45)));
    if (shown && !dismissed.has(last.id)) {
      const running = last.tools.find((t) => t.status === 'running');
      const text = last.error ? last.text : last.cancelled ? 'Okay, stopped.' : tail(plainText(last.text), 280);
      if (text || running) {
        return { key: last.id, text, tool: running ? toolLabel(running.name) : undefined, tone: last.error ? 'error' : 'reply', pending: last.pending, openTab: 'chat' };
      }
    }
  }
  if (s.petState === 'listening' && s.conn.connected) {
    return { key: 'listening', text: 'Listening…', tone: 'status' };
  }
  if (s.transcript && now - s.transcript.at < 5000 && s.petState !== 'idle') {
    const key = `tr-${s.transcript.at}`;
    if (!dismissed.has(key)) return { key, text: `“${s.transcript.text}”`, tone: 'status' };
  }
  const notice = [...s.notices].reverse().find((n) => now - n.at < (n.level === 'error' ? 9000 : 6000));
  if (notice && !dismissed.has(`n-${notice.id}`)) {
    return { key: `n-${notice.id}`, text: notice.text, tone: notice.level === 'error' ? 'error' : 'status', openTab: notice.level === 'error' ? 'chat' : undefined };
  }
  if (!s.conn.connected && now - bootAt > 4000) {
    const b = s.conn.backend;
    const broken = b && (b.state === 'missing' || b.state === 'error' || b.state === 'stopped');
    const key = `conn-${b?.state ?? 'none'}`;
    if (!dismissed.has(key)) {
      return {
        key,
        text: broken ? b?.message || 'My AI backend is not running. Click me for help.' : 'Waking up my brain…',
        tone: broken ? 'error' : 'status',
        openTab: broken ? 'settings' : undefined,
      };
    }
  }
  if (setupNeeded(s) && !dismissed.has('setup')) {
    return { key: 'setup', text: 'Hi! I need a quick setup before I can help. Click me!', tone: 'hint', openTab: 'setup' };
  }
  return null;
}

function rectOf(el: Element | null): Rect | null {
  if (!el) return null;
  const r = el.getBoundingClientRect();
  if (r.width === 0 || r.height === 0) return null;
  return { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) };
}

// --------------------------------------------------------------------------- //
// Confirmation bubble
// --------------------------------------------------------------------------- //
function ConfirmBubble({ req, onAnswer }: { req: ConfirmRequest; onAnswer: (ok: boolean) => void }) {
  const [armed, setArmed] = useState(false);
  const dangerous = req.risk === 'dangerous';
  useEffect(() => setArmed(false), [req.id]);
  return (
    <div className={`confirm-card risk-${req.risk}`}>
      <div className="confirm-head">
        <span className="risk-tag">{dangerous ? '⚠ Needs your OK' : 'Please confirm'}</span>
      </div>
      <div className="confirm-title">{req.title}</div>
      {req.details && <div className="confirm-details">{req.details}</div>}
      {req.voice && (
        <div className="confirm-voice">{dangerous ? 'Or say “confirm” / “cancel”.' : 'Or just say “yes” or “no”.'}</div>
      )}
      <div className="confirm-actions">
        <button className="btn-deny" onClick={() => onAnswer(false)}>No</button>
        {dangerous && !armed ? (
          <button className="btn-allow danger" onClick={() => setArmed(true)}>Yes…</button>
        ) : (
          <button className={`btn-allow${dangerous ? ' danger armed' : ''}`} onClick={() => onAnswer(true)}>
            {dangerous ? 'Yes, really do it' : 'Yes'}
          </button>
        )}
      </div>
    </div>
  );
}

// --------------------------------------------------------------------------- //
// Overlay
// --------------------------------------------------------------------------- //
export function Overlay() {
  const store = useStore();
  const s = useAppState();
  const ctrl = useMemo(() => new PetController(), []);
  const [frame, setFrame] = useState<PetFrame>(STATIC_FRAME);
  const [geom, setGeom] = useState<OverlayGeometry>({ x: 0, y: 0, width: window.innerWidth, height: window.innerHeight, scaleFactor: 1 });
  const [dismissed, setDismissed] = useState<Set<string>>(() => new Set());
  const [menu, setMenu] = useState<{ x: number; y: number; at: number } | null>(null);
  const bootAt = useRef(Date.now());
  const pointer = useRef<{ id: number; x: number; y: number; dragging: boolean } | null>(null);
  const bubbleRef = useRef<HTMLDivElement>(null);
  const confirmRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const lastRegions = useRef('');
  const firstRunOpened = useRef(false);

  const settings = s.settings;
  const animal = settings?.animal ?? 'dog';
  const persona = settings?.persona ?? 'eva';

  // ---- world geometry ---------------------------------------------------------
  useEffect(() => {
    const apply = (g: OverlayGeometry) => {
      setGeom(g);
      ctrl.setWorld(g.width, g.height);
    };
    void bridge.getOverlayGeometry().then(apply).catch(() => apply({ x: 0, y: 0, width: window.innerWidth, height: window.innerHeight, scaleFactor: 1 }));
    const off = bridge.onOverlayGeometry(apply);
    const onResize = () => ctrl.setWorld(window.innerWidth, window.innerHeight);
    window.addEventListener('resize', onResize);
    return () => {
      off();
      window.removeEventListener('resize', onResize);
    };
  }, [ctrl]);

  // ---- settings → controller ---------------------------------------------------
  useEffect(() => {
    if (!settings) return;
    const p = settings.pet;
    ctrl.configure({
      walkSpeed: p.walk_speed,
      scale: p.scale,
      sleepAfterMs: p.sleep_after_idle_min > 0 ? p.sleep_after_idle_min * 60_000 : Infinity,
      roam: p.roam,
      walkOnWindows: p.walk_on_windows,
    });
  }, [ctrl, settings]);

  // ---- backend state → controller ---------------------------------------------
  const mode = modeFor(s);
  useEffect(() => ctrl.setMode(mode), [ctrl, mode]);
  useEffect(() => {
    if (s.lipsync) ctrl.setLipsync(s.lipsync.envelope, s.lipsync.frameMs);
    else ctrl.setLipsync([], 40);
  }, [ctrl, s.lipsync]);
  useEffect(() => {
    if (s.lastWake) ctrl.poke();
  }, [ctrl, s.lastWake]);
  useEffect(() => {
    const r = s.activeWindow;
    if (!r) {
      ctrl.setActiveWindow(null);
      return;
    }
    // Window rectangles arrive in physical pixels on Windows/Linux and points on macOS.
    const k = bridge.platform === 'darwin' ? 1 : geom.scaleFactor || 1;
    ctrl.setActiveWindow({ x: r.x / k - geom.x, y: r.y / k - geom.y, w: r.w / k, h: r.h / k });
  }, [ctrl, s.activeWindow, geom]);

  // ---- cursor, hotkeys, tray commands -----------------------------------------
  useEffect(() => bridge.onCursor((c) => ctrl.setCursor(c.x, c.y)), [ctrl]);
  useEffect(() => {
    const offHotkey = bridge.onHotkey((name) => {
      if (name === 'push-to-talk') {
        ctrl.poke();
        store.client.request('voice_ptt', { persona }).catch((e) => store.addLocalNotice(errorText(e), 'error'));
      } else if (name === 'stop') {
        store.client.send('cancel');
      }
    });
    const offCmd = bridge.onPetCommand((cmd) => {
      if (cmd === 'sleep') ctrl.sleep();
      else if (cmd === 'wake') ctrl.wake();
      else if (cmd === 'come-here') ctrl.comeHere();
    });
    return () => {
      offHotkey();
      offCmd();
    };
  }, [ctrl, store, persona]);

  // ---- UI requests from the backend (screen/webcam capture fallbacks) ---------
  useEffect(
    () =>
      store.client.on((ev) => {
        if (ev.type !== 'ui_request') return;
        if (ev.method === 'capture_screen') {
          bridge
            .captureScreen()
            .then((res) => store.client.respondUi(ev.id, res))
            .catch((e) => store.client.respondUi(ev.id, { error: errorText(e) }));
        } else if (ev.method === 'capture_webcam') {
          captureWebcamDataUrl()
            .then((dataUrl) => store.client.respondUi(ev.id, { dataUrl }))
            .catch((e) => store.client.respondUi(ev.id, { error: errorText(e) }));
        }
      }),
    [store],
  );

  // ---- first run: open the setup drawer once ------------------------------------
  useEffect(() => {
    if (s.ready && settings && !settings.first_run_done && !firstRunOpened.current) {
      firstRunOpened.current = true;
      setTimeout(() => bridge.openDrawer('setup'), 1200);
    }
  }, [s.ready, settings]);

  // ---- animation loop (adaptive frame rate) -------------------------------------
  useEffect(() => {
    let raf = 0;
    let timer = 0;
    let last = 0;
    let stopped = false;
    const step = () => {
      if (stopped) return;
      const now = performance.now();
      const fps = ctrl.desiredFps();
      if (now - last >= 1000 / fps - 4) {
        last = now;
        setFrame(ctrl.update(now));
      }
      if (fps >= 30) raf = requestAnimationFrame(step);
      else timer = window.setTimeout(step, 1000 / fps);
    };
    raf = requestAnimationFrame(step);
    return () => {
      stopped = true;
      cancelAnimationFrame(raf);
      clearTimeout(timer);
    };
  }, [ctrl]);

  // ---- context menu auto-close ---------------------------------------------------
  useEffect(() => {
    if (!menu) return;
    const off = bridge.onCursor((c) => {
      const r = rectOf(menuRef.current);
      if (!r) return;
      const dx = Math.max(r.x - c.x, 0, c.x - (r.x + r.w));
      const dy = Math.max(r.y - c.y, 0, c.y - (r.y + r.h));
      if (Math.hypot(dx, dy) > 140) setMenu(null);
    });
    const t = setTimeout(() => setMenu(null), 12_000);
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setMenu(null);
    window.addEventListener('keydown', onKey);
    return () => {
      off();
      clearTimeout(t);
      window.removeEventListener('keydown', onKey);
    };
  }, [menu]);

  // ---- report hit regions after every render --------------------------------------
  useLayoutEffect(() => {
    const pet = ctrl.hitRect();
    const regions: Rect[] = [{ x: Math.round(pet.x), y: Math.round(pet.y), w: Math.round(pet.w), h: Math.round(pet.h) }];
    for (const el of [confirmRef.current, bubbleRef.current, menuRef.current]) {
      const r = rectOf(el);
      if (r) regions.push(r);
    }
    const key = JSON.stringify(regions);
    if (key !== lastRegions.current) {
      lastRegions.current = key;
      bridge.setHitRegions(regions);
    }
  });

  // ---- pointer handling on the pet ---------------------------------------------------
  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    pointer.current = { id: e.pointerId, x: e.clientX, y: e.clientY, dragging: false };
    bridge.setDragging(true);
  };
  const onPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const p = pointer.current;
    if (!p || p.id !== e.pointerId) return;
    if (!p.dragging && Math.hypot(e.clientX - p.x, e.clientY - p.y) > DRAG_THRESHOLD) {
      p.dragging = true;
      setMenu(null);
      ctrl.startDrag(p.x, p.y);
    }
    if (p.dragging) ctrl.dragTo(e.clientX, e.clientY);
  };
  const onPointerUp = (e: ReactPointerEvent<HTMLDivElement>) => {
    const p = pointer.current;
    if (!p || p.id !== e.pointerId) return;
    pointer.current = null;
    bridge.setDragging(false);
    if (p.dragging) {
      ctrl.endDrag();
    } else {
      ctrl.poke();
      setMenu(null);
      bridge.toggleDrawer(setupNeeded(s) ? 'setup' : 'chat');
    }
  };
  const onPointerCancel = () => {
    if (pointer.current?.dragging) ctrl.endDrag();
    pointer.current = null;
    bridge.setDragging(false);
  };

  // ---- layout -------------------------------------------------------------------------
  const size = ctrl.size;
  const petLeft = ctrl.x - size / 2;
  const petTop = ctrl.y - size * GROUND;
  const hit = ctrl.hitRect();
  const now = Date.now();
  const confirm = s.confirms[0];
  const bubble = confirm ? null : bubbleFor(s, now, dismissed, bootAt.current);
  const showBadge = s.conn.connected ? setupNeeded(s) : now - bootAt.current > 4000;

  const width = geom.width || window.innerWidth;
  const bubbleLeft = Math.max(8, Math.min(ctrl.x - BUBBLE_W / 2, width - BUBBLE_W - 8));
  const above = hit.y > 190;
  const bubbleStyle = above
    ? { left: bubbleLeft, bottom: Math.max(8, window.innerHeight - hit.y + 10) }
    : { left: bubbleLeft, top: hit.y + hit.h + 10 };
  const tailX = Math.max(18, Math.min(ctrl.x - bubbleLeft, BUBBLE_W - 18));

  const dismiss = (key: string) => setDismissed((d) => new Set(d).add(key));
  const answer = (req: ConfirmRequest, ok: boolean) => store.client.respondUi(req.id, ok);

  const menuItems: Array<{ label: string; action: () => void }> = [
    { label: '💬  Chat', action: () => bridge.openDrawer('chat') },
    {
      label: '🎤  Talk to me',
      action: () => store.client.request('voice_ptt', { persona }).catch((e) => store.addLocalNotice(errorText(e), 'error')),
    },
    {
      label: '🖥  Look at my screen',
      action: () => store.client.request('analyze', { kind: 'screen' }).catch((e) => store.addLocalNotice(errorText(e), 'error')),
    },
    frame.pose === 'sleep' ? { label: '☀  Wake up', action: () => ctrl.wake() } : { label: '💤  Take a nap', action: () => ctrl.sleep() },
    { label: '⚙  Settings', action: () => bridge.openDrawer('settings') },
  ];
  if (s.petState !== 'idle') menuItems.splice(3, 0, { label: '⏹  Stop', action: () => store.client.send('cancel') });

  return (
    <div className={`overlay persona-${persona}`}>
      <div
        className="pet"
        style={{ transform: `translate3d(${petLeft}px, ${petTop}px, 0)`, width: size, height: size }}
      >
        <Pet animal={animal} persona={persona} frame={frame} size={size} />
        {showBadge && !bubble && (
          <div className="pet-badge" style={frame.facing === 1 ? { left: '14%' } : { right: '14%' }} title="Setup needed">!</div>
        )}
      </div>

      <div
        className="pet-hit"
        style={{ left: hit.x, top: hit.y, width: hit.w, height: hit.h }}
        title={`${personaName(persona)} — click to chat, drag to move, right-click for more`}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerCancel}
        onContextMenu={(e) => {
          e.preventDefault();
          ctrl.poke();
          setMenu({ x: e.clientX, y: e.clientY, at: Date.now() });
        }}
      />

      {confirm && (
        <div ref={confirmRef} className={`bubble-wrap ${above ? 'above' : 'below'}`} style={{ ...bubbleStyle, width: BUBBLE_W, ['--tail-x' as string]: `${tailX}px` }}>
          <ConfirmBubble req={confirm} onAnswer={(ok) => answer(confirm, ok)} />
        </div>
      )}

      {bubble && !menu && (
        <div
          ref={bubbleRef}
          className={`bubble-wrap ${above ? 'above' : 'below'}`}
          style={{ ...bubbleStyle, width: BUBBLE_W, ['--tail-x' as string]: `${tailX}px` }}
        >
          <div
            className={`bubble tone-${bubble.tone}`}
            onClick={() => bubble.openTab && bridge.openDrawer(bubble.openTab)}
            role="status"
          >
            <button
              className="bubble-close"
              aria-label="Dismiss"
              onClick={(e) => {
                e.stopPropagation();
                dismiss(bubble.key);
              }}
            >
              ×
            </button>
            {bubble.text && <div className="bubble-text">{bubble.text}{bubble.pending && bubble.text && <span className="caret" />}</div>}
            {bubble.tool && <div className="bubble-tool"><span className="spinner" /> {bubble.tool}…</div>}
          </div>
        </div>
      )}

      {menu && (
        <div
          ref={menuRef}
          className="pet-menu"
          style={{
            // beside the pet (never covering it), on whichever side has room
            left: hit.x + hit.w + 214 < width ? hit.x + hit.w + 6 : Math.max(8, hit.x - 208),
            top: Math.max(8, Math.min(hit.y - 10, window.innerHeight - 38 * menuItems.length - 40)),
          }}
        >
          <div className="pet-menu-title">{personaName(persona)}</div>
          {menuItems.map((item) => (
            <button
              key={item.label}
              onClick={() => {
                setMenu(null);
                item.action();
              }}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
