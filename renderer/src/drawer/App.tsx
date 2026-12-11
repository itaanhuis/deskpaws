/** The drawer window: title bar, tabs, panels, toasts and the confirmation modal. */
import { useEffect, useState } from 'react';
import type { DrawerTab } from '../../../shared/ipc';
import { Pet, STATIC_FRAME } from '../avatar/Pet';
import { bridge } from '../shared/bridge';
import { setupNeeded, useAppState, useStore, voiceSetupNeeded } from '../shared/store';
import { personaName } from '../shared/text';
import { ActivityPanel } from './ActivityPanel';
import { ChatPanel } from './ChatPanel';
import { ConfirmDialog } from './ConfirmDialog';
import { SettingsPanel } from './SettingsPanel';
import { SetupPanel } from './SetupPanel';

const STATE_TEXT: Record<string, string> = {
  idle: 'Ready',
  listening: 'Listening…',
  thinking: 'Thinking…',
  speaking: 'Speaking…',
  task: 'Working on it…',
};

function Toasts() {
  const store = useStore();
  const s = useAppState();
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const visible = s.notices.filter((n) => now - n.at < (n.level === 'error' ? 10_000 : 5_000)).slice(-3);
  if (!visible.length) return null;
  return (
    <div className="toasts">
      {visible.map((n) => (
        <div key={n.id} className={`toast ${n.level}`} onClick={() => store.dismissNotice(n.id)}>
          {n.text}
        </div>
      ))}
    </div>
  );
}

export function App() {
  const s = useAppState();
  const [tab, setTab] = useState<DrawerTab>('chat');
  const settings = s.settings;
  const persona = settings?.persona ?? 'eva';
  const animal = settings?.animal ?? 'dog';
  const needsSetup = setupNeeded(s);
  const needsVoice = voiceSetupNeeded(s);
  const runningJobs = s.jobs.filter((j) => j.status === 'running').length;

  useEffect(() => bridge.onDrawerOpened((t) => t && setTab(t)), []);
  // Go straight to setup on the very first run.
  useEffect(() => {
    if (settings && !settings.first_run_done) setTab('setup');
  }, [settings?.first_run_done]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.defaultPrevented && s.confirms.length === 0) bridge.closeDrawer();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [s.confirms.length]);

  const status = !s.conn.connected
    ? s.conn.backend?.state === 'starting' || !s.conn.backend ? 'Starting…' : 'Backend offline'
    : STATE_TEXT[s.petState] ?? s.petState;

  const tabs: Array<{ id: DrawerTab; label: string; badge?: string | number }> = [
    { id: 'chat', label: 'Chat' },
    { id: 'setup', label: 'Setup', badge: needsSetup ? '!' : needsVoice ? '•' : undefined },
    { id: 'settings', label: 'Settings' },
    { id: 'activity', label: 'Activity', badge: runningJobs || undefined },
  ];

  return (
    <div className={`drawer persona-${persona}`}>
      <header className="titlebar">
        <div className="title-avatar">
          <Pet animal={animal} persona={persona} frame={{ ...STATIC_FRAME, pose: 'stand', mode: 'idle', lookX: 0.6 }} size={44} />
        </div>
        <div className="title-text">
          <div className="title-name">{personaName(persona)}</div>
          <div className="title-status">
            <span className={`dot ${s.conn.connected ? (s.petState === 'idle' ? 'ok' : 'busy') : 'bad'}`} />
            {status}
            {s.conn.connected && s.stateDetail ? <span className="title-detail"> · {s.stateDetail}</span> : null}
          </div>
        </div>
        <div className="title-actions">
          {settings?.agent.online_enabled && <span className="tag online" title="Online tools are enabled">online</span>}
          <button className="title-btn" title="Close (Esc)" aria-label="Close" onClick={() => bridge.closeDrawer()}>
            ✕
          </button>
        </div>
      </header>

      <nav className="tabs" role="tablist">
        {tabs.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} className={`tab${tab === t.id ? ' active' : ''}`} onClick={() => setTab(t.id)}>
            {t.label}
            {t.badge !== undefined && <span className="tab-badge">{t.badge}</span>}
          </button>
        ))}
      </nav>

      <main className="content">
        {tab === 'chat' && <ChatPanel onGoSetup={() => setTab('setup')} />}
        {tab === 'setup' && <SetupPanel onDone={() => setTab('chat')} />}
        {tab === 'settings' && <SettingsPanel />}
        {tab === 'activity' && <ActivityPanel />}
      </main>

      <Toasts />
      <ConfirmDialog />
    </div>
  );
}
