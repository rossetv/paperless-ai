import type { Meta, StoryObj } from '@storybook/react-vite';
import { SaveBar } from './SaveBar';

const meta = {
  title: 'Features/Settings/SaveBar',
  component: SaveBar,
  tags: ['autodocs'],
  parameters: { layout: 'fullscreen' },
} satisfies Meta<typeof SaveBar>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Hidden: Story = {
  args: {
    dirtyCount: 0,
    isPending: false,
    onDiscard: () => {},
    onSave: () => {},
  },
};

export const DirtyOne: Story = {
  args: {
    dirtyCount: 1,
    isPending: false,
    onDiscard: () => {},
    onSave: () => {},
  },
};

export const DirtyMany: Story = {
  args: {
    dirtyCount: 11,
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
      'OCR_REASONING_EFFORT',
    ],
    isPending: false,
    onDiscard: () => {},
    onSave: () => {},
  },
};

export const Saving: Story = {
  args: {
    dirtyCount: 3,
    isPending: true,
    onDiscard: () => {},
    onSave: () => {},
  },
};
