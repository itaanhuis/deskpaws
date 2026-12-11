/** Chat tab: conversation, tool activity, image attachments, screen/webcam/mic buttons. */
import { useEffect, useLayoutEffect, useRef, useState, type ClipboardEvent, type DragEvent } from 'react';
import { Markdown } from '../shared/markdown';
import { fileToJpegBase64 } from '../shared/media';
import { setupNeeded, useAppState, useStore } from '../shared/store';
import { errorText, personaName, toolLabel, voiceHealth } from '../shared/text';
import type { ChatMessage, ToolCallInfo } from '../shared/types';
import { usePatch } from './ui';

interface Attachment {
  id: number;
  b64: string;
  url: string;
  name: string;
}

const SUGGESTIONS = [
  'What am I looking at?',
  'Open my web browser',
  "What's on my calendar today?",
  'Check for system updates',
  'Help me with the error on my screen',
];

const SCREEN_QUESTIONS = new Set([SUGGESTIONS[0], SUGGESTIONS[4]]);
const MAX_IMAGES = 4;
let attachSeq = 0;

function ToolChip({ t }: { t: ToolCallInfo }) {
  const icon = t.status === 'running' ? <span className="spinner" /> : t.status === 'ok' ? '✓' : '✕';
  return (
    <div className={`tool-chip ${t.status}`} title={JSON.stringify(t.args, null, 2)}>
      <span className="tool-icon">{icon}</span>
      <span className="tool-name">{toolLabel(t.name)}</span>
      {t.summary && <span className="tool-summary">— {t.summary}</span>}
    </div>
  );
}

function Message({ m, name }: { m: ChatMessage; name: string }) {
  if (m.role === 'user') {
    return (
      <div className="msg user">
        <div className="msg-bubble">
          {m.source === 'voice' && <span className="msg-src" title="Spoken">🎤 </span>}
          {m.text}
          {!!m.images && <div className="msg-meta">📎 {m.images} image{m.images > 1 ? 's' : ''}</div>}
        </div>
      </div>
    );
  }
  const empty = !m.text.trim();
  return (
    <div className={`msg assistant${m.error ? ' error' : ''}`}>
      <div className="msg-who">{name}</div>
      {m.tools.length > 0 && (
        <div className="tool-list">
          {m.tools.map((t) => (
            <ToolChip key={t.id} t={t} />
          ))}
        </div>
      )}
      {(!empty || m.pending) && (
        <div className="msg-bubble">
          {empty && m.pending ? <span className="typing"><i /><i /><i /></span> : <Markdown text={m.text} />}
        </div>
      )}
      {m.cancelled && <div className="msg-meta">Stopped.</div>}
    </div>
  );
}

