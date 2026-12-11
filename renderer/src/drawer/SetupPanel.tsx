/**
 * Setup tab (auto-setup wizard): Ollama status → AI models (one-click pull) →
 * offline voice files → done. Everything is re-checkable at any time.
 */
import { useState, type ReactNode } from 'react';
import { bridge } from '../shared/bridge';
import { useAppState } from '../shared/store';
import { personaName, voiceHealth } from '../shared/text';
import type { CatalogModel, ModelsStatus, PullProgress } from '../shared/types';
import { HealthDot, Progress, StatusDot, Toggle, useAction, usePatch } from './ui';

function Step({ n, title, done, children, warn }: { n: number; title: string; done: boolean; warn?: boolean; children: ReactNode }) {
  return (
    <div className={`step${done ? ' done' : ''}${warn ? ' warn' : ''}`}>
      <div className="step-head">
        <span className="step-num">{done ? '✓' : n}</span>
        <span className="step-title">{title}</span>
      </div>
      <div className="step-body">{children}</div>
    </div>
  );
}

function pullLabel(p: PullProgress): string {
  if (p.error || p.status === 'error') return `Failed: ${p.error ?? 'unknown error'}`;
  if (p.status === 'success') return 'Done';
  const gb = (n?: number) => (n ? (n / 1e9).toFixed(2) : '0');
  return p.total ? `${p.status} — ${gb(p.completed)} / ${gb(p.total)} GB` : p.status || 'Starting…';
}

function ModelRow({ m, models, pull, onUse, onPull }: {
  m: CatalogModel; models: ModelsStatus; pull?: PullProgress; onUse: () => void; onPull: () => void;
}) {
  const selected = (m.kind === 'chat' ? models.chat_model : models.vision_model) === m.name;
  const pulling = pull && !['success', 'error'].includes(pull.status) && !pull.error;
  return (
    <div className={`model-row${selected ? ' selected' : ''}`}>
      <label className="model-pick">
        <input type="radio" name={`model-${m.kind}`} checked={selected} onChange={onUse} />
        <span className="model-name">{m.name}</span>
        {selected && <span className="tag">in use</span>}
        {!m.fits_ram && <span className="tag warn" title={`Recommended: ${m.min_ram_gb} GB RAM or more`}>needs {m.min_ram_gb} GB RAM</span>}
      </label>
      <div className="model-meta">
        {m.params_b}B params · {m.download_gb} GB download{m.note ? ` · ${m.note}` : ''}
      </div>
      <div className="model-state">
        {m.installed ? (
          <span className="ok-text">✓ Installed</span>
        ) : pulling ? (
          <Progress percent={pull?.total ? pull.percent : null} label={pullLabel(pull!)} />
        ) : (
          <>
            {pull?.error && <span className="err-text">{pullLabel(pull)} </span>}
            <button className="btn small" disabled={!models.ollama_running} onClick={onPull}>⬇ Download</button>
          </>
        )}
      </div>
    </div>
  );
}

