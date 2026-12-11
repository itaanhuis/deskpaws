#!/usr/bin/env node
/**
 * Freeze the Python backend into a self-contained folder with PyInstaller:
 *   backend/dist/deskpaws-backend/deskpaws-backend(.exe)
 * electron-builder copies that folder into the app's resources (see package.json "extraResources").
 *
 * Uses backend/.venv (created by scripts/setup.*) or $DESKPAWS_PYTHON.
 * PyInstaller cannot cross-compile: build on each target OS.
 */
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const backend = path.join(root, 'backend');
const win = process.platform === 'win32';

function findPython() {
  const candidates = [
    process.env.DESKPAWS_PYTHON,
    path.join(backend, '.venv', win ? 'Scripts' : 'bin', win ? 'python.exe' : 'python'),
  ].filter(Boolean);
  for (const py of candidates) if (fs.existsSync(py)) return py;
  console.error('No backend Python found. Run scripts/setup first (creates backend/.venv) or set DESKPAWS_PYTHON.');
  process.exit(1);
}

function run(cmd, args, opts = {}) {
  const r = spawnSync(cmd, args, { stdio: 'inherit', cwd: backend, ...opts });
  if (r.status !== 0) {
    console.error(`\n✘ ${path.basename(cmd)} ${args.slice(0, 3).join(' ')} … failed (exit ${r.status})`);
    process.exit(r.status ?? 1);
  }
}

const py = findPython();
const has = (mod) =>
  spawnSync(py, ['-c', `import importlib.util,sys; sys.exit(0 if importlib.util.find_spec("${mod}") else 1)`], { cwd: backend }).status === 0;

if (!has('PyInstaller')) {
  console.log('Installing PyInstaller into the backend environment…');
  run(py, ['-m', 'pip', 'install', '--quiet', 'pyinstaller>=6.10']);
}

// Packages with native libraries / data files that PyInstaller does not find on its own.
const collectAll = [
  'faster_whisper', 'ctranslate2', 'vosk', 'piper', 'piper_tts', 'onnxruntime', 'tokenizers',
  'openwakeword', 'pvporcupine', 'kokoro_onnx', 'espeakng_loader', 'webrtcvad', '_sounddevice_data',
  'recurring_ical_events', 'icalendar', 'tzdata', 'caldav',
].filter(has);
const collectSubmodules = ['companion', 'uvicorn', 'keyring.backends', 'pywinctl', 'pymonctl', 'pywinbox', 'mss'].filter((m) => has(m.split('.')[0]));

const args = [
  '-m', 'PyInstaller',
  '--noconfirm', '--clean', '--onedir',
  '--name', 'deskpaws-backend',
  '--distpath', path.join(backend, 'dist'),
  '--workpath', path.join(backend, 'build'),
  '--specpath', path.join(backend, 'build'),
  '--paths', backend,
  '--console', // stdout carries the DESKPAWS_READY handshake; Electron hides the window
  ...collectAll.flatMap((m) => ['--collect-all', m]),
  ...collectSubmodules.flatMap((m) => ['--collect-submodules', m]),
  '--hidden-import', 'sounddevice',
  '--exclude-module', 'tkinter',
  '--exclude-module', 'pytest',
  '--exclude-module', 'icalendar.tests',
  '--exclude-module', 'piper_tts.train',
  path.join(backend, 'run_backend.py'),
];

console.log(`Bundling backend with ${py}`);
console.log(`  collect-all: ${collectAll.join(', ')}`);
run(py, args);

const exe = path.join(backend, 'dist', 'deskpaws-backend', win ? 'deskpaws-backend.exe' : 'deskpaws-backend');
if (!fs.existsSync(exe)) {
  console.error(`✘ Expected ${exe} after bundling`);
  process.exit(1);
}
const check = spawnSync(exe, ['--version'], { encoding: 'utf8' });
if (check.status !== 0) {
  console.error('✘ The bundled backend does not start:\n' + (check.stderr || check.stdout));
  process.exit(1);
}
console.log(`\n✔ Backend bundled: ${exe} (version ${check.stdout.trim()})`);
