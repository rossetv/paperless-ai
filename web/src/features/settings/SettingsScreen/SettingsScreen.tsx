import React from 'react';
import { useBlocker, useLocation, useNavigate } from 'react-router-dom';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { SettingsAlert } from '../SettingsAlert/SettingsAlert';
import { Toast } from '../../../components/patterns/Toast/Toast';
import { SettingsFrame } from '../../shell/SettingsFrame/SettingsFrame';
import { SETTINGS_ROOT } from '../../shell/settingsNav';
import { useProviderCatalogue, useSettings, useUpdateSettings } from '../../../api/hooks';
import { errorDetail } from '../../../api/client';
import type { SettingItem } from '../../../api/types';
import { usePhoneViewport } from '../../../hooks/usePhoneViewport';
import type { ConfigValue, SettingsDraft } from '../fieldModel';
import { HIDDEN_KEYS, SETTINGS_PAGES, fieldByKey, pageKeys, parseKey, parseValue, serialiseValue } from '../fieldModel';
import { useUnsavedSettings } from '../useUnsavedSettings';
import { isConfigured, servicesOf, useConnectionStatus } from '../useConnectionStatus';
import type { Service } from '../useConnectionStatus';
import { missingCredential, providersInUse } from '../aiSummary';
import { PROVIDER_NAMES } from '../providerSwitch';
import { AiPage } from '../AiPage/AiPage';
import { FieldPage } from '../FieldPage/FieldPage';
import { Overview, SettingsList } from '../Overview/Overview';
import { LeaveSettingsModal } from '../LeaveSettingsModal/LeaveSettingsModal';
import type { LeaveReason } from '../LeaveSettingsModal/LeaveSettingsModal';
import { SaveBar } from '../SaveBar/SaveBar';
import { useSignOutGuard } from '../signOutGuard';
import type { PageProps } from '../pageProps';
import styles from './SettingsScreen.module.css';

/** The pages that edit settings. They share one set of unsaved edits, so moving between them keeps them. */
export const FIELD_PATHS: ReadonlySet<string> = new Set([SETTINGS_ROOT, ...SETTINGS_PAGES.map((page) => page.path)]);

/** The heading shown while settings load: the page's own. */
function titleOf(pathname: string, phone: boolean): string {
  const page = SETTINGS_PAGES.find((candidate) => candidate.path === pathname);
  if (page !== undefined) return page.title;
  return phone ? 'Settings' : 'Overview';
}

const SERVICE_NAMES: Record<Service, string> = { paperless: 'Paperless', ...PROVIDER_NAMES };

/** The setting that, when empty, uses another one's value. */
const FALLBACK_KEY = 'PAPERLESS_PUBLIC_URL';

/**
 * Parse the server's `SettingItem[]` into the typed draft the pages edit.
 *
 * A null `value` (key on its coded default) falls back to `default_value`, so the control shows
 * a real value rather than its empty state. Keys the model does not know are skipped.
 */
