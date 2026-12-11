/** Small form/UI building blocks for the drawer. Text fields commit on blur/Enter. */
import { useEffect, useId, useState, type ReactNode } from 'react';
import { useStore } from '../shared/store';
import { errorText } from '../shared/text';
import type { Settings } from '../shared/types';

type DeepPartial<T> = { [K in keyof T]?: T[K] extends object ? DeepPartial<T[K]> : T[K] };
export type SettingsPatch = DeepPartial<Settings>;

/** Returns a function that sends a settings patch and reports errors as notices. */
export function usePatch(): (patch: SettingsPatch) => Promise<boolean> {
  const store = useStore();
  return async (patch) => {
    try {
      await store.client.request('update_settings', { patch });
      return true;
    } catch (e) {
      store.addLocalNotice(errorText(e), 'error');
      return false;
    }
  };
}

/** Fire a backend request, reporting failures as notices. */
export function useAction() {
  const store = useStore();
  return async <T = unknown,>(type: string, data: Record<string, unknown> = {}, timeoutMs?: number): Promise<T | undefined> => {
    try {
      return await store.client.request<T>(type, data, timeoutMs);
    } catch (e) {
      store.addLocalNotice(errorText(e), 'error');
      return undefined;
    }
  };
}

export function Row({ label, hint, children, htmlFor }: { label: ReactNode; hint?: ReactNode; children: ReactNode; htmlFor?: string }) {
  return (
    <div className="row">
      <div className="row-label">
        <label htmlFor={htmlFor}>{label}</label>
        {hint && <div className="hint">{hint}</div>}
      </div>
      <div className="row-control">{children}</div>
    </div>
  );
}

export function Toggle({ label, hint, checked, onChange, disabled }: {
  label: ReactNode; hint?: ReactNode; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean;
}) {
  const id = useId();
  return (
    <Row label={label} hint={hint} htmlFor={id}>
      <button
        id={id}
        role="switch"
        aria-checked={checked}
        className={`switch${checked ? ' on' : ''}`}
        disabled={disabled}
        onClick={() => onChange(!checked)}
      >
        <span className="knob" />
      </button>
    </Row>
  );
}

export function TextField({ label, hint, value, onCommit, placeholder, type = 'text', disabled, wide }: {
  label: ReactNode; hint?: ReactNode; value: string; onCommit: (v: string) => void; placeholder?: string;
  type?: 'text' | 'url' | 'email'; disabled?: boolean; wide?: boolean;
}) {
  const id = useId();
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  const commit = () => {
    if (draft !== value) onCommit(draft.trim());
  };
  return (
    <Row label={label} hint={hint} htmlFor={id}>
      <input
        id={id}
        className={wide ? 'wide' : undefined}
        type={type}
        value={draft}
        placeholder={placeholder}
        disabled={disabled}
        spellCheck={false}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') (e.target as HTMLInputElement).blur();
          if (e.key === 'Escape') setDraft(value);
        }}
      />
    </Row>
  );
}

export function NumberField({ label, hint, value, onCommit, min, max, step = 1, suffix }: {
  label: ReactNode; hint?: ReactNode; value: number; onCommit: (v: number) => void; min: number; max: number; step?: number; suffix?: string;
}) {
  const id = useId();
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);
  const commit = () => {
    const n = Number(draft);
    if (!Number.isFinite(n)) {
      setDraft(String(value));
      return;
    }
    const clamped = Math.min(max, Math.max(min, n));
    setDraft(String(clamped));
    if (clamped !== value) onCommit(clamped);
  };
  return (
    <Row label={label} hint={hint} htmlFor={id}>
      <span className="number">
        <input
          id={id}
          type="number"
          min={min}
          max={max}
          step={step}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()}
        />
        {suffix && <span className="suffix">{suffix}</span>}
      </span>
    </Row>
  );
}

