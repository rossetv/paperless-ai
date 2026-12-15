import React, { useState } from 'react';
import type { Meta, StoryObj } from '@storybook/react-vite';
import { Avatar } from '../../primitives/Avatar/Avatar';
import { Badge } from '../../primitives/Badge/Badge';
import { Brand } from '../../primitives/Brand/Brand';
import { Button } from '../../primitives/Button/Button';
import { Card } from '../../primitives/Card/Card';
import { Checkbox } from '../../primitives/Checkbox/Checkbox';
import { Chip } from '../../primitives/Chip/Chip';
import { CitationMark } from '../../primitives/CitationMark/CitationMark';
import { Disclosure } from '../../primitives/Disclosure/Disclosure';
import { Icon, ICON_NAMES } from '../../primitives/Icon/Icon';
import { IconButton } from '../../primitives/IconButton/IconButton';
import { Input } from '../../primitives/Input/Input';
import { PageHeader } from '../../primitives/PageHeader/PageHeader';
import { Paper, PaperThumb } from '../../primitives/Paper/Paper';
import { RoleBadge } from '../../primitives/RoleBadge/RoleBadge';
import { Segmented } from '../../primitives/Segmented/Segmented';
import { Skeleton } from '../../primitives/Skeleton/Skeleton';
import { Spinner } from '../../primitives/Spinner/Spinner';
import { StatusBadge } from '../../primitives/StatusBadge/StatusBadge';
import { Table } from '../../primitives/Table/Table';
import { TextArea } from '../../primitives/TextArea/TextArea';
import { Text } from '../../primitives/Text/Text';
import { Toggle } from '../../primitives/Toggle/Toggle';
import { Tooltip } from '../../primitives/Tooltip/Tooltip';
import { EmptyState } from '../EmptyState/EmptyState';
import { ErrorState } from '../ErrorState/ErrorState';
import { FilterableListbox } from '../FilterableListbox/FilterableListbox';
import { LoadingState } from '../LoadingState/LoadingState';
import { Menu } from '../Menu/Menu';
import { Modal } from '../Modal/Modal';
import { SearchField } from '../SearchField/SearchField';
import { Select } from '../Select/Select';
import { Tabs } from '../Tabs/Tabs';
import { Toast } from '../Toast/Toast';
import { UserMenu } from '../UserMenu/UserMenu';
import { cn } from '../../../lib/cn';
import glass from '../../../styles/glass.module.css';
import motion from '../../../styles/motion.module.css';
import styles from './StyleGuide.module.css';

/*
 * The living style page: every token, the glass weights, the motion and every
 * primitive and pattern, in the one place a new screen is checked against.
 * Run `npm run storybook` and open Foundation / Style guide.
 */

const COLOURS = [
  'bg', 'text-strong', 'text-primary', 'text-secondary', 'text-tertiary', 'line', 'line-strong',
  'fill-card', 'fill-hover', 'fill', 'fill-strong', 'fill-pressed', 'field-bg', 'scrim',
  'accent', 'accent-hover', 'on-accent', 'accent-wash', 'accent-wash-strong', 'accent-halo',
  'ok', 'ok-wash', 'bad', 'bad-wash', 'neutral-dot', 'paper', 'ink', 'ink-secondary', 'mark',
];
const TYPE: ReadonlyArray<[string, string]> = [
  ['display', 'Ask your documents'],
  ['title-1', 'Connections'],
  ['title-2', 'Add user'],
  ['title-3', 'Your car insurance renews on 14 January.'],
  ['headline', 'Paperless'],
  ['body', 'Where your documents come from, and which AI answers from them.'],
  ['callout', 'Balanced (recommended)'],
  ['footnote', 'Northgate Motor Insurance · 2 Dec'],
  ['caption', 'Sort by'],
  ['micro', 'Library'],
];
const SPACES = ['2', '4', '6', '8', '10', '12', '14', '16', '20', '24', '28', '32', '40', '44', '56', '64', '96', '128'];
const RADII = ['thumb', 'page', 'small', 'field', 'item', 'row', 'card', 'menu', 'toast', 'modal', 'sheet', 'pill'];
const ELEVATIONS = ['card', 'raised', 'float', 'thumb', 'page'];
const SPRING = Array.from({ length: 37 }, (_, i) => {
  const w = (9.5 * i) / 36;
  return 1 - (1 + w) * Math.exp(-w);
});

