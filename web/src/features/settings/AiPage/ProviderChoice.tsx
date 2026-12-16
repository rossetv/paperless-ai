import React from 'react';
import type { LlmProvider } from '../../../api/types';
import { cn } from '../../../lib/cn';
import { PROVIDER_NAMES } from '../providerSwitch';
import { ProviderMark } from './ProviderMark';
import styles from './ProviderChoice.module.css';

export interface ProviderChoiceProps {
  /** The group's accessible name. */
  label: string;
  /** The chosen provider, or '' when none is (the jobs run on several). */
  value: LlmProvider | '';
  providers: readonly LlmProvider[];
  /**
   * What each provider is and whether it is ready, under its name: with it each choice is a tile,
   * without it a pill. A narrow screen shows only the state.
   */
  details?: Partial<Record<LlmProvider, { kind: string; state: string }>> | undefined;
  onChange: (provider: LlmProvider) => void;
  disabled?: boolean | undefined;
}

/**
 * One choice of provider, each with its mark and name: a radio group with a single tab stop,
 * moved through with the arrow keys as the platform's own radio buttons are.
 */
export function ProviderChoice({ label, value, providers, details, onChange, disabled = false }: ProviderChoiceProps): React.ReactElement {
  const id = React.useId();
  const refs = React.useRef<Array<HTMLButtonElement | null>>([]);
  const tabStop = providers.includes(value as LlmProvider) ? value : providers[0];

  const onKeyDown = (event: React.KeyboardEvent, index: number): void => {
    const count = providers.length;
    const next =
      event.key === 'ArrowRight' || event.key === 'ArrowDown'
        ? (index + 1) % count
        : event.key === 'ArrowLeft' || event.key === 'ArrowUp'
          ? (index - 1 + count) % count
          : event.key === 'Home'
            ? 0
            : event.key === 'End'
              ? count - 1
              : undefined;
    const provider = next === undefined ? undefined : providers[next];
    if (next === undefined || provider === undefined) return;
    event.preventDefault();
    refs.current[next]?.focus();
    if (provider !== value) onChange(provider);
  };

  return (
    <div role="radiogroup" aria-label={label} className={cn(styles['group'], details === undefined ? styles['pills'] : styles['cards'])}>
      {providers.map((provider, index) => {
        const checked = provider === value;
        const detail = details?.[provider];
        return (
          <button
            key={provider}
            ref={(el) => {
              refs.current[index] = el;
            }}
            type="button"
            role="radio"
            aria-checked={checked}
            aria-labelledby={`${id}-${provider}`}
            aria-describedby={detail === undefined ? undefined : `${id}-${provider}-detail`}
            tabIndex={provider === tabStop ? 0 : -1}
            disabled={disabled}
            className={cn(styles['choice'], checked && styles['checked'])}
            onKeyDown={(event) => onKeyDown(event, index)}
            onClick={() => {
              if (!checked) onChange(provider);
            }}
          >
            <ProviderMark provider={provider} className={styles['mark']} />
            <span className={styles['text']}>
              <span id={`${id}-${provider}`} className={styles['name']}>
                {PROVIDER_NAMES[provider]}
              </span>
              {detail !== undefined && (
                <span id={`${id}-${provider}-detail`} className={styles['detail']}>
                  <span className={styles['kind']}>
                    {detail.kind}{' '}
                    <span className={styles['separator']}>·</span>
                  </span>{' '}
                  {detail.state}
                </span>
              )}
            </span>
          </button>
        );
      })}
    </div>
  );
}
