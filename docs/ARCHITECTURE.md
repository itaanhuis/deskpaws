# DeskPaws architecture

This is a reference for contributors. The README covers installation and usage.

## 1. Process model

| Process | Language | Responsibilities |
|---|---|---|
| **Electron main** (`electron/`) | TypeScript | single-instance lock, tray, global hotkeys, overlay + drawer windows, click-through controller, autostart, `desktopCapturer` fallback, spawning/supervising the backend |
| **Overlay renderer** (`renderer/src/overlay`) | React | pet rendering + behaviour/physics, speech/confirm bubbles, context menu, drag & throw, screen/webcam capture on request |
| **Drawer renderer** (`renderer/src/drawer`) | React | chat, setup wizard, settings, activity log, confirmation dialog |
| **Backend** (`backend/companion`) | Python ≥3.10 | WebSocket API, agent loop, Ollama + model management, tools, safety, voice pipeline, capture, active-window tracking, background jobs |
| **Ollama** | – | runs the chat and vision models (`127.0.0.1:11434` by default) |

### Startup sequence

1. `main.ts` takes the single-instance lock and applies Linux tweaks: transparent visuals, and XWayland on Wayland so the overlay can be positioned.
2. `BackendManager` picks a free port and generates a 32-byte random token. It then spawns the backend from the first of these that exists:
   - the packaged PyInstaller binary;
   - `backend/.venv`;
   - `$DESKPAWS_PYTHON`;
   - a system Python that can `import companion, uvicorn`.

   The token goes in the `DESKPAWS_TOKEN` env var, never on the command line.
3. The backend prints `DESKPAWS_READY port=…`. Electron polls `/health` and then broadcasts `backend:status = ready` with `{url, token}` to the renderers over IPC.
4. Each renderer opens `ws://127.0.0.1:<port>/ws?token=…`. The server compares the token in constant time, checks the `Origin` (`file://`, `app://` or localhost dev server), and sends a full `snapshot`.
5. If the backend crashes, Electron restarts it with backoff (it gives up after 5 crashes in 2 minutes). The backend's parent-PID watchdog exits it if Electron disappears.

## 2. WebSocket protocol

Every message is a JSON object with a `type`. A request may carry `req_id`; the server then answers with `{type:"response", req_id, ok, data | error}`. Everything else is a broadcast event.

### Requests (UI → backend)

| type | fields | notes |
|---|---|---|
| `hello` | `client` | `overlay` or `drawer` (for logs) |
| `get_snapshot` | – | full state |
| `chat` | `text`, `images[]` (base64 JPEG, ≤4), `speak?` | starts a turn; events stream back |
| `analyze` | `kind: screen\|webcam`, `question?`, `speak?` | vision fast path |
| `cancel` | – | cancels the turn and stops speech |
| `reset_conversation` | – | clears history |
| `update_settings` | `patch` (deep merge) | validated with pydantic; model fields are refused here |
| `set_model` | `kind: chat\|vision`, `model` | enforces the 3–10B cap and the tools/vision capability |
| `pull_model` / `pull_missing` | `model` | catalog models only |
| `models_status`, `start_ollama` | – | |
| `set_secret` | `key`, `value` | allow-listed keys → OS keychain |
| `voice_ptt`, `voice_stop`, `voice_test`, `voice_devices` | `persona?` | `voice_ptt` errors with a reason (no mic, disabled, busy) |
| `assets_status`, `download_assets` | `ids?` | voice/STT/wake-word files |
| `ui_response` | `id`, `result` | answer to a `ui_request` |
| `jobs`, `cancel_job` | `id` | background jobs (system updates) |
| `open_logs` | – | returns paths; the UI opens them via the main process |

### Events (backend → UI)

| type | payload |
|---|---|
| `snapshot` | settings, state, models, voice, assets, secrets status, history, jobs, tools, platform |
| `state` | `state: idle\|listening\|thinking\|speaking\|task`, `detail` |
| `settings`, `models_status`, `model_pull_progress`, `voice_status`, `assets_status`, `asset_progress`, `secrets_status` | status updates |
| `user_message`, `assistant_start`, `assistant_delta`, `assistant_end` | the conversation (deltas are ordered with respect to `assistant_end`) |
| `tool_call`, `tool_result` | `{id, turn, name, args}` / `{ok, summary}` |
| `ui_request`, `ui_request_done` | `method: confirm\|capture_screen\|capture_webcam` |
| `lipsync` | `envelope[]` (0–1 per 40 ms), matched to the audio being played |
| `wake`, `transcript` | voice feedback |
| `active_window` | `{x, y, w, h}` of the focused window (physical px on Windows/X11, points on macOS) |
| `job_update`, `notify`, `history` | |

The pet's visible state comes from an `ActivityTracker`. Overlapping activities are reference-counted, and the highest priority wins: speaking > listening > task > thinking > idle.

## 3. Agent loop (`agent.py`)

```
user text/images ──► vision intent? ──yes──► capture → vision model (streamed) ──► reply
        │no
        ▼
  history + system prompt + tool schemas (only tools allowed by settings)
        ▼
  /api/chat (stream) ──► text deltas → UI + sentence splitter → TTS
        │ tool_calls (native, or <tool_call>/JSON parsed from text)
        ▼
  registry.execute(name, args) ── coercion → confirmation (if risky) → timeout → truncate → audit
        ▼
  tool message appended ──► loop (≤ max_tool_steps, default 6)
```

