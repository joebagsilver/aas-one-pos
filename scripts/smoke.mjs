// Launches the real Electron app headlessly-ish, checks console errors, missing
// files, prompt(), localStorage persistence and the 58mm receipt PDF.
// Output: smoke-output/ (screenshots, receipt PDF, smoke-report.json).
// Run twice: the second run's report shows the first run's saved value.
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.join(here, '..');
const electron = createRequire(import.meta.url)('electron');
const out = path.join(root, 'smoke-output');

const child = spawn(electron, ['.'], {
  cwd: root,
  stdio: 'inherit',
  env: { ...process.env, AAS_SMOKE_TEST: out, ELECTRON_ENABLE_LOGGING: '0' }
});
child.on('exit', (code) => {
  console.log(code === 0 ? '\nSMOKE TEST PASSED' : `\nSMOKE TEST FAILED (exit ${code}) — see smoke-output/smoke-report.json`);
  process.exit(code ?? 1);
});
