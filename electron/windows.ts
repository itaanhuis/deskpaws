/**
 * Window management.
 *
 * Overlay: a transparent, frameless, always-on-top window covering the work area
 * of the primary display. It is click-through (setIgnoreMouseEvents) except where
 * the renderer reports "hit regions" (the pet and its speech bubbles). Instead of
 * relying on forwarded mouse events (unsupported on Linux), the main process polls
 * the global cursor position at ~30 Hz and toggles click-through itself — this
 * works identically on Windows, macOS and X11/XWayland, and also feeds the pet's
 * "look at the cursor" behaviour.
 *
 * Drawer: a separate small frameless window (chat + settings) that slides out next
 * to the pet. A separate window is needed so it can take keyboard focus while the
 * overlay itself never steals focus.
 */
import { BrowserWindow, Rectangle, screen } from 'electron';
import path from 'node:path';
import { IPC, type DrawerTab, type OverlayGeometry, type Rect } from '../shared/ipc';

const isDev = !!process.env.VITE_DEV_SERVER_URL;

function pageUrl(page: 'overlay' | 'drawer'): { url?: string; file?: string } {
  if (isDev) return { url: `${process.env.VITE_DEV_SERVER_URL}/${page}.html` };
  return { file: path.join(__dirname, '..', '..', 'dist-renderer', `${page}.html`) };
}

function load(win: BrowserWindow, page: 'overlay' | 'drawer'): void {
  const target = pageUrl(page);
  if (target.url) void win.loadURL(target.url);
  else void win.loadFile(target.file!);
}

const webPreferences = (kind: 'overlay' | 'drawer') => ({
  preload: path.join(__dirname, 'preload.js'),
  contextIsolation: true,
  nodeIntegration: false,
  sandbox: true,
  spellcheck: kind === 'drawer',
  backgroundThrottling: false, // keep animating / listening while unfocused
  additionalArguments: [`--deskpaws-window=${kind}`],
});

function hardenNavigation(win: BrowserWindow): void {
  // Never navigate away from the app or open new windows from renderer content.
  win.webContents.on('will-navigate', (e, url) => {
    if (!isDev || !url.startsWith(process.env.VITE_DEV_SERVER_URL ?? '')) e.preventDefault();
  });
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
}

// --------------------------------------------------------------------------- //
// Overlay
// --------------------------------------------------------------------------- //
export class OverlayController {
  readonly win: BrowserWindow;
  private regions: Rect[] = [];
  private interactive = false;
  private dragging = false;
  private lastCursor = { x: NaN, y: NaN };
  private timer: NodeJS.Timeout | null = null;

  constructor() {
    const { workArea } = screen.getPrimaryDisplay();
    this.win = new BrowserWindow({
      x: workArea.x,
      y: workArea.y,
      width: workArea.width,
      height: workArea.height,
      transparent: true,
      backgroundColor: '#00000000',
      frame: false,
      resizable: false,
      movable: false,
      minimizable: false,
      maximizable: false,
      fullscreenable: false,
      skipTaskbar: true,
      hasShadow: false,
      focusable: false,
      alwaysOnTop: true,
      show: false,
      title: 'DeskPaws Overlay',
      webPreferences: webPreferences('overlay'),
    });
    hardenNavigation(this.win);
    this.win.setAlwaysOnTop(true, 'screen-saver');
    this.win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
    this.win.setIgnoreMouseEvents(true, { forward: true });
    // Keep the pet out of screenshots (Windows 10 2004+ / macOS) so the vision
    // model sees the user's screen, not the companion.
    this.win.setContentProtection(true);
    this.win.once('ready-to-show', () => this.win.showInactive());
    load(this.win, 'overlay');

    const relayout = () => this.fitToPrimaryDisplay();
    screen.on('display-metrics-changed', relayout);
    screen.on('display-added', relayout);
    screen.on('display-removed', relayout);
  }

  geometry(): OverlayGeometry {
    const b = this.win.getBounds();
    const display = screen.getDisplayMatching(b);
    return { x: b.x, y: b.y, width: b.width, height: b.height, scaleFactor: display.scaleFactor };
  }

  private fitToPrimaryDisplay(): void {
    if (this.win.isDestroyed()) return;
    const { workArea } = screen.getPrimaryDisplay();
    this.win.setBounds(workArea);
    this.win.webContents.send(IPC.overlayGeometry, this.geometry());
  }

