import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Menu, type MenuProps } from './Menu';

const SORTS = [
  { id: 'newest', label: 'Newest' },
  { id: 'oldest', label: 'Oldest' },
  { id: 'title', label: 'Title' },
];

function renderMenu(props: Partial<MenuProps> = {}) {
  const onSelect = vi.fn();
  render(
    <Menu
      label="Sort by"
      title="Sort by"
      items={SORTS}
      onSelect={onSelect}
      renderTrigger={(trigger) => (
        <button type="button" {...trigger}>
          Sort
        </button>
      )}
      {...props}
    />,
  );
  return { onSelect, trigger: screen.getByRole('button', { name: 'Sort' }) };
}

function mockPhone(matches: boolean): void {
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: matches && query.includes('700px'), media: query }));
}

afterEach(() => vi.unstubAllGlobals());

describe('Menu', () => {
  it('opens a named menu from its trigger', async () => {
    const { trigger } = renderMenu();
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(trigger);
    expect(screen.getByRole('menu', { name: 'Sort by' })).toBeInTheDocument();
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    expect(trigger).toHaveAttribute('aria-controls', screen.getByRole('menu').id);
  });

  it('marks the chosen item of a pick-one menu and puts focus on it', async () => {
    const { trigger } = renderMenu({ selected: 'title' });
    await userEvent.click(trigger);
    const title = screen.getByRole('menuitemradio', { name: 'Title' });
    expect(title).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('menuitemradio', { name: 'Newest' })).toHaveAttribute('aria-checked', 'false');
    expect(title).toHaveFocus();
  });

  it('is a menu of plain actions when nothing is selected', async () => {
    const { trigger } = renderMenu();
    await userEvent.click(trigger);
    expect(screen.queryAllByRole('menuitemradio')).toHaveLength(0);
    expect(screen.getByRole('menuitem', { name: 'Newest' })).toHaveFocus();
  });

  it('reports the pick, closes and gives focus back to the trigger', async () => {
    const { trigger, onSelect } = renderMenu({ selected: 'newest' });
    await userEvent.click(trigger);
    await userEvent.keyboard('{ArrowDown}{Enter}');
    expect(onSelect).toHaveBeenCalledWith('oldest');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('skips a disabled item and does not pick it', async () => {
    const { trigger, onSelect } = renderMenu({
      items: [SORTS[0]!, { id: 'oldest', label: 'Oldest', disabled: true }, SORTS[2]!],
    });
    await userEvent.click(trigger);
    await userEvent.keyboard('{ArrowDown}');
    expect(screen.getByRole('menuitem', { name: 'Title' })).toHaveFocus();
    await userEvent.click(screen.getByRole('menuitem', { name: 'Oldest' }));
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('opens from the keyboard with an arrow key on the trigger', async () => {
    const { trigger } = renderMenu();
    trigger.focus();
    await userEvent.keyboard('{ArrowDown}');
    expect(screen.getByRole('menu')).toBeInTheDocument();
  });

  it('shows each item count', async () => {
    const { trigger } = renderMenu({ items: [{ id: 'bills', label: 'Bills', count: 4 }] });
    await userEvent.click(trigger);
    expect(screen.getByRole('menuitem', { name: 'Bills 4' })).toBeInTheDocument();
  });

  it('closes on a pointer-down outside it', async () => {
    const { trigger } = renderMenu();
    await userEvent.click(trigger);
    await userEvent.click(document.body);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('on a phone, opens as a sheet that its scrim closes', async () => {
    mockPhone(true);
    const { trigger } = renderMenu();
    await userEvent.click(trigger);
    const menu = screen.getByRole('menu');
    const sheet = menu.closest('[data-sheet]');
    expect(sheet).not.toBeNull();
    const scrim = sheet?.parentElement?.querySelector('[data-scrim]');
    await userEvent.click(scrim as Element);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('opens as a popover on a wide screen', async () => {
    mockPhone(false);
    const { trigger } = renderMenu();
    await userEvent.click(trigger);
    expect(screen.getByRole('menu').closest('[data-sheet]')).toBeNull();
  });

  it('keeps the popover, padding included, 12px from the window edge', async () => {
    mockPhone(false);
    // The list is 224 wide and its padded popover 236: only the popover's width clears the edge.
    vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockImplementation(function (this: HTMLElement) {
      return this.getAttribute('role') === 'menu' ? 224 : 236;
    });
    const { trigger } = renderMenu();
    vi.spyOn(trigger, 'getBoundingClientRect').mockReturnValue(new DOMRect(window.innerWidth - 60, 10, 36, 36));
    await userEvent.click(trigger);
    const popover = screen.getByRole('menu').parentElement as HTMLElement;
    expect(parseFloat(popover.style.left)).toBe(window.innerWidth - 236 - 12);
  });
});
