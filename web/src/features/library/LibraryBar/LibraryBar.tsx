import React from 'react';
import { Menu, type MenuItem } from '../../../components/patterns/Menu/Menu';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { cn } from '../../../lib/cn';
import glass from '../../../styles/glass.module.css';
import { SORT_CHOICES, type SortChoice } from '../LibraryScreen/librarySort';
import styles from './LibraryBar.module.css';

export interface LibraryBarProps {
  searchText: string;
  onSearchTextChange: (text: string) => void;
  /** Called at once on Enter, and when the field is emptied; typing in between goes to `onSearchTextChange`. */
  onSearch: (text: string) => void;
  searchPlaceholder: string;
  /** The kind menu; left out on a phone, where the kinds are chips under the title. */
  kind?: { label: string; items: ReadonlyArray<MenuItem>; selected: string; onSelect: (id: string) => void };
  sort: SortChoice;
  onSortSelect: (id: string) => void;
}

const SORT_ITEMS: ReadonlyArray<MenuItem> = SORT_CHOICES.map((c) => ({ id: c.id, label: c.label }));

/** The glass bar along the foot of the screen: search, then the kind and the order. */
export function LibraryBar({
  searchText,
  onSearchTextChange,
  onSearch,
  searchPlaceholder,
  kind,
  sort,
  onSortSelect,
}: LibraryBarProps): React.ReactElement {
  return (
    <div className={cn(styles['bar'], glass['glass'], glass['regular'])}>
      <form
        className={styles['find']}
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          onSearch(searchText);
        }}
      >
        <Icon name="search" size="small" className={styles['find-icon']} />
        <input
          type="search"
          aria-label="Search the library"
          placeholder={searchPlaceholder}
          value={searchText}
          onChange={(event) => {
            onSearchTextChange(event.target.value);
            if (event.target.value === '') onSearch('');
          }}
          className={styles['input']}
          autoComplete="off"
          autoCorrect="off"
          spellCheck={false}
          enterKeyHint="search"
        />
      </form>
      {kind !== undefined && (
        <>
          <span className={styles['sep']} aria-hidden="true" />
          <Menu
            label="Kind"
            title="Show"
            placement="above"
            items={kind.items}
            selected={kind.selected}
            onSelect={kind.onSelect}
            renderTrigger={(props) => (
              <button type="button" className={styles['tool']} {...props}>
                <Icon name="filter" size="small" />
                <span className={styles['tool-label']}>{kind.label}</span>
              </button>
            )}
          />
        </>
      )}
      <Menu
        label="Sort by"
        title="Sort by"
        placement="above"
        items={SORT_ITEMS}
        selected={sort.id}
        onSelect={onSortSelect}
        renderTrigger={(props) => (
          <button type="button" className={styles['tool']} aria-label={`Sort: ${sort.label}`} {...props}>
            <Icon name="sort" size="small" />
            <span className={styles['tool-label']}>{sort.label}</span>
          </button>
        )}
      />
    </div>
  );
}