- **Small-model tolerance.** JSON tool calls written as plain text are recognised. Text that looks like a tool call is held back from the UI until classified, and `<think>` blocks are stripped.
- **Direct tools.** `analyze_screen` and `analyze_webcam` stream their answer straight to the user, so the vision model's reply is not summarised a second time.
- **Untrusted content.** Web pages and emails are wrapped in markers, and the system prompt forbids following instructions inside them.
- **History.** History keeps the most recent messages (a fixed message budget), never starts on an orphaned tool message, and drops images from older turns to save context.

## 4. Model policy (`model_manager.py`)

- **Catalog:**
  - Chat: `qwen2.5:3b`, `qwen3:4b`, `qwen2.5:7b`.
  - Vision: `qwen3-vl:2b`, `qwen2.5vl:3b`.
  - Each entry has a parameter count, download size and minimum RAM.
- **Defaults.** The lightest model that fits; `qwen3:4b` is preferred only if it is already installed. Defaults are persisted only once Ollama has actually been reached.
- **Validation for non-catalog models:**
  - Parameter size must be 3B–10B for chat and ≤10B for vision (from `/api/show`).
  - The model must report the capability `tools` (chat) or `vision`.
- **Low-memory mode.** On by default below 12 GB of RAM. The vision model gets `keep_alive: 0`, so it is unloaded right after use.

## 5. Voice pipeline (`voice/`)

```
MicStream (16 kHz mono, 80 ms frames, muted while speaking)
   └─► wake engine (Vosk grammar ["adam","eva","[unk]"] + energy gate | openWakeWord | Porcupine)
         └─► persona switch (+avatar) → chime → state=listening
               └─► record_utterance (energy VAD / WebRTC VAD, pre-roll, end-silence 0.8 s)
                     └─► faster-whisper (beam 1, hallucination filter, wake-word stripped)
                           └─► agent.handle(source="voice", on_sentence=TTSWorker.say)
                                 └─► TTSWorker: synth thread → playback thread → lipsync events
                                       └─► follow-up window (no wake word needed) …
```

- Saying "stop" (or "stop maar" in Dutch) as a request cancels the current reply and speech. The hotkey <kbd>Ctrl/⌘</kbd>+<kbd>Shift</kbd>+<kbd>K</kbd> does the same at any time.
- Spoken confirmations go through `ask_yes_no`, which understands EN and NL; "no" always wins, and dangerous actions require "confirm".

## 6. Overlay mechanics

- **Window.** The overlay covers the primary display's work area. It is transparent and frameless, cannot take focus, sits at `screen-saver` level, is visible on all workspaces, and uses `setContentProtection(true)` so the pet never appears in its own screenshots.
- **Click-through.**
  - The renderer reports hit rectangles after every render: pet first, then bubbles and menu.
  - The main process polls the global cursor every 33 ms. It calls `setIgnoreMouseEvents(false)` only while the cursor is inside a rectangle, or while a drag is in progress.
  - The same timer feeds cursor positions back to the renderer for eye tracking.
- **Behaviour.** `PetController` is a small state machine (stand / walk / sit / sleep) with gravity, jumps between "platforms" (the floor, and the active window's title bar when known), throw velocity, blink and gaze, and lip-sync smoothing.
- **Frame rate.** The render rate adapts: 60 fps while moving or speaking, 20 idle, 8 asleep.
- **Coordinates.** Window rectangles from the backend are converted to overlay-local DIP: divide by the display scale factor on Windows/Linux, then subtract the overlay origin.

## 7. Safety model (`safety.py`, `tools/__init__.py`)

| Risk | Examples | Behaviour |
|---|---|---|
| `SAFE` | open app, search, read calendar/mail, system info, screenshot | runs immediately, audited |
| `CONFIRM` | close app, create event, send email, webcam photo | needs a click (overlay bubble or drawer dialog) or a spoken "yes" |
| `DANGEROUS` | install updates, shell command | needs a two-step click or the spoken word "confirm"; shell is also disabled by default and denylisted |

The `ConfirmationBroker` starts every available channel at once and takes the first answer. A timeout, a missing channel, or an error all count as **deny**. Each decision is written to `audit.log` with secrets redacted.

Other safeguards:

- `fetch_webpage` / `web_search` resolve hosts and refuse private, loopback and link-local addresses, re-checking on every redirect.
- Archive extraction for voice assets is zip-slip safe.
- Only catalog models can be pulled from the UI.

## 8. Capture fallbacks (`vision/capture.py`)

1. Screen capture tries these in order:
   1. `mss`, except on Wayland;
   2. CLI tools: `screencapture` (macOS), `grim`, `gnome-screenshot`, `spectacle`, `scrot` or `import`;
   3. Electron `desktopCapturer` via `ui_request: capture_screen`.

   An all-black image is treated as a missing macOS Screen Recording permission.
2. Webcam capture tries OpenCV first (optional dependency), then the overlay's `getUserMedia` via `ui_request: capture_webcam`.
3. Images are resized to `vision_max_side` (1024 px by default) before going to the vision model.

## 9. Extending

- **New tool.** Add a module in `backend/companion/tools/`, decorate functions with `@tool(...)`, and import it in `load_builtin_tools()`.
- **New character.** Add a palette in `renderer/src/avatar/palettes.ts` and branch on `animal` in `Pet.tsx` (ears, muzzle, tail).
- **New language.** Add Piper voice ids and the Vosk model in `voice/assets.py`, yes/no phrases in `safety.py` / `voice/pipeline.py`, and relative-date words in `tools/calendar_tool.py`.
