/**
 * Tiny event-sourced store: every backend event is reduced into AppState.
 * Both the overlay and the drawer own one (each has its own WebSocket).
 */
import { createContext, useContext, useSyncExternalStore } from 'react';
import { BackendClient, type ConnectionState } from './backend';
import type {
  ActiveWindowRect, AssetsStatus, BackendEvent, ChatMessage, ConfirmRequest, Job, ModelsStatus, Notice, PetState,
  PullProgress, Settings, Snapshot, VoiceStatus,
} from './types';

export interface AppState {
  conn: ConnectionState;
  ready: boolean;
  version: string;
  platform: Snapshot['platform'] | null;
  settings: Settings | null;
  petState: PetState;
  stateDetail: string;
  models: ModelsStatus | null;
  voice: VoiceStatus;
  assets: AssetsStatus | null;
  assetProgress: Record<string, { stage: string; percent: number | null; error?: string }>;
  pulls: Record<string, PullProgress>;
  secrets: Record<string, boolean>;
  secretsBackend: string;
  messages: ChatMessage[];
  confirms: ConfirmRequest[];
  jobs: Job[];
  notices: Notice[];
  lipsync: { envelope: number[]; frameMs: number; at: number } | null;
  lastWake: { persona: string; at: number } | null;
  transcript: { text: string; at: number } | null;
  activeWindow: ActiveWindowRect | null;
  windowTracking: Snapshot['window_tracking'] | null;
  tools: Snapshot['tools'];
}

const initial: AppState = {
  conn: { connected: false, backend: null },
  ready: false,
  version: '',
  platform: null,
  settings: null,
  petState: 'idle',
  stateDetail: '',
  models: null,
  voice: {},
  assets: null,
  assetProgress: {},
  pulls: {},
  secrets: {},
  secretsBackend: '',
  messages: [],
  confirms: [],
  jobs: [],
  notices: [],
  lipsync: null,
  lastWake: null,
  transcript: null,
  activeWindow: null,
  windowTracking: null,
  tools: [],
};

let noticeSeq = 0;

function updateMsg(messages: ChatMessage[], id: string, fn: (m: ChatMessage) => ChatMessage): ChatMessage[] {
  const idx = messages.findIndex((m) => m.id === id);
  if (idx < 0) return messages;
  const copy = messages.slice();
  copy[idx] = fn(copy[idx]);
  return copy;
}

