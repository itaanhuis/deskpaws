/**
 * Preload (sandboxed): exposes a small, typed, capability-limited API on
 * window.deskpaws. Renderers never get Node.js or raw ipcRenderer access.
 */
import { contextBridge, ipcRenderer, IpcRendererEvent } from 'electron';
import {
  IPC,
  type BackendInfo,
  type CaptureResult,
  type CursorInfo,
  type DeskPawsBridge,
  type DrawerTab,
  type HotkeyName,
  type OverlayGeometry,
  type PetCommand,
  type Rect,
} from '../shared/ipc';

const windowArg = process.argv.find((a) => a.startsWith('--deskpaws-window='));
const windowKind = (windowArg?.split('=')[1] ?? 'overlay') as 'overlay' | 'drawer';

function subscribe<T>(channel: string, cb: (value: T) => void): () => void {
  const listener = (_e: IpcRendererEvent, value: T) => cb(value);
  ipcRenderer.on(channel, listener);
  return () => ipcRenderer.removeListener(channel, listener);
}

const bridge: DeskPawsBridge = {
  platform: process.platform,
  window: windowKind,
  getBackend: () => ipcRenderer.invoke(IPC.getBackend) as Promise<BackendInfo>,
  restartBackend: () => ipcRenderer.send(IPC.restartBackend),
  onBackendStatus: (cb) => subscribe<BackendInfo>(IPC.backendStatus, cb),
  setHitRegions: (rects: Rect[]) => ipcRenderer.send(IPC.setHitRegions, rects),
  setDragging: (active: boolean) => ipcRenderer.send(IPC.setDragging, active),
  onCursor: (cb) => subscribe<CursorInfo>(IPC.cursor, cb),
  getOverlayGeometry: () => ipcRenderer.invoke(IPC.getOverlayGeometry) as Promise<OverlayGeometry>,
  onOverlayGeometry: (cb) => subscribe<OverlayGeometry>(IPC.overlayGeometry, cb),
  toggleDrawer: (tab?: DrawerTab) => ipcRenderer.send(IPC.toggleDrawer, tab),
  openDrawer: (tab?: DrawerTab) => ipcRenderer.send(IPC.openDrawer, tab),
  closeDrawer: () => ipcRenderer.send(IPC.closeDrawer),
  onDrawerOpened: (cb) => subscribe<DrawerTab | undefined>(IPC.drawerOpened, cb),
  captureScreen: () => ipcRenderer.invoke(IPC.captureScreen) as Promise<CaptureResult>,
  setAutostart: (enabled: boolean) => ipcRenderer.invoke(IPC.setAutostart, enabled) as Promise<boolean>,
  openExternal: (url: string) => ipcRenderer.send(IPC.openExternal, url),
  openPath: (p: string) => ipcRenderer.send(IPC.openPath, p),
  quit: () => ipcRenderer.send(IPC.quit),
  onHotkey: (cb) => subscribe<HotkeyName>(IPC.hotkey, cb),
  onPetCommand: (cb) => subscribe<PetCommand>(IPC.petCommand, cb),
};

contextBridge.exposeInMainWorld('deskpaws', bridge);
