import type React from 'react';
import type { ProviderCatalogue } from '../../api/types';
import type { ConfigValue, SettingsDraft } from './fieldModel/types';
import type { ConnectionStatus } from './useConnectionStatus';

/** What every settings page gets from the screen that holds the one set of unsaved edits. */
export interface PageProps {
  values: SettingsDraft;
  /** The values as last saved. */
  saved: SettingsDraft;
  /** For a secret the value is the new secret, or `null` when it is not being replaced. */
  onChange: (key: string, value: ConfigValue | null) => void;
  /** Several changes at once, each a wire string as the save would send it. */
  onChangeMany: (changes: Record<string, string>) => void;
  /** Numbers typed out of range, by key: kept out of `values`, and Save waits until each is put right. */
  rejected: Readonly<Record<string, string>>;
  /** A number box's text out of range, or `null` once it is back in range. */
  onReject: (key: string, text: string | null) => void;
  /** Keys whose change rebuilds the search index. */
  reindexKeys: ReadonlySet<string>;
  /** Keys whose shown value is their default. */
  defaultKeys: ReadonlySet<string>;
  /** Keys with no value of their own, which the server resolves. */
  unsetKeys: ReadonlySet<string>;
  catalogue: ProviderCatalogue | undefined;
  catalogueFailed: boolean;
  connections: ConnectionStatus;
  /**
   * A box started or stopped holding a model id still being typed, by the box's id, for the
   * setting `key`: unsaved work not yet in `values`.
   */
  onHold?: ((id: string, key: string, held: boolean) => void) | undefined;
  /** A problem to show under the page title, until it is dismissed or the next save. */
  alert?: React.ReactNode;
}
