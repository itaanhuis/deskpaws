/**
 * Minimal, safe markdown → React renderer for chat messages. It never injects
 * HTML: everything becomes React text nodes. Supported: paragraphs, line breaks,
 * headings, bullet/numbered lists, fenced code, inline code, bold, italic and
 * links (http/https only, opened through the main process).
 */
import { Fragment, type ReactNode } from 'react';
import { bridge } from './bridge';

const INLINE = /(`[^`\n]+`)|(\*\*[^*\n]+\*\*|__[^_\n]+__)|(\*[^*\s][^*\n]*\*)|(\[[^\]\n]+\]\([^)\s]+\))|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;

function Link({ href, children }: { href: string; children: ReactNode }) {
  let safe = '';
  try {
    const u = new URL(href);
    if (u.protocol === 'http:' || u.protocol === 'https:') safe = u.toString();
  } catch {
    /* not a URL */
  }
  if (!safe) return <>{children}</>;
  return (
    <a
      href={safe}
      title={safe}
      onClick={(e) => {
        e.preventDefault();
        bridge.openExternal(safe);
      }}
    >
      {children}
    </a>
  );
}

function inline(text: string, keyBase: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let i = 0;
  for (const m of text.matchAll(INLINE)) {
    const idx = m.index ?? 0;
    if (idx > last) out.push(text.slice(last, idx));
    const key = `${keyBase}-${i++}`;
    const [tok] = m;
    if (m[1]) out.push(<code key={key}>{tok.slice(1, -1)}</code>);
    else if (m[2]) out.push(<strong key={key}>{inline(tok.slice(2, -2), key)}</strong>);
    else if (m[3]) out.push(<em key={key}>{inline(tok.slice(1, -1), key)}</em>);
    else if (m[4]) {
      const close = tok.indexOf('](');
      out.push(<Link key={key} href={tok.slice(close + 2, -1)}>{tok.slice(1, close)}</Link>);
    } else if (m[5]) out.push(<Link key={key} href={tok}>{tok}</Link>);
    last = idx + tok.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function lines(text: string, keyBase: string): ReactNode[] {
  return text.split('\n').map((ln, i, arr) => (
    <Fragment key={`${keyBase}-l${i}`}>
      {inline(ln, `${keyBase}-l${i}`)}
      {i < arr.length - 1 && <br />}
    </Fragment>
  ));
}

export function Markdown({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  const src = text.replace(/\r\n/g, '\n');
  const parts = src.split(/```/);
  parts.forEach((part, pi) => {
    if (pi % 2 === 1) {
      // fenced code (first line may be the language)
      const nl = part.indexOf('\n');
      const body = nl >= 0 && /^[\w+-]*$/.test(part.slice(0, nl).trim()) ? part.slice(nl + 1) : part;
      blocks.push(<pre key={`c${pi}`}><code>{body.replace(/\n$/, '')}</code></pre>);
      return;
    }
    const paras = part.split(/\n{2,}/);
    paras.forEach((para, qi) => {
      const p = para.replace(/^\n+|\n+$/g, '');
      if (!p.trim()) return;
      const key = `p${pi}-${qi}`;
      const rows = p.split('\n');
      if (rows.every((r) => /^\s*[-*+•]\s+/.test(r))) {
        blocks.push(<ul key={key}>{rows.map((r, i) => <li key={i}>{inline(r.replace(/^\s*[-*+•]\s+/, ''), `${key}-${i}`)}</li>)}</ul>);
      } else if (rows.every((r) => /^\s*\d+[.)]\s+/.test(r))) {
        blocks.push(<ol key={key}>{rows.map((r, i) => <li key={i}>{inline(r.replace(/^\s*\d+[.)]\s+/, ''), `${key}-${i}`)}</li>)}</ol>);
      } else if (/^#{1,6}\s/.test(p) && rows.length === 1) {
        blocks.push(<p key={key} className="md-h">{inline(p.replace(/^#{1,6}\s+/, ''), key)}</p>);
      } else {
        blocks.push(<p key={key}>{lines(p.replace(/^#{1,6}\s+/gm, ''), key)}</p>);
      }
    });
  });
  return <div className="md">{blocks}</div>;
}
