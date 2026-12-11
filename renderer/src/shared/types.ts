import type { Animal, Persona } from '../avatar/palettes';

export type PetState = 'idle' | 'listening' | 'thinking' | 'speaking' | 'task';
export type Risk = 'safe' | 'confirm' | 'dangerous';

export interface Settings {
  version: number;
  language: 'en' | 'nl';
  animal: Animal;
  persona: Persona;
  wake_switches_avatar: boolean;
  user_name: string;
  first_run_done: boolean;
  autostart: boolean;
  pet: { walk_speed: number; scale: number; sleep_after_idle_min: number; roam: boolean; walk_on_windows: boolean };
  voice: {
    enabled: boolean;
    wake_word_enabled: boolean;
    wake_engine: 'vosk' | 'openwakeword' | 'porcupine';
    wake_sensitivity: number;
    stt_model: 'tiny' | 'base' | 'small';
    stt_device: 'auto' | 'cpu' | 'cuda';
    tts_engine: 'piper' | 'kokoro';
    piper_voice_adam: string;
    piper_voice_eva: string;
    speech_rate: number;
    input_device: string | null;
    output_device: string | null;
    follow_up_seconds: number;
    speak_typed_replies: boolean;
    chime: boolean;
  };
  email: {
    imap_host: string; imap_port: number; imap_security: 'ssl' | 'starttls';
    smtp_host: string; smtp_port: number; smtp_security: 'ssl' | 'starttls';
    username: string; from_address: string; display_name: string; drafts_folder: string;
  };
  calendar: { backend: 'local' | 'caldav'; caldav_url: string; username: string; calendar_name: string; open_in_native_app: boolean };
  models: {
    ollama_url: string; chat_model: string; vision_model: string; num_ctx: number; temperature: number;
    reasoning: boolean; vision_max_side: number; low_memory_mode: boolean | null;
  };
  agent: {
    online_enabled: boolean; allow_shell: boolean; confirm_timeout_s: number;
    search_engine: 'duckduckgo' | 'startpage' | 'google' | 'bing'; searxng_url: string; max_tool_steps: number;
  };
}

export interface CatalogModel {
  name: string;
  kind: 'chat' | 'vision';
  params_b: number;
  download_gb: number;
  min_ram_gb: number;
  note: string;
  installed: boolean;
  fits_ram: boolean;
}

export interface PullProgress {
  status: string;
  percent: number;
  completed?: number;
  total?: number;
  error?: string;
}

export interface ModelsStatus {
  ollama_running: boolean;
  ollama_version: string | null;
  ollama_url: string;
  chat_model: string;
  vision_model: string;
  missing: string[];
  installed: Array<{ name: string; size_gb: number; parameter_size: string | null; family: string | null }>;
  catalog: CatalogModel[];
  ram_gb: number;
  low_memory: boolean;
  pulls: Record<string, PullProgress>;
}

export interface VoiceStatus {
  enabled?: boolean;
  running?: boolean;
  mic?: string | null;
  wake?: string | null;
  stt?: string | null;
  error?: string | null;
}

export interface AssetInfo {
  id: string;
  label: string;
  size_mb: number;
  installed: boolean;
  required: boolean;
}

export interface AssetsStatus {
  assets: AssetInfo[];
  missing_required: string[];
  downloading: string | null;
}

export interface ToolCallInfo {
  id: string;
  name: string;
  args: Record<string, unknown>;
  status: 'running' | 'ok' | 'error';
  summary?: string;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  pending?: boolean;
  error?: boolean;
  cancelled?: boolean;
  source?: string;
  images?: number;
  tools: ToolCallInfo[];
  endedAt?: number;
}

export interface ConfirmRequest {
  id: string;
  title: string;
  details: string;
  risk: Risk;
  tool: string;
  voice: boolean;
}

export interface Job {
  id: string;
  name: string;
  status: 'running' | 'success' | 'failed' | 'cancelled';
  returncode?: number | null;
  tail: string[];
  started?: number;
  finished?: number | null;
}

export interface Notice {
  id: number;
  level: 'info' | 'error' | 'warning';
  text: string;
  at: number;
}

export interface ActiveWindowRect {
  x: number;
  y: number;
  w: number;
  h: number;
  maximized?: boolean;
}

export interface Snapshot {
  version: string;
  platform: { family: string; name: string; python: string; machine: string; wayland: boolean };
  settings: Settings;
  state: PetState;
  state_detail: string;
  models: ModelsStatus;
  voice: VoiceStatus;
  assets: AssetsStatus;
  secrets: Record<string, boolean>;
  secrets_backend: string;
  history: Array<{ role: 'user' | 'assistant'; text: string }>;
  jobs: Job[];
  active_window: ActiveWindowRect | null;
  window_tracking: { available: boolean; error: string };
  tools: Array<{ name: string; group: string; risk: Risk; online: boolean }>;
  busy: boolean;
}

/** Raw backend event; fields depend on `type` (see backend/companion/server.py). */
export type BackendEvent = { type: string; [key: string]: any };