export function SetupPanel({ onDone }: { onDone: () => void }) {
  const s = useAppState();
  const action = useAction();
  const patch = usePatch();
  const [starting, setStarting] = useState(false);
  const [checking, setChecking] = useState(false);
  const models = s.models;
  const settings = s.settings;
  const assets = s.assets;

  if (!s.conn.connected || !models || !settings) {
    const b = s.conn.backend;
    return (
      <div className="panel">
        <Step n={0} title="AI backend" done={false} warn>
          <p>{b?.message ?? 'Connecting to the local AI backend…'}</p>
          {b && (b.state === 'missing' || b.state === 'error' || b.state === 'stopped') && (
            <>
              <p className="hint">
                Run the setup script once (<code>scripts/setup.sh</code> or <code>scripts\setup.ps1</code>) to create the Python
                environment, or set <code>DESKPAWS_PYTHON</code>. Logs are in the app's <em>logs</em> folder.
              </p>
              <button className="btn" onClick={() => bridge.restartBackend()}>↻ Retry</button>
            </>
          )}
        </Step>
      </div>
    );
  }

  const recheck = async () => {
    setChecking(true);
    await action('models_status');
    await action('assets_status');
    setChecking(false);
  };
  const startOllama = async () => {
    setStarting(true);
    await action('start_ollama', {}, 25_000);
    setStarting(false);
  };

  const chat = models.catalog.filter((m) => m.kind === 'chat');
  const vision = models.catalog.filter((m) => m.kind === 'vision');
  const ollamaOk = models.ollama_running;
  const modelsOk = ollamaOk && models.missing.length === 0;
  const missingAssets = assets?.missing_required ?? [];
  const voiceOk = !settings.voice.enabled || missingAssets.length === 0;
  const anyPulling = Object.values(s.pulls).some((p) => !['success', 'error'].includes(p.status) && !p.error);
  const activePulls = models.missing.map((m) => s.pulls[m]).filter((p): p is PullProgress => !!p && !p.error && p.status !== 'error');
  const pullTotal = activePulls.length ? activePulls.reduce((a, p) => a + (p.status === 'success' ? 100 : p.percent || 0), 0) / models.missing.length : 0;
  const missingSize = models.catalog.filter((m) => models.missing.includes(m.name)).reduce((a, m) => a + m.download_gb, 0);
  const assetsSize = (assets?.assets ?? []).filter((a) => missingAssets.includes(a.id)).reduce((a, x) => a + x.size_mb, 0);
  const otherInstalled = models.installed.filter((i) => !models.catalog.some((c) => c.name === i.name));

  return (
    <div className="panel">
      <div className="panel-intro">
        Everything runs locally. Default models are the lightest ones that work well
        {models.ram_gb ? ` (this computer has ${models.ram_gb} GB RAM${models.low_memory ? ' — low-memory mode is on' : ''})` : ''}.
        <button className="btn small ghost" onClick={recheck} disabled={checking}>{checking ? 'Checking…' : '↻ Re-check'}</button>
      </div>

      <Step n={1} title="Ollama" done={ollamaOk} warn={!ollamaOk}>
        {ollamaOk ? (
          <p><StatusDot ok /> Running{models.ollama_version ? ` (v${models.ollama_version})` : ''} at <code>{models.ollama_url}</code></p>
        ) : (
          <>
            <p><StatusDot ok={false} /> Ollama is not reachable at <code>{models.ollama_url}</code>.</p>
            <div className="btn-row">
              <button className="btn primary" onClick={startOllama} disabled={starting}>{starting ? 'Starting…' : '▶ Start Ollama'}</button>
              <button className="btn" onClick={() => bridge.openExternal('https://ollama.com/download')}>Get Ollama…</button>
            </div>
            <p className="hint">Install Ollama, then press Start (or run <code>ollama serve</code>).</p>
          </>
        )}
      </Step>

      <Step n={2} title="AI models" done={modelsOk} warn={ollamaOk && !modelsOk}>
        {models.missing.length > 0 && (
          <div className="banner">
            <span>Missing: <strong>{models.missing.join(', ')}</strong>{missingSize ? ` (~${missingSize.toFixed(1)} GB)` : ''}</span>
            {anyPulling ? (
              <Progress percent={pullTotal} label={`Downloading… ${pullTotal.toFixed(0)}%`} />
            ) : (
              <button className="btn primary small" disabled={!ollamaOk} onClick={() => action('pull_missing')}>
                ⬇ Download all
              </button>
            )}
          </div>
        )}
        <div className="model-group-title">Chat & tools (3B–10B)</div>
        {chat.map((m) => (
          <ModelRow key={m.name} m={m} models={models} pull={s.pulls[m.name]}
            onUse={() => action('set_model', { kind: 'chat', model: m.name })}
            onPull={() => action('pull_model', { model: m.name })} />
        ))}
        <div className="model-group-title">Vision (screen & webcam)</div>
        {vision.map((m) => (
          <ModelRow key={m.name} m={m} models={models} pull={s.pulls[m.name]}
            onUse={() => action('set_model', { kind: 'vision', model: m.name })}
            onPull={() => action('pull_model', { model: m.name })} />
        ))}
        {otherInstalled.length > 0 && (
          <div className="other-models">
            <span className="hint">Use another installed model (checked for size and tool/vision support):</span>
            <div className="btn-row">
              <select
                defaultValue=""
                onChange={(e) => {
                  const [kind, model] = e.target.value.split('|');
                  if (model) void action('set_model', { kind, model });
                  e.target.value = '';
                }}
              >
                <option value="" disabled>Choose…</option>
                {otherInstalled.map((i) => (
                  <optgroup key={i.name} label={`${i.name}${i.parameter_size ? ` (${i.parameter_size})` : ''}`}>
                    <option value={`chat|${i.name}`}>as chat model</option>
                    <option value={`vision|${i.name}`}>as vision model</option>
                  </optgroup>
                ))}
              </select>
            </div>
          </div>
        )}
      </Step>

      <Step n={3} title="Offline voice (optional)" done={voiceOk && settings.voice.enabled} warn={!voiceOk}>
        <Toggle
          label="Voice: wake word, speech recognition & speech"
          hint="Say “Adam” or “Eva” to talk. Audio never leaves this computer."
          checked={settings.voice.enabled}
          onChange={(v) => patch({ voice: { enabled: v } })}
        />
        {settings.voice.enabled && assets && (
          <>
            <ul className="asset-list">
              {assets.assets.filter((a) => a.required || a.installed).map((a) => {
                const p = s.assetProgress[a.id];
                const active = assets.downloading === a.id || (p && !['done', 'error'].includes(p.stage) && !a.installed);
                return (
                  <li key={a.id}>
                    <span className={a.installed ? 'ok-text' : ''}>{a.installed ? '✓' : '○'}</span>
                    <span className="asset-label">{a.label}</span>
                    <span className="asset-size">{a.size_mb} MB</span>
                    {active && <Progress percent={p?.percent ?? null} label={p?.stage} />}
                    {p?.stage === 'error' && <span className="err-text" title={p.error}>failed</span>}
                  </li>
                );
              })}
            </ul>
            {missingAssets.length > 0 ? (
              <button className="btn primary" disabled={!!assets.downloading} onClick={() => action('download_assets')}>
                {assets.downloading ? 'Downloading…' : `⬇ Download voice files (~${assetsSize} MB)`}
              </button>
            ) : (
              <div className="voice-status">
                <HealthDot level={voiceHealth(s.voice, true).level} /> {voiceHealth(s.voice, true).text}
                <div className="btn-row">
                  <button className="btn small" onClick={() => action('voice_test', { persona: 'adam' })}>▶ Test Adam</button>
                  <button className="btn small" onClick={() => action('voice_test', { persona: 'eva' })}>▶ Test Eva</button>
                </div>
              </div>
            )}
          </>
        )}
      </Step>

      <Step n={4} title="Ready" done={settings.first_run_done}>
        <ul className="tips">
          <li><kbd>Ctrl/⌘</kbd>+<kbd>Shift</kbd>+<kbd>Space</kbd> open/close this drawer</li>
          <li><kbd>Ctrl/⌘</kbd>+<kbd>Shift</kbd>+<kbd>L</kbd> talk (push-to-talk), <kbd>K</kbd> stop</li>
          <li>Drag {personaName(settings.persona)} anywhere; right-click for more.</li>
          <li>Risky actions (sending mail, updates, closing apps) always ask first.</li>
        </ul>
        <button
          className="btn primary"
          disabled={!modelsOk}
          onClick={async () => {
            if (await patch({ first_run_done: true })) onDone();
          }}
        >
          {settings.first_run_done ? 'Go to chat' : `Start using ${personaName(settings.persona)}`}
        </button>
        {!modelsOk && <span className="hint"> (finish steps 1–2 first)</span>}
      </Step>
    </div>
  );
}
