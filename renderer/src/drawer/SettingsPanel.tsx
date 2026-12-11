/** Settings tab: avatar, behaviour, voice, models, agent & safety, email, calendar, about. */
import { useEffect, useState } from 'react';
import { Pet, STATIC_FRAME } from '../avatar/Pet';
import { AVATARS } from '../avatar/palettes';
import { bridge } from '../shared/bridge';
import { useAppState, useStore } from '../shared/store';
import { errorText, voiceHealth } from '../shared/text';
import { HealthDot, NumberField, Row, SecretField, Section, Select, Slider, StatusDot, TextField, Toggle, useAction, usePatch } from './ui';

function AvatarPicker() {
  const s = useAppState();
  const patch = usePatch();
  const settings = s.settings!;
  return (
    <div className="avatar-grid">
      {AVATARS.map((a) => {
        const active = settings.animal === a.animal && settings.persona === a.persona;
        return (
          <button
            key={`${a.animal}-${a.persona}`}
            className={`avatar-card${active ? ' active' : ''}`}
            onClick={() => patch({ animal: a.animal, persona: a.persona })}
            aria-pressed={active}
          >
            <Pet animal={a.animal} persona={a.persona} frame={{ ...STATIC_FRAME, mode: active ? 'speaking' : 'idle', mouth: active ? 0.35 : 0 }} size={84} />
            <span>{a.label}</span>
          </button>
        );
      })}
    </div>
  );
}

function DeviceSelects() {
  const s = useAppState();
  const patch = usePatch();
  const action = useAction();
  const [devices, setDevices] = useState<{ inputs: string[]; outputs: string[]; error?: string } | null>(null);
  const voice = s.settings!.voice;
  useEffect(() => {
    void action<{ inputs: string[]; outputs: string[]; error?: string }>('voice_devices').then((d) => d && setDevices(d));
  }, []);
  const opts = (list: string[] | undefined, current: string | null) => {
    const names = new Set(list ?? []);
    if (current) names.add(current);
    return [{ value: '', label: 'System default' }, ...[...names].map((n) => ({ value: n, label: n }))];
  };
  return (
    <>
      <Select label="Microphone" value={voice.input_device ?? ''} options={opts(devices?.inputs, voice.input_device)}
        hint={devices?.error ? `Audio devices unavailable: ${devices.error}` : undefined}
        onChange={(v) => patch({ voice: { input_device: v || null } })} />
      <Select label="Speaker" value={voice.output_device ?? ''} options={opts(devices?.outputs, voice.output_device)}
        onChange={(v) => patch({ voice: { output_device: v || null } })} />
    </>
  );
}

