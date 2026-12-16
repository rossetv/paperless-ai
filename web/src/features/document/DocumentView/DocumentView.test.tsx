import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, cleanup, render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ApiError, getDocumentText } from '../../../api/client';
import type { DocumentText } from '../../../api/types';
import type { CitedPassage } from '../../../api/ask';
import { DocumentView } from './DocumentView';

vi.mock('../../../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/client')>()),
  getDocumentText: vi.fn(),
}));

const mockGetText = getDocumentText as ReturnType<typeof vi.fn>;

const TEXT =
  '--- Page 1 ---\nDear Alex,\nYour policy renews on\n3 January 2027.\n\n--- Page 2 ---\nAnnual premium £612.40, paid monthly.';

function textOf(text: string, extra: Partial<DocumentText> = {}): DocumentText {
  return { id: 5, text, truncated: false, total_chars: text.length, ...extra };
}

function renderView(props: { passages?: CitedPassage[]; cited?: boolean; onUnmarked?: () => void } = {}): void {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <DocumentView
        documentId={5}
        title="Car insurance renewal"
        passages={props.passages ?? [{ text: 'your policy renews on 3 January 2027.', page_hint: 1 }]}
        cited={props.cited ?? true}
        {...(props.onUnmarked !== undefined ? { onUnmarked: props.onUnmarked } : {})}
      />
    </QueryClientProvider>,
  );
}

const marks = (): string[] => Array.from(document.querySelectorAll('mark')).map((m) => m.textContent ?? '');

let scrolled: Array<{ text: string; options: ScrollIntoViewOptions | undefined }>;

let pdfFetch: ReturnType<typeof vi.fn>;

function pdfAnswers(status: number, type: string): void {
  pdfFetch.mockResolvedValue(new Response('x', { status, headers: { 'Content-Type': type } }));
}

beforeEach(() => {
  // jsdom draws nothing, so it cannot say what is under a point.
  document.elementFromPoint = () => null;
  pdfFetch = vi.fn();
  pdfAnswers(206, 'application/pdf');
  vi.stubGlobal('fetch', pdfFetch);
  mockGetText.mockReset().mockResolvedValue(textOf(TEXT));
  localStorage.clear();
  scrolled = [];
  Element.prototype.scrollIntoView = function (this: Element, options?: boolean | ScrollIntoViewOptions) {
    scrolled.push({ text: this.textContent ?? '', options: typeof options === 'object' ? options : undefined });
  };
});

afterEach(() => {
  delete (Element.prototype as Partial<Element>).scrollIntoView;
  vi.unstubAllGlobals();
});

