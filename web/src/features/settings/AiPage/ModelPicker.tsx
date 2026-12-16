import React from 'react';
import type { LlmProvider, ProviderCatalogue } from '../../../api/types';
import { SelectField } from '../controls/SelectField';
import { TextField } from '../controls/TextField';
import styles from './AiPage.module.css';

const OTHER = '__other__';

/** A per-million-token price: whole dollars bare, otherwise two decimals ("$4", "$0.10"). */
export function dollars(perMtok: number): string {
  return `$${Number.isInteger(perMtok) ? perMtok : perMtok.toFixed(2)}`;
}

export interface PickerOption {
  id: string;
  label: string;
}

/**
 * The models a picker offers for one provider, each with its price where the catalogue has one;
 * the recommended one is marked (an Ollama answering model only once it is known to call tools). Chat models, or the search index's models with `index`. With
 * `answering`, a model that cannot call tools is marked as unable to answer questions.
 */
export function modelOptions(
  catalogue: ProviderCatalogue | undefined,
  provider: LlmProvider,
  recommended: string | undefined,
  index = false,
  answering = false,
): PickerOption[] {
  const entry = catalogue?.providers[provider];
  if (entry === undefined) return [];
  const local = provider === 'ollama';
  const describe = (id: string, label: string, price: string | null, canAnswer?: boolean | null): PickerOption => {
    const parts = [label.replace(/^Claude (?=[A-Za-z])/, '')];
    if (local) parts.push('Local, no charge');
    else if (price !== null) parts.push(price);
    if (answering && canAnswer === false) parts.push('cannot answer questions (no tool support)');
    // An Ollama model is no recommended answerer until it is known to call tools.
    if (id === recommended && !(answering && local && canAnswer !== true)) parts.push('recommended');
    return { id, label: parts.join(' · ') };
  };
  if (index) {
    return (entry.embedding_models ?? []).map((m) =>
      describe(m.id, m.label, m.input_per_mtok === null ? null : `${dollars(m.input_per_mtok)} per 1M tokens`),
    );
  }
  const ordered = [...entry.models.filter((m) => m.current), ...entry.models.filter((m) => !m.current)];
  const listed = ordered.map((m) =>
    describe(
      m.id,
      m.label,
      m.input_per_mtok === null || m.output_per_mtok === null
        ? null
        : `${dollars(m.input_per_mtok)} / ${dollars(m.output_per_mtok)}`,
      m.can_answer,
    ),
  );
  // A switch to the provider picks its defaults, so they are offered even where a live list
  // (an Ollama's installed models, the models a key can see) leaves them out. With no list at
  // all the id is typed.
  if (ordered.length === 0) return [];
  const { ocr, classify, answer } = entry.defaults;
  const defaults = [...ocr.models, ...classify.models, answer.model];
  const missing = [...new Set(defaults)].filter((id) => !ordered.some((m) => m.id === id));
  return [...missing.map((id) => describe(id, id, null)), ...listed];
}

export interface ModelPickerProps {
  id: string;
  /** The accessible name. */
  label: string;
  value: string;
  options: readonly PickerOption[];
  /** What the typed box shows while empty. */
  placeholder: string;
  onChange: (value: string) => void;
  /** Each change to the typed id, when it is to be handled apart from a pick in the list. */
  onType?: ((value: string) => void) | undefined;
}

/**
 * The one model picker for every job and provider: the catalogue's models, and "Other model…" to
 * type any id it does not list. With nothing listed (an Ollama that cannot say what it has, or a
 * catalogue still loading) the id is typed. Once the box for a typed id is open it stays open
 * while the id is edited, even empty or matching a listed model, until a model is picked from
 * the list or the value is changed from elsewhere.
 */
export function ModelPicker({ id, label, value, options, placeholder, onChange, onType }: ModelPickerProps): React.ReactElement {
  const [otherChosen, setOtherChosen] = React.useState(false);
  // The last id typed here, so a value that comes back from it is not taken for one from elsewhere.
  const typed = React.useRef<string | null>(null);
  const [seen, setSeen] = React.useState(value);
  if (value !== seen) {
    setSeen(value);
    if (value !== typed.current) setOtherChosen(false);
  }
  const type = (next: string): void => {
    typed.current = next;
    setOtherChosen(true);
    (onType ?? onChange)(next);
  };
  if (options.length === 0) {
    return <TextField id={id} label={label} mono placeholder={placeholder} value={value} onChange={type} />;
  }
  const custom = otherChosen || (value !== '' && !options.some((option) => option.id === value));
  return (
    <div className={styles['picker']}>
      <SelectField
        id={id}
        label={label}
        value={custom ? OTHER : value}
        options={[
          ...(value === '' && !custom ? [{ value: '', label: 'Choose a model' }] : []),
          ...options.map((option) => ({ value: option.id, label: option.label })),
          { value: OTHER, label: 'Other model…' },
        ]}
        onChange={(next) => {
          setOtherChosen(next === OTHER);
          if (next !== OTHER) {
            typed.current = null;
            onChange(next);
          }
        }}
      />
      {custom && (
        <TextField
          id={`${id}-other`}
          label={`${label}, model ID`}
          mono
          placeholder={placeholder}
          value={value}
          onChange={type}
        />
      )}
    </div>
  );
}
