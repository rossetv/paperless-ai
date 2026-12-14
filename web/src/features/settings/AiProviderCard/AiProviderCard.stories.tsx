import type { Meta, StoryObj } from '@storybook/react-vite';
import { AiProviderCard } from './AiProviderCard';
import { CATALOGUE, DRAFT_ANTHROPIC, SAVED_MIXED, SAVED_OPENAI } from './__fixtures__/catalogue';

const meta = {
  title: 'Features/Settings/AiProviderCard',
  component: AiProviderCard,
  tags: ['autodocs'],
  args: {
    values: SAVED_OPENAI,
    saved: SAVED_OPENAI,
    catalogue: CATALOGUE,
    ollamaAvailable: false,
    onChangeMany: () => undefined,
    onAddAnthropicKey: () => undefined,
  },
} satisfies Meta<typeof AiProviderCard>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Default: Story = {};

/** Anthropic pressed, not yet saved: each step's model now and after saving. */
export const SwitchPreview: Story = {
  args: { values: DRAFT_ANTHROPIC },
};

/** Only the search answer runs on Anthropic, so no single provider is selected. */
export const Mixed: Story = {
  args: { values: SAVED_MIXED, saved: SAVED_MIXED },
};

/** Anthropic pressed with no Anthropic key saved or typed. */
export const MissingKey: Story = {
  args: { values: { ...DRAFT_ANTHROPIC, ANTHROPIC_API_KEY: '' } },
};