export function ChatPanel({ onGoSetup }: { onGoSetup: () => void }) {
  const store = useStore();
  const s = useAppState();
  const patch = usePatch();
  const [text, setText] = useState('');
  const [images, setImages] = useState<Attachment[]>([]);
  const [dragOver, setDragOver] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const settings = s.settings;
  const persona = settings?.persona ?? 'eva';
  const name = personaName(persona);
  const last = s.messages[s.messages.length - 1];
  const busy = (last?.role === 'assistant' && last.pending) || (s.petState !== 'idle' && s.petState !== 'listening');
  const speak = settings?.voice.speak_typed_replies ?? false;
  const online = settings?.agent.online_enabled ?? false;
  const voiceOn = settings?.voice.enabled ?? false;
  const vh = voiceHealth(s.voice, voiceOn);
  const needsSetup = setupNeeded(s);

  // keep scrolled to the bottom while new text streams in (unless the user scrolled up)
  useLayoutEffect(() => {
    const el = listRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [s.messages]);

  // release thumbnail object URLs when the panel unmounts
  const imagesRef = useRef(images);
  imagesRef.current = images;
  useEffect(() => () => imagesRef.current.forEach((i) => URL.revokeObjectURL(i.url)), []);

  const addFiles = async (files: Iterable<File>) => {
    const list = [...files].filter((f) => f.type.startsWith('image/'));
    for (const file of list) {
      if (images.length >= MAX_IMAGES) break;
      try {
        const b64 = await fileToJpegBase64(file, 1280);
        setImages((cur) =>
          cur.length >= MAX_IMAGES ? cur : [...cur, { id: ++attachSeq, b64, url: URL.createObjectURL(file), name: file.name || 'image' }],
        );
      } catch (e) {
        store.addLocalNotice(`Could not read ${file.name}: ${errorText(e)}`, 'error');
      }
    }
  };

  const clearInput = () => {
    images.forEach((i) => URL.revokeObjectURL(i.url));
    setImages([]);
    setText('');
  };

  const send = async (override?: string) => {
    const msg = (override ?? text).trim();
    if ((!msg && images.length === 0) || busy) return;
    const payload = { text: msg, images: images.map((i) => i.b64), speak };
    stick.current = true;
    clearInput();
    try {
      await store.client.request('chat', payload);
    } catch (e) {
      store.addLocalNotice(errorText(e), 'error');
      setText(msg);
    }
  };

  const analyze = async (kind: 'screen' | 'webcam') => {
    if (busy) return;
    const question = text.trim();
    stick.current = true;
    setText('');
    try {
      await store.client.request('analyze', { kind, question: question || undefined, speak });
    } catch (e) {
      store.addLocalNotice(errorText(e), 'error');
    }
  };

  const talk = () => store.client.request('voice_ptt', { persona }).catch((e) => store.addLocalNotice(errorText(e), 'error'));

  const onPaste = (e: ClipboardEvent) => {
    const files = [...e.clipboardData.files].filter((f) => f.type.startsWith('image/'));
    if (files.length) {
      e.preventDefault();
      void addFiles(files);
    }
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    void addFiles(e.dataTransfer.files);
  };

  return (
    <div className={`chat${dragOver ? ' drag-over' : ''}`} onDragOver={(e) => { e.preventDefault(); setDragOver(true); }} onDragLeave={() => setDragOver(false)} onDrop={onDrop}>
      {needsSetup && (
        <div className="banner warn">
          <span>{!s.models?.ollama_running ? 'Ollama is not running yet.' : `Model${(s.models?.missing.length ?? 0) > 1 ? 's' : ''} still to download: ${s.models?.missing.join(', ')}.`}</span>
          <button className="btn small" onClick={onGoSetup}>Open setup</button>
        </div>
      )}

      <div
        className="messages"
        ref={listRef}
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
        }}
      >
        {s.messages.length === 0 ? (
          <div className="empty">
            <div className="empty-title">Hi{settings?.user_name ? ` ${settings.user_name}` : ''}! I'm {name}.</div>
            <div className="empty-sub">
              {vh.level === 'ok' && settings?.voice.wake_word_enabled ? <>Say “{name}” or type below. </> : <>Type below. </>}
              I run completely on this computer{online ? ' (online tools are on)' : ''}.
            </div>
            <div className="suggestions">
              {SUGGESTIONS.map((q) => (
                <button key={q} className="chip" disabled={!s.conn.connected} onClick={() => void (SCREEN_QUESTIONS.has(q) ? analyzeWith(q) : send(q))}>
                  {q}
                </button>
              ))}
            </div>
          </div>
        ) : (
          s.messages.map((m) => <Message key={m.id} m={m} name={name} />)
        )}
      </div>

      {images.length > 0 && (
        <div className="attachments">
          {images.map((img) => (
            <div key={img.id} className="thumb" title={img.name}>
              <img src={img.url} alt={img.name} />
              <button
                aria-label="Remove image"
                onClick={() => {
                  URL.revokeObjectURL(img.url);
                  setImages((cur) => cur.filter((c) => c.id !== img.id));
                }}
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="composer">
        <textarea
          ref={inputRef}
          value={text}
          rows={2}
          placeholder={busy ? `${name} is busy… (Esc to stop)` : `Message ${name}…  (Enter to send, Shift+Enter for a new line)`}
          onChange={(e) => setText(e.target.value)}
          onPaste={onPaste}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void send();
            } else if (e.key === 'Escape' && busy) {
              e.preventDefault();
              e.stopPropagation();
              store.client.send('cancel');
            }
          }}
        />
        <div className="composer-bar">
          <input
            ref={fileRef}
            type="file"
            accept="image/*"
            multiple
            hidden
            onChange={(e) => {
              if (e.target.files) void addFiles(e.target.files);
              e.target.value = '';
            }}
          />
          <button className="icon-btn" title="Attach image(s)" onClick={() => fileRef.current?.click()} disabled={images.length >= MAX_IMAGES}>📎</button>
          <button className="icon-btn" title="Look at my screen (uses the vision model; your text becomes the question)" onClick={() => analyze('screen')} disabled={busy || !s.conn.connected}>🖥</button>
          <button className="icon-btn" title="Look through the webcam (asks first)" onClick={() => analyze('webcam')} disabled={busy || !s.conn.connected}>📷</button>
          <button className="icon-btn" title={vh.level === 'ok' ? 'Talk (Ctrl/Cmd+Shift+L)' : vh.text} onClick={talk} disabled={vh.level === 'off' || vh.level === 'bad' || !s.conn.connected}>🎤</button>
          <span className="spacer" />
          <button
            className={`pill${online ? ' on' : ''}`}
            title={online ? 'Online tools ON: web search & page reading allowed' : 'Offline: no internet access for the assistant'}
            onClick={() => patch({ agent: { online_enabled: !online } })}
          >
            {online ? '🌐 Online' : '🔒 Offline'}
          </button>
          <button
            className={`pill${speak ? ' on' : ''}`}
            title="Speak replies to typed messages"
            onClick={() => patch({ voice: { speak_typed_replies: !speak } })}
            disabled={!voiceOn}
          >
            {speak ? '🔊' : '🔈'}
          </button>
          {busy ? (
            <button className="btn stop" onClick={() => store.client.send('cancel')} title="Stop (Ctrl/Cmd+Shift+K)">■ Stop</button>
          ) : (
            <button className="btn primary" onClick={() => void send()} disabled={!s.conn.connected || (!text.trim() && images.length === 0)}>Send</button>
          )}
        </div>
      </div>
    </div>
  );

  async function analyzeWith(question: string) {
    setText('');
    try {
      await store.client.request('analyze', { kind: 'screen', question, speak });
    } catch (e) {
      store.addLocalNotice(errorText(e), 'error');
    }
  }
}
