#!/usr/bin/env node
/** Run the backend test-suite with the project's virtualenv:  npm run test:backend [-- pytest args] */
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const backend = path.join(root, 'backend');
const win = process.platform === 'win32';
const venvPy = path.join(backend, '.venv', win ? 'Scripts' : 'bin', win ? 'python.exe' : 'python');
const py = process.env.DESKPAWS_PYTHON || (fs.existsSync(venvPy) ? venvPy : win ? 'python' : 'python3');

const hasPytest = spawnSync(py, ['-c', 'import pytest, pytest_asyncio'], { cwd: backend }).status === 0;
if (!hasPytest) {
  console.log('Installing test dependencies (requirements-dev.txt)…');
  const r = spawnSync(py, ['-m', 'pip', 'install', '--quiet', '-r', 'requirements-dev.txt'], { cwd: backend, stdio: 'inherit' });
  if (r.status !== 0) process.exit(r.status ?? 1);
}
const r = spawnSync(py, ['-m', 'pytest', '-q', ...process.argv.slice(2)], { cwd: backend, stdio: 'inherit' });
process.exit(r.status ?? 1);
