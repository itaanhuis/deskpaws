/**
 * DeskPaws – Electron main process.
 *
 * Responsibilities: single-instance lock, platform quirks, spawning the Python
 * backend, creating the overlay + drawer windows, tray, global hotkeys and the
 * (small, validated) IPC surface used by the renderers.
 */
import { app, globalShortcut, ipcMain, shell } from 'electron';
import path from 'node:path';
import { IPC, type DrawerTab, type PetCommand, type Rect } from '../shared/ipc';
import { BackendManager } from './backend';
import { captureScreen, createTray, hardenSession, openExternalSafe, openPathSafe, setAutostart } from './system';
import { DrawerController, OverlayController } from './windows';

// ---- platform quirks (must run before "ready") ------------------------------ //
if (process.platform === 'linux') {
  app.commandLine.appendSwitch('enable-transparent-visuals');
  // Native Wayland forbids always-on-top & self-positioning; run the overlay via XWayland.
  const onWayland = process.env.XDG_SESSION_TYPE === 'wayland' || !!process.env.WAYLAND_DISPLAY;
  if (onWayland && process.env.DESKPAWS_NATIVE_WAYLAND !== '1') {
    app.commandLine.appendSwitch('ozone-platform', 'x11');
  }
}
if (process.env.DESKPAWS_DISABLE_GPU === '1') app.disableHardwareAcceleration();

if (!app.requestSingleInstanceLock()) {
  app.quit();
}

const backend = new BackendManager();
let overlay: OverlayController | null = null;
let drawer: DrawerController | null = null;

function broadcast(channel: string, ...args: unknown[]): void {
  overlay?.send(channel, ...args);
  if (drawer && !drawer.win.isDestroyed()) drawer.win.webContents.send(channel, ...args);
}

function quit(): void {
  (global as { deskpawsQuitting?: boolean }).deskpawsQuitting = true;
  app.quit();
}

function registerIpc(): void {
  ipcMain.handle(IPC.getBackend, () => backend.info());
  ipcMain.on(IPC.restartBackend, () => void backend.restart());
  ipcMain.on(IPC.setHitRegions, (e, rects: Rect[]) => {
    if (overlay && e.sender.id === overlay.win.webContents.id) overlay.setRegions(rects);
  });
  ipcMain.on(IPC.setDragging, (e, active: boolean) => {
    if (overlay && e.sender.id === overlay.win.webContents.id) overlay.setDragging(!!active);
  });
  ipcMain.handle(IPC.getOverlayGeometry, () => overlay?.geometry());
  ipcMain.on(IPC.toggleDrawer, (_e, tab?: DrawerTab) => drawer?.toggle(tab));
  ipcMain.on(IPC.openDrawer, (_e, tab?: DrawerTab) => drawer?.open(tab));
  ipcMain.on(IPC.closeDrawer, () => drawer?.close());
  ipcMain.handle(IPC.captureScreen, () => captureScreen());
  ipcMain.handle(IPC.setAutostart, (_e, enabled: boolean) => setAutostart(!!enabled));
  ipcMain.on(IPC.openExternal, (_e, url: string) => openExternalSafe(String(url)));
  ipcMain.on(IPC.openPath, (_e, p: string) => openPathSafe(String(p)));
  ipcMain.on(IPC.quit, () => quit());
}

function registerHotkeys(): void {
  const bindings: Array<[string, () => void]> = [
    ['CommandOrControl+Shift+Space', () => drawer?.toggle()],
    ['CommandOrControl+Shift+L', () => overlay?.send(IPC.hotkey, 'push-to-talk')],
    ['CommandOrControl+Shift+K', () => overlay?.send(IPC.hotkey, 'stop')],
  ];
  for (const [accel, fn] of bindings) {
    try {
      if (!globalShortcut.register(accel, fn)) console.warn(`[deskpaws] hotkey ${accel} is taken by another app`);
    } catch (err) {
      console.warn(`[deskpaws] cannot register ${accel}:`, err);
    }
  }
}

async function boot(): Promise<void> {
  if (process.platform === 'darwin') app.dock?.hide(); // tray-only app, like a classic desktop buddy
  registerIpc();
  backend.on('status', (info) => broadcast(IPC.backendStatus, info));
  void backend.start();

  // Transparent windows on some Linux compositors render black if created too early.
  if (process.platform === 'linux') await new Promise((r) => setTimeout(r, 300));

  overlay = new OverlayController();
  drawer = new DrawerController(overlay);
  overlay.startTracking();
  hardenSession(() => [overlay!.win, drawer!.win]);
  registerHotkeys();
  createTray({
    openDrawer: (tab) => drawer?.open(tab),
    pushToTalk: () => overlay?.send(IPC.hotkey, 'push-to-talk'),
    petCommand: (cmd: PetCommand) => overlay?.send(IPC.petCommand, cmd),
    restartBackend: () => void backend.restart(),
    openLogs: () => void shell.openPath(path.join(app.getPath('userData'), 'logs')),
    quit,
  });
}

app.on('second-instance', () => drawer?.open('chat'));
app.on('window-all-closed', () => {
  /* keep running in the tray */
});
app.on('before-quit', () => {
  (global as { deskpawsQuitting?: boolean }).deskpawsQuitting = true;
  globalShortcut.unregisterAll();
  overlay?.stopTracking();
  backend.stop();
});

app.whenReady().then(boot).catch((err) => {
  console.error('[deskpaws] failed to start', err);
  app.exit(1);
});
