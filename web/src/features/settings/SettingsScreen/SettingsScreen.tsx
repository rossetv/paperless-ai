import React from 'react';
import { useBlocker, useLocation } from 'react-router-dom';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { AdminNav } from '../../shell/AdminNav/AdminNav';
import { useProviderCatalogue, useSettings, useUpdateSettings } from '../../../api/hooks';
import { errorDetail } from '../../../api/client';
import type { SettingItem } from '../../../api/types';
import type { ConfigValue, SettingsDraft } from '../fieldModel';
import {
  SETTINGS_SECTIONS,
  fieldByKey,
  parseValue,
  serialiseValue,
} from '../fieldModel';
import { useUnsavedSettings } from '../useUnsavedSettings';
import { STEP_BY_PROVIDER_KEY, applyStepProvider } from '../providerSwitch';
import { SettingsSection } from '../SettingsSection/SettingsSection';
import { ConnectionsPanel, focusSetting } from '../ConnectionsPanel/ConnectionsPanel';
import { LeaveSettingsModal } from '../LeaveSettingsModal/LeaveSettingsModal';
import type { LeaveReason } from '../LeaveSettingsModal/LeaveSettingsModal';
import { ReadinessChecklist } from '../ReadinessChecklist/ReadinessChecklist';
import { SectionIndex } from '../SectionIndex/SectionIndex';
import { SaveBar } from '../SaveBar/SaveBar';
import { useSignOutGuard } from '../signOutGuard';
import { Toast } from '../../../components/patterns/Toast/Toast';
import styles from './SettingsScreen.module.css';

const TITLE = 'Settings';
const LEDE = 'Everything the app runs on. Saved changes apply at once, with no restart.';

/**
 * Parse the server's `SettingItem[]` into the typed draft the screen edits.
 *
 * A null `value` (key on its coded default) falls back to `default_value`, so the control shows
 * a real value rather than its empty state. Items with no field-model entry are skipped: the
 * model decides what is editable.
 */
function toDraft(items: SettingItem[]): SettingsDraft {
  const draft: SettingsDraft = {};
  for (const item of items) {
    const field = fieldByKey(item.key);
    if (field) {
      const raw = item.value ?? item.default_value ?? null;
      draft[item.key] = parseValue(field, raw);
    }
  }
  return draft;
}

const JUDGE_KEYS = [
  'SEARCH_JUDGE_PROVIDER',
  'SEARCH_JUDGE_MODEL',
  'SEARCH_JUDGE_REASONING_EFFORT',
] as const;

function reindexKeySet(items: SettingItem[]): Set<string> {
  return new Set(items.filter((i) => i.requires_reindex).map((i) => i.key));
}

/** Keys with no value of their own: the server resolves them. */
function unsetKeySet(items: SettingItem[]): Set<string> {
  return new Set(items.filter((i) => i.source === 'default').map((i) => i.key));
}

/**
 * Keys whose shown value, saved or not, is their default. A key with no default of its own to
 * compare against counts while it stays unset and untouched.
 */
function defaultKeySet(items: SettingItem[], draft: SettingsDraft, baseline: SettingsDraft): Set<string> {
  const keys = new Set<string>();
  for (const item of items) {
    const field = fieldByKey(item.key);
    const shown = draft[item.key];
    if (field === undefined || shown === undefined) continue;
    const isDefault =
      item.default_value !== null
        ? serialiseValue(shown) === serialiseValue(parseValue(field, item.default_value))
        : item.source === 'default' && serialiseValue(shown) === serialiseValue(baseline[item.key] ?? '');
    if (isDefault) keys.add(item.key);
  }
  return keys;
}

/** The keys each provider needs, and the settings that put work on it. */
const KEYED_PROVIDERS = [
  { provider: 'openai', name: 'OpenAI', key: 'OPENAI_API_KEY' },
  { provider: 'anthropic', name: 'Anthropic', key: 'ANTHROPIC_API_KEY' },
] as const;

