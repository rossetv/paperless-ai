import { render, screen } from '@testing-library/react';
import { PageHeader } from './PageHeader';

describe('PageHeader', () => {
  it('gives the page its level-one heading, with the description and actions beside it', () => {
    render(<PageHeader title="Users" description="People who can ask and browse." actions={<button type="button">Add user</button>} />);
    expect(screen.getByRole('heading', { level: 1, name: 'Users' })).toBeInTheDocument();
    expect(screen.getByText('People who can ask and browse.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add user' })).toBeInTheDocument();
  });
});
