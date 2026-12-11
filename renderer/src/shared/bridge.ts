/**
 * Access to the Electron preload API. When the renderer is opened in a normal
 * browser (development / UI testing) a stub is used instead; it reads the backend
 * URL and token from the query string:  overlay.html?backend=ws://127.0.0.1:8765/ws&token=…
 */
import type { BackendInfo, DeskPawsBridge } from '../../../shared/ipc';

declare global {
  interface Window {
    deskpaws?: DeskPawsBridge;
  }
}

function browserStub(): DeskPawsBridge {
  const q = new URLSearchParams(location.search);
  const info: BackendInfo = {
    state: q.get('backend') ? 'ready' : 'missing',
    url: q.get('backend') ?? '',
    token: q.get('token') ?? '',
    message: q.get('backend') ? undefined : 'Running outside Electron: add ?backend=ws://…/ws&token=… to the URL',
  };
  const noop = () => () => undefined;
  const page = location.pathname.includes('drawer') ? 'drawer' : 'overlay';
  return {
    platform: 'browser',
    window: page,
    getBackend: async () => info,
    restartBackend: () => undefined,
    onBackendStatus: noop,
    setHitRegions: () => undefined,
    setDragging: () => undefined,
    onCursor: (cb) => {
      const fn = (e: MouseEvent) => cb({ x: e.clientX, y: e.clientY });
      window.addEventListener('mousemove', fn);
      return () => window.removeEventListener('mousemove', fn);
    },
    getOverlayGeometry: async () => ({ x: 0, y: 0, width: window.innerWidth, height: window.innerHeight, scaleFactor: window.devicePixelRatio }),
    onOverlayGeometry: (cb) => {
      const fn = () => cb({ x: 0, y: 0, width: window.innerWidth, height: window.innerHeight, scaleFactor: window.devicePixelRatio });
      window.addEventListener('resize', fn);
      return () => window.removeEventListener('resize', fn);
    },
    toggleDrawer: () => console.info('[stub] toggleDrawer'),
    openDrawer: () => console.info('[stub] openDrawer'),
    closeDrawer: () => console.info('[stub] closeDrawer'),
    onDrawerOpened: noop,
    captureScreen: async () => ({ error: 'Screen capture needs the Electron app' }),
    setAutostart: async (enabled) => enabled,
    openExternal: (url) => window.open(url, '_blank', 'noopener'),
    openPath: () => undefined,
    quit: () => undefined,
    onHotkey: noop,
    onPetCommand: noop,
  };
}

export const bridge: DeskPawsBridge = window.deskpaws ?? browserStub();
