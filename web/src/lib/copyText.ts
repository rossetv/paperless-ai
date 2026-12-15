/** What to tell someone when `copyText` could not copy. */
export const COPY_FAILED = "Couldn't copy here — select the text instead.";

/**
 * Puts text on the clipboard; resolves to whether it got there. The clipboard
 * API exists only on https and localhost, and a self-hosted install is often
 * opened over plain http, so without it (or when it refuses) the text is
 * copied from a hidden, selected field instead.
 */
export async function copyText(text: string): Promise<boolean> {
  if (navigator.clipboard?.writeText !== undefined) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Refused, as some browsers do outside a secure page: try the field.
    }
  }
  return copyThroughField(text);
}

function copyThroughField(text: string): boolean {
  const before = document.activeElement;
  const field = document.createElement('textarea');
  field.value = text;
  field.setAttribute('readonly', '');
  field.setAttribute('aria-hidden', 'true');
  field.style.position = 'fixed';
  field.style.top = '0';
  field.style.left = '0';
  field.style.opacity = '0';
  document.body.appendChild(field);
  field.focus();
  field.select();
  field.setSelectionRange(0, text.length);
  try {
    return document.execCommand('copy');
  } catch {
    return false;
  } finally {
    field.remove();
    if (before instanceof HTMLElement) before.focus();
  }
}
