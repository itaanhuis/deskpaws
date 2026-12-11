/**
 * Vite builds the two renderer pages (overlay + drawer) into dist-renderer/.
 * No React plugin is needed: Vite's built-in Oxc transform handles TSX with the
 * automatic JSX runtime, and the output contains no inline scripts (strict CSP).
 */
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';

const r = (p: string) => fileURLToPath(new URL(p, import.meta.url));

export default defineConfig({
  root: r('./renderer'),
  base: './',
  oxc: { jsx: { runtime: 'automatic' } },
  build: {
    outDir: r('./dist-renderer'),
    emptyOutDir: true,
    target: 'chrome130',
    sourcemap: true,
    modulePreload: { polyfill: false },
    rolldownOptions: {
      input: {
        overlay: r('./renderer/overlay.html'),
        drawer: r('./renderer/drawer.html'),
      },
    },
  },
  server: { host: '127.0.0.1', port: 5173, strictPort: true },
});