function Section({ title, children }: { title: string; children: React.ReactNode }): React.ReactElement {
  return (
    <section className={styles['section']}>
      <h2 className={styles['heading']}>{title}</h2>
      {children}
    </section>
  );
}

function Foundations(): React.ReactElement {
  return (
    <>
      <Section title="Colour">
        <div className={styles['swatches']}>
          {COLOURS.map((name) => (
            <div key={name} className={styles['swatch']}>
              <span className={styles['chip']} style={{ background: `var(--colour-${name})` }} />
              <code>--colour-{name}</code>
            </div>
          ))}
        </div>
      </Section>

      <Section title="Type">
        <div>
          {TYPE.map(([size, sample]) => (
            <div key={size} className={styles['scale-row']}>
              <span style={{ fontSize: `var(--font-size-${size})`, lineHeight: 'var(--line-height-title)' }}>{sample}</span>
              <span className={styles['token']}>--font-size-{size}</span>
            </div>
          ))}
        </div>
      </Section>

      <Section title="Space">
        <div>
          {SPACES.map((space) => (
            <div key={space} className={styles['scale-row']}>
              <span className={styles['bar']} style={{ width: `var(--space-${space})` }} />
              <span className={styles['token']}>--space-{space}</span>
            </div>
          ))}
        </div>
      </Section>

      <Section title="Radius and elevation">
        <div className={styles['row']}>
          {RADII.map((radius) => (
            <div key={radius} className={styles['swatch']}>
              <span className={styles['radius']} style={{ borderRadius: `var(--radius-${radius})` }} />
              <code>{radius}</code>
            </div>
          ))}
        </div>
        <div className={styles['row']}>
          {ELEVATIONS.map((elevation) => (
            <span key={elevation} className={styles['elevation']} style={{ boxShadow: `var(--elevation-${elevation})` }}>
              {elevation}
            </span>
          ))}
        </div>
      </Section>

      <Section title="Glass">
        <Text tone="secondary">
          One material in three weights, only for what floats and is touched: bars, the nav, menus, sheets and
          toasts. Never behind text that is read.
        </Text>
        <div className={styles['backdrop']}>
          <PaperThumb width={128} className={styles['backdrop-paper']} />
          <p className={styles['backdrop-text']}>
            Your car insurance with Northgate Motor renews on 14 January. The new premium is £612.40, up from £548.10
            last year.
          </p>
          <div className={cn(styles['glass-bar'], glass['glass'], glass['regular'])}>
            regular: bars and the nav
            <Button size="small">Save</Button>
          </div>
          <div className={cn(styles['glass-bar'], glass['glass'], glass['dense'])}>
            dense: over the paper
            <Button size="small" variant="secondary">
              Open in Paperless
            </Button>
          </div>
          <div className={cn(styles['glass-bar'], glass['glass'], glass['solid'])}>
            solid: menus, sheets, toasts
            <Button size="small" variant="ghost">
              Cancel
            </Button>
          </div>
        </div>
      </Section>
    </>
  );
}

function Motion(): React.ReactElement {
  const [run, setRun] = useState(0);
  const [kind, setKind] = useState('pop-in');
  const points = SPRING.map((y, i) => `${(i / 36) * 100},${(1 - y) * 90 + 5}`).join(' ');
  return (
    <Section title="Motion">
      <Text tone="secondary">
        150ms for small changes, 240ms for most, 350ms for a sheet. Transforms ride one critically damped spring;
        fades ease out. Under reduced motion every entrance is a fade, and nothing ever waits on an animation.
      </Text>
      <svg className={styles['curve']} viewBox="0 0 100 100" preserveAspectRatio="none" aria-label="The spring curve">
        <polyline points={points} vectorEffect="non-scaling-stroke" />
      </svg>
      <div className={styles['row']}>
        {['fade-in', 'pop-in', 'rise-in', 'reveal'].map((name) => (
          <Button
            key={name}
            variant={kind === name ? 'primary' : 'secondary'}
            size="small"
            onClick={() => {
              setKind(name);
              setRun((n) => n + 1);
            }}
          >
            {name}
          </Button>
        ))}
      </div>
      <div className={styles['motion-stage']}>
        <div key={run} className={cn(styles['motion-box'], glass['glass'], glass['solid'], motion[kind])}>
          .{kind}
        </div>
      </div>
    </Section>
  );
}