const WORK_KEYS = [
  'OCR_PROVIDER',
  'CLASSIFY_PROVIDER',
  'SEARCH_PLANNER_PROVIDER',
  'SEARCH_JUDGE_PROVIDER',
  'SEARCH_ANSWER_PROVIDER',
  'EMBEDDING_PROVIDER',
] as const;

/** The first provider that something runs on but that has no key, which the server would refuse. */
function providerMissingKey(draft: SettingsDraft): (typeof KEYED_PROVIDERS)[number] | undefined {
  return KEYED_PROVIDERS.find(
    ({ provider, key }) =>
      WORK_KEYS.some((work) => draft[work] === provider) && String(draft[key] ?? '').trim() === '',
  );
}

/**
 * The screen once settings have loaded. Split out so `useUnsavedSettings` only ever mounts with
 * a real baseline, never a placeholder, which keeps dirty-tracking honest.
 */
function SettingsContent({
  items,
}: {
  items: SettingItem[];
}): React.ReactElement {
  const baseline = React.useMemo(() => toDraft(items), [items]);
  const reindexKeys = React.useMemo(() => reindexKeySet(items), [items]);
  const unsetKeys = React.useMemo(() => unsetKeySet(items), [items]);
  const { draft, setValue, setValues, changedKeys, isDirty, changedValues, discard } =
    useUnsavedSettings(baseline);
  const defaultKeys = React.useMemo(() => defaultKeySet(items, draft, baseline), [items, draft, baseline]);
  const catalogueQuery = useProviderCatalogue();
  const catalogue = catalogueQuery.data;
  const save = useUpdateSettings();
  // A re-index-forcing save (embedding model / chunking) shows a toast: the whole library is
  // being re-embedded server-side.
  const [reindexNotice, setReindexNotice] = React.useState(false);
  const [savedNotice, setSavedNotice] = React.useState(false);
  const [saveError, setSaveError] = React.useState<string | null>(null);
  // The server sends a saved secret back masked; the connection cards need to know what it holds.
  const [savedSecrets, setSavedSecrets] = React.useState<Record<string, string>>({});
  const screenRef = React.useRef<HTMLDivElement>(null);
  const barRef = React.useRef<HTMLDivElement>(null);
  // The last settings control the person focused, where focus returns after a save.
  const lastFieldRef = React.useRef<HTMLElement | null>(null);
  // The last input the person used. Focusing a text field after a tap raises the on-screen
  // keyboard, so only a keyboard save returns focus to a field.
  const keyboardRef = React.useRef(false);

  React.useEffect(() => {
    const onKey = (): void => {
      keyboardRef.current = true;
    };
    const onPointer = (): void => {
      keyboardRef.current = false;
    };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('pointerdown', onPointer, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('pointerdown', onPointer, true);
    };
  }, []);

  React.useEffect(() => {
    const screen = screenRef.current;
    if (screen === null) return undefined;
    const remember = (event: FocusEvent): void => {
      const target = event.target;
      if (target instanceof HTMLElement && target.matches('input, select, textarea, button')) {
        lastFieldRef.current = target;
      }
    };
    screen.addEventListener('focusin', remember);
    return () => screen.removeEventListener('focusin', remember);
  }, []);

  // After a save the focused Save button goes inert with the bar. Leave focus alone if the person
  // has moved on to a field; otherwise, after a keyboard save, return it to the last field, or the heading as a last resort.
  const restoreFocus = (fromKeyboard: boolean): void => {
    const active = document.activeElement;
    if (active !== null && active !== document.body && !barRef.current?.contains(active)) return;
    const field = lastFieldRef.current;
    if (fromKeyboard && field?.isConnected === true && !field.hasAttribute('disabled') && !field.closest('[inert]')) {
      field.focus({ preventScroll: true });
      return;
    }
    const heading = screenRef.current?.querySelector('h1');
    heading?.setAttribute('tabindex', '-1');
    heading?.focus({ preventScroll: true });
  };

  // Reload, closing the tab and leaving the site would drop the edits; in-app navigation is
  // caught by the blocker below.
  React.useEffect(() => {
    if (!isDirty) return;
    const warn = (event: BeforeUnloadEvent): void => {
      event.preventDefault();
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [isDirty]);

  // A hash or search change within /settings moves between sections and never asks.
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      isDirty &&
      currentLocation.pathname !== nextLocation.pathname &&
      // A lapsed session ends here and must never wait on a prompt; a sign-out asks before it starts.
      nextLocation.pathname !== '/login',
  );

  // The sign-out the person asked for, held until they choose.
  const [heldSignOut, setHeldSignOut] = React.useState<(() => void) | null>(null);
  useSignOutGuard(isDirty, (proceed) => setHeldSignOut(() => proceed));
  const leaving: LeaveReason | null = heldSignOut !== null ? 'sign-out' : blocker.state === 'blocked' ? 'navigate' : null;
  // Kept after the dialog closes, so its words do not change while it fades out.
  const [lastLeaving, setLastLeaving] = React.useState<LeaveReason>('navigate');
  if (leaving !== null && leaving !== lastLeaving) setLastLeaving(leaving);

  const missingKey = providerMissingKey(draft);

  /** Apply wire-string changes (as the provider switch builds them) to the draft at once. */
  const handleChangeMany = (changes: Record<string, string>): void => {
    const typed: SettingsDraft = {};
    for (const [key, raw] of Object.entries(changes)) {
      const field = fieldByKey(key);
      if (field) typed[key] = parseValue(field, raw);
    }
    setValues(typed);
  };

  const handleChange = (key: string, value: ConfigValue | null): void => {
    // `null` is an untouched secret: restore the baseline (the server mask) so the key counts as
    // unchanged. The baseline is undefined for a key the server never sent, hence the ''.
    const base = baseline[key];
    const step = STEP_BY_PROVIDER_KEY[key];
    // A step's provider brings its models and effort along: the old provider's would not run.
    if (step !== undefined && typeof value === 'string') {
      // Without the catalogue the new provider's models are unknown, so the switch waits.
      if (catalogue === undefined) return;
      const current: Record<string, string> = {};
      for (const [k, v] of Object.entries(draft)) current[k] = serialiseValue(v);
      if (value === 'openai' || value === 'anthropic' || value === 'ollama') {
        handleChangeMany(applyStepProvider(current, step, value, catalogue));
        return;
      }
    }
    setValue(key, value === null ? (base ?? '') : value);
  };

  const handleSave = (): void => {
    if (!isDirty) return;
    const changes: Record<string, string> = {};
    for (const [key, value] of Object.entries(changedValues())) {
      changes[key] = serialiseValue(value);
    }
    // An unset judge follows the planner's provider on the server, so a planner change would
    // move it unseen; pin the judge to what the screen shows.
    if ('SEARCH_PLANNER_PROVIDER' in changes && unsetKeys.has('SEARCH_JUDGE_PROVIDER')) {
      for (const key of JUDGE_KEYS) {
        const value = draft[key];
        if (!(key in changes) && unsetKeys.has(key) && value !== undefined) {
          changes[key] = serialiseValue(value);
        }
      }
    }
    const fromKeyboard = keyboardRef.current;
    setSaveError(null);
    setSavedNotice(false);
    setReindexNotice(false);
    save.mutate(
      { changes },
      {
        onSuccess: (data) => {
          const secrets = Object.entries(changes).filter(([key]) => fieldByKey(key)?.secret === true);
          if (secrets.length > 0) setSavedSecrets((prev) => ({ ...prev, ...Object.fromEntries(secrets) }));
          if (data.reindex_triggered) {
            setReindexNotice(true);
          } else {
            setSavedNotice(true);
          }
          restoreFocus(fromKeyboard);
        },
        onError: (error) => {
          setSaveError(errorDetail(error, 'Could not save the settings. Try again.'));
        },
      },
    );
  };

  // The sections only exist once the data has loaded, so the browser's own jump to the
  // landing hash finds nothing; do it once they have rendered, clear of the top bar.
  const landingHash = useLocation().hash.slice(1);
  React.useEffect(() => {
    const el = landingHash === '' ? null : document.getElementById(landingHash);
    if (el === null) return;
    const margin = parseFloat(getComputedStyle(el).scrollMarginTop);
    window.scrollTo({
      top: el.getBoundingClientRect().top + window.scrollY - (Number.isFinite(margin) ? margin : 0),
      behavior: 'instant',
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <>
      <div ref={screenRef} className={styles['screen']}>
        <div className={styles['first']}>
          <AdminNav />
        </div>
        {/* Before the title so it lines up with the admin links in the wide layout. */}
        <SectionIndex sections={SETTINGS_SECTIONS} />
        <PageHeader title={TITLE} description={LEDE} className={styles['first']} />
        <ReadinessChecklist />
        {SETTINGS_SECTIONS.map((section) =>
          section.id === 'connections' ? (
            <ConnectionsPanel
              key={section.id}
              section={section}
              values={draft}
              onChange={handleChange}
              onChangeMany={handleChangeMany}
              reindexKeys={reindexKeys}
              defaultKeys={defaultKeys}
              savedSecrets={savedSecrets}
            />
          ) : (
            <SettingsSection
              key={section.id}
              section={section}
              values={draft}
              reindexKeys={reindexKeys}
              defaultKeys={defaultKeys}
              onChange={handleChange}
              {...(catalogue !== undefined ? { catalogue } : {})}
              catalogueFailed={catalogueQuery.isError}
            />
          ),
        )}
      </div>
      <div ref={barRef} className={styles['bar-slot']}>
        <SaveBar
          dirtyCount={changedKeys.length}
          changedKeys={changedKeys}
          isPending={save.isPending}
          onDiscard={discard}
          onSave={handleSave}
          reindexPending={changedKeys.some((k) => reindexKeys.has(k))}
          missingKey={
            missingKey === undefined
              ? undefined
              : { provider: missingKey.name, onFix: () => focusSetting(missingKey.key) }
          }
        />
      </div>
      <LeaveSettingsModal
        isOpen={leaving !== null}
        reason={leaving ?? lastLeaving}
        onStay={() => {
          setHeldSignOut(null);
          if (blocker.state === 'blocked') blocker.reset();
        }}
        onLeave={() => {
          if (heldSignOut !== null) {
            setHeldSignOut(null);
            heldSignOut();
          } else if (blocker.state === 'blocked') {
            blocker.proceed();
          }
        }}
      />
      {saveError !== null && (
        <Toast message={saveError} variant="error" onDismiss={() => setSaveError(null)} />
      )}
      {savedNotice && (
        <Toast
          message="Settings saved."
          variant="info"
          onDismiss={() => setSavedNotice(false)}
          dismissAfterMs={4000}
        />
      )}
      {reindexNotice && (
        <Toast
          message="Settings saved. Re-indexing every document; search draws on the documents done so far until it finishes."
          variant="info"
          onDismiss={() => setReindexNotice(false)}
          dismissAfterMs={8000}
        />
      )}
    </>
  );
}

/**
 * The Settings screen: every configuration value, editable in-app. Save sends only the changed
 * keys, each serialised back to a string.
 */
export function SettingsScreen(): React.ReactElement {
  const query = useSettings();

  if (query.data === undefined) {
    return (
      <div className={styles['screen']}>
        <AdminNav />
        <PageHeader title={TITLE} description={LEDE} />
        {query.isError ? (
          <ErrorState
            message="Could not load settings."
            detail={errorDetail(query.error, 'The server did not answer.')}
            onRetry={() => void query.refetch()}
            retrying={query.isFetching}
            className={styles['state']}
          />
        ) : (
          <LoadingState label="Loading settings…" className={styles['state']} />
        )}
      </div>
    );
  }

  return <SettingsContent items={query.data.settings} />;
}
