/**
 * OS integrations: tray menu, autostart, screen capture fallback, permissions.
 */
import {
  app,
  BrowserWindow,
  desktopCapturer,
  Menu,
  nativeImage,
  screen,
  session,
  shell,
  systemPreferences,
  Tray,
} from 'electron';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import type { CaptureResult, DrawerTab, PetCommand } from '../shared/ipc';

export function assetPath(...parts: string[]): string {
  return path.join(app.getAppPath(), 'assets', ...parts);
}

/** Same as assetPath, but a real file on disk (assets are asar-unpacked) for other programs to read. */
function diskAssetPath(...parts: string[]): string {
  return assetPath(...parts).replace(`app.asar${path.sep}`, `app.asar.unpacked${path.sep}`);
}

// --------------------------------------------------------------------------- //
// Tray
// --------------------------------------------------------------------------- //
export interface TrayActions {
  openDrawer(tab?: DrawerTab): void;
  pushToTalk(): void;
  petCommand(cmd: PetCommand): void;
  restartBackend(): void;
  openLogs(): void;
  quit(): void;
}

export function createTray(actions: TrayActions): Tray {
  const iconFile = process.platform === 'darwin' ? 'trayTemplate.png' : 'tray.png';
  let image = nativeImage.createFromPath(assetPath(iconFile));
  if (image.isEmpty()) image = nativeImage.createFromPath(assetPath('icon.png')).resize({ width: 18, height: 18 });
  if (process.platform === 'darwin') image.setTemplateImage(true);
  const tray = new Tray(image);
  tray.setToolTip('DeskPaws – your AI desktop companion');
  const accel = process.platform === 'darwin' ? 'Cmd' : 'Ctrl';
  tray.setContextMenu(
    Menu.buildFromTemplate([
      { label: `Open chat\t${accel}+Shift+Space`, click: () => actions.openDrawer('chat') },
      { label: `Talk now\t${accel}+Shift+L`, click: () => actions.pushToTalk() },
      { type: 'separator' },
      { label: 'Pet: come here', click: () => actions.petCommand('come-here') },
      { label: 'Pet: take a nap', click: () => actions.petCommand('sleep') },
      { label: 'Pet: wake up', click: () => actions.petCommand('wake') },
      { type: 'separator' },
      { label: 'Models & voice setup…', click: () => actions.openDrawer('setup') },
      { label: 'Settings…', click: () => actions.openDrawer('settings') },
      { label: 'Restart AI backend', click: () => actions.restartBackend() },
      { label: 'Open logs folder', click: () => actions.openLogs() },
      { type: 'separator' },
      { label: 'Quit DeskPaws', click: () => actions.quit() },
    ]),
  );
  tray.on('click', () => actions.openDrawer());
  return tray;
}

// --------------------------------------------------------------------------- //
// Autostart
// --------------------------------------------------------------------------- //
export function setAutostart(enabled: boolean): boolean {
  if (process.platform === 'linux') {
    const dir = path.join(os.homedir(), '.config', 'autostart');
    const file = path.join(dir, 'deskpaws.desktop');
    if (!enabled) {
      fs.rmSync(file, { force: true });
      return false;
    }
    const exec = process.env.APPIMAGE || process.execPath;
    const args = app.isPackaged ? '' : ` "${app.getAppPath()}"`;
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(
      file,
      `[Desktop Entry]\nType=Application\nName=DeskPaws\nComment=AI desktop companion\nExec="${exec}"${args}\n` +
        `Icon=${diskAssetPath('icon.png')}\nX-GNOME-Autostart-enabled=true\nTerminal=false\n`,
    );
    return true;
  }
  app.setLoginItemSettings({ openAtLogin: enabled });
  return app.getLoginItemSettings().openAtLogin;
}

// --------------------------------------------------------------------------- //
// Screen capture fallback (used by the backend on Wayland / when mss fails)
// --------------------------------------------------------------------------- //
export async function captureScreen(): Promise<CaptureResult> {
  try {
    if (process.platform === 'darwin' && systemPreferences.getMediaAccessStatus('screen') !== 'granted') {
      return { error: 'Screen Recording permission not granted (System Settings → Privacy & Security)' };
    }
    const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const scale = Math.min(1, 1920 / (display.size.width * display.scaleFactor));
    const thumbnailSize = {
      width: Math.round(display.size.width * display.scaleFactor * scale),
      height: Math.round(display.size.height * display.scaleFactor * scale),
    };
    const sources = await desktopCapturer.getSources({ types: ['screen'], thumbnailSize });
    const source = sources.find((s) => s.display_id === String(display.id)) ?? sources[0];
    if (!source || source.thumbnail.isEmpty()) return { error: 'No screen source available' };
    return { dataUrl: `data:image/jpeg;base64,${source.thumbnail.toJPEG(85).toString('base64')}` };
  } catch (err) {
    return { error: (err as Error).message };
  }
}

// --------------------------------------------------------------------------- //
// Permissions & session hardening
// --------------------------------------------------------------------------- //
export function hardenSession(windows: () => BrowserWindow[]): void {
  const ours = (id: number) => windows().some((w) => !w.isDestroyed() && w.webContents.id === id);
  // Only our own windows may use the camera/microphone (webcam fallback); deny everything else.
  session.defaultSession.setPermissionRequestHandler((wc, permission, callback) => {
    callback(permission === 'media' && ours(wc.id));
  });
  session.defaultSession.setPermissionCheckHandler((wc, permission) => permission === 'media' && !!wc && ours(wc.id));
  if (process.platform === 'darwin') {
    void systemPreferences.askForMediaAccess('microphone').catch(() => undefined);
  }
}

export function openExternalSafe(url: string): void {
  try {
    const parsed = new URL(url);
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:' || parsed.protocol === 'mailto:') {
      void shell.openExternal(parsed.toString());
    }
  } catch {
    /* ignore malformed URLs */
  }
}

export function openPathSafe(p: string): void {
  // Only allow opening our own data/log folders.
  const allowed = [app.getPath('userData'), path.join(os.homedir(), '.config', 'DeskPaws'), path.join(os.homedir(), '.local')];
  const resolved = path.resolve(p);
  const isAllowed =
    allowed.some((root) => resolved.startsWith(path.resolve(root))) ||
    /[\\/]DeskPaws([\\/]|$)/i.test(resolved);
  if (isAllowed && fs.existsSync(resolved)) void shell.openPath(resolved);
}
