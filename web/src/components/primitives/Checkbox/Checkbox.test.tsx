import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Checkbox } from './Checkbox';

describe('Checkbox', () => {
  it('is a checkbox named by its label, reporting its state', () => {
    render(
      <Checkbox checked onChange={() => {}}>
        Search scope
      </Checkbox>,
    );
    expect(screen.getByRole('checkbox', { name: 'Search scope' })).toBeChecked();
  });

  it('reports the new state when its label is clicked', async () => {
    const onChange = vi.fn();
    render(
      <Checkbox checked={false} onChange={onChange}>
        Search scope
      </Checkbox>,
    );
    await userEvent.click(screen.getByText('Search scope'));
    expect(onChange).toHaveBeenCalledWith(true);
  });

  it('toggles with Space from the keyboard', async () => {
    const onChange = vi.fn();
    render(
      <Checkbox checked onChange={onChange}>
        Search scope
      </Checkbox>,
    );
    screen.getByRole('checkbox').focus();
    await userEvent.keyboard(' ');
    expect(onChange).toHaveBeenCalledWith(false);
  });

  it('does not change when disabled', async () => {
    const onChange = vi.fn();
    render(
      <Checkbox checked={false} onChange={onChange} disabled>
        Search scope
      </Checkbox>,
    );
    await userEvent.click(screen.getByText('Search scope'));
    expect(onChange).not.toHaveBeenCalled();
  });
});
