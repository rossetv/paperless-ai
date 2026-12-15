/**
 * The connections, in two views. The Connections page holds what each one needs to work:
 * Paperless's address and token, the AI provider with its answer model and key, and whether each
 * answers, with its own Test. Advanced holds the rest of each connection, with every AI service
 * in a card of its own.
 *
 * A secret equal to the server mask ('********') has not been replaced by the user: it
 * counts as configured, but the probe omits it so the backend tests its stored value.
 */

import React from 'react';
import type { LlmProvider } from '../../../api/types';
import type {
  ConfigValue,
  SettingsDraft,
  SettingsField,
  SettingsSection as SectionModel,
} from '../fieldModel/types';
import { AiProviderCard } from '../AiProviderCard/AiProviderCard';
import { StatusRow } from '../StatusRow/StatusRow';
import type { StatusTone } from '../StatusRow/StatusRow';
import { FieldRow, SectionFrame } from '../SettingsSection/SettingsSection';
import { STEPS, describeSetup } from '../providerSwitch';
import { fieldByKey } from '../fieldModel';
import { SettingsGroup } from '../SettingsGroup/SettingsGroup';
import { errorDetail } from '../../../api/client';
import { useProviderCatalogue, useSettings, useTestConnection } from '../../../api/hooks/settings';
import { SECRET_MASK } from '../../../api/types/settings';
import { prefersReducedMotion } from '../../../lib/motion';

export interface ConnectionsPanelProps {
  /** `main` is the Connections page; `detail` the rest of each connection, under Advanced. */
  view?: 'main' | 'detail';
  section: SectionModel;
  values: SettingsDraft;
  /** Same contract as SettingsSection. */
  onChange: (key: string, value: ConfigValue | null) => void;
  /** Applies several changes at once, each serialised as the save payload would be. */
  onChangeMany: (changes: Record<string, string>) => void;
  /** Keys that require a full re-index on change. */
  reindexKeys: ReadonlySet<string>;
  /** Keys currently on their coded default. */
  defaultKeys: ReadonlySet<string>;
  /** Each secret saved in this visit, by key: what the server's mask now stands for. */
  savedSecrets?: Readonly<Record<string, string>>;
}

type ServiceName = 'paperless' | 'openai' | 'anthropic' | 'ollama';

interface ServiceStatus {
  tone: StatusTone;
  label: string;
}

/** A card's status for one set of its field values, and the test run that set it. */
interface Verdict {
  status: ServiceStatus;
  run: number;
}

/** A card's verdicts by the field values they were found for. */
type Verdicts = Partial<Record<string, Verdict>>;

/** Each connection card, in display order. */
interface CardDef {
  service: ServiceName;
  /** Field-model group id holding this service's fields. */
  groupId: string;
}

const SERVICES: readonly ServiceName[] = ['paperless', 'openai', 'anthropic', 'ollama'];

const EMBEDDINGS_HINT = 'Search indexing runs on OpenAI, so it needs this key even when answers come from another provider.';

const SERVICE_NAMES: Record<ServiceName, string> = {
  paperless: 'Paperless',
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  ollama: 'Ollama',
};

/** What each AI provider needs on the Connections page: its key, or Ollama's address. */
const CREDENTIAL_KEYS: Record<LlmProvider, string> = {
  openai: 'OPENAI_API_KEY',
  anthropic: 'ANTHROPIC_API_KEY',
  ollama: 'OLLAMA_BASE_URL',
};

/** The Connections page's Paperless rows; the rest of the card is under Advanced. */
const PAPERLESS_MAIN_KEYS: ReadonlySet<string> = new Set(['PAPERLESS_URL', 'PAPERLESS_TOKEN']);

const CARD_DEFS: readonly CardDef[] = [
  { service: 'paperless', groupId: 'paperless' },
  { service: 'openai', groupId: 'openai' },
  { service: 'anthropic', groupId: 'anthropic' },
  { service: 'ollama', groupId: 'ollama' },
];

const UNTESTED: ServiceStatus = { tone: 'untested', label: 'Not tested yet' };
const NOT_USED: ServiceStatus = { tone: 'off', label: 'Not used' };
const NOT_CONFIGURED: Record<ServiceName, ServiceStatus> = {
  paperless: { tone: 'off', label: 'No address yet' },
  openai: { tone: 'off', label: 'No API key yet' },
  anthropic: { tone: 'off', label: 'No API key yet' },
  ollama: { tone: 'off', label: 'No address yet' },
};