export function reduce(s: AppState, ev: BackendEvent): AppState {
  switch (ev.type) {
    case 'snapshot': {
      const snap = ev as unknown as Snapshot;
      return {
        ...s,
        ready: true,
        version: snap.version,
        platform: snap.platform,
        settings: snap.settings,
        petState: snap.state,
        stateDetail: snap.state_detail,
        models: snap.models,
        pulls: snap.models?.pulls ?? {},
        voice: snap.voice ?? {},
        assets: snap.assets,
        secrets: snap.secrets,
        secretsBackend: snap.secrets_backend,
        messages: snap.history.map((h, i) => ({ id: `h${i}`, role: h.role, text: h.text, tools: [] })),
        jobs: snap.jobs,
        activeWindow: snap.active_window,
        windowTracking: snap.window_tracking,
        tools: snap.tools,
        confirms: [],
      };
    }
    case 'settings':
      return { ...s, settings: ev.settings };
    case 'state':
      return { ...s, petState: ev.state, stateDetail: ev.detail ?? '' };
    case 'models_status':
      return { ...s, models: ev as unknown as ModelsStatus, pulls: { ...s.pulls, ...(ev.pulls ?? {}) } };
    case 'model_pull_progress': {
      const { model, type: _t, ...rest } = ev;
      return { ...s, pulls: { ...s.pulls, [model]: rest as PullProgress } };
    }
    case 'voice_status':
      return { ...s, voice: { ...(ev as VoiceStatus) } };
    case 'assets_status':
      return { ...s, assets: ev as unknown as AssetsStatus };
    case 'asset_progress':
      return { ...s, assetProgress: { ...s.assetProgress, [ev.id]: { stage: ev.stage, percent: ev.percent ?? null, error: ev.error } } };
    case 'secrets_status':
      return { ...s, secrets: ev.secrets };
    case 'history':
      return { ...s, messages: [] };
    case 'user_message':
      return { ...s, messages: [...s.messages, { id: `u-${ev.id}`, role: 'user', text: ev.text, source: ev.source, images: ev.images, tools: [] }] };
    case 'assistant_start':
      return { ...s, messages: [...s.messages, { id: ev.id, role: 'assistant', text: '', pending: true, tools: [] }] };
    case 'assistant_delta':
      return { ...s, messages: updateMsg(s.messages, ev.id, (m) => ({ ...m, text: m.text + ev.delta })) };
    case 'assistant_end':
      return {
        ...s,
        messages: updateMsg(s.messages, ev.id, (m) => ({
          ...m,
          text: ev.text || m.text,
          pending: false,
          error: !!ev.error,
          cancelled: !!ev.cancelled,
          endedAt: Date.now(),
        })),
      };
    case 'tool_call':
      return {
        ...s,
        messages: updateMsg(s.messages, ev.turn, (m) => ({
          ...m,
          tools: [...m.tools, { id: ev.id, name: ev.name, args: ev.args ?? {}, status: 'running' }],
        })),
      };
    case 'tool_result':
      return {
        ...s,
        messages: updateMsg(s.messages, ev.turn, (m) => ({
          ...m,
          tools: m.tools.map((t) => (t.id === ev.id ? { ...t, status: ev.ok ? 'ok' : 'error', summary: ev.summary } : t)),
        })),
      };
    case 'ui_request':
      if (ev.method === 'confirm') {
        return { ...s, confirms: [...s.confirms, { id: ev.id, ...(ev.params as Omit<ConfirmRequest, 'id'>) }] };
      }
      return s;
    case 'ui_request_done':
      return { ...s, confirms: s.confirms.filter((c) => c.id !== ev.id) };
    case 'job_update': {
      const existing = s.jobs.find((j) => j.id === ev.id);
      const tail = ev.tail ?? (existing ? (ev.line ? [...existing.tail, ev.line].slice(-200) : existing.tail) : ev.line ? [ev.line] : []);
      const job: Job = { ...(existing ?? { id: ev.id, name: ev.name, status: 'running', tail: [] }), ...ev, tail } as Job;
      return { ...s, jobs: existing ? s.jobs.map((j) => (j.id === ev.id ? job : j)) : [job, ...s.jobs] };
    }
    case 'notify':
      return { ...s, notices: [...s.notices, { id: ++noticeSeq, level: ev.level ?? 'info', text: ev.text, at: Date.now() }].slice(-30) };
    case 'lipsync':
      return { ...s, lipsync: ev.envelope?.length ? { envelope: ev.envelope, frameMs: ev.frame_ms, at: performance.now() } : null };
    case 'wake':
      return { ...s, lastWake: { persona: ev.persona, at: Date.now() } };
    case 'transcript':
      return { ...s, transcript: { text: ev.text, at: Date.now() } };
    case 'active_window':
      return { ...s, activeWindow: ev.rect ?? null };
    default:
      return s;
  }
}

export interface Store {
  client: BackendClient;
  getState(): AppState;
  subscribe(listener: () => void): () => void;
  dismissNotice(id: number): void;
  addLocalNotice(text: string, level?: Notice['level']): void;
}

export function createStore(kind: 'overlay' | 'drawer'): Store {
  const client = new BackendClient(kind);
  let state = initial;
  const listeners = new Set<() => void>();
  const emit = () => listeners.forEach((l) => l());
  client.on((ev) => {
    state = reduce(state, ev);
    emit();
  });
  client.onConnection((conn) => {
    state = { ...state, conn, ready: conn.connected ? state.ready : false };
    emit();
  });
  client.start();
  return {
    client,
    getState: () => state,
    subscribe: (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    dismissNotice: (id) => {
      state = { ...state, notices: state.notices.filter((n) => n.id !== id) };
      emit();
    },
    addLocalNotice: (text, level = 'info') => {
      state = { ...state, notices: [...state.notices, { id: ++noticeSeq, level, text, at: Date.now() }].slice(-30) };
      emit();
    },
  };
}

export const StoreContext = createContext<Store | null>(null);

export function useStore(): Store {
  const store = useContext(StoreContext);
  if (!store) throw new Error('StoreContext missing');
  return store;
}

export function useAppState(): AppState {
  const store = useStore();
  return useSyncExternalStore(store.subscribe, store.getState);
}

/** True when the core (Ollama + selected models) is not ready yet: the assistant cannot answer. */
export function setupNeeded(s: AppState): boolean {
  if (!s.ready || !s.models) return false;
  return !s.models.ollama_running || s.models.missing.length > 0;
}

/** True when voice is enabled but its offline model files are not downloaded yet (optional step). */
export function voiceSetupNeeded(s: AppState): boolean {
  return s.ready && !!s.settings?.voice.enabled && (s.assets?.missing_required.length ?? 0) > 0;
}