export function Select<T extends string | number>({ label, hint, value, options, onChange, disabled }: {
  label: ReactNode; hint?: ReactNode; value: T; options: Array<{ value: T; label: string }>; onChange: (v: T) => void; disabled?: boolean;
}) {
  const id = useId();
  return (
    <Row label={label} hint={hint} htmlFor={id}>
      <select
        id={id}
        value={String(value)}
        disabled={disabled}
        onChange={(e) => {
          const opt = options.find((o) => String(o.value) === e.target.value);
          if (opt) onChange(opt.value);
        }}
      >
        {options.map((o) => (
          <option key={String(o.value)} value={String(o.value)}>
            {o.label}
          </option>
        ))}
      </select>
    </Row>
  );
}

export function Slider({ label, hint, value, min, max, step, onCommit, format }: {
  label: ReactNode; hint?: ReactNode; value: number; min: number; max: number; step: number;
  onCommit: (v: number) => void; format?: (v: number) => string;
}) {
  const id = useId();
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  const commit = () => draft !== value && onCommit(draft);
  return (
    <Row label={label} hint={hint} htmlFor={id}>
      <span className="slider">
        <input
          id={id}
          type="range"
          min={min}
          max={max}
          step={step}
          value={draft}
          onChange={(e) => setDraft(Number(e.target.value))}
          onPointerUp={commit}
          onKeyUp={commit}
          onBlur={commit}
        />
        <span className="slider-value">{format ? format(draft) : draft}</span>
      </span>
    </Row>
  );
}

export function SecretField({ label, hint, secretKey, saved }: { label: ReactNode; hint?: ReactNode; secretKey: string; saved: boolean }) {
  const id = useId();
  const action = useAction();
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState(false);
  const save = async (v: string) => {
    setBusy(true);
    await action('set_secret', { key: secretKey, value: v });
    setBusy(false);
    setValue('');
  };
  return (
    <Row label={label} hint={hint} htmlFor={id}>
      <span className="secret">
        <input
          id={id}
          type="password"
          autoComplete="off"
          value={value}
          placeholder={saved ? '•••••••• (saved)' : 'not set'}
          onChange={(e) => setValue(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && value && save(value)}
        />
        <button className="btn small" disabled={!value || busy} onClick={() => save(value)}>Save</button>
        {saved && (
          <button className="btn small ghost" disabled={busy} title="Remove the stored secret" onClick={() => save('')}>
            Clear
          </button>
        )}
      </span>
    </Row>
  );
}

export function Section({ title, icon, children, defaultOpen = false, badge }: {
  title: string; icon?: string; children: ReactNode; defaultOpen?: boolean; badge?: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <section className={`section${open ? ' open' : ''}`}>
      <button className="section-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="chev">{open ? '▾' : '▸'}</span>
        {icon && <span className="section-icon">{icon}</span>}
        <span className="section-title">{title}</span>
        {badge}
      </button>
      {open && <div className="section-body">{children}</div>}
    </section>
  );
}

export function Progress({ percent, label }: { percent: number | null; label?: string }) {
  return (
    <div className="progress" role="progressbar" aria-valuenow={percent ?? undefined} aria-valuemin={0} aria-valuemax={100}>
      <div className={`progress-bar${percent == null ? ' indeterminate' : ''}`} style={{ width: percent == null ? '35%' : `${Math.max(2, percent)}%` }} />
      {label && <span className="progress-label">{label}</span>}
    </div>
  );
}

export function StatusDot({ ok, warn, title }: { ok: boolean; warn?: boolean; title?: string }) {
  return <span className={`dot ${ok ? 'ok' : warn ? 'warn' : 'bad'}`} title={title} />;
}

/** Dot for a voiceHealth() level. */
export function HealthDot({ level, title }: { level: 'ok' | 'warn' | 'bad' | 'off'; title?: string }) {
  return <span className={`dot ${level === 'off' ? 'off' : level}`} title={title} />;
}
