import React from 'react';
import type { LlmProvider, ProviderCatalogue } from '../../../api/types';
import { Disclosure } from '../../../components/primitives/Disclosure/Disclosure';
import { modelIds, modelLabel, toStrings } from '../aiSummary';
import { JOBS, PROVIDER_NAMES, providersByJob } from '../providerSwitch';
import type { SettingsDraft } from '../fieldModel/types';
import { dollars } from './ModelPicker';
import { priceOf } from './ProviderSwitch';
import { ProviderMark } from './ProviderMark';
import styles from './AiPage.module.css';

interface Row {
  provider: LlmProvider;
  id: string;
  jobs: string[];
  index: boolean;
}

/** Every model something runs on, backups included, each once with the jobs that use it. */
function modelsInUse(values: SettingsDraft): Row[] {
  const byJob = providersByJob(toStrings(values));
  const rows: Row[] = [];
  for (const def of JOBS) {
    for (const id of modelIds(values[def.model])) {
      const provider = byJob[def.job];
      const found = rows.find((row) => row.provider === provider && row.id === id);
      if (found === undefined) rows.push({ provider, id, jobs: [def.label], index: def.job === 'index' });
      else if (!found.jobs.includes(def.label)) found.jobs.push(def.label);
    }
  }
  return rows;
}

function price(catalogue: ProviderCatalogue | undefined, row: Row): string {
  if (!row.index || row.provider === 'ollama') return priceOf(catalogue, row.provider, row.id);
  const model = (catalogue?.providers[row.provider].embedding_models ?? []).find((m) => m.id === row.id);
  return model?.input_per_mtok == null ? 'Not known' : `${dollars(model.input_per_mtok)} in`;
}

/** What each model in use costs, folded at the foot of the page. */
export function Prices({ values, catalogue }: { values: SettingsDraft; catalogue: ProviderCatalogue | undefined }): React.ReactElement {
  const rows = modelsInUse(values);
  return (
    <Disclosure summary="Prices" className={styles['prices'] ?? ''}>
      <div className={styles['preview']}>
        <table className={styles['table']}>
          <caption className="visually-hidden">Price of each model in use</caption>
          <thead>
            <tr>
              <th scope="col">Model</th>
              <th scope="col">Used for</th>
              <th scope="col">Per 1M tokens, in / out</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={`${row.provider}-${row.id}`}>
                <th scope="row">
                  <span className={styles['price-model']}>
                    <ProviderMark provider={row.provider} className={styles['provider-mark']} />
                    <span>
                      {modelLabel(catalogue, row.id)}
                      <span className={styles['muted']}> · {PROVIDER_NAMES[row.provider]}</span>
                    </span>
                  </span>
                </th>
                <td data-label="Used for" className={styles['muted']}>
                  {row.jobs.join(', ')}
                </td>
                <td data-label="Price" className={styles['price']}>
                  {price(catalogue, row)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className={styles['footnote']}>List prices in US dollars. A backup model costs only when it is used.</p>
      </div>
    </Disclosure>
  );
}
