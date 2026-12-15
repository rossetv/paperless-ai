import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SaveBar } from './SaveBar';

function renderBar(props: Partial<Parameters<typeof SaveBar>[0]> = {}) {
  return render(
    <SaveBar dirtyCount={0} isPending={false} onDiscard={() => {}} onSave={() => {}} {...props} />,
  );
}

describe('SaveBar', () => {
  it('is visually hidden when dirtyCount is zero', () => {
    const { container } = renderBar({ dirtyCount: 0 });
    const bar = container.firstElementChild as HTMLElement;
    expect(bar.className).toMatch(/hidden/);
    expect(bar).toHaveAttribute('inert', '');
    expect(bar).not.toHaveAttribute('data-save-bar');
  });

  it('is visible when dirtyCount is greater than zero', () => {
    const { container } = renderBar({ dirtyCount: 1 });
    const bar = container.firstElementChild as HTMLElement;
    expect(bar.className).not.toMatch(/hidden/);
    expect(bar).not.toHaveAttribute('inert');
    expect(bar).toHaveAttribute('data-save-bar', 'shown');
  });

  it('carries aria-live and aria-atomic for screen-reader announcements', () => {
    const { container } = renderBar({ dirtyCount: 1 });
    const bar = container.firstElementChild as HTMLElement;
    expect(bar).toHaveAttribute('aria-live', 'polite');
    expect(bar).toHaveAttribute('aria-atomic', 'true');
  });

  it('shows the unsaved change count', () => {
    renderBar({ dirtyCount: 3 });
    expect(screen.getByText(/3 unsaved changes/i)).toBeInTheDocument();
  });

  it('uses singular "change" when dirtyCount is 1', () => {
    renderBar({ dirtyCount: 1 });
    expect(screen.getByText(/1 unsaved change/i)).toBeInTheDocument();
  });

  it('renders a Discard button', () => {
    renderBar({ dirtyCount: 2 });
    expect(screen.getByRole('button', { name: /discard/i })).toBeInTheDocument();
  });

  it('renders a Save button', () => {
    renderBar({ dirtyCount: 2 });
    expect(screen.getByRole('button', { name: 'Save' })).toBeInTheDocument();
  });

  it('keeps both buttons focusable but ignores them while pending', async () => {
    const onSave = vi.fn();
    const onDiscard = vi.fn();
    const { container } = renderBar({ dirtyCount: 2, isPending: true, onSave, onDiscard });
    const discard = screen.getByRole('button', { name: /discard/i });
    const saving = screen.getByRole('button', { name: /saving/i });
    expect(discard).toBeEnabled();
    expect(saving).toBeEnabled();
    await userEvent.click(discard);
    await userEvent.click(saving);
    expect(onSave).not.toHaveBeenCalled();
    expect(onDiscard).not.toHaveBeenCalled();
    expect(container.firstElementChild).toHaveAttribute('aria-busy', 'true');
    expect(saving.className).toMatch(/waiting/);
  });

  it('calls onDiscard when Discard is clicked', async () => {
    const onDiscard = vi.fn();
    renderBar({ dirtyCount: 2, onDiscard });
    await userEvent.click(screen.getByRole('button', { name: /discard/i }));
    expect(onDiscard).toHaveBeenCalledOnce();
  });

  it('calls onSave when Save is clicked', async () => {
    const onSave = vi.fn();
    renderBar({ dirtyCount: 2, onSave });
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(onSave).toHaveBeenCalledOnce();
  });

  it('says nothing of re-indexing when no changed key needs it', () => {
    renderBar({ dirtyCount: 1 });
    expect(screen.queryByText(/re-index/i)).toBeNull();
    expect(screen.getByRole('button', { name: 'Save' })).toBeInTheDocument();
  });

  it('warns that saving re-indexes, and Save says so, when a changed key needs it', () => {
    renderBar({ dirtyCount: 1, reindexPending: true });
    expect(screen.getByText('Saving re-indexes every document')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save and re-index' })).toBeInTheDocument();
  });

  it('names a missing key or address, leads to it, and will not save until it is there', async () => {
    const onSave = vi.fn();
    const onFix = vi.fn();
    renderBar({ dirtyCount: 1, onSave, missingKey: { message: 'Ollama needs an address', onFix } });
    const save = screen.getByRole('button', { name: 'Save' });
    expect(save).toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(save);
    expect(onSave).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'Ollama needs an address' }));
    expect(onFix).toHaveBeenCalledOnce();
  });

  /** Matches the one element reading exactly `text`, though the count and breakdown are separate spans. */
  // The innermost element holding the whole text, though the count and breakdown are separate spans.
  const wholeText = (text: string) => (_: string, el: Element | null) =>
    el?.textContent === text && !Array.from(el.children).some((child) => child.textContent === text);

  it('itemises provider, model and effort changes after the count', () => {
    renderBar({
      dirtyCount: 10,
      changedKeys: [
        'OCR_PROVIDER',
        'CLASSIFY_PROVIDER',
        'SEARCH_PLANNER_PROVIDER',
        'SEARCH_JUDGE_PROVIDER',
        'SEARCH_ANSWER_PROVIDER',
        'OCR_MODELS',
        'CLASSIFY_MODELS',
        'SEARCH_PLANNER_MODEL',
        'SEARCH_JUDGE_MODEL',
        'SEARCH_ANSWER_MODEL',
      ],
    });
    expect(screen.getByText(wholeText('10 unsaved changes · 5 providers, 5 models'))).toBeInTheDocument();
  });

  it('adds efforts, keeps singular nouns right and does not itemise other changes', () => {
    renderBar({
      dirtyCount: 4,
      changedKeys: ['OCR_PROVIDER', 'OCR_MODELS', 'OCR_REASONING_EFFORT', 'SEARCH_TOP_K'],
    });
    expect(
      screen.getByText(wholeText('4 unsaved changes · 1 provider, 1 model, 1 effort')),
    ).toBeInTheDocument();
  });

  it('shows only the count when no provider, model or effort changed', () => {
    renderBar({ dirtyCount: 2, changedKeys: ['SEARCH_TOP_K', 'CHUNK_SIZE'] });
    expect(screen.getByText('2 unsaved changes')).toBeInTheDocument();
  });
});
