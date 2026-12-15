// Boots the stage once for the whole run and stops it afterwards.
// STAGE_FILE=<json> reuses a stage already running from `python -m tests.browser.stage ... --json <json>`.
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import type { FullConfig } from '@playwright/test';

const BOOT_TIMEOUT_MS = 10 * 60 * 1000;

// Specs that finish setup each take their own fresh install: two per project.
function defaultStates(projects: number): string {
  const fresh = Array.from({ length: projects * 2 }, (_, i) => `fresh-${i + 1}`);
  return ['fresh', 'populated', 'rebuilding', 'ai-quota', 'paperless-down', ...fresh].join(',');
}

export default async function globalSetup(config: FullConfig): Promise<() => Promise<void>> {
  if (process.env['STAGE_FILE'] && existsSync(process.env['STAGE_FILE'])) {
    return async () => {};
  }
  const repo = path.resolve(path.dirname(config.configFile ?? ''), '..');
  const folder = mkdtempSync(path.join(tmpdir(), 'paperless-ai-browser-'));
  const file = path.join(folder, 'stage.json');
  const states = (process.env['STAGE_STATES'] ?? defaultStates(config.projects.length)).split(',');
  const python = process.env['STAGE_PYTHON'] ?? 'python3';

  const stage = spawn(python, ['-m', 'tests.browser.stage', ...states, '--json', file], {
    cwd: repo,
    stdio: ['ignore', 'inherit', 'inherit'],
  });
  let exitCode: number | null = null;
  stage.on('exit', (code) => {
    exitCode = code ?? 1;
  });

  const deadline = Date.now() + BOOT_TIMEOUT_MS;
  while (!existsSync(file)) {
    if (exitCode !== null) throw new Error(`the stage exited with ${exitCode} before it was ready`);
    if (Date.now() > deadline) {
      stage.kill('SIGTERM');
      throw new Error('the stage was not ready in time');
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  JSON.parse(readFileSync(file, 'utf8'));
  process.env['STAGE_FILE'] = file;

  return async () => {
    if (exitCode === null) {
      const exited = new Promise((resolve) => stage.once('exit', resolve));
      stage.kill('SIGTERM');
      await exited;
    }
    rmSync(folder, { recursive: true, force: true });
  };
}
