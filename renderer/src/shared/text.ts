/** Small text helpers shared by the overlay and the drawer. */

const TOOL_LABELS: Record<string, string> = {
  open_app: 'Opening app',
  close_app: 'Closing app',
  list_installed_apps: 'Looking at installed apps',
  list_running_apps: 'Checking running apps',
  open_url: 'Opening link',
  browser_search: 'Searching in the browser',
  web_search: 'Searching the web',
  fetch_webpage: 'Reading a web page',
  calendar_list_events: 'Checking the calendar',
  calendar_create_event: 'Adding to the calendar',
  email_list: 'Checking email',
  email_read: 'Reading an email',
  email_draft: 'Drafting an email',
  email_send: 'Sending an email',
  check_updates: 'Checking for updates',
  run_updates: 'Installing updates',
  system_info: 'Checking the system',
  run_command: 'Running a command',
  analyze_screen: 'Looking at your screen',
  analyze_webcam: 'Looking through the webcam',
};

export function toolLabel(name: string): string {
  return TOOL_LABELS[name] ?? name.replace(/_/g, ' ');
}

/** Strip the light markdown the models produce, for the speech bubble. */
export function plainText(md: string): string {
  return md
    .replace(/```[a-z]*\n?([\s\S]*?)```/gi, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
    .replace(/\[([^\]]+)\]\((?:[^)]+)\)/g, '$1')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/(\*\*|__)(.+?)\1/g, '$2')
    .replace(/(^|[^*])\*(?!\s)([^*\n]+)\*/g, '$1$2')
    .replace(/^\s*[-*+]\s+/gm, '• ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

/** Keep the last `max` characters, starting at a word boundary. */
export function tail(text: string, max: number): string {
  if (text.length <= max) return text;
  const cut = text.slice(text.length - max);
  const space = cut.indexOf(' ');
  return '…' + (space > 0 && space < 30 ? cut.slice(space + 1) : cut);
}

export function timeAgo(epochSeconds: number | undefined | null): string {
  if (!epochSeconds) return '';
  const diff = Date.now() / 1000 - epochSeconds;
  if (diff < 45) return 'just now';
  if (diff < 3600) return `${Math.round(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)} h ago`;
  return new Date(epochSeconds * 1000).toLocaleString();
}

/** Summarise the voice pipeline status for dots/labels. */
export function voiceHealth(v: { enabled?: boolean; running?: boolean; mic?: string | null; wake?: string | null; stt?: string | null; error?: string | null }, enabledSetting: boolean): {
  level: 'ok' | 'warn' | 'bad' | 'off';
  text: string;
} {
  if (!enabledSetting) return { level: 'off', text: 'Voice is off' };
  if (v.error) return { level: 'bad', text: v.error };
  if (v.mic && v.mic !== 'ok') return { level: 'bad', text: `Microphone ${v.mic}` };
  if (!v.running) return { level: 'warn', text: 'Voice is starting…' };
  if (v.stt && v.stt !== 'ready') return { level: 'warn', text: `Speech recognition: ${v.stt}` };
  const wake = v.wake && !/^(disabled|no microphone)/.test(v.wake) ? `say the name (${v.wake})` : 'use push-to-talk';
  return { level: 'ok', text: `Ready — ${wake}` };
}

export function personaName(persona: string | undefined): string {
  return persona === 'adam' ? 'Adam' : 'Eva';
}

export function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}
