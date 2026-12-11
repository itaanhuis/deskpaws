/**
 * Spawns and supervises the Python "brain" (companion backend).
 *
 * - Dev:      backend/.venv python  →  python -m companion
 * - Packaged: resources/backend/deskpaws-backend/deskpaws-backend(.exe) (PyInstaller)
 *
 * A random per-launch token is passed through the environment (not argv, which
 * other local users can read from the process list). The backend binds to
 * 127.0.0.1 only and exits by itself when this process dies.
 */
import { app } from 'electron';
import { ChildProcess, spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import path from 'node:path';
import type { BackendInfo, BackendState } from '../shared/ipc';

interface LaunchCommand {
  command: string;
  args: string[];
  cwd: string;
}

function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const addr = srv.address();
      const port = typeof addr === 'object' && addr ? addr.port : 0;
      srv.close(() => resolve(port));
    });
  });
}

function healthCheck(port: number): Promise<boolean> {
  return new Promise((resolve) => {
    const req = http.get({ host: '127.0.0.1', port, path: '/health', timeout: 1500 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.on('timeout', () => {
      req.destroy();
      resolve(false);
    });
  });
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export class BackendManager extends EventEmitter {
  private proc: ChildProcess | null = null;
  private port = 0;
  private readonly token = randomBytes(32).toString('base64url');
  private state: BackendState = 'stopped';
  private message = '';
  private stopping = false;
  private crashTimes: number[] = [];
  private logStream: fs.WriteStream | null = null;

  info(): BackendInfo {
    return { state: this.state, url: `ws://127.0.0.1:${this.port}/ws`, token: this.token, message: this.message };
  }

  private setState(state: BackendState, message = ''): void {
    this.state = state;
    this.message = message;
    this.emit('status', this.info());
  }

  private resolveCommand(): LaunchCommand | null {
    const exe = process.platform === 'win32' ? 'deskpaws-backend.exe' : 'deskpaws-backend';
    if (app.isPackaged) {
      const dir = path.join(process.resourcesPath, 'backend', 'deskpaws-backend');
      const bin = path.join(dir, exe);
      if (fs.existsSync(bin)) return { command: bin, args: [], cwd: dir };
    }
    const backendDir = path.join(app.getAppPath(), 'backend');
    const candidates = [
      process.env.DESKPAWS_PYTHON,
      path.join(backendDir, '.venv', 'bin', 'python'),
      path.join(backendDir, '.venv', 'Scripts', 'python.exe'),
    ].filter((p): p is string => !!p);
    for (const py of candidates) {
      if (fs.existsSync(py)) return { command: py, args: ['-m', 'companion'], cwd: backendDir };
    }
    // Fall back to a system interpreter that has the requirements installed.
    for (const py of process.platform === 'win32' ? ['python', 'py'] : ['python3', 'python']) {
      const probe = spawnSync(py, ['-c', 'import companion, uvicorn'], { cwd: backendDir, windowsHide: true });
      if (probe.status === 0) return { command: py, args: ['-m', 'companion'], cwd: backendDir };
    }
    return null;
  }

  private openLog(): fs.WriteStream {
    if (!this.logStream) {
      const dir = path.join(app.getPath('userData'), 'logs');
      fs.mkdirSync(dir, { recursive: true });
      this.logStream = fs.createWriteStream(path.join(dir, 'backend-stdio.log'), { flags: 'a' });
    }
    return this.logStream;
  }

  async start(): Promise<void> {
    this.stopping = false;
    const cmd = this.resolveCommand();
    if (!cmd) {
      this.setState(
        'missing',
        'Python backend not found. Run scripts/setup (creates backend/.venv) or set DESKPAWS_PYTHON.',
      );
      return;
    }
    this.port = await freePort();
    this.setState(this.crashTimes.length ? 'restarting' : 'starting');
    const log = this.openLog();
    log.write(`\n=== ${new Date().toISOString()} starting ${cmd.command} ${cmd.args.join(' ')} (port ${this.port})\n`);

    const proc = spawn(cmd.command, [...cmd.args, '--port', String(this.port), '--parent-pid', String(process.pid)], {
      cwd: cmd.cwd,
      env: {
        ...process.env,
        DESKPAWS_TOKEN: this.token,
        PYTHONUNBUFFERED: '1',
        PYTHONIOENCODING: 'utf-8',
      },
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    this.proc = proc;
    proc.stdout?.on('data', (d: Buffer) => log.write(d));
    proc.stderr?.on('data', (d: Buffer) => log.write(d));
    proc.on('error', (err) => {
      log.write(`spawn error: ${err.message}\n`);
      this.setState('error', err.message);
    });
    proc.on('exit', (code, signal) => {
      log.write(`=== backend exited code=${code} signal=${signal}\n`);
      if (this.proc === proc) this.proc = null;
      if (!this.stopping) void this.handleCrash(code);
    });

    for (let i = 0; i < 240 && this.proc === proc; i++) {
      if (await healthCheck(this.port)) {
        this.setState('ready');
        return;
      }
      await sleep(250);
    }
    if (this.proc === proc) this.setState('error', 'Backend did not become ready within 60 s (see logs/backend-stdio.log)');
  }

  private async handleCrash(code: number | null): Promise<void> {
    const now = Date.now();
    this.crashTimes = [...this.crashTimes.filter((t) => now - t < 120_000), now];
    if (this.crashTimes.length > 5) {
      this.setState('error', `Backend keeps crashing (exit code ${code}). See logs/backend-stdio.log.`);
      return;
    }
    const delay = Math.min(30_000, 1000 * 2 ** (this.crashTimes.length - 1));
    this.setState('restarting', `Backend stopped (exit ${code}); restarting in ${Math.round(delay / 1000)} s`);
    await sleep(delay);
    if (!this.stopping) await this.start();
  }

  async restart(): Promise<void> {
    this.stop();
    this.crashTimes = [];
    await sleep(500);
    await this.start();
  }

  stop(): void {
    this.stopping = true;
    const proc = this.proc;
    this.proc = null;
    if (proc && proc.pid && proc.exitCode === null) {
      if (process.platform === 'win32') {
        spawnSync('taskkill', ['/pid', String(proc.pid), '/T', '/F'], { windowsHide: true });
      } else {
        proc.kill('SIGTERM');
        setTimeout(() => {
          if (proc.exitCode === null) proc.kill('SIGKILL');
        }, 3000).unref();
      }
    }
    this.setState('stopped');
  }
}
