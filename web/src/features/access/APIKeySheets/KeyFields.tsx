import React from 'react';
import { Chip } from '../../../components/primitives/Chip/Chip';
import { Checkbox } from '../../../components/primitives/Checkbox/Checkbox';
import { Input } from '../../../components/primitives/Input/Input';
import type { ApiScope } from '../../../api/types';
import { EXPIRY_CHOICES, SCOPES } from '../apiKeyFormData';
import access from '../access.module.css';
import styles from './APIKeySheets.module.css';

export interface KeyFieldsProps {
  name: string;
  onNameChange: (name: string) => void;
  nameError: string | undefined;
  scopes: ReadonlySet<ApiScope>;
  onToggleScope: (scope: ApiScope) => void;
  scopeError: string | undefined;
  /** The chosen lifetime in days, `null` for never. Nothing looks chosen until `expiryTouched`. */
  expiryDays: number | null;
  expiryTouched: boolean;
  onExpiryChange: (days: number | null) => void;
  /** A line under the expiry choices, such as what it is now. */
  expiryHint?: string | undefined;
}

/** Name, scopes and expiry: the three things a key is made of, for the create and edit sheets alike. */
export function KeyFields({
  name,
  onNameChange,
  nameError,
  scopes,
  onToggleScope,
  scopeError,
  expiryDays,
  expiryTouched,
  onExpiryChange,
  expiryHint,
}: KeyFieldsProps): React.ReactElement {
  return (
    <div className={access['fields']}>
      <Input
        id="key-name"
        label="Name"
        hint="What the key is for, so you can tell it apart later."
        value={name}
        error={nameError}
        onChange={(e) => onNameChange(e.target.value)}
      />
      <fieldset className={styles['fieldset']}>
        <legend className={access['field-label']}>Allowed to use</legend>
        {SCOPES.map((scope) => (
          <Checkbox
            key={scope.id}
            checked={scopes.has(scope.id)}
            onChange={() => onToggleScope(scope.id)}
            description={scope.description}
          >
            {scope.label}
          </Checkbox>
        ))}
        {scopeError !== undefined && (
          <p className={access['error']} role="alert">
            {scopeError}
          </p>
        )}
      </fieldset>
      <div className={access['field-group']}>
        <span className={access['field-label']} id="key-expiry-label">
          Expires
        </span>
        <div className={styles['chips']} role="group" aria-labelledby="key-expiry-label">
          {EXPIRY_CHOICES.map((choice) => (
            <Chip
              key={choice.label}
              selected={expiryTouched && expiryDays === choice.days}
              onClick={() => onExpiryChange(choice.days)}
            >
              {choice.label}
            </Chip>
          ))}
        </div>
        {expiryHint !== undefined && <span className={styles['hint']}>{expiryHint}</span>}
      </div>
    </div>
  );
}
