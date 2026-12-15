import React from 'react';
import { Link } from 'react-router-dom';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { cn } from '../../../lib/cn';
import { SETTINGS_PLACES, SETTINGS_ROOT } from '../../shell/settingsNav';
import { ReadinessChecklist } from '../ReadinessChecklist/ReadinessChecklist';
import { SettingsGroup } from '../SettingsGroup/SettingsGroup';
import type { StatusTone } from '../StatusRow/StatusRow';
import type { PageProps } from '../pageProps';
import { plural, useSummaries } from './summaries';
import type { Summaries } from './summaries';
import styles from './Overview.module.css';

function Dot({ tone }: { tone: StatusTone }): React.ReactElement {
  return <span className={cn(styles['dot'], styles[tone])} aria-hidden="true" />;
}

function Line({
  to,
  label,
  children,
}: {
  to: string;
  label: string;
  children: React.ReactNode;
}): React.ReactElement {
  return (
    <li>
      <Link to={to} className={styles['row']}>
        <span className={styles['label']}>{label}</span>
        <span className={styles['state']}>{children}</span>
        <Icon name="chevron-right" size="small" className={styles['chevron']} />
      </Link>
    </li>
  );
}

/**
 * The Settings overview on a wide screen: what is left to set up, then how each part is doing,
 * each line leading to its page.
 */
export function Overview(props: PageProps): React.ReactElement {
  const s = useSummaries(props);
  const people = [
    s.users === undefined ? undefined : plural(s.users, 'person', 'people'),
    s.keys === undefined ? undefined : plural(s.keys, 'API key', 'API keys'),
  ]
    .filter((part) => part !== undefined)
    .join(' · ');
  return (
    <>
      <PageHeader title="Overview" description="How each part of Paperless AI is doing." />
      {props.alert}
      <ReadinessChecklist />
      <SettingsGroup title="Status">
        <ul className={styles['lines']}>
          <Line to="/settings/paperless" label="Paperless">
            <Dot tone={s.paperless.tone} />
            {s.paperless.label}
          </Line>
          <Line to="/settings/ai" label="AI">
            <span className={styles['providers']}>
              {s.providers.map((provider) => (
                <span key={provider.name} className={styles['provider']}>
                  <Dot tone={provider.tone} />
                  {provider.name} · {provider.label}
                </span>
              ))}
            </span>
          </Line>
          <Line to="/index" label="Index">
            {s.index === undefined ? (
              'Not known'
            ) : (
              <>
                <Dot tone={s.index.tone} />
                {s.index.label}
              </>
            )}
          </Line>
          <Line to="/settings/users" label="People">
            {people === '' ? 'Loading…' : people}
          </Line>
        </ul>
      </SettingsGroup>
    </>
  );
}

/** Each place's state, as the phone's list shows it under the place's name. */
function subtitleFor(to: string, s: Summaries): string | undefined {
  switch (to) {
    case '/settings/paperless':
      return s.paperless.label;
    case '/settings/ai':
      return s.ai;
    case '/settings/reading':
      return s.reading;
    case '/settings/sorting':
      return s.sorting;
    case '/settings/search':
      return s.search;
    case '/settings/users':
      return s.users === undefined ? undefined : plural(s.users, 'person', 'people');
    case '/settings/keys':
      return s.keys === undefined ? undefined : plural(s.keys, 'key', 'keys');
    case '/index':
      return s.index?.label;
    case '/settings/system':
      return s.system;
    default:
      return undefined;
  }
}

/**
 * Settings on a phone: a grouped list, as in the phone's own settings, each row showing its
 * state and opening its page. What is left to set up comes first.
 */
export function SettingsList(props: PageProps): React.ReactElement {
  const s = useSummaries(props);
  return (
    <>
      <PageHeader title="Settings" />
      {props.alert}
      <ReadinessChecklist />
      {SETTINGS_PLACES.filter((group) => group.title !== null).map((group) => (
        <section key={group.title} className={styles['list-group']} aria-label={group.title ?? ''}>
          <h2 className={styles['list-title']}>{group.title}</h2>
          <ul className={styles['list']}>
            {group.places
              .filter((place) => place.to !== SETTINGS_ROOT)
              .map((place) => {
                const subtitle = subtitleFor(place.to, s);
                return (
                  <li key={place.to}>
                    <Link to={place.to} className={styles['item']}>
                      <span className={styles['item-text']}>
                        <span className={styles['item-name']}>{place.label}</span>
                        {subtitle !== undefined && <span className={styles['item-state']}>{subtitle}</span>}
                      </span>
                      <Icon name="chevron-right" size="small" className={styles['chevron']} />
                    </Link>
                  </li>
                );
              })}
          </ul>
        </section>
      ))}
    </>
  );
}
