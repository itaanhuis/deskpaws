/**
 * WebSocket client for the Python backend: auto-reconnect, event fan-out and
 * request/response correlation (req_id).
 */
import type { BackendInfo } from '../../../shared/ipc';
import { bridge } from './bridge';
import type { BackendEvent } from './types';

export interface ConnectionState {
  connected: boolean;
  backend: BackendInfo | null;
}

type Listener = (ev: BackendEvent) => void;

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export class BackendClient {
  private ws: WebSocket | null = null;
  private connecting = false;
  private listeners = new Set<Listener>();
  private connListeners = new Set<(c: ConnectionState) => void>();
  private pending = new Map<number, { resolve: (v: unknown) => void; reject: (e: Error) => void; timer: number }>();
  private seq = 0;
  private started = false;
  conn: ConnectionState = { connected: false, backend: null };

  constructor(private readonly kind: 'overlay' | 'drawer') {}

  start(): void {
    if (this.started) return;
    this.started = true;
    bridge.onBackendStatus((info) => {
      this.setConn({ backend: info });
      if (info.state === 'ready') void this.connect(info);
    });
    void this.loop();
  }

  private async loop(): Promise<void> {
    for (;;) {
      if (!this.ws && !this.connecting) {
        try {
          const info = await bridge.getBackend();
          this.setConn({ backend: info });
          if (info.state === 'ready') await this.connect(info);
        } catch {
          /* main process not ready yet */
        }
      }
      await sleep(1500);
    }
  }

  private setConn(patch: Partial<ConnectionState>): void {
    this.conn = { ...this.conn, ...patch };
    this.connListeners.forEach((l) => l(this.conn));
  }

  private connect(info: BackendInfo): Promise<void> {
    if (this.ws || this.connecting) return Promise.resolve();
    this.connecting = true;
    return new Promise((resolve) => {
      let ws: WebSocket;
      try {
        ws = new WebSocket(`${info.url}?token=${encodeURIComponent(info.token)}`);
      } catch {
        this.connecting = false;
        resolve();
        return;
      }
      ws.onopen = () => {
        this.ws = ws;
        this.connecting = false;
        this.setConn({ connected: true });
        ws.send(JSON.stringify({ type: 'hello', client: this.kind }));
        resolve();
      };
      ws.onmessage = (msg) => {
        let ev: BackendEvent;
        try {
          ev = JSON.parse(String(msg.data));
        } catch {
          return;
        }
        if (ev.type === 'response' && typeof ev.req_id === 'number') {
          const p = this.pending.get(ev.req_id);
          if (p) {
            this.pending.delete(ev.req_id);
            window.clearTimeout(p.timer);
            if (ev.ok) p.resolve(ev.data);
            else p.reject(new Error(ev.error || 'Request failed'));
          }
          return;
        }
        this.listeners.forEach((l) => l(ev));
      };
      ws.onclose = () => {
        if (this.ws === ws) this.ws = null;
        this.connecting = false;
        this.setConn({ connected: false });
        this.pending.forEach((p) => {
          window.clearTimeout(p.timer);
          p.reject(new Error('Disconnected from backend'));
        });
        this.pending.clear();
        resolve();
      };
      ws.onerror = () => {
        /* onclose follows */
      };
    });
  }

  on(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  onConnection(listener: (c: ConnectionState) => void): () => void {
    this.connListeners.add(listener);
    return () => this.connListeners.delete(listener);
  }

  send(type: string, data: Record<string, unknown> = {}): boolean {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify({ type, ...data }));
    return true;
  }

  request<T = unknown>(type: string, data: Record<string, unknown> = {}, timeoutMs = 30_000): Promise<T> {
    return new Promise<T>((resolve, reject) => {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
        reject(new Error('Not connected to the AI backend'));
        return;
      }
      const id = ++this.seq;
      const timer = window.setTimeout(() => {
        this.pending.delete(id);
        reject(new Error('Request timed out'));
      }, timeoutMs);
      this.pending.set(id, { resolve: resolve as (v: unknown) => void, reject, timer });
      this.ws.send(JSON.stringify({ type, req_id: id, ...data }));
    });
  }

  respondUi(id: string, result: unknown): void {
    this.send('ui_response', { id, result });
  }
}
