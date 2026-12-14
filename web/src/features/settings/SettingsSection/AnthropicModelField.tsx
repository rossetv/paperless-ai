import React from 'react';
import { SettingsSelectField } from '../../../components/primitives/SettingsSelectField/SettingsSelectField';
import { SettingsTextField } from '../../../components/primitives/SettingsTextField/SettingsTextField';
import type { ProviderModel } from '../../../api/types';
import styles from './AnthropicModelField.module.css';

const OTHER = '__other__';

/** A per-million-token price: whole dollars bare, otherwise two decimals ("$4", "$0.10"). */
function price(perMtok: number): string {
  return `$${Number.isInteger(perMtok) ? perMtok : perMtok.toFixed(2)}`;
}

/**
 * Short enough for a phone's select: "Claude Opus 5.5" reads as "Opus 5.5" in a list of Claude
 * models, but "Claude 3 Old" keeps its prefix, since "3 Old" alone names nothing.
 */
function optionLabel(model: ProviderModel, isDefault: boolean): string {
  const parts = [model.label.replace(/^Claude (?=[A-Za-z])/, '')];
  if (model.input_per_mtok !== null && model.output_per_mtok !== null) {
    parts.push(`${price(model.input_per_mtok)}/${price(model.output_per_mtok)}`);
  }
  if (isDefault) parts.push('default');
  return parts.join(' · ');
}

/** The catalogue's models as dropdown options: current generation first, each priced, the default marked. */
export function claudeModelOptions(
  models: readonly ProviderModel[],
  defaultModel: string | undefined,
): { value: string; label: string }[] {
  const ordered = [...models.filter((m) => m.current), ...models.filter((m) => !m.current)];
  return ordered.map((m) => ({ value: m.id, label: optionLabel(m, m.id === defaultModel) }));
}

export interface AnthropicModelFieldProps {
  id: string;
  /** Accessible name of the model dropdown. */
  label: string;
  value: string;
  /** The catalogue's Claude models; empty until it loads, when a plain text box stands in. */
  models: readonly ProviderModel[];
  /** The step's recommended model id, marked "default" in the list. */
  defaultModel: string | undefined;
  onChange: (value: string) => void;
}

/**
 * A Claude model dropdown, current generation first, each priced, with "Other model ID…" to type
 * any id the catalogue does not list.
 */
export function AnthropicModelField({
  id,
  label,
  value,
  models,
  defaultModel,
  onChange,
}: AnthropicModelFieldProps): React.ReactElement {
  const [otherChosen, setOtherChosen] = React.useState(false);

  if (models.length === 0) {
    return <SettingsTextField id={id} label={label} mono value={value} onChange={onChange} />;
  }

  const custom = otherChosen || (value !== '' && !models.some((m) => m.id === value));
  const options = [
    ...claudeModelOptions(models, defaultModel),
    { value: OTHER, label: 'Other model ID…' },
  ];

  return (
    <div className={styles['field']}>
      <SettingsSelectField
        id={id}
        label={label}
        options={options}
        value={custom ? OTHER : value}
        onChange={(next) => {
          if (next === OTHER) {
            setOtherChosen(true);
          } else {
            setOtherChosen(false);
            onChange(next);
          }
        }}
      />
      {custom && (
        <SettingsTextField
          id={`${id}-other`}
          label={`${label} ID`}
          mono
          placeholder="claude-…"
          value={value}
          onChange={onChange}
        />
      )}
    </div>
  );
}
