/** Activity tab: background jobs (system updates), recent tool calls and notifications. */
import { useState } from 'react';
import { bridge } from '../shared/bridge';
import { useAppState } from '../shared/store';
import { timeAgo, toolLabel } from '../shared/text';
import type { Job } from '../shared/types';
import { useAction } from './ui';

function JobCard({ job }: { job: Job }) {
  const action = useAction();
  const [open, setOpen] = useState(job.status === 'running');
  return (
    <div className={`job ${job.status}`}>
      <div className="job-head" onClick={() => setOpen(!open)}>
        <span className={`job-status ${job.status}`}>{job.status === 'running' ? <span className="spinner" /> : job.status === 'success' ? '✓' : '✕'}</span>
        <span className="job-name">{job.name}</span>
        <span className="job-time">{timeAgo(job.started)}</span>
        {job.status === 'running' && (
          <button className="btn small danger" onClick={(e) => { e.stopPropagation(); void action('cancel_job', { id: job.id }); }}>
            Cancel
          </button>
        )}
      </div>
      {open && job.tail.length > 0 && <pre className="job-log">{job.tail.slice(-60).join('\n')}</pre>}
    </div>
  );
}

export function ActivityPanel() {
  const s = useAppState();
  const action = useAction();
  const tools = s.messages.flatMap((m) => m.tools).slice(-25).reverse();

  return (
    <div className="panel">
      <h3 className="panel-h">Background jobs</h3>
      {s.jobs.length === 0 ? <p className="hint">No jobs yet. System updates run here so you can keep chatting.</p> : s.jobs.map((j) => <JobCard key={j.id} job={j} />)}

      <h3 className="panel-h">Recent actions</h3>
      {tools.length === 0 ? (
        <p className="hint">Nothing yet.</p>
      ) : (
        <ul className="activity-list">
          {tools.map((t) => (
            <li key={t.id} className={t.status}>
              <span className="act-icon">{t.status === 'running' ? '…' : t.status === 'ok' ? '✓' : '✕'}</span>
              <span className="act-name">{toolLabel(t.name)}</span>
              {t.summary && <span className="act-summary">{t.summary}</span>}
            </li>
          ))}
        </ul>
      )}

      <h3 className="panel-h">Notifications</h3>
      {s.notices.length === 0 ? (
        <p className="hint">No notifications.</p>
      ) : (
        <ul className="activity-list">
          {[...s.notices].reverse().map((n) => (
            <li key={n.id} className={n.level}>
              <span className="act-icon">{n.level === 'error' ? '⚠' : 'ℹ'}</span>
              <span className="act-summary">{n.text}</span>
              <span className="act-time">{new Date(n.at).toLocaleTimeString()}</span>
            </li>
          ))}
        </ul>
      )}

      <div className="btn-row">
        <button
          className="btn small"
          onClick={async () => {
            const r = await action<{ audit_log: string }>('open_logs');
            if (r) bridge.openPath(r.audit_log);
          }}
        >
          Open audit log
        </button>
      </div>
    </div>
  );
}
