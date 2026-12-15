import React from 'react';
import { Link } from 'react-router-dom';
import { Disclosure } from '../../../components/primitives/Disclosure/Disclosure';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { FieldControl } from '../FieldControl/FieldControl';
import { SettingRow } from '../SettingRow/SettingRow';
import { SettingsGroup } from '../SettingsGroup/SettingsGroup';
import { StatusRow } from '../StatusRow/StatusRow';
import { jobSummary } from '../aiSummary';
import { jobDef } from '../providerSwitch';
import type { ConfigValue, SettingsDraft, SettingsField, SettingsPageModel } from '../fieldModel/types';
import type { PageProps } from '../pageProps';
import styles from './FieldPage.module.css';

/** One field as a row: its label, its control and what it does. */
export function FieldRow({
  field,
  values,
  reindexKeys,
  defaultKeys,
  onChange,
}: {
  field: SettingsField;
  values: SettingsDraft;
  reindexKeys?: ReadonlySet<string> | undefined;
  defaultKeys?: ReadonlySet<string> | undefined;
  onChange: (key: string, value: ConfigValue | null) => void;
}): React.ReactElement {
  let control = field.control;
  // Empty, the address for links is the Paperless address: shown as the hint of what is used.
  if (field.key === 'PAPERLESS_PUBLIC_URL' && control.kind === 'text' && typeof values['PAPERLESS_URL'] === 'string') {
    control = { ...control, placeholder: values['PAPERLESS_URL'] };
  }
  const resolved = control === field.control ? field : { ...field, control };
  // A segmented group or a secret's buttons are not one element a label can focus.
  const labellable = control.kind !== 'segmented' && control.kind !== 'secret';
  const controlId = labellable ? `setting-${field.key}` : undefined;
  return (
    <SettingRow
      label={field.label}
      hint={field.hint}
      controlId={controlId}
      isDefault={defaultKeys?.has(field.key) ?? false}
      requiresReindex={reindexKeys?.has(field.key) ?? false}
      inline={control.kind === 'toggle'}
      keys={field.key}
    >
      <FieldControl
        field={resolved}
        value={values[field.key]}
        onChange={onChange}
        {...(controlId !== undefined ? { controlId } : {})}
      />
    </SettingRow>
  );
}

/** The models a page's jobs run on, read-only, each leading to where it is changed. */
function JobLinks({ page, values, catalogue }: { page: SettingsPageModel } & Pick<PageProps, 'values' | 'catalogue'>): React.ReactElement | null {
  const jobs = page.jobs ?? [];
  if (jobs.length === 0) return null;
  return (
    <SettingsGroup label="AI models">
      <ul className={styles['jobs']}>
        {jobs.map((job) => (
          <li key={job}>
            <Link to={`/settings/ai#job-${job}`} className={styles['job']}>
              <span className={styles['job-text']}>
                <span className={styles['job-name']}>{jobs.length === 1 ? 'AI model' : jobDef(job).label}</span>
                <span className={styles['job-summary']}>{jobSummary(values, job, catalogue)}</span>
              </span>
              <span className={styles['change']}>
                Change
                <Icon name="chevron-right" size="small" />
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </SettingsGroup>
  );
}

/**
 * A page of settings: the models its jobs use, then a card per group. A group's "More" fields
 * sit folded at the foot of its card.
 */
export function FieldPage({
  page,
  values,
  onChange,
  reindexKeys,
  defaultKeys,
  catalogue,
  connections,
}: { page: SettingsPageModel } & PageProps): React.ReactElement {
  const rowProps = { values, reindexKeys, defaultKeys, onChange };
  return (
    <>
      <PageHeader title={page.title} description={page.lede} />
      <JobLinks page={page} values={values} catalogue={catalogue} />
      {page.groups.map((group) => (
        <SettingsGroup
          key={group.id}
          title={group.title}
          label={group.title ?? `More ${page.title.toLowerCase()} settings`}
          subtitle={group.subtitle}
          note={group.note}
        >
          {group.fields.map((field) => (
            <React.Fragment key={field.key}>
              <FieldRow field={field} {...rowProps} />
              {/* Whether Paperless answers belongs with what it is reached by. */}
              {field.key === 'PAPERLESS_TOKEN' && (
                <StatusRow
                  name="Paperless"
                  label="Status"
                  status={connections.status('paperless')}
                  onTest={() => connections.test('paperless')}
                />
              )}
            </React.Fragment>
          ))}
          {(group.advanced ?? []).length > 0 && (
            <Disclosure
              summary={`More · ${group.advanced?.length ?? 0}`}
              className={group.fields.length === 0 ? styles['more-alone'] ?? '' : styles['more'] ?? ''}
            >
              {(group.advanced ?? []).map((field) => (
                <FieldRow key={field.key} field={field} {...rowProps} />
              ))}
            </Disclosure>
          )}
        </SettingsGroup>
      ))}
    </>
  );
}
