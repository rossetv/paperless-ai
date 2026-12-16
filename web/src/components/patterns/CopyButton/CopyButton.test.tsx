import React from 'react';
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { CopyButton } from './CopyButton';

beforeEach(() => {
  // jsdom draws nothing, so it cannot say what is under a point.
  document.elementFromPoint = () => null;
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('CopyButton', () => {
  it('tells a refused copy for a few seconds, then clears it, with the button always named Copy after the failure has been read', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: () => Promise.reject(new Error('no')) } });
    document.execCommand = () => false;
    render(<CopyButton text="hello" />);
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByRole('status')).toHaveTextContent(/couldn.t copy/i);
    expect(screen.queryByRole('alert')).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(screen.getByRole('status')).toHaveTextContent(/couldn.t copy/i);
    await act(() => vi.advanceTimersByTimeAsync(1500));
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
  });
});