/**
 * Each set of field values keeps its own verdict, so an edit reads untested until it is tested,
 * and undoing it (Cancel, Discard) brings back the stored value's verdict even after the edit
 * was tested. An untested card whose credential has been cleared says so rather than "Untested".
 */
function shownStatus(
  service: ServiceName,
  verdicts: Verdicts | undefined,
  fields: string,
  values: SettingsDraft,
): ServiceStatus {
  if (!isConfigured(service, values)) return unusedStatus(service, values);
  const status = verdicts?.[fields]?.status;
  // A mount-time "off" verdict is stale once the form makes the service live.
  return status === undefined || status.tone === 'off' ? UNTESTED : status;
}

/** Ollama's address always has a default, so it matters only while some step runs on it. */
function ollamaUsed(values: SettingsDraft): boolean {
  const setup = describeSetup(toStrings(values));
  const steps = setup.kind === 'single' ? [setup.provider] : Object.values(setup.byStep);
  return setup.embeddings === 'ollama' || steps.includes('ollama');
}

/** Why an unconfigured service is off: no step uses it, or it lacks what it needs. */
function unusedStatus(service: ServiceName, values: SettingsDraft): ServiceStatus {
  return service === 'ollama' && stringValue(values, 'OLLAMA_BASE_URL').trim().length > 0
    ? NOT_USED
    : NOT_CONFIGURED[service];
}

/** The providers the AI steps run on, in step order; embeddings are left to Advanced. */
function stepProviders(values: SettingsDraft): LlmProvider[] {
  const setup = describeSetup(toStrings(values));
  if (setup.kind === 'single') return [setup.provider];
  return [...new Set(STEPS.map((step) => setup.byStep[step]))];
}

/** The services a view shows a status for, which it tests when it opens. */
function shownServices(view: 'main' | 'detail', values: SettingsDraft): ServiceName[] {
  return view === 'main' ? ['paperless', ...stepProviders(values)] : ['openai', 'anthropic', 'ollama'];
}

/** A field as the Connections page shows it: its own short label, in plain type, and no hint. */
function onMain(key: string, label: string): SettingsField | undefined {
  const field = fieldByKey(key);
  if (field === undefined) return undefined;
  const control = field.control.kind === 'text' ? { ...field.control, mono: false } : field.control;
  return { ...field, label, hint: '', control };
}

function isMasked(v: string): boolean {
  return v === SECRET_MASK;
}

function stringValue(values: SettingsDraft, key: string): string {
  const value = values[key];
  return typeof value === 'string' ? value : '';
}

/** The draft as the strings the provider switch compares against; a list is comma-joined. */
function toStrings(values: SettingsDraft): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(values)) {
    out[key] = Array.isArray(value) ? value.join(',') : String(value);
  }
  return out;
}

/** The OpenAI key says it still serves embeddings once the AI steps move elsewhere. */
function withConnectionHints(field: SettingsField, values: SettingsDraft): SettingsField {
  if (field.key !== 'OPENAI_API_KEY') return field;
  // Embeddings are independent of the chat provider and default to OpenAI.
  const embeddings = stringValue(values, 'EMBEDDING_PROVIDER') || 'openai';
  if (embeddings !== 'openai') return field;
  return { ...field, hint: `${field.hint} ${EMBEDDINGS_HINT}` };
}

function isConfigured(service: ServiceName, values: SettingsDraft): boolean {
  switch (service) {
    case 'paperless': {
      const url = values['PAPERLESS_URL'];
      return typeof url === 'string' && url.trim().length > 0;
    }
    case 'openai':
      // Masked value (still the server mask) counts as configured.
      return stringValue(values, 'OPENAI_API_KEY').trim().length > 0;
    case 'anthropic':
      return stringValue(values, 'ANTHROPIC_API_KEY').trim().length > 0;
    case 'ollama': {
      return stringValue(values, 'OLLAMA_BASE_URL').trim().length > 0 && ollamaUsed(values);
    }
  }
}

/**
 * Auto-tests each configured service on mount, staggered by 200ms; unconfigured
 * services show "Not configured" without probing.
 */
