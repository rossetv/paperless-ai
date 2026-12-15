// What the stage wrote about each booted state: URL, users, setup token, fake services.
import { readFileSync } from 'node:fs';

export type StageUser = {
  username: string;
  password: string;
  role: 'admin' | 'member' | 'readonly';
  display_name: string;
  email: string | null;
};

export type StageState = {
  url: string;
  setup_token: string | null;
  users: StageUser[];
  paperless_url: string;
  paperless_token: string;
  openai_key: string;
  anthropic_key: string;
  ollama_url: string;
  logs: string;
};

export type StateName =
  | 'fresh'
  | `fresh-${number}`
  | 'populated'
  | 'paperless-down'
  | 'ai-quota'
  | 'rebuilding';

export function stage(name: StateName): StageState {
  const file = process.env['STAGE_FILE'];
  if (!file) throw new Error('STAGE_FILE is not set: run through the Playwright config');
  const states = JSON.parse(readFileSync(file, 'utf8')) as Partial<Record<StateName, StageState>>;
  const state = states[name];
  if (!state) throw new Error(`the stage has no "${name}" state: add it to STAGE_STATES`);
  return state;
}

export function user(state: StageState, role: StageUser['role']): StageUser {
  const found = state.users.find((u) => u.role === role);
  if (!found) throw new Error(`no ${role} user in this state`);
  return found;
}
