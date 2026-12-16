import React from 'react';
import type { LlmProvider } from '../../../api/types';
import { Button } from '../../../components/primitives/Button/Button';
import { cn } from '../../../lib/cn';
import { FieldRow } from '../FieldPage/FieldPage';
import { SettingsGroup } from '../SettingsGroup/SettingsGroup';
import { StatusRow } from '../StatusRow/StatusRow';
import { fieldByKey } from '../fieldModel/helpers';
import { usedFor } from '../aiSummary';
import { PROVIDER_NAMES } from '../providerSwitch';
import type { PageProps } from '../pageProps';
import { ProviderMark } from './ProviderMark';
import styles from './AiPage.module.css';

export const PROVIDERS: readonly LlmProvider[] = ['openai', 'anthropic', 'ollama'];

/** Each provider's own settings: its key or address first. */
export const PROVIDER_KEYS: Record<LlmProvider, readonly string[]> = {
  openai: ['OPENAI_API_KEY', 'OPENAI_FLEX_TIER'],
  anthropic: ['ANTHROPIC_API_KEY'],
  ollama: ['OLLAMA_BASE_URL'],
};

interface KeysProps extends PageProps {
  /** Providers opened by hand, though nothing runs on them. */
  opened: ReadonlySet<LlmProvider>;
  onOpen: (provider: LlmProvider) => void;
}

/** The provider's row: what it is used for, then its key or address and whether it answers. */
function ProviderKeys({ provider, opened, onOpen, values, onChange, rejected, onReject, connections }: KeysProps & { provider: LlmProvider }): React.ReactElement {
  const used = usedFor(values, provider);
  const open = used.length > 0 || opened.has(provider);
  const credential = PROVIDER_KEYS[provider][0] ?? '';
  const isAddress = provider === 'ollama';
  const hasValue = String(values[credential] ?? '').trim() !== '';
  const name = PROVIDER_NAMES[provider];
  const action = `${hasValue ? 'Change' : 'Add'} ${isAddress ? 'address' : 'key'}`;
  return (
    <section
      className={cn(styles['provider'], open && styles['provider-open'])}
      id={`key-${provider}`}
      aria-labelledby={`key-${provider}-name`}
      // Folded, the row stands for the keys its fields would show.
      data-keys={open ? undefined : PROVIDER_KEYS[provider].join(' ')}
    >
      <div className={styles['provider-head']}>
        <div className={styles['provider-text']}>
          <h3 id={`key-${provider}-name`} className={styles['provider-name']}>
            <ProviderMark provider={provider} className={styles['provider-mark']} />
            {name}
          </h3>
          <p className={styles['provider-use']}>{used.length > 0 ? `Used for: ${used.join(', ')}` : 'Not used'}</p>
        </div>
        {!open && (
          // The name starts with the words on the button, so voice control finds it by them.
          <Button variant="secondary" size="small" onClick={() => onOpen(provider)} aria-label={`${action} for ${name}`}>
            {action}
          </Button>
        )}
      </div>
      {open && (
        <div className={styles['provider-rows']}>
          {PROVIDER_KEYS[provider].map((key) => {
            const field = fieldByKey(key);
            return field === undefined ? null : <FieldRow key={key} field={field} values={values} onChange={onChange} rejected={rejected} onReject={onReject} />;
          })}
          <StatusRow
            name={name}
            label="Status"
            status={connections.status(provider)}
            onTest={() => void connections.test(provider)}
          />
        </div>
      )}
    </section>
  );
}

/**
 * One row per provider, always all three: the ones something runs on first and open, the rest a
 * line with a way to add a key or an address. The order follows what is saved, so a row does not
 * jump while a job is being moved.
 */
export function Keys(props: KeysProps): React.ReactElement {
  const inUse = PROVIDERS.filter((provider) => usedFor(props.saved, provider).length > 0);
  const order = [...inUse, ...PROVIDERS.filter((provider) => !inUse.includes(provider))];
  return (
    <SettingsGroup title="Keys and addresses">
      {order.map((provider) => (
        <ProviderKeys key={provider} provider={provider} {...props} />
      ))}
    </SettingsGroup>
  );
}