export function ConnectionsPanel({
  view = 'main',
  section,
  values,
  onChange,
  onChangeMany,
  reindexKeys,
  defaultKeys,
  savedSecrets = {},
}: ConnectionsPanelProps): React.ReactElement {
  const testMutation = useTestConnection();
  const settingsQuery = useSettings();
  const catalogueQuery = useProviderCatalogue();

  const savedItems = settingsQuery.data?.settings;
  const saved = React.useMemo(
    () =>
      savedItems === undefined
        ? undefined
        : Object.fromEntries(savedItems.map((item) => [item.key, item.value ?? item.default_value ?? ''])),
    [savedItems],
  );

  const groupById = React.useMemo(() => {
    const map: Record<string, typeof section.groups[0]> = {};
    for (const group of section.groups) {
      map[group.id] = group;
    }
    return map;
  }, [section]);

  const cardFields = (service: ServiceName): string => {
    const groupId = CARD_DEFS.find((def) => def.service === service)?.groupId;
    const fields = (groupId === undefined ? undefined : groupById[groupId]?.fields) ?? [];
    // A saved secret comes back masked; read as what was saved, a key tested and then saved keeps its verdict.
    return JSON.stringify(
      fields.map((field) => {
        const value = values[field.key] ?? null;
        return value === SECRET_MASK ? (savedSecrets[field.key] ?? value) : value;
      }),
    );
  };

  const [verdicts, setVerdicts] = React.useState<Partial<Record<ServiceName, Verdicts>>>({});

  const setStatus = (service: ServiceName, status: ServiceStatus, fields: string, run = 0): void => {
    setVerdicts((prev) => ({ ...prev, [service]: { ...prev[service], [fields]: { status, run } } }));
  };

  /** Settles a test's result, unless a newer test of the same values has started since. */
  const settleStatus = (service: ServiceName, status: ServiceStatus, fields: string, run: number): void => {
    setVerdicts((prev) =>
      prev[service]?.[fields]?.run === run
        ? { ...prev, [service]: { ...prev[service], [fields]: { status, run } } }
        : prev,
    );
  };

  // Bumped by each test, so an older test still running cannot overwrite a newer one's verdict.
  const probeRuns = React.useRef<Record<ServiceName, number>>({
    paperless: 0,
    openai: 0,
    anthropic: 0,
    ollama: 0,
  });

  const buildProbeBody = (service: ServiceName) => {
    const paperlessUrl = typeof values['PAPERLESS_URL'] === 'string' ? values['PAPERLESS_URL'] : '';
    const paperlessToken = typeof values['PAPERLESS_TOKEN'] === 'string' ? values['PAPERLESS_TOKEN'] : '';
    const openaiKey = stringValue(values, 'OPENAI_API_KEY');
    const anthropicKey = stringValue(values, 'ANTHROPIC_API_KEY');
    const ollamaUrl = typeof values['OLLAMA_BASE_URL'] === 'string' ? values['OLLAMA_BASE_URL'] : '';
    // The unsaved plaintext-HTTP toggle, so Test judges the URL as Save would.
    const allowInsecure = values['ALLOW_INSECURE_HTTP'];
    const insecureField = typeof allowInsecure === 'boolean' ? { allow_insecure_http: allowInsecure } : {};

    switch (service) {
      case 'paperless':
        return {
          service: 'paperless' as const,
          // The base fields are always sent for backwards compatibility.
          paperless_url: paperlessUrl,
          // Masked token: send empty so the server uses its stored secret.
          paperless_token: isMasked(paperlessToken) ? '' : paperlessToken,
          ...insecureField,
        };
      case 'openai':
        return {
          service: 'openai' as const,
          paperless_url: '',
          paperless_token: '',
          ...(!isMasked(openaiKey) && openaiKey.length > 0 ? { openai_api_key: openaiKey } : {}),
        };
      case 'anthropic':
        return {
          service: 'anthropic' as const,
          paperless_url: '',
          paperless_token: '',
          ...(!isMasked(anthropicKey) && anthropicKey.length > 0 ? { anthropic_api_key: anthropicKey } : {}),
        };
      case 'ollama':
        return {
          service: 'ollama' as const,
          paperless_url: '',
          paperless_token: '',
          ollama_base_url: ollamaUrl,
          ...insecureField,
        };
    }
  };

  const probeService = React.useCallback(async (service: ServiceName): Promise<void> => {
    const fields = cardFields(service);
    if (!isConfigured(service, values)) {
      setStatus(service, unusedStatus(service, values), fields);
      return;
    }
    const run = ++probeRuns.current[service];
    const settle = (status: ServiceStatus): void => {
      settleStatus(service, status, fields, run);
    };
    setStatus(service, { tone: 'testing', label: 'Testing…' }, fields, run);
    try {
      const body = buildProbeBody(service);
      const result = await testMutation.mutateAsync(body);
      if (result.ok) {
        const count = result.document_count;
        const label =
          service === 'paperless' && count != null
            ? `Connected · ${count.toLocaleString()} ${count === 1 ? 'document' : 'documents'}`
            : 'Connected';
        settle({ tone: 'ok', label });
      } else {
        settle({ tone: 'err', label: result.detail ?? 'Error' });
      }
    } catch (e) {
      settle({ tone: 'err', label: errorDetail(e, 'Error') });
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [values]);

  React.useEffect(() => {
    const timers: ReturnType<typeof setTimeout>[] = [];

    const shown = shownServices(view, values);
    SERVICES.filter((service) => shown.includes(service)).forEach((service, index) => {
      if (!isConfigured(service, values)) {
        setStatus(service, unusedStatus(service, values), cardFields(service));
        return;
      }
      const timer = setTimeout(() => {
        void probeService(service);
      }, index * 200);
      timers.push(timer);
    });

    return () => {
      for (const timer of timers) clearTimeout(timer);
    };
  // Mount only.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const rowProps = { values, reindexKeys, defaultKeys, onChange };

  const statusRow = (service: ServiceName, label = 'Status'): React.ReactNode => (
    <StatusRow
      key={`${service}-status`}
      name={SERVICE_NAMES[service]}
      label={label}
      status={shownStatus(service, verdicts[service], cardFields(service), values)}
      onTest={() => {
        void probeService(service);
      }}
    />
  );

  if (view === 'detail') {
    return (
      <SectionFrame id={section.id} title={section.title} subtitle={section.subtitle}>
        {CARD_DEFS.map((def) => {
          const group = groupById[def.groupId];
          if (group === undefined) return null;
          const fields =
            def.service === 'paperless' ? group.fields.filter((field) => !PAPERLESS_MAIN_KEYS.has(field.key)) : group.fields;
          return (
            <SettingsGroup key={def.service} title={group.title} subtitle={group.subtitle}>
              {fields.map((field) => (
                <FieldRow key={field.key} field={withConnectionHints(field, values)} {...rowProps} />
              ))}
              {def.service !== 'paperless' && statusRow(def.service)}
            </SettingsGroup>
          );
        })}
      </SectionFrame>
    );
  }

  // The essentials carry no Default mark: whether a key or model is the shipped one says nothing here.
  const mainProps = { values, reindexKeys, onChange };
  const address = onMain('PAPERLESS_URL', 'Address');
  const token = onMain('PAPERLESS_TOKEN', 'API token');
  const answerModel = onMain('SEARCH_ANSWER_MODEL', 'Answer model');
  const providers = stepProviders(values);
  const several = providers.length > 1;

  return (
    <>
      <SettingsGroup title="Paperless">
        {address !== undefined && <FieldRow field={address} {...mainProps} />}
        {token !== undefined && <FieldRow field={token} {...mainProps} />}
        {statusRow('paperless')}
      </SettingsGroup>
      <AiProviderCard
        values={toStrings(values)}
        saved={saved}
        catalogue={catalogueQuery.data}
        catalogueFailed={catalogueQuery.isError}
        ollamaAvailable={stringValue(values, 'OLLAMA_BASE_URL').trim().length > 0}
        onChangeMany={onChangeMany}
        onAddAnthropicKey={() => focusSetting('ANTHROPIC_API_KEY')}
      >
        {answerModel !== undefined && (
          <FieldRow
            field={answerModel}
            {...mainProps}
            catalogue={catalogueQuery.data}
            catalogueFailed={catalogueQuery.isError}
          />
        )}
        {providers.map((provider) => {
          const name = SERVICE_NAMES[provider];
          const credential = provider === 'ollama' ? 'address' : 'API key';
          const label = several ? `${name} ${credential}` : credential === 'address' ? 'Address' : credential;
          const field = onMain(CREDENTIAL_KEYS[provider], label);
          return (
            <React.Fragment key={provider}>
              {field !== undefined && <FieldRow field={field} {...mainProps} />}
              {statusRow(provider, several ? `${name} status` : 'Status')}
            </React.Fragment>
          );
        })}
      </AiProviderCard>
    </>
  );
}

/** Bring a setting's control into view and put focus in it. */
export function focusSetting(key: string): void {
  const el = document.getElementById(`setting-${key}`);
  if (el === null) return;
  el.focus({ preventScroll: true });
  // jsdom has no scrollIntoView.
  if (typeof el.scrollIntoView === 'function') {
    el.scrollIntoView({ block: 'center', behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
  }
}