describe('DocumentView', () => {
  it('opened from a citation, marks the passage in the text and scrolls to it', async () => {
    renderView();
    expect(screen.getByRole('status')).toHaveTextContent(/loading the text/i);
    await waitFor(() => expect(marks()).toEqual(['Your policy renews on\n3 January 2027.']));
    expect(mockGetText).toHaveBeenCalledWith(5);
    expect(scrolled.map((s) => s.text)).toEqual(['Your policy renews on\n3 January 2027.']);
    expect(scrolled[0]?.options).toMatchObject({ block: 'center', behavior: 'smooth' });
  });

  it('shows the text’s page markers as page breaks, not as raw markers', async () => {
    renderView();
    await screen.findByText('Page 2');
    expect(screen.queryByText(/--- Page/)).not.toBeInTheDocument();
  });

  it('steps between several marks, in reading order', async () => {
    renderView({
      passages: [{ text: 'Annual premium £612.40' }, { text: 'Your policy renews on 3 January 2027.' }],
    });
    await screen.findByText('1 of 2');
    const previous = screen.getByRole('button', { name: 'Previous passage' });
    const next = screen.getByRole('button', { name: 'Next passage' });
    expect(previous).toBeDisabled();

    fireEvent.click(next);
    expect(screen.getByText('2 of 2')).toBeInTheDocument();
    expect(scrolled.at(-1)?.text).toBe('Annual premium £612.40');
    expect(next).toBeDisabled();

    fireEvent.click(previous);
    expect(screen.getByText('1 of 2')).toBeInTheDocument();
    expect(scrolled.at(-1)?.text).toBe('Your policy renews on\n3 January 2027.');
  });

  it('offers no stepper for a single mark', async () => {
    renderView();
    await waitFor(() => expect(marks()).toHaveLength(1));
    expect(screen.queryByRole('button', { name: 'Next passage' })).not.toBeInTheDocument();
  });

  it('jumps instead of gliding to the mark when motion is reduced', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({ matches: query.includes('reduce'), media: query }));
    renderView();
    await waitFor(() => expect(scrolled).toHaveLength(1));
    expect(scrolled[0]?.options).toMatchObject({ behavior: 'auto' });
  });

  it('keeps the PDF one tap away, opened at the first passage’s page', async () => {
    renderView();
    await waitFor(() => expect(marks()).toHaveLength(1));
    fireEvent.click(screen.getByRole('radio', { name: 'Page' }));
    expect(screen.getByTitle(/pdf$/i).getAttribute('src')).toMatch(/#.*\bpage=1\b/);
    expect(marks()).toEqual([]);

    fireEvent.click(screen.getByRole('radio', { name: 'Text' }));
    expect(marks()).toHaveLength(1);
  });

  it('without a citation shows the PDF first, and asks for the text only when Text is chosen', async () => {
    renderView({ cited: false, passages: [] });
    expect(screen.getByTitle(/pdf$/i)).toBeInTheDocument();
    expect(mockGetText).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('radio', { name: 'Text' }));
    expect(await screen.findByText(/Dear Alex/)).toBeInTheDocument();
    expect(screen.queryByTitle(/pdf$/i)).not.toBeInTheDocument();
  });

  it('opens the next document on the view chosen last', async () => {
    renderView({ cited: false, passages: [] });
    fireEvent.click(screen.getByRole('radio', { name: 'Text' }));
    await screen.findByText(/Dear Alex/);
    cleanup();

    renderView({ cited: false, passages: [] });
    expect(await screen.findByText(/Dear Alex/)).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Text' })).toHaveAttribute('aria-checked', 'true');
  });

  it('copies the text as it reads, without the page markers', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    renderView({ cited: false, passages: [] });
    fireEvent.click(screen.getByRole('radio', { name: 'Text' }));
    fireEvent.click(await screen.findByRole('button', { name: /copy/i }));
    expect(writeText).toHaveBeenCalledTimes(1);
    const copied = writeText.mock.calls[0]?.[0] as string;
    expect(copied).toContain('Dear Alex,');
    expect(copied).toContain('Annual premium £612.40');
    expect(copied).not.toMatch(/--- Page/);
    expect(await screen.findByRole('button', { name: /copied/i })).toBeInTheDocument();
  });

  it('offers no copy button on the page view', () => {
    renderView({ cited: false, passages: [] });
    expect(screen.queryByRole('button', { name: /copy/i })).not.toBeInTheDocument();
    expect(document.querySelector('[inert]')).toBeNull();
  });

  it('names its copy button where it can be seen, not only to a screen reader', async () => {
    renderView({ cited: false, passages: [] });
    fireEvent.click(screen.getByRole('radio', { name: 'Text' }));
    const copy = await screen.findByRole('button', { name: /copy/i });
    expect(copy).toHaveTextContent('Copy');
  });

  it('says plainly when the text could not be copied, and never that it was', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    renderView({ cited: false, passages: [] });
    fireEvent.click(screen.getByRole('radio', { name: 'Text' }));
    fireEvent.click(await screen.findByRole('button', { name: /copy/i }));
    expect(await screen.findByRole('status')).toHaveTextContent(/couldn.t copy/i);
    expect(screen.queryByRole('button', { name: /copied/i })).toBeNull();
  });

  it('shows a failed copy on the button itself, with no notice floating over the page, then offers Copy again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    renderView({ cited: false, passages: [] });
    fireEvent.click(screen.getByRole('radio', { name: 'Text' }));
    fireEvent.click(await screen.findByRole('button', { name: /copy/i }));
    expect(await screen.findByRole('status')).toHaveTextContent(/couldn.t copy/i);
    expect(screen.getByRole('button', { name: /^copy$/i })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
    // Nothing is portalled out over the page: the only notice is the one inside the document's bar.
    expect(document.body.children).toHaveLength(1);

    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
    vi.useRealTimers();
  });

  it('says Paperless is slow once the text has loaded a while, and not before', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockGetText.mockReturnValue(new Promise(() => undefined));
    renderView({ cited: false, passages: [] });
    fireEvent.click(screen.getByRole('radio', { name: 'Text' }));
    expect(await screen.findByText('Loading the text')).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(screen.queryByText(/slow to answer/)).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(screen.getByRole('status')).toHaveTextContent(/Loading the text.*Paperless is slow to answer/);
    vi.useRealTimers();
  });

  it('offers the text when the page cannot be shown', async () => {
    pdfAnswers(502, 'application/json');
    renderView({ cited: false, passages: [] });
    fireEvent.click(await screen.findByRole('button', { name: 'Show the text' }));
    expect(await screen.findByText(/Dear Alex/)).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Page' })).toBeInTheDocument();
  });

  it('on a phone, offers no link to a PDF the server cannot send', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query.includes('width'),
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    pdfAnswers(502, 'application/json');
    renderView({ cited: false, passages: [] });
    expect(await screen.findByText("Couldn't load the preview")).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Open the PDF' })).not.toBeInTheDocument();
  });

  it('tries the page again when asked after it could not be shown', async () => {
    pdfAnswers(502, 'application/json');
    renderView({ cited: false, passages: [] });
    const retry = await screen.findByRole('button', { name: 'Try again' });
    pdfAnswers(206, 'application/pdf');
    fireEvent.click(retry);
    await waitFor(() => expect(pdfFetch).toHaveBeenCalledTimes(2));
    expect(screen.getByTitle(/pdf$/i)).toBeInTheDocument();
    expect(screen.queryByText("Couldn't load the preview")).not.toBeInTheDocument();
  });

  it('marks nothing and reports it when no passage is in the text', async () => {
    const onUnmarked = vi.fn();
    renderView({ passages: [{ text: 'Not in this document at all' }], onUnmarked });
    await screen.findByText(/Dear Alex/);
    expect(marks()).toEqual([]);
    expect(onUnmarked).toHaveBeenCalledTimes(1);
  });

  it('says the text could not be loaded, retries, and reports nothing was marked', async () => {
    const onUnmarked = vi.fn();
    mockGetText.mockRejectedValueOnce(new ApiError(502, 'Paperless-ngx upstream error'));
    renderView({ onUnmarked });
    expect(await screen.findByRole('alert')).toHaveTextContent(/couldn't load the document's text/i);
    expect(onUnmarked).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /try again/i }));
    await waitFor(() => expect(marks()).toHaveLength(1));
  });

  it('says when the text was cut short', async () => {
    mockGetText.mockResolvedValue(textOf(TEXT, { truncated: true, total_chars: 90_000 }));
    renderView();
    expect(await screen.findByText(/the text stops here/i)).toBeInTheDocument();
  });

  it('says when the text comes from the search index because Paperless is down', async () => {
    mockGetText.mockResolvedValue(textOf(TEXT, { source: 'index' }));
    renderView();
    expect(await screen.findByText(/text saved in the search index/i)).toBeInTheDocument();
  });

  it('says nothing about the source when Paperless sent the text', async () => {
    mockGetText.mockResolvedValue(textOf(TEXT, { source: 'paperless' }));
    renderView();
    expect(await screen.findByText(/Dear Alex/)).toBeInTheDocument();
    expect(screen.queryByText(/search index/i)).not.toBeInTheDocument();
  });

  it('says a document with no text has none', async () => {
    mockGetText.mockResolvedValue(textOf('  \n'));
    renderView();
    expect(await screen.findByText(/this document has no text yet/i)).toBeInTheDocument();
  });
});