export function SettingsPanel() {
  const store = useStore();
  const s = useAppState();
  const patch = usePatch();
  const action = useAction();
  const settings = s.settings;
  if (!settings) return <div className="panel"><p className="hint">Waiting for the AI backend…</p></div>;
  const { pet, voice, models, agent, email, calendar } = settings;
  const wt = s.windowTracking;
  const vh = voiceHealth(s.voice, voice.enabled);

  const openFolder = async (which: 'log_dir' | 'audit_log') => {
    const r = await action<{ log_dir: string; audit_log: string }>('open_logs');
    if (r) bridge.openPath(r[which]);
  };

  return (
    <div className="panel settings">
      <Section title="Companion" icon="🐾" defaultOpen>
        <AvatarPicker />
        <TextField label="What should I call you?" value={settings.user_name} placeholder="(optional)"
          onCommit={(v) => patch({ user_name: v })} />
        <Select label="Language" hint="Speech recognition, voices and replies" value={settings.language}
          options={[{ value: 'en', label: 'English' }, { value: 'nl', label: 'Nederlands' }]}
          onChange={(v) => patch({ language: v })} />
        <Toggle label="Wake word switches avatar" hint="“Adam” → Adam, “Eva” → Eva (voice + look)"
          checked={settings.wake_switches_avatar} onChange={(v) => patch({ wake_switches_avatar: v })} />
        <Toggle label="Start with my computer" checked={settings.autostart}
          onChange={async (v) => {
            try {
              const applied = await bridge.setAutostart(v);
              await patch({ autostart: applied });
            } catch (e) {
              store.addLocalNotice(errorText(e), 'error');
            }
          }} />
      </Section>

      <Section title="Desktop behaviour" icon="🦴">
        <Slider label="Size" value={pet.scale} min={0.5} max={2} step={0.05} format={(v) => `${Math.round(v * 100)}%`}
          onCommit={(v) => patch({ pet: { scale: v } })} />
        <Slider label="Walking speed" value={pet.walk_speed} min={10} max={200} step={5} format={(v) => `${v} px/s`}
          onCommit={(v) => patch({ pet: { walk_speed: v } })} />
        <Toggle label="Wander around" checked={pet.roam} onChange={(v) => patch({ pet: { roam: v } })} />
        <Toggle label="Climb onto windows" checked={pet.walk_on_windows}
          hint={wt && !wt.available ? `Not available here: ${wt.error}` : 'Hops onto the active window’s title bar'}
          disabled={!!wt && !wt.available} onChange={(v) => patch({ pet: { walk_on_windows: v } })} />
        <NumberField label="Nap after idle" value={pet.sleep_after_idle_min} min={0.5} max={240} step={0.5} suffix="min"
          onCommit={(v) => patch({ pet: { sleep_after_idle_min: v } })} />
      </Section>

      <Section title="Voice" icon="🎙" badge={<HealthDot level={vh.level} title={vh.text} />}>
        <Toggle label="Voice enabled" checked={voice.enabled} onChange={(v) => patch({ voice: { enabled: v } })}
          hint={voice.enabled ? `${vh.level === 'ok' ? '' : '⚠ '}${vh.text}` : undefined} />
        <Toggle label="Wake word (“Adam” / “Eva”)" checked={voice.wake_word_enabled} disabled={!voice.enabled}
          onChange={(v) => patch({ voice: { wake_word_enabled: v } })} />
        <Select label="Wake-word engine" value={voice.wake_engine}
          hint={voice.wake_engine === 'vosk' ? 'Offline keyword spotting, no training needed'
            : voice.wake_engine === 'openwakeword' ? 'Uses custom adam.onnx / eva.onnx models (see README)'
            : 'Picovoice Porcupine: needs a free access key + custom keyword files'}
          options={[{ value: 'vosk', label: 'Vosk (default)' }, { value: 'openwakeword', label: 'openWakeWord' }, { value: 'porcupine', label: 'Porcupine' }]}
          onChange={(v) => patch({ voice: { wake_engine: v } })} />
        {voice.wake_engine === 'porcupine' && (
          <SecretField label="Porcupine access key" secretKey="porcupine_access_key" saved={!!s.secrets.porcupine_access_key} />
        )}
        <Slider label="Wake sensitivity" value={voice.wake_sensitivity} min={0} max={1} step={0.05}
          format={(v) => `${Math.round(v * 100)}%`} onCommit={(v) => patch({ voice: { wake_sensitivity: v } })} />
        <Select label="Speech recognition" hint="faster-whisper; larger = more accurate, slower" value={voice.stt_model}
          options={[{ value: 'tiny', label: 'Tiny (fastest)' }, { value: 'base', label: 'Base (default)' }, { value: 'small', label: 'Small (best)' }]}
          onChange={(v) => patch({ voice: { stt_model: v } })} />
        <Select label="Recognition device" value={voice.stt_device}
          options={[{ value: 'auto', label: 'Auto' }, { value: 'cpu', label: 'CPU' }, { value: 'cuda', label: 'NVIDIA GPU (CUDA)' }]}
          onChange={(v) => patch({ voice: { stt_device: v } })} />
        <Select label="Voice engine" value={voice.tts_engine}
          hint={voice.tts_engine === 'kokoro' ? 'Kokoro (English voices am_adam / af_bella; ~115 MB download)' : 'Piper (fast, EN + NL voices)'}
          options={[{ value: 'piper', label: 'Piper (default)' }, { value: 'kokoro', label: 'Kokoro' }]}
          onChange={(v) => patch({ voice: { tts_engine: v } })} />
        <Slider label="Speaking speed" value={voice.speech_rate} min={0.5} max={2} step={0.05}
          format={(v) => `${v.toFixed(2)}×`} onCommit={(v) => patch({ voice: { speech_rate: v } })} />
        <DeviceSelects />
        <Slider label="Follow-up listening" hint="Keep listening after a reply (no wake word needed)" value={voice.follow_up_seconds}
          min={0} max={15} step={0.5} format={(v) => (v ? `${v} s` : 'off')} onCommit={(v) => patch({ voice: { follow_up_seconds: v } })} />
        <Toggle label="Speak replies to typed messages" checked={voice.speak_typed_replies}
          onChange={(v) => patch({ voice: { speak_typed_replies: v } })} />
        <Toggle label="Chime when I start listening" checked={voice.chime} onChange={(v) => patch({ voice: { chime: v } })} />
        <TextField label="Custom Piper voice (Adam)" value={voice.piper_voice_adam} placeholder="default"
          hint="Piper voice id, e.g. en_GB-alan-medium" onCommit={(v) => patch({ voice: { piper_voice_adam: v } })} />
        <TextField label="Custom Piper voice (Eva)" value={voice.piper_voice_eva} placeholder="default"
          hint="Piper voice id, e.g. en_GB-jenny_dioco-medium" onCommit={(v) => patch({ voice: { piper_voice_eva: v } })} />
        <div className="btn-row">
          <button className="btn small" disabled={!voice.enabled} onClick={() => action('voice_test', { persona: 'adam' })}>▶ Test Adam</button>
          <button className="btn small" disabled={!voice.enabled} onClick={() => action('voice_test', { persona: 'eva' })}>▶ Test Eva</button>
          <button className="btn small" disabled={!voice.enabled} onClick={() => action('download_assets')}>⬇ Get missing voice files</button>
        </div>
      </Section>

      <Section title="AI models" icon="🧠">
        <Row label="Chat model"><code>{models.chat_model || '—'}</code></Row>
        <Row label="Vision model"><code>{models.vision_model || '—'}</code></Row>
        <p className="hint">Change models in the Setup tab (chat models are limited to 3B–10B parameters).</p>
        <TextField label="Ollama address" type="url" value={models.ollama_url} hint="Only local addresses are recommended"
          onCommit={(v) => patch({ models: { ollama_url: v } })} />
        <Select label="Context window" value={models.num_ctx}
          options={[2048, 4096, 8192, 16384, 32768].map((n) => ({ value: n, label: `${n.toLocaleString()} tokens` }))}
          onChange={(v) => patch({ models: { num_ctx: v } })} />
        <Slider label="Creativity (temperature)" value={models.temperature} min={0} max={1.5} step={0.05}
          format={(v) => v.toFixed(2)} onCommit={(v) => patch({ models: { temperature: v } })} />
        <Toggle label="Allow “thinking” (qwen3)" hint="Better reasoning, noticeably slower" checked={models.reasoning}
          onChange={(v) => patch({ models: { reasoning: v } })} />
        <Select label="Screenshot resolution" hint="Longest side sent to the vision model" value={models.vision_max_side}
          options={[448, 768, 1024, 1280, 1600, 2048].map((n) => ({ value: n, label: `${n} px` }))}
          onChange={(v) => patch({ models: { vision_max_side: v } })} />
        <Select label="Low-memory mode" hint="Unload the vision model after use" value={models.low_memory_mode === null ? 'auto' : models.low_memory_mode ? 'on' : 'off'}
          options={[{ value: 'auto', label: 'Auto (RAM < 12 GB)' }, { value: 'on', label: 'On' }, { value: 'off', label: 'Off' }]}
          onChange={(v) => patch({ models: { low_memory_mode: v === 'auto' ? null : v === 'on' } })} />
      </Section>

      <Section title="Agent & safety" icon="🛡">
        <Toggle label="Online tools" hint="Web search and reading web pages. Off = fully offline." checked={agent.online_enabled}
          onChange={(v) => patch({ agent: { online_enabled: v } })} />
        <Select label="Search engine (browser)" value={agent.search_engine}
          options={[{ value: 'duckduckgo', label: 'DuckDuckGo' }, { value: 'startpage', label: 'Startpage' }, { value: 'google', label: 'Google' }, { value: 'bing', label: 'Bing' }]}
          onChange={(v) => patch({ agent: { search_engine: v } })} />
        <TextField label="SearXNG URL" type="url" value={agent.searxng_url} placeholder="(optional, self-hosted)"
          hint="Used for the assistant's own web search instead of DuckDuckGo" onCommit={(v) => patch({ agent: { searxng_url: v } })} />
        <Toggle label="Allow shell commands" checked={agent.allow_shell}
          hint="Lets the assistant propose terminal commands. Every command is shown and needs your explicit OK; dangerous patterns are always blocked."
          onChange={(v) => patch({ agent: { allow_shell: v } })} />
        <NumberField label="Confirmation timeout" value={agent.confirm_timeout_s} min={10} max={300} suffix="s"
          hint="Unanswered requests are denied" onCommit={(v) => patch({ agent: { confirm_timeout_s: v } })} />
        <NumberField label="Max tool steps per request" value={agent.max_tool_steps} min={1} max={12}
          onCommit={(v) => patch({ agent: { max_tool_steps: v } })} />
        <p className="hint">Sending email, installing updates, closing apps, webcam use and shell commands always require your confirmation (click or voice). Everything the assistant does is written to the audit log.</p>
        <div className="btn-row">
          <button className="btn small" onClick={() => openFolder('audit_log')}>Open audit log</button>
          <button className="btn small" onClick={() => openFolder('log_dir')}>Open logs folder</button>
        </div>
      </Section>

      <Section title="Email" icon="✉" badge={<StatusDot ok={!!email.imap_host && !!s.secrets.email_password} warn={!email.imap_host} />}>
        <p className="hint">Works with any IMAP/SMTP provider. For Gmail/Outlook/iCloud use an app password. Without a mail server, drafts open in your mail app.</p>
        <TextField label="Email address" type="email" value={email.from_address} onCommit={(v) => patch({ email: { from_address: v } })} />
        <TextField label="Display name" value={email.display_name} onCommit={(v) => patch({ email: { display_name: v } })} />
        <TextField label="Username" value={email.username} placeholder="usually your address" onCommit={(v) => patch({ email: { username: v } })} />
        <SecretField label="Password / app password" secretKey="email_password" saved={!!s.secrets.email_password}
          hint={`Stored in ${s.secretsBackend || 'the OS keychain'}`} />
        <TextField label="IMAP server" value={email.imap_host} placeholder="imap.example.com" onCommit={(v) => patch({ email: { imap_host: v } })} />
        <NumberField label="IMAP port" value={email.imap_port} min={1} max={65535} onCommit={(v) => patch({ email: { imap_port: v } })} />
        <Select label="IMAP security" value={email.imap_security} options={[{ value: 'ssl', label: 'SSL/TLS' }, { value: 'starttls', label: 'STARTTLS' }]}
          onChange={(v) => patch({ email: { imap_security: v } })} />
        <TextField label="SMTP server" value={email.smtp_host} placeholder="smtp.example.com" onCommit={(v) => patch({ email: { smtp_host: v } })} />
        <NumberField label="SMTP port" value={email.smtp_port} min={1} max={65535} onCommit={(v) => patch({ email: { smtp_port: v } })} />
        <Select label="SMTP security" value={email.smtp_security} options={[{ value: 'ssl', label: 'SSL/TLS' }, { value: 'starttls', label: 'STARTTLS' }]}
          onChange={(v) => patch({ email: { smtp_security: v } })} />
        <TextField label="Drafts folder" value={email.drafts_folder} placeholder="auto-detect" onCommit={(v) => patch({ email: { drafts_folder: v } })} />
      </Section>

      <Section title="Calendar" icon="📅">
        <Select label="Calendar" value={calendar.backend}
          hint={calendar.backend === 'local' ? 'A private calendar file on this computer' : 'Nextcloud, iCloud, Fastmail, Radicale, …'}
          options={[{ value: 'local', label: 'Local (offline)' }, { value: 'caldav', label: 'CalDAV server' }]}
          onChange={(v) => patch({ calendar: { backend: v } })} />
        {calendar.backend === 'caldav' && (
          <>
            <TextField label="CalDAV URL" type="url" value={calendar.caldav_url} placeholder="https://…/remote.php/dav"
              onCommit={(v) => patch({ calendar: { caldav_url: v } })} />
            <TextField label="Username" value={calendar.username} onCommit={(v) => patch({ calendar: { username: v } })} />
            <SecretField label="Password" secretKey="caldav_password" saved={!!s.secrets.caldav_password} />
            <TextField label="Calendar name" value={calendar.calendar_name} placeholder="first calendar"
              onCommit={(v) => patch({ calendar: { calendar_name: v } })} />
          </>
        )}
        <Toggle label="Also add new events to my calendar app" hint="Opens a .ics file in the system calendar (Outlook, Calendar.app, …)"
          checked={calendar.open_in_native_app} onChange={(v) => patch({ calendar: { open_in_native_app: v } })} />
      </Section>

      <Section title="About" icon="ℹ">
        <Row label="DeskPaws">v{s.version}</Row>
        {s.platform && <Row label="System">{s.platform.name} · {s.platform.machine} · Python {s.platform.python}{s.platform.wayland ? ' · Wayland' : ''}</Row>}
        <Row label="Secrets stored in">{s.secretsBackend || '—'}</Row>
        <div className="btn-row">
          <button className="btn small" onClick={() => bridge.restartBackend()}>↻ Restart AI backend</button>
          <button className="btn small" onClick={() => action('reset_conversation')}>Clear conversation</button>
          <button className="btn small danger" onClick={() => bridge.quit()}>Quit DeskPaws</button>
        </div>
      </Section>
    </div>
  );
}
