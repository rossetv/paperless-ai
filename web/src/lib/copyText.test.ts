import { afterEach, describe, expect, it, vi } from 'vitest';
import { copyText } from './copyText';

function withClipboard(clipboard: Partial<Clipboard> | undefined): void {
  vi.stubGlobal('navigator', { ...navigator, clipboard });
}

function withExecCommand(result: boolean | Error): ReturnType<typeof vi.fn> {
  const exec = vi.fn((command: string) => {
    if (result instanceof Error) throw result;
    return command === 'copy' && result;
  });
  Object.defineProperty(document, 'execCommand', { value: exec, configurable: true });
  return exec;
}

afterEach(() => {
  vi.unstubAllGlobals();
  Reflect.deleteProperty(document, 'execCommand');
});

describe('copyText', () => {
  it('writes through the clipboard API where the page has one', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    withClipboard({ writeText });
    const exec = withExecCommand(true);
    await expect(copyText('hello')).resolves.toBe(true);
    expect(writeText).toHaveBeenCalledWith('hello');
    expect(exec).not.toHaveBeenCalled();
  });

  it('copies through a selected hidden field over plain http, where there is no clipboard API', async () => {
    withClipboard(undefined);
    let selected = '';
    const exec = withExecCommand(true);
    exec.mockImplementation(() => {
      const field = document.activeElement as HTMLTextAreaElement;
      selected = field.value.slice(field.selectionStart, field.selectionEnd);
      return true;
    });
    const button = document.body.appendChild(document.createElement('button'));
    button.focus();

    await expect(copyText('line one\nline two')).resolves.toBe(true);

    expect(selected).toBe('line one\nline two');
    expect(document.querySelector('textarea')).toBeNull();
    expect(document.activeElement).toBe(button);
    button.remove();
  });

  it('falls back when the clipboard API refuses', async () => {
    withClipboard({ writeText: vi.fn().mockRejectedValue(new DOMException('denied', 'NotAllowedError')) });
    withExecCommand(true);
    await expect(copyText('hello')).resolves.toBe(true);
  });

  it('says it failed when neither way copies', async () => {
    withClipboard(undefined);
    withExecCommand(false);
    await expect(copyText('hello')).resolves.toBe(false);
    withExecCommand(new Error('not supported'));
    await expect(copyText('hello')).resolves.toBe(false);
    expect(document.querySelector('textarea')).toBeNull();
  });
});
