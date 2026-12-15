import React from 'react';
import type { ApiScope } from '../../../api/types';
import { expiryIso } from '../apiKeyFormData';

export interface KeyFormState {
  name: string;
  setName: (name: string) => void;
  nameError: string | undefined;
  scopes: ReadonlySet<ApiScope>;
  toggleScope: (scope: ApiScope) => void;
  scopeError: string | undefined;
  expiryDays: number | null;
  expiryTouched: boolean;
  setExpiry: (days: number | null) => void;
  /** Checks the name and scopes, showing what is wrong. */
  validate: () => boolean;
  /** The chosen expiry as the server takes it. */
  expiresAt: () => string | null;
}

/** The state both key sheets share: a name, a set of scopes and an expiry nobody has picked yet. */
export function useKeyForm(initial: { name: string; scopes: ApiScope[] }): KeyFormState {
  const [name, setNameValue] = React.useState(initial.name);
  const [scopes, setScopes] = React.useState<ReadonlySet<ApiScope>>(() => new Set(initial.scopes));
  const [expiryDays, setExpiryDays] = React.useState<number | null>(null);
  const [expiryTouched, setExpiryTouched] = React.useState(false);
  const [nameError, setNameError] = React.useState<string | undefined>();
  const [scopeError, setScopeError] = React.useState<string | undefined>();

  return {
    name,
    setName: (value) => {
      setNameValue(value);
      setNameError(undefined);
    },
    nameError,
    scopes,
    toggleScope: (scope) => {
      setScopeError(undefined);
      setScopes((prev) => {
        const next = new Set(prev);
        if (next.has(scope)) next.delete(scope);
        else next.add(scope);
        return next;
      });
    },
    scopeError,
    expiryDays,
    expiryTouched,
    setExpiry: (days) => {
      setExpiryDays(days);
      setExpiryTouched(true);
    },
    validate: () => {
      const noName = name.trim() === '';
      const noScope = scopes.size === 0;
      setNameError(noName ? 'Give the key a name.' : undefined);
      setScopeError(noScope ? 'Choose at least one.' : undefined);
      return !noName && !noScope;
    },
    expiresAt: () => expiryIso(expiryDays),
  };
}