const USERS = [
  { id: 1, name: 'Alex Morgan', email: 'alex@example.com', role: 'admin' as const, seen: 'Active now' },
  { id: 2, name: 'Sam Reyes', email: 'sam@example.com', role: 'member' as const, seen: '2 days ago' },
];

function Primitives(): React.ReactElement {
  const [provider, setProvider] = useState('openai');
  const [on, setOn] = useState(true);
  const [checked, setChecked] = useState(true);
  const [kind, setKind] = useState('all');
  const [model, setModel] = useState('balanced');
  const [tag, setTag] = useState<string | null>(null);
  return (
    <>
      <Section title="Page header">
        <PageHeader
          title="Users"
          description="People who can ask and browse. Admins can also change these settings."
          actions={<Button icon="plus">Add user</Button>}
        />
      </Section>

      <Section title="Buttons">
        <div className={styles['row']}>
          <Button>Save</Button>
          <Button variant="secondary">Test</Button>
          <Button variant="ghost">Discard</Button>
          <Button variant="destructive">Delete</Button>
          <Button disabled>Save</Button>
        </div>
        <div className={styles['row']}>
          <Button size="small" variant="secondary">
            Replace
          </Button>
          <Button icon="plus">Add user</Button>
          <Button size="large">Add user</Button>
          <IconButton label="Close">
            <Icon name="close" />
          </IconButton>
          <IconButton label="More" size="large">
            <Icon name="more" />
          </IconButton>
        </div>
      </Section>

      <Section title="Fields">
        <div className={styles['stack']}>
          <Input id="sg-name" label="Name" defaultValue="Robin Hale" />
          <Input id="sg-address" label="Address" hint="The address Paperless answers on." placeholder="https://paperless.example.com" />
          <Input id="sg-email" label="Email" defaultValue="robin@" error="This is not an email address." />
          <Input id="sg-off" label="Disabled" defaultValue="Read only" disabled />
          <TextArea id="sg-note" label="Note" rows={3} placeholder="Anything the others should know" />
          <Select
            id="sg-model"
            label="Answer model"
            value={model}
            onChange={setModel}
            options={[
              { value: 'fast', label: 'Fast' },
              { value: 'balanced', label: 'Balanced (recommended)' },
              { value: 'best', label: 'Most capable' },
            ]}
          />
          <FilterableListbox
            id="sg-tag"
            triggerLabel={tag ?? 'Choose a tag'}
            value={tag}
            onSelect={setTag}
            placeholder="Find a tag"
            items={[
              { value: 'insurance', label: 'Insurance', meta: '4' },
              { value: 'bills', label: 'Bills', meta: '12' },
              { value: 'tax', label: 'Tax', meta: '3' },
            ]}
          />
          <SearchField id="sg-search" ariaLabel="Search documents" placeholder="Search 22 documents" onSubmit={() => {}} />
        </div>
      </Section>

      <Section title="Choices">
        <div className={styles['row']}>
          <Segmented
            label="Provider"
            value={provider}
            onChange={setProvider}
            options={[
              { value: 'openai', label: 'OpenAI' },
              { value: 'anthropic', label: 'Anthropic' },
              { value: 'ollama', label: 'Ollama' },
            ]}
          />
          <Toggle label="Index new documents" checked={on} onChange={setOn} />
        </div>
        <Checkbox checked={checked} onChange={setChecked} description="Members can search, but not change settings.">
          Can ask questions
        </Checkbox>
        <div className={styles['row']}>
          {[
            ['all', 'All', 22],
            ['bills', 'Bills', 4],
            ['insurance', 'Insurance', 4],
          ].map(([id, label, count]) => (
            <Chip key={id} count={count as number} selected={kind === id} onClick={() => setKind(id as string)}>
              {label}
            </Chip>
          ))}
          <Chip onRemove={() => {}}>Harbour Mutual</Chip>
        </div>
        <div className={styles['row']}>
          <Badge>Insurance</Badge>
          <Badge variant="accent">New</Badge>
          <RoleBadge role="admin" />
          <RoleBadge role="member" />
        </div>
      </Section>

      <Section title="Status and waiting">
        <div className={styles['stack']}>
          <StatusBadge tone="ok">Connected · 22 documents · checked just now</StatusBadge>
          <StatusBadge tone="danger">No API key for OpenAI. Add one to test and save.</StatusBadge>
          <StatusBadge tone="neutral">Not tested yet</StatusBadge>
          <div className={styles['row']}>
            <Spinner size="small" />
            <Spinner />
            <Spinner size="large" />
          </div>
          <Skeleton variant="text" lines={3} width="full" />
          <div className={styles['row']}>
            <Skeleton variant="circular" />
            <Skeleton width="half" height="control" />
          </div>
        </div>
      </Section>

      <Section title="Cards and rows">
        <Card padding="none">
          <div className={styles['settings-row']}>
            <span className={styles['settings-key']}>Address</span>
            <span className={styles['settings-value']}>
              <Input id="sg-row-address" aria-label="Address" compact defaultValue="https://paperless.example.com" />
            </span>
          </div>
          <div className={styles['settings-row']}>
            <span className={styles['settings-key']}>Status</span>
            <span className={styles['settings-value']}>
              <StatusBadge tone="ok">Connected</StatusBadge>
            </span>
            <Button size="small" variant="secondary">
              Test
            </Button>
          </div>
        </Card>
        <Table
          columns={[
            {
              key: 'name',
              header: 'Name',
              render: (u: (typeof USERS)[number]) => (
                <span className={styles['row']}>
                  <Avatar initials={u.name.split(' ').map((p) => p[0]).join('')} />
                  {u.name}
                </span>
              ),
            },
            { key: 'role', header: 'Role', render: (u) => <RoleBadge role={u.role} /> },
            { key: 'seen', header: 'Last seen', align: 'end', render: (u) => u.seen },
          ]}
          rows={USERS}
          getRowKey={(u) => u.id}
        />
        <Disclosure summary="How this answer was found">
          <Text tone="secondary">Searched 22 documents, read 3, cited 2.</Text>
        </Disclosure>
        <Tabs
          tabs={[
            { id: 'conn', label: 'Connections', content: <Text tone="secondary">Paperless and the AI provider.</Text> },
            { id: 'users', label: 'Users', content: <Text tone="secondary">People who can sign in.</Text> },
            { id: 'index', label: 'Indexing', content: <Text tone="secondary">How documents are picked up.</Text> },
          ]}
        />
      </Section>

      <Section title="Paper">
        <Text variant="body-large">
          Your premium rises to £612.40
          <CitationMark index={1} sourceTitle="Car insurance renewal notice" />
          <CitationMark index={2} sourceTitle="Car insurance policy schedule" />.
        </Text>
        <div className={styles['row']}>
          <PaperThumb />
          <Tooltip content="Car insurance renewal notice">
            <button type="button">Hover for a tooltip</button>
          </Tooltip>
        </div>
        <Paper>
          <h3 className={styles['paper-title']}>Car insurance renewal notice</h3>
          <p>
            Thank you for insuring your car with us. <mark>Your renewal premium is £612.40</mark>, payable from 14
            January 2027.
          </p>
          <p>If you do nothing, your policy renews on the same terms.</p>
        </Paper>
      </Section>

      <Section title="Icons and marks">
        <div className={styles['row']}>
          <Brand />
          <Brand size={20} />
          <Avatar initials="AM" />
        </div>
        <div className={styles['icons']}>
          {ICON_NAMES.map((name) => (
            <span key={name} className={styles['icon-cell']}>
              <Icon name={name} />
              {name}
            </span>
          ))}
        </div>
      </Section>
    </>
  );
}

