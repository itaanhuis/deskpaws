/**
 * IPC contract shared by the Electron main process, the preload script and the
 * renderers. Only types and string constants live here.
 */

/** Channel names. A const enum so tsc inlines the strings (sandboxed preloads cannot require files). */
export const enum IPC {
  getBackend = 'backend:get',
  backendStatus = 'backend:status',
  restartBackend = 'backend:restart',
  setHitRegions = 'overlay:hit-regions',
  setDragging = 'overlay:dragging',
  cursor = 'overlay:cursor',
  overlayGeometry = 'overlay:geometry',
  getOverlayGeometry = 'overlay:get-geometry',
  toggleDrawer = 'drawer:toggle',
  openDrawer = 'drawer:open',
  closeDrawer = 'drawer:close',
  drawerOpened = 'drawer:opened',
  captureScreen = 'capture:screen',
  setAutostart = 'app:autostart',
  openExternal = 'app:open-external',
  openPath = 'app:open-path',
  quit = 'app:quit',
  hotkey = 'app:hotkey',
  petCommand = 'pet:command',
}

export type BackendState = 'starting' | 'ready' | 'restarting' | 'stopped' | 'missing' | 'error';

export interface BackendInfo {
  state: BackendState;
  url: string;
  token: string;
  message?: string;
}

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface CursorInfo {
  /** cursor position relative to the overlay window (DIP) */
  x: number;
  y: number;
}

export interface OverlayGeometry {
  /** overlay window bounds in screen DIP coordinates */
  x: number;
  y: number;
  width: number;
  height: number;
  scaleFactor: number;
}

export type DrawerTab = 'chat' | 'setup' | 'settings' | 'activity';
export type HotkeyName = 'push-to-talk' | 'stop';
export type PetCommand = 'sleep' | 'wake' | 'come-here';

export interface CaptureResult {
  dataUrl?: string;
  error?: string;
}

/** API exposed on window.deskpaws by the preload script. */
export interface DeskPawsBridge {
  platform: 'win32' | 'darwin' | 'linux' | string;
  window: 'overlay' | 'drawer';
  getBackend(): Promise<BackendInfo>;
  restartBackend(): void;
  onBackendStatus(cb: (info: BackendInfo) => void): () => void;
  setHitRegions(rects: Rect[]): void;
  setDragging(active: boolean): void;
  onCursor(cb: (c: CursorInfo) => void): () => void;
  getOverlayGeometry(): Promise<OverlayGeometry>;
  onOverlayGeometry(cb: (g: OverlayGeometry) => void): () => void;
  toggleDrawer(tab?: DrawerTab): void;
  openDrawer(tab?: DrawerTab): void;
  closeDrawer(): void;
  onDrawerOpened(cb: (tab?: DrawerTab) => void): () => void;
  captureScreen(): Promise<CaptureResult>;
  setAutostart(enabled: boolean): Promise<boolean>;
  openExternal(url: string): void;
  openPath(path: string): void;
  quit(): void;
  onHotkey(cb: (name: HotkeyName) => void): () => void;
  onPetCommand(cb: (cmd: PetCommand) => void): () => void;
}
