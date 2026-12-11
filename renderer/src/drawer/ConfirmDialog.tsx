/**
 * Modal confirmation for risky agent actions. Answers race with the overlay
 * bubble and a spoken yes/no; whichever comes first wins (ui_request_done closes
 * the others). Dangerous actions need an extra acknowledgement checkbox.
 */
import { useEffect, useRef, useState } from 'react';
import { useAppState, useStore } from '../shared/store';
import { toolLabel } from '../shared/text';

export function ConfirmDialog() {
  const store = useStore();
  const s = useAppState();
  const req = s.confirms[0];
  const [ack, setAck] = useState(false);
  const denyRef = useRef<HTMLButtonElement>(null);
  const timeout = s.settings?.agent.confirm_timeout_s ?? 60;
  const [left, setLeft] = useState(timeout);

  useEffect(() => {
    setAck(false);
    setLeft(timeout);
    if (!req) return;
    denyRef.current?.focus();
    const started = Date.now();
    const t = setInterval(() => setLeft(Math.max(0, timeout - Math.floor((Date.now() - started) / 1000))), 1000);
    return () => clearInterval(t);
  }, [req?.id, timeout]);

  if (!req) return null;
  const dangerous = req.risk === 'dangerous';
  const answer = (ok: boolean) => store.client.respondUi(req.id, ok);

  return (
    <div
      className="modal-backdrop"
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.stopPropagation();
          answer(false);
        }
      }}
    >
      <div className={`modal risk-${req.risk}`} role="alertdialog" aria-modal="true" aria-labelledby="confirm-title">
        <div className="modal-head">
          <span className="modal-icon">{dangerous ? '⚠' : '?'}</span>
          <div>
            <div className="modal-kicker">{toolLabel(req.tool)} · needs your OK</div>
            <div id="confirm-title" className="modal-title">{req.title}</div>
          </div>
        </div>
        {req.details && <pre className="modal-details">{req.details}</pre>}
        {req.voice && <p className="hint">You can also answer out loud: {dangerous ? '“confirm” or “cancel”' : '“yes” or “no”'}.</p>}
        {dangerous && (
          <label className="ack">
            <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
            I understand this changes my system.
          </label>
        )}
        <div className="modal-actions">
          <span className="hint">Auto-deny in {left}s</span>
          <button ref={denyRef} className="btn" onClick={() => answer(false)}>Deny</button>
          <button className={`btn ${dangerous ? 'danger-solid' : 'primary'}`} disabled={dangerous && !ack} onClick={() => answer(true)}>
            {dangerous ? 'Allow' : 'Yes, do it'}
          </button>
        </div>
      </div>
    </div>
  );
}
