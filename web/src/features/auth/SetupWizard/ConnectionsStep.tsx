import React from 'react';
import { Input } from '../../../components/primitives/Input/Input';
import { Button } from '../../../components/primitives/Button/Button';
import { Checkbox } from '../../../components/primitives/Checkbox/Checkbox';
import { Segmented } from '../../../components/primitives/Segmented/Segmented';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { useProviderCatalogue, useSettings, useUpdateSettings } from '../../../api/hooks';
import { applyGlobalProvider, describeSetup } from '../../settings/providerSwitch';
import { errorDetail, testConnection } from '../../../api/client';
import type { SettingItem, TestConnectionRequest } from '../../../api/types';
import { PasswordInput } from '../PasswordInput/PasswordInput';
import entry from '../entry.module.css';
import styles from './SetupWizard.module.css';

type Provider = 'openai' | 'anthropic' | 'ollama';
export type Service = 'paperless' | Provider;
type Field = 'url' | 'token' | 'openai' | 'anthropic' | 'ollama';

const PROVIDERS: { value: Provider; label: string }[] = [
  { value: 'openai', label: 'OpenAI' },
  { value: 'anthropic', label: 'Anthropic' },
  { value: 'ollama', label: 'Ollama' },
];

const SERVICE_NAMES: Record<Service, string> = {
  paperless: 'Paperless',
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  ollama: 'Ollama',
};

/** A connection whose test failed when the admin chose to go on anyway. */
export interface FailedConnection {
  service: Service;
  name: string;
}

interface TestState {
  tone: 'idle' | 'testing' | 'ok' | 'bad';
  text: string;
}

const UNTESTED: TestState = { tone: 'idle', text: 'Not tested yet' };

/** The effective value: what is set, else the coded default. */
function valueOf(items: SettingItem[], key: string): string {
  const item = items.find((candidate) => candidate.key === key);
  return item?.value ?? item?.default_value ?? '';
}

/** Secrets come back masked; a null or blank one is not set. */
function isSecretSet(items: SettingItem[], key: string): boolean {
  const value = items.find((candidate) => candidate.key === key)?.value;
  return value !== null && value !== undefined && value.trim() !== '';
}

function isProvider(value: string): value is Provider {
  return PROVIDERS.some((provider) => provider.value === value);
}

function isPlainHttp(url: string): boolean {
  return /^http:\/\//i.test(url.trim());
}

function plural(count: number, word: string): string {
  return `${count.toLocaleString('en-GB')} ${word}${count === 1 ? '' : 's'}`;
}

function TestRow({
  service,
  state,
  onTest,
}: {
  service: Service;
  state: TestState;
  onTest: () => void;
}): React.ReactElement {
  return (
    <div className={styles['test-row']}>
      <p className={styles['result']} data-tone={state.tone} role="status">
        <span className={styles['dot']} aria-hidden="true" />
        <span>{state.text}</span>
      </p>
      <Button
        variant="secondary"
        size="small"
        disabled={state.tone === 'testing'}
        aria-label={`Test ${SERVICE_NAMES[service]}`}
        onClick={onTest}
      >
        Test
      </Button>
    </div>
  );
}

