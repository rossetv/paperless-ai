/**
 * Whether each connection answers, for the values on screen. Each set of a connection's values
 * keeps its own verdict, so an edit reads untested until it is tested, and undoing it brings the
 * stored value's verdict back even after the edit was tested.
 *
 * A secret equal to the server mask has not been replaced: it counts as set, and the probe omits
 * it so the server tests its stored value.
 */

import React from 'react';
import { errorDetail } from '../../api/client';
import { useTestConnection } from '../../api/hooks/settings';
import type { TestConnectionRequest } from '../../api/types';
import { SECRET_MASK } from '../../api/types/settings';
import type { SettingsDraft } from './fieldModel/types';
import type { StatusTone } from './StatusRow/StatusRow';

export type Service = 'paperless' | 'openai' | 'anthropic' | 'ollama';

export interface ServiceStatus {
  tone: StatusTone;
  label: string;
}

/** The values a verdict depends on: change one and the connection needs testing again. */
const SERVICE_KEYS: Record<Service, readonly string[]> = {
  paperless: ['PAPERLESS_URL', 'PAPERLESS_TOKEN', 'ALLOW_INSECURE_HTTP'],
  openai: ['OPENAI_API_KEY'],
  anthropic: ['ANTHROPIC_API_KEY'],
  ollama: ['OLLAMA_BASE_URL', 'ALLOW_INSECURE_HTTP'],
};

/** What a connection needs before it can be tried. */
const CREDENTIAL: Record<Service, string> = {
  paperless: 'PAPERLESS_URL',
  openai: 'OPENAI_API_KEY',
  anthropic: 'ANTHROPIC_API_KEY',
  ollama: 'OLLAMA_BASE_URL',
};

const UNTESTED: ServiceStatus = { tone: 'untested', label: 'Not tested yet' };
const NOT_SET: Record<Service, ServiceStatus> = {
  paperless: { tone: 'off', label: 'No address yet' },
  openai: { tone: 'off', label: 'No API key yet' },
  anthropic: { tone: 'off', label: 'No API key yet' },
  ollama: { tone: 'off', label: 'No address yet' },
};

interface Verdict {
  status: ServiceStatus;
  run: number;
}

function text(values: SettingsDraft, key: string): string {
  const value = values[key];
  return typeof value === 'string' ? value : '';
}

/** The connections a change to these keys needs tested again; a provider nothing runs on is left out. */
export function servicesOf(keys: readonly string[], inUse: readonly Service[]): Service[] {
  return (Object.keys(SERVICE_KEYS) as Service[]).filter(
    (service) =>
      (service === 'paperless' || inUse.includes(service)) && SERVICE_KEYS[service].some((key) => keys.includes(key)),
  );
}

export function isConfigured(service: Service, values: SettingsDraft): boolean {
  return text(values, CREDENTIAL[service]).trim().length > 0;
}

function probeBody(service: Service, values: SettingsDraft): TestConnectionRequest {
  const secret = (key: string): string => {
    const value = text(values, key);
    return value === SECRET_MASK ? '' : value;
  };
  // The unsaved plaintext-HTTP toggle, so Test judges an address as Save would.
  const insecure = values['ALLOW_INSECURE_HTTP'];
  const insecureField = typeof insecure === 'boolean' ? { allow_insecure_http: insecure } : {};
  switch (service) {
    case 'paperless':
      return {
        service,
        paperless_url: text(values, 'PAPERLESS_URL'),
        paperless_token: secret('PAPERLESS_TOKEN'),
        ...insecureField,
      };
    case 'openai': {
      const key = secret('OPENAI_API_KEY');
      return { service, paperless_url: '', paperless_token: '', ...(key === '' ? {} : { openai_api_key: key }) };
    }
    case 'anthropic': {
      const key = secret('ANTHROPIC_API_KEY');
      return { service, paperless_url: '', paperless_token: '', ...(key === '' ? {} : { anthropic_api_key: key }) };
    }
    case 'ollama':
      return {
        service,
        paperless_url: '',
        paperless_token: '',
        ollama_base_url: text(values, 'OLLAMA_BASE_URL'),
        ...insecureField,
      };
  }
}

export interface ConnectionStatus {
  status: (service: Service) => ServiceStatus;
  /** Tests the connection with the values on screen; resolves to the verdict, or nothing when it is not set. */
  test: (service: Service) => Promise<ServiceStatus | undefined>;
}

/**
 * The verdict for each connection, testing `autoTest` once on mount, 200 ms apart.
 * `savedSecrets` holds each secret saved in this visit, which the server's mask now stands for, so
 * a key tested and then saved keeps its verdict.
 */
export function useConnectionStatus(
  values: SettingsDraft,
  savedSecrets: Readonly<Record<string, string>>,
  autoTest: readonly Service[],
): ConnectionStatus {
  const mutation = useTestConnection();
  const [verdicts, setVerdicts] = React.useState<Partial<Record<Service, Partial<Record<string, Verdict>>>>>({});
  const runs = React.useRef<Record<Service, number>>({ paperless: 0, openai: 0, anthropic: 0, ollama: 0 });

  const fingerprint = (service: Service): string =>
    JSON.stringify(
      SERVICE_KEYS[service].map((key) => {
        const value = values[key] ?? null;
        return value === SECRET_MASK ? (savedSecrets[key] ?? value) : value;
      }),
    );

  const test = (service: Service): Promise<ServiceStatus | undefined> => {
    if (!isConfigured(service, values)) return Promise.resolve(undefined);
    const fields = fingerprint(service);
    const run = ++runs.current[service];
    const put = (status: ServiceStatus, onlyIfLatest: boolean): void =>
      setVerdicts((prev) =>
        onlyIfLatest && prev[service]?.[fields]?.run !== run
          ? prev
          : { ...prev, [service]: { ...prev[service], [fields]: { status, run } } },
      );
    put({ tone: 'testing', label: 'Testing…' }, false);
    return mutation
      .mutateAsync(probeBody(service, values))
      .then((result): ServiceStatus => {
        if (!result.ok) return { tone: 'err', label: result.detail || 'Error' };
        const count = result.document_count;
        const label =
          service === 'paperless'
            ? `Connected · ${count.toLocaleString()} ${count === 1 ? 'document' : 'documents'}`
            : 'Connected';
        return { tone: 'ok', label };
      })
      .catch((error: unknown): ServiceStatus => ({ tone: 'err', label: errorDetail(error, 'Error') }))
      .then((status) => {
        put(status, true);
        return status;
      });
  };

  // Tests the values the page opened with, once.
  React.useEffect(() => {
    const timers = autoTest
      .filter((service) => isConfigured(service, values))
      .map((service, index) => setTimeout(() => void test(service), index * 200));
    return () => timers.forEach((timer) => clearTimeout(timer));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return {
    status: (service) =>
      isConfigured(service, values) ? (verdicts[service]?.[fingerprint(service)]?.status ?? UNTESTED) : NOT_SET[service],
    test,
  };
}
