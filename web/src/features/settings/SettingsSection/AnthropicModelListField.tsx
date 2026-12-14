import React from 'react';
import { SettingsListField } from '../../../components/primitives/SettingsListField/SettingsListField';
import { SettingsSelectField } from '../../../components/primitives/SettingsSelectField/SettingsSelectField';
import type { ProviderModel } from '../../../api/types';
import { claudeModelOptions } from './AnthropicModelField';
import styles from './AnthropicModelField.module.css';
// The list's own Add style, so the two Add buttons of this field look alike.
import listStyles from '../../../components/primitives/SettingsListField/SettingsListField.module.css';

const ADD = '';

export interface AnthropicModelListFieldProps {
  id: string;
  label: string;
  value: string[];
  /** The catalogue's Claude models; empty until it loads, when only typing is offered. */
  models: readonly ProviderModel[];
  /** The step's recommended first model id, marked "default" in the dropdown. */
  defaultModel: string | undefined;
  onChange: (next: string[]) => void;
}

/**
 * The ordered model list with a dropdown of Claude models to append from, on top of the list's
 * own box for typing any other id.
 */
export function AnthropicModelListField({
  id,
  label,
  value,
  models,
  defaultModel,
  onChange,
}: AnthropicModelListFieldProps): React.ReactElement {
  const options = claudeModelOptions(
    models.filter((m) => !value.includes(m.id)),
    defaultModel,
  );

  // Choosing only stages a model: a change event fires per arrow key on a closed select.
  const [picked, setPicked] = React.useState(ADD);
  const pending = options.some((o) => o.value === picked) ? picked : ADD;

  return (
    <div className={styles['field']}>
      {options.length > 0 && (
        <div className={styles['pick']}>
          <SettingsSelectField
            id={`${id}-pick`}
            label={`${label}: add a Claude model`}
            options={[{ value: ADD, label: 'Add a Claude model…' }, ...options]}
            value={pending}
            onChange={setPicked}
          />
          <button
            type="button"
            className={listStyles['add-button']}
            disabled={pending === ADD}
            aria-label={`${label}: add the chosen Claude model`}
            onClick={() => {
              onChange([...value, pending]);
              setPicked(ADD);
              // Add disables itself once nothing is chosen; without this, focus would fall to the
              // page. The dropdown goes away once every model is listed, so then the typing box.
              const rest = options.length > 1 ? `${id}-pick` : id;
              document.getElementById(rest)?.focus();
            }}
          >
            Add
          </button>
        </div>
      )}
      <SettingsListField
        id={id}
        label={label}
        value={value}
        itemLabel={(item) => models.find((m) => m.id === item)?.label ?? item}
        placeholder="Or type any model ID…"
        onChange={onChange}
      />
    </div>
  );
}
