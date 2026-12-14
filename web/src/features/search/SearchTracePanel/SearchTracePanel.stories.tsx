import type { Meta, StoryObj } from '@storybook/react-vite';
import { SearchTracePanel } from './SearchTracePanel';
import type { CostSummary, PhaseRecord } from '../../../api/types';

const anthropicPhases: PhaseRecord[] = [
  {
    phase: 'plan',
    label: 'Planning the query',
    detail: {
      rewritten_query: 'npower bills 2024',
      skipped_trivial: false,
      model: 'claude-sonnet-5-5',
    },
    tokens: {
      prompt: 4300,
      completion: 300,
      reasoning: 0,
      total: 4600,
      cached: 3100,
      cache_write: 0,
    },
    cost: { usd: 0.012, local: false, saved_usd: 0.0021 },
    ms: 1200,
  },
  {
    phase: 'judge',
    label: 'Judging relevance',
    detail: { degraded: false, bailed: false, verdicts: [], model: 'claude-sonnet-5-5' },
    tokens: {
      prompt: 8800,
      completion: 400,
      reasoning: 0,
      total: 9200,
      cached: 3100,
      cache_write: 0,
    },
    cost: { usd: 0.021, local: false, saved_usd: 0.0039 },
    ms: 2100,
  },
  {
    phase: 'synthesise',
    label: 'Synthesising the answer',
    detail: { model: 'claude-opus-5-1' },
    tokens: { prompt: 7000, completion: 800, reasoning: 0, total: 7800 },
    cost: { usd: 0.039, local: false },
    ms: 4800,
  },
];

const anthropicCost: CostSummary & { cache_saved_usd: number } = {
  tokens: { prompt: 20100, completion: 1500, reasoning: 0, total: 21600, cached: 6200 },
  usd: 0.072,
  local: false,
  llm_calls: 3,
  cache_saved_usd: 0.006,
};

const meta = {
  title: 'Features/Search/SearchTracePanel',
  component: SearchTracePanel,
} satisfies Meta<typeof SearchTracePanel>;

export default meta;
type Story = StoryObj<typeof meta>;

/** A deep-search trace on Anthropic: model per phase, cached tokens, caching saved. */
export const AnthropicDeepSearch: Story = {
  args: { phases: anthropicPhases, cost: anthropicCost },
};

/** An older payload: no model, no cache fields. */
export const WithoutCacheFields: Story = {
  args: {
    phases: [
      {
        phase: 'plan',
        label: 'Planning the query',
        detail: { rewritten_query: 'npower bills 2024', skipped_trivial: false },
        tokens: { prompt: 1200, completion: 40, reasoning: 0, total: 1240 },
        cost: { usd: 0.004, local: false },
        ms: 320,
      },
    ],
    cost: {
      tokens: { prompt: 1200, completion: 40, reasoning: 0, total: 1240 },
      usd: 0.004,
      local: false,
      llm_calls: 1,
    },
  },
};