function toDraft(items: SettingItem[]): SettingsDraft {
  const draft: SettingsDraft = {};
  for (const item of items) {
    // Its default is only the Paperless address it falls back to: shown as a placeholder, never as a value.
    const raw = item.value ?? (item.key === FALLBACK_KEY ? null : item.default_value) ?? null;
    const value = parseKey(item.key, raw);
    if (value !== undefined) draft[item.key] = value;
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

/**
 * Every settings page once settings have loaded. Split out so `useUnsavedSettings` only ever
 * mounts with a real baseline, never a placeholder, which keeps dirty-tracking honest.
 */
function SettingsContent({ items }: { items: SettingItem[] }): React.ReactElement {
  const baseline = React.useMemo(() => toDraft(items), [items]);
  const reindexKeys = React.useMemo(() => reindexKeySet(items), [items]);
  const unsetKeys = React.useMemo(() => unsetKeySet(items), [items]);
  const { draft, setValue, setValues, changedKeys, isDirty: draftDirty, changedValues, discard, settle } =
    useUnsavedSettings(baseline);
  // Numbers typed out of range, by key. They never reach the draft, yet they are unsaved work:
  // leaving asks, and Save waits until each is put right.
  const [rejected, setRejected] = React.useState<Readonly<Record<string, string>>>({});
  const rejectedKeys = Object.keys(rejected);
  // Model ids still being typed, by their box's id, each for its setting: not yet in the draft,
  // yet unsaved work. Save and Discard take them in first.
  const [held, setHeld] = React.useState<Readonly<Record<string, string>>>({});
  const isDirty = draftDirty || rejectedKeys.length > 0 || Object.keys(held).length > 0;
  const defaultKeys = React.useMemo(() => defaultKeySet(items, draft, baseline), [items, draft, baseline]);
  const catalogueQuery = useProviderCatalogue();
  const save = useUpdateSettings();
  const location = useLocation();
  const navigate = useNavigate();
  const phone = usePhoneViewport();
  // What a save did, in one toast. A re-index-forcing save (embedding model / chunking) says the
  // whole library is being re-embedded. When a connection the save changed does not answer, an
  // alert in the page says both, and the toast goes.
  // `ms` is how long it stays; without one it stays until dismissed.
  const [notice, setNotice] = React.useState<{ id: number; message: string; ms: number } | null>(null);
  const [connectionAlert, setConnectionAlert] = React.useState<string | null>(null);
  const noticeId = React.useRef(0);
  const [saveError, setSaveError] = React.useState<string | null>(null);
  // The server sends a saved secret back masked; the connection checks need to know what it holds.
  const [savedSecrets, setSavedSecrets] = React.useState<Record<string, string>>({});
  // Paperless and each provider something runs on are checked once, for every page to show.
  const [checked] = React.useState<Service[]>(() => ['paperless', ...providersInUse(baseline)]);
  const connections = useConnectionStatus(draft, savedSecrets, checked);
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

  // The bar rises over the foot of the window, and on a phone that is where the field being typed
  // in often is: lift the field, and the range line under a number box, clear of it.
  const rejectedList = rejectedKeys.join();
  React.useEffect(() => {
    if (!isDirty) return;
    const active = document.activeElement;
    if (!(active instanceof HTMLElement) || screenRef.current?.contains(active) !== true) return;
    const note = document.getElementById(active.getAttribute('aria-describedby') ?? '');
    const target = note ?? active;
    // jsdom has no scrollIntoView.
    if (typeof target.scrollIntoView === 'function') target.scrollIntoView({ block: 'nearest' });
  }, [isDirty, rejectedList]);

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

  // Moving between the settings pages keeps the edits, so never asks.
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      isDirty &&
      currentLocation.pathname !== nextLocation.pathname &&
      !(FIELD_PATHS.has(currentLocation.pathname) && FIELD_PATHS.has(nextLocation.pathname)) &&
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

  const missing = missingCredential(draft);

  /** Apply wire-string changes (as the provider switch builds them) to the draft at once. */
  const handleChangeMany = (changes: Record<string, string>): void => {
    const typed: SettingsDraft = {};
    for (const [key, raw] of Object.entries(changes)) {
      const value = parseKey(key, raw);
      if (value !== undefined) typed[key] = value;
    }
    setValues(typed);
  };

  const handleChange = (key: string, value: ConfigValue | null): void => {
    // `null` is an untouched secret: restore the baseline (the server mask) so the key counts as
    // unchanged. The baseline is undefined for a key the server never sent, hence the ''.
    setValue(key, value === null ? (baseline[key] ?? '') : value);
  };

  const handleReject = (key: string, text: string | null): void => {
    setRejected(({ [key]: _, ...rest }) => (text === null ? rest : { ...rest, [key]: text }));
  };

  /** Takes the person to the first number out of range, on whichever page it is. */
  const showRejected = (): void => {
    const key = rejectedKeys[0];
    const home = SETTINGS_PAGES.find((candidate) => key !== undefined && pageKeys(candidate).includes(key));
    if (key === undefined || home === undefined) return;
    navigate(`${home.path}#setting-${key}`, { replace: location.pathname === home.path });
  };

  const handleHold = (id: string, key: string, holding: boolean): void => {
    setHeld(({ [id]: _, ...rest }) => (holding ? { ...rest, [id]: key } : rest));
  };

  /**
   * Hands a model id still being typed to the draft, as leaving its box does; a phone's browser
   * may leave the focus in the box when Save is tapped. True when there was one.
   */
  const releaseHeld = (): boolean => {
    const active = document.activeElement;
    if (Object.keys(held).length === 0 || !(active instanceof HTMLElement) || screenRef.current?.contains(active) !== true) {
      return false;
    }
    active.blur();
    return true;
  };

  const handleDiscard = (): void => {
    releaseHeld();
    discard();
    setRejected({});
  };

  // A save asked for while an id was being typed goes out once the draft has it, from the
  // render that has it.
  const [saveQueued, setSaveQueued] = React.useState(false);
  const saveLatest = React.useRef<() => void>(() => undefined);
  React.useEffect(() => {
    if (!saveQueued) return;
    setSaveQueued(false);
    saveLatest.current();
  }, [saveQueued]);

  const handleSave = (): void => {
    if (releaseHeld()) setSaveQueued(true);
    else saveDraft();
  };

  const saveDraft = (): void => {
    if (!isDirty) return;
    // A number out of range is not in the draft: saving now would quietly drop it.
    if (rejectedKeys.length > 0) {
      showRejected();
      return;
    }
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
    setNotice(null);
    setConnectionAlert(null);
    // The connections this save changed, tested with what was saved.
    const retest = servicesOf(Object.keys(changes), providersInUse(draft)).filter((service) => isConfigured(service, draft));
    save.mutate(
      { changes },
      {
        onSuccess: (data) => {
          const secrets = Object.entries(changes).filter(([key]) => fieldByKey(key)?.secret === true);
          if (secrets.length > 0) {
            setSavedSecrets((prev) => ({ ...prev, ...Object.fromEntries(secrets) }));
            // The server answers a saved secret with the same mask, so a re-typed one would stay changed.
            settle(secrets.map(([key]) => key));
          }
          const message = data.reindex_triggered
            ? 'Settings saved. Re-indexing every document; search draws on the documents done so far until it finishes.'
            : 'Settings saved.';
          const id = ++noticeId.current;
          setNotice({ id, message, ms: data.reindex_triggered ? 8000 : 4000 });
          restoreFocus(fromKeyboard);
          void Promise.all(retest.map((service) => connections.test(service).then((status) => ({ service, status })))).then(
            (verdicts) => {
              const problems = verdicts.flatMap(({ service, status }) => {
                if (status?.tone !== 'err') return [];
                const name = SERVICE_NAMES[service];
                return [status.label.includes(name) ? status.label : `${name}: ${status.label}`];
              });
              if (problems.length === 0) return;
              // Only while no later save has spoken.
              if (noticeId.current !== id) return;
              // The alert says the save went through, so the toast goes at once: even fading out,
              // it would cover the alert's end.
              setConnectionAlert(`${message} ${problems.join(' ')}`);
              setNotice(null);
            },
          );
        },
        onError: (error) => {
          setSaveError(errorDetail(error, 'Could not save the settings. Try again.'));
        },
      },
    );
  };

  saveLatest.current = saveDraft;

  const pageProps: PageProps = {
    values: draft,
    saved: baseline,
    onChange: handleChange,
    onChangeMany: handleChangeMany,
    rejected,
    onReject: handleReject,
    onHold: handleHold,
    reindexKeys,
    defaultKeys,
    unsetKeys,
    catalogue: catalogueQuery.data,
    catalogueFailed: catalogueQuery.isError,
    connections,
    alert:
      connectionAlert === null ? null : (
        <SettingsAlert message={connectionAlert} onDismiss={() => setConnectionAlert(null)} />
      ),
  };

  const page = SETTINGS_PAGES.find((candidate) => candidate.path === location.pathname);
  const body =
    page === undefined ? (
      phone ? (
        <SettingsList {...pageProps} />
      ) : (
        <Overview {...pageProps} />
      )
    ) : page.id === 'ai' ? (
      <AiPage {...pageProps} />
    ) : (
      <FieldPage page={page} {...pageProps} />
    );

  // The LLM_PROVIDER the switch writes follows the jobs; it is counted only when nothing else changed.
  const shownChanges = changedKeys.filter((key) => !HIDDEN_KEYS.has(key));
  const outOfRange =
    rejectedKeys.length === 0
      ? undefined
      : {
          // Short enough for a phone's bar; Fix number shows which.
          message: rejectedKeys.length === 1 ? 'Number out of range' : `${rejectedKeys.length} numbers out of range`,
          action: 'Fix number',
          onFix: showRejected,
        };

  return (
    <>
      <SettingsFrame>
        <div ref={screenRef} className={styles['screen']}>
          {body}
        </div>
      </SettingsFrame>
      <div ref={barRef} className={styles['bar-slot']}>
        <SaveBar
          dirtyCount={
            (shownChanges.length > 0 ? shownChanges.length : changedKeys.length) +
            rejectedKeys.length +
            new Set(Object.values(held).filter((key) => !changedKeys.includes(key))).size
          }
          changedKeys={changedKeys}
          isPending={save.isPending}
          onDiscard={handleDiscard}
          onSave={handleSave}
          reindexPending={changedKeys.some((k) => reindexKeys.has(k))}
          blocked={
            outOfRange ??
            (missing === undefined
              ? undefined
              : {
                  message: `${PROVIDER_NAMES[missing.provider]} ${missing.need}`,
                  action: missing.action,
                  onFix: () =>
                    navigate(`/settings/ai#key-${missing.provider}`, {
                      replace: location.pathname === '/settings/ai',
                    }),
                })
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
      {notice !== null && (
        <Toast
          key={notice.id}
          message={notice.message}
          variant="info"
          onDismiss={() => setNotice(null)}
          dismissAfterMs={notice.ms}
        />
      )}
    </>
  );
}

/**
 * Settings, editable in-app: an overview at `/settings` (the list of places, on a phone) and a
 * page for each part. Every page shares one set of unsaved edits and one save bar; Save sends
 * only the changed keys, each serialised back to a string.
 */
export function SettingsScreen(): React.ReactElement {
  const query = useSettings();
  const { pathname } = useLocation();
  const phone = usePhoneViewport();

  if (query.data === undefined) {
    return (
      <SettingsFrame>
        <div className={styles['screen']}>
          <PageHeader title={titleOf(pathname, phone)} />
          {query.isError ? (
            <ErrorState
              message="Could not load settings."
              onRetry={() => void query.refetch()}
              retrying={query.isFetching}
              className={styles['state']}
            />
          ) : (
            <LoadingState label="Loading settings…" className={styles['state']} />
          )}
        </div>
      </SettingsFrame>
    );
  }

  return <SettingsContent items={query.data.settings} />;
}