  setRegions(rects: Rect[]): void {
    this.regions = Array.isArray(rects) ? rects.slice(0, 16) : [];
  }

  setDragging(active: boolean): void {
    this.dragging = active;
    if (active) this.applyInteractive(true);
  }

  /** Pet rectangle in screen coordinates (first hit region), used to place the drawer. */
  petScreenRect(): Rectangle | null {
    const pet = this.regions[0];
    if (!pet) return null;
    const b = this.win.getBounds();
    return { x: Math.round(b.x + pet.x), y: Math.round(b.y + pet.y), width: Math.round(pet.w), height: Math.round(pet.h) };
  }

  private applyInteractive(on: boolean): void {
    if (this.win.isDestroyed() || on === this.interactive) return;
    this.interactive = on;
    this.win.setIgnoreMouseEvents(!on, { forward: true });
  }

  startTracking(): void {
    if (this.timer) return;
    this.timer = setInterval(() => this.tick(), 33);
  }

  stopTracking(): void {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }

  private tick(): void {
    if (this.win.isDestroyed()) return;
    const p = screen.getCursorScreenPoint();
    const b = this.win.getBounds();
    const local = { x: p.x - b.x, y: p.y - b.y };
    const pad = 2;
    const inside = this.regions.some(
      (r) => local.x >= r.x - pad && local.x <= r.x + r.w + pad && local.y >= r.y - pad && local.y <= r.y + r.h + pad,
    );
    this.applyInteractive(this.dragging || inside);
    if (local.x !== this.lastCursor.x || local.y !== this.lastCursor.y) {
      this.lastCursor = local;
      this.win.webContents.send(IPC.cursor, local);
    }
  }

  send(channel: string, ...args: unknown[]): void {
    if (!this.win.isDestroyed()) this.win.webContents.send(channel, ...args);
  }
}

// --------------------------------------------------------------------------- //
// Drawer
// --------------------------------------------------------------------------- //
export class DrawerController {
  readonly win: BrowserWindow;
  private readonly width = 430;
  private readonly height = 660;

  constructor(private readonly overlay: OverlayController) {
    this.win = new BrowserWindow({
      width: this.width,
      height: this.height,
      minWidth: 360,
      minHeight: 460,
      show: false,
      frame: false,
      transparent: true,
      backgroundColor: '#00000000',
      resizable: true,
      maximizable: false,
      fullscreenable: false,
      alwaysOnTop: true,
      skipTaskbar: false,
      title: 'DeskPaws',
      webPreferences: webPreferences('drawer'),
    });
    hardenNavigation(this.win);
    this.win.setAlwaysOnTop(true, 'floating');
    load(this.win, 'drawer');
    // Closing the drawer only hides it; the companion keeps running in the tray.
    this.win.on('close', (e) => {
      if (!(global as { deskpawsQuitting?: boolean }).deskpawsQuitting) {
        e.preventDefault();
        this.win.hide();
      }
    });
  }

  private position(): void {
    const pet = this.overlay.petScreenRect();
    const [w, h] = this.win.getSize();
    const display = pet ? screen.getDisplayNearestPoint({ x: pet.x, y: pet.y }) : screen.getPrimaryDisplay();
    const wa = display.workArea;
    let x: number;
    let y: number;
    if (pet) {
      const petCenter = pet.x + pet.width / 2;
      x = petCenter > wa.x + wa.width / 2 ? pet.x - w - 8 : pet.x + pet.width + 8;
      y = pet.y + pet.height - h;
    } else {
      x = wa.x + wa.width - w - 24;
      y = wa.y + wa.height - h - 24;
    }
    x = Math.max(wa.x + 8, Math.min(x, wa.x + wa.width - w - 8));
    y = Math.max(wa.y + 8, Math.min(y, wa.y + wa.height - h - 8));
    this.win.setPosition(Math.round(x), Math.round(y));
  }

  isOpen(): boolean {
    return this.win.isVisible();
  }

  open(tab?: DrawerTab): void {
    if (!this.win.isVisible()) this.position();
    this.win.show();
    this.win.focus();
    this.win.webContents.send(IPC.drawerOpened, tab);
  }

  close(): void {
    this.win.hide();
  }

  toggle(tab?: DrawerTab): void {
    if (this.win.isVisible() && this.win.isFocused() && !tab) this.close();
    else this.open(tab);
  }
}