function Patterns(): React.ReactElement {
  const [sort, setSort] = useState('newest');
  const [modalOpen, setModalOpen] = useState(false);
  const [toast, setToast] = useState<'info' | 'error' | null>(null);
  return (
    <>
      <Section title="Menus">
        <div className={styles['row']}>
          <Menu
            label="Sort by"
            title="Sort by"
            selected={sort}
            onSelect={setSort}
            items={[
              { id: 'newest', label: 'Newest' },
              { id: 'oldest', label: 'Oldest' },
              { id: 'title', label: 'Title' },
              { id: 'sender', label: 'Sender' },
            ]}
            renderTrigger={(trigger) => (
              <Button variant="secondary" icon="sort" {...trigger}>
                {sort[0]?.toUpperCase() + sort.slice(1)}
              </Button>
            )}
          />
          <Menu
            label="Show"
            title="Show"
            selected="all"
            onSelect={() => {}}
            items={[
              { id: 'all', label: 'All kinds', count: 22 },
              { id: 'bills', label: 'Bills', count: 4 },
              { id: 'insurance', label: 'Insurance', count: 4 },
            ]}
            renderTrigger={(trigger) => (
              <Button variant="ghost" icon="filter" {...trigger}>
                All kinds
              </Button>
            )}
          />
          <UserMenu
            initials="AM"
            displayName="Alex Morgan"
            email="alex@example.com"
            actions={[{ id: 'account', label: 'Your account', onSelect: () => {} }]}
            onSignOut={() => {}}
          />
        </div>
      </Section>

      <Section title="Dialogs and toasts">
        <div className={styles['row']}>
          <Button variant="secondary" onClick={() => setModalOpen(true)}>
            Open a dialog
          </Button>
          <Button variant="secondary" onClick={() => setToast('info')}>
            Show a toast
          </Button>
          <Button variant="secondary" onClick={() => setToast('error')}>
            Show an error toast
          </Button>
        </div>
        <Modal
          isOpen={modalOpen}
          title="Add user"
          description="They get an email with a link to set a password."
          onClose={() => setModalOpen(false)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setModalOpen(false)}>
                Cancel
              </Button>
              <Button onClick={() => setModalOpen(false)}>Add user</Button>
            </>
          }
        >
          <Input id="sg-modal-name" label="Name" />
          <Input id="sg-modal-email" label="Email" type="email" />
        </Modal>
        {toast !== null && (
          <Toast
            variant={toast}
            message={toast === 'info' ? 'Settings saved.' : 'Could not reach Paperless. Nothing was saved.'}
            onDismiss={() => setToast(null)}
            dismissAfterMs={5000}
          />
        )}
      </Section>

      <Section title="Empty, error and loading">
        <EmptyState message="No documents match “zzz”." action={<Button variant="secondary">Show all documents</Button>} />
        <ErrorState message="Could not load the library." detail="Paperless did not answer in time." onRetry={() => {}} />
        <LoadingState label="Loading documents" />
      </Section>
    </>
  );
}

function StyleGuide({ part }: { part: 'all' | 'foundations' | 'motion' | 'primitives' | 'patterns' }): React.ReactElement {
  return (
    <div className={styles['page']}>
      {(part === 'all' || part === 'foundations') && <Foundations />}
      {(part === 'all' || part === 'motion') && <Motion />}
      {(part === 'all' || part === 'primitives') && <Primitives />}
      {(part === 'all' || part === 'patterns') && <Patterns />}
    </div>
  );
}

const meta = {
  title: 'Foundation/Style guide',
  component: StyleGuide,
  parameters: { layout: 'fullscreen' },
} satisfies Meta<typeof StyleGuide>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Everything: Story = { args: { part: 'all' } };
export const Foundations_: Story = { name: 'Foundations', args: { part: 'foundations' } };
export const Motion_: Story = { name: 'Motion', args: { part: 'motion' } };
export const Primitives_: Story = { name: 'Primitives', args: { part: 'primitives' } };
export const Patterns_: Story = { name: 'Patterns', args: { part: 'patterns' } };