function ConnectionsForm({
  items,
  onSaved,
  onBack,
}: {
  items: SettingItem[];
  onSaved: (failed: FailedConnection[]) => void;
  onBack: () => void;
}): React.ReactElement {
  const initial = React.useMemo(() => {
    const values = Object.fromEntries(items.map((item) => [item.key, valueOf(items, item.key)]));
    const setup = describeSetup(values);
    // Every job on one provider shows that one; a mix shows LLM_PROVIDER, and is left alone unless changed.
    const provider = setup.kind === 'single' ? setup.provider : values['LLM_PROVIDER'] ?? '';
    return {
      values,
      url: valueOf(items, 'PAPERLESS_URL'),
      insecure: ['true', '1', 'yes', 'on'].includes(valueOf(items, 'ALLOW_INSECURE_HTTP').toLowerCase()),
      provider: isProvider(provider) ? provider : 'openai',
      ollamaUrl: valueOf(items, 'OLLAMA_BASE_URL'),
      embedding: valueOf(items, 'EMBEDDING_PROVIDER') || 'openai',
    };
  }, [items]);
  const catalogue = useProviderCatalogue();
  const tokenSet = isSecretSet(items, 'PAPERLESS_TOKEN');
  const openaiSet = isSecretSet(items, 'OPENAI_API_KEY');
  const anthropicSet = isSecretSet(items, 'ANTHROPIC_API_KEY');

  const [url, setUrl] = React.useState(initial.url);
  const [token, setToken] = React.useState('');
  const [insecure, setInsecure] = React.useState(initial.insecure);
  const [provider, setProvider] = React.useState<Provider>(initial.provider);
  const [openaiKey, setOpenaiKey] = React.useState('');
  const [anthropicKey, setAnthropicKey] = React.useState('');
  const [ollamaUrl, setOllamaUrl] = React.useState(initial.ollamaUrl);
  const [tests, setTests] = React.useState<Record<Service, TestState>>({
    paperless: UNTESTED,
    openai: UNTESTED,
    anthropic: UNTESTED,
    ollama: UNTESTED,
  });
  const [errors, setErrors] = React.useState<Partial<Record<Field, string | undefined>>>({});
  const [alert, setAlert] = React.useState<string | null>(null);
  // The connections whose test failed on the last Save and continue, until the admin goes on anyway or edits.
  const [failed, setFailed] = React.useState<FailedConnection[]>([]);
  const [checking, setChecking] = React.useState(false);
  const [loadingModels, setLoadingModels] = React.useState(false);
  const [focusTarget, setFocusTarget] = React.useState<{ field: Field } | null>(null);
  const save = useUpdateSettings();

  React.useEffect(() => {
    if (focusTarget !== null) document.getElementById(`setup-${focusTarget.field}`)?.focus();
  }, [focusTarget]);

  // The search index runs on OpenAI unless Settings moved it to Ollama.
  const needsOpenai = provider === 'openai' || initial.embedding === 'openai';
  const showInsecure = isPlainHttp(url) || (provider === 'ollama' && isPlainHttp(ollamaUrl)) || initial.insecure;

  function edit(service: Service, setter: (value: string) => void): (event: React.ChangeEvent<HTMLInputElement>) => void {
    return (event) => {
      setter(event.target.value);
      setTests((current) => ({ ...current, [service]: UNTESTED }));
      setFailed([]);
    };
  }

  async function runTest(service: Service): Promise<TestState> {
    const body: TestConnectionRequest = { service, paperless_url: '', paperless_token: '' };
    if (service === 'paperless') {
      body.paperless_url = url.trim();
      body.paperless_token = token.trim();
      body.allow_insecure_http = insecure;
    } else if (service === 'openai') {
      body.openai_api_key = openaiKey.trim();
    } else if (service === 'anthropic') {
      body.anthropic_api_key = anthropicKey.trim();
    } else {
      body.ollama_base_url = ollamaUrl.trim();
      body.allow_insecure_http = insecure;
    }
    setTests((current) => ({ ...current, [service]: { tone: 'testing', text: 'Testing…' } }));
    const started = performance.now();
    let result: TestState;
    try {
      const response = await testConnection(body);
      const seconds = (performance.now() - started) / 1000;
      if (!response.ok) result = { tone: 'bad', text: response.detail };
      else if (service === 'paperless') result = { tone: 'ok', text: `Connected · ${plural(response.document_count, 'document')}` };
      else if (seconds < 0.1) result = { tone: 'ok', text: `${SERVICE_NAMES[service]} answered` };
      else result = { tone: 'ok', text: `${SERVICE_NAMES[service]} answered in ${seconds.toFixed(1)} s` };
    } catch (e) {
      result = { tone: 'bad', text: errorDetail(e, 'The test could not run. Try again.') };
    }
    setTests((current) => ({ ...current, [service]: result }));
    return result;
  }

  function validate(): Partial<Record<Field, string | undefined>> {
    return {
      url: url.trim() === '' ? 'Enter the address of your Paperless.' : undefined,
      token: !tokenSet && token.trim() === '' ? 'Enter a Paperless access token.' : undefined,
      anthropic:
        provider === 'anthropic' && !anthropicSet && anthropicKey.trim() === ''
          ? 'Enter your Anthropic API key.'
          : undefined,
      ollama: provider === 'ollama' && ollamaUrl.trim() === '' ? 'Enter the address of your Ollama.' : undefined,
      openai: needsOpenai && !openaiSet && openaiKey.trim() === '' ? 'Enter your OpenAI API key.' : undefined,
    };
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const found = validate();
    setErrors(found);
    setAlert(null);
    const first = (Object.keys(found) as Field[]).find((field) => found[field] !== undefined);
    if (first !== undefined) {
      setFocusTarget({ field: first });
      return;
    }

    // Every connection setup relies on is tested before moving on; one already passed is not asked again.
    const used: Service[] = ['paperless', provider, ...(provider !== 'openai' && needsOpenai ? ['openai' as const] : [])];
    setChecking(true);
    const results = await Promise.all(
      used.map(async (service) => ({ service, state: tests[service].tone === 'ok' ? tests[service] : await runTest(service) })),
    );
    setChecking(false);
    const failures = results
      .filter((result) => result.state.tone === 'bad')
      .map((result) => ({ service: result.service, name: SERVICE_NAMES[result.service] }));
    setFailed(failures);
    if (failures.length === 0) await saveAndGoOn([]);
  }

  async function saveAndGoOn(failures: FailedConnection[]): Promise<void> {
    setAlert(null);
    const changes: Record<string, string> = {};
    if (url.trim() !== initial.url) changes['PAPERLESS_URL'] = url.trim();
    if (token.trim() !== '') changes['PAPERLESS_TOKEN'] = token.trim();
    if (insecure !== initial.insecure) changes['ALLOW_INSECURE_HTTP'] = insecure ? 'true' : 'false';
    // A changed provider moves every job, as the AI settings switch does, so the two never disagree.
    if (provider !== initial.provider) {
      let models = catalogue.data;
      if (models === undefined) {
        setLoadingModels(true);
        models = (await catalogue.refetch()).data;
        setLoadingModels(false);
      }
      if (models === undefined) {
        setAlert(`The list of models could not load, so the jobs cannot move to ${SERVICE_NAMES[provider]} yet. Try again.`);
        return;
      }
      Object.assign(changes, applyGlobalProvider(initial.values, provider, models));
    }
    if (needsOpenai && openaiKey.trim() !== '') changes['OPENAI_API_KEY'] = openaiKey.trim();
    if (provider === 'anthropic' && anthropicKey.trim() !== '') changes['ANTHROPIC_API_KEY'] = anthropicKey.trim();
    if (provider === 'ollama' && ollamaUrl.trim() !== initial.ollamaUrl) changes['OLLAMA_BASE_URL'] = ollamaUrl.trim();

    if (Object.keys(changes).length === 0) {
      onSaved(failures);
      return;
    }
    try {
      await save.mutateAsync({ changes });
      onSaved(failures);
    } catch (e) {
      setAlert(errorDetail(e, 'The settings could not be saved. Try again.'));
    }
  }

  const openaiField = (label: string, hint?: string) => (
    <>
      <PasswordInput
        id="setup-openai"
        label={label}
        name="openai"
        value={openaiKey}
        autoComplete="off"
        placeholder={openaiSet ? 'Saved. Enter a new key to replace it.' : undefined}
        hint={hint}
        error={errors.openai}
        onChange={edit('openai', setOpenaiKey)}
      />
      <TestRow service="openai" state={tests.openai} onTest={() => void runTest('openai')} />
    </>
  );

  return (
    <form onSubmit={(e) => void handleSubmit(e)} noValidate className={entry['form']}>
      <section className={entry['group']} aria-labelledby="setup-paperless-title">
        <h2 id="setup-paperless-title" className={entry['group-title']}>
          Paperless
        </h2>
        <Input
          id="setup-url"
          label="Address"
          name="url"
          type="url"
          value={url}
          autoComplete="off"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          hint="As this server reaches it, such as http://paperless:8000."
          error={errors.url}
          onChange={edit('paperless', setUrl)}
        />
        {showInsecure && (
          <Checkbox
            checked={insecure}
            onChange={setInsecure}
            description="Only for servers on your own network: http:// sends tokens unencrypted. It covers Ollama too."
          >
            Allow http:// addresses
          </Checkbox>
        )}
        <PasswordInput
          id="setup-token"
          label="Access token"
          name="paperless-token"
          value={token}
          autoComplete="off"
          placeholder={tokenSet ? 'Saved. Enter a new token to replace it.' : undefined}
          hint="In Paperless, open My Profile and create an API auth token."
          error={errors.token}
          onChange={edit('paperless', setToken)}
        />
        <TestRow service="paperless" state={tests.paperless} onTest={() => void runTest('paperless')} />
      </section>

      <section className={entry['group']} aria-labelledby="setup-ai-title">
        <h2 id="setup-ai-title" className={entry['group-title']}>
          AI provider
        </h2>
        <Segmented
          className={styles['provider'] ?? ''}
          label="AI provider"
          options={PROVIDERS}
          value={provider}
          onChange={(value) => {
            if (isProvider(value)) setProvider(value);
          }}
        />
        {provider === 'openai' && openaiField('OpenAI API key')}
        {provider === 'anthropic' && (
          <>
            <PasswordInput
              id="setup-anthropic"
              label="Anthropic API key"
              name="anthropic"
              value={anthropicKey}
              autoComplete="off"
              placeholder={anthropicSet ? 'Saved. Enter a new key to replace it.' : undefined}
              error={errors.anthropic}
              onChange={edit('anthropic', setAnthropicKey)}
            />
            <TestRow service="anthropic" state={tests.anthropic} onTest={() => void runTest('anthropic')} />
          </>
        )}
        {provider === 'ollama' && (
          <>
            <Input
              id="setup-ollama"
              label="Ollama address"
              name="ollama"
              type="url"
              value={ollamaUrl}
              autoComplete="off"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              hint={
                isPlainHttp(ollamaUrl)
                  ? 'Such as http://ollama:11434. An http:// address needs “Allow http:// addresses” under the Paperless address.'
                  : 'Such as http://ollama:11434.'
              }
              error={errors.ollama}
              onChange={edit('ollama', setOllamaUrl)}
            />
            <TestRow service="ollama" state={tests.ollama} onTest={() => void runTest('ollama')} />
          </>
        )}
        {provider !== 'openai' &&
          needsOpenai &&
          openaiField(
            'OpenAI API key, for the search index',
            'The search index runs on OpenAI, so it needs a key even when answers use another provider. Settings › AI can move the search index to Ollama.',
          )}
      </section>

      {failed.length > 0 && (
        <div className={entry['alert']} role="alert">
          <p className={styles['failed']}>
            {failed.length === 1
              ? `${failed[0]?.name} did not connect. Check what its test says above, or go on and finish it later in Settings.`
              : `${failed.map((f) => f.name).join(' and ')} did not connect. Check what their tests say above, or go on and finish them later in Settings.`}
          </p>
          <Button
            variant="secondary"
            size="small"
            disabled={save.isPending || loadingModels}
            onClick={() => void saveAndGoOn(failed)}
          >
            Continue anyway
          </Button>
        </div>
      )}

      {alert !== null && (
        <p className={entry['alert']} role="alert">
          {alert}
        </p>
      )}

      <div className={entry['actions']}>
        <Button variant="ghost" size="large" disabled={save.isPending || checking || loadingModels} onClick={onBack}>
          Back
        </Button>
        <Button type="submit" size="large" disabled={save.isPending || checking || loadingModels} className={entry['actions-end']}>
          {checking ? 'Testing…' : save.isPending || loadingModels ? 'Saving…' : 'Save and continue'}
        </Button>
      </div>
    </form>
  );
}

/** The third step: Paperless and the AI provider, each with a Test that says plainly what happened. */
export function ConnectionsStep({
  onSaved,
  onBack,
}: {
  onSaved: (failed: FailedConnection[]) => void;
  onBack: () => void;
}): React.ReactElement {
  const settings = useSettings();
  return (
    <>
      <h1 className={entry['title']} tabIndex={-1}>
        Connect your services
      </h1>
      <p className={entry['lede']}>
        Paperless AI reads your documents from Paperless and asks an AI provider about them. Test each one before you go on.
      </p>
      {settings.isPending && <LoadingState label="Loading your settings" />}
      {settings.isError && (
        <ErrorState
          message="The settings could not be loaded."
          onRetry={() => void settings.refetch()}
          retrying={settings.isFetching}
        />
      )}
      {settings.data !== undefined && <ConnectionsForm items={settings.data.settings} onSaved={onSaved} onBack={onBack} />}
    </>
  );
}
