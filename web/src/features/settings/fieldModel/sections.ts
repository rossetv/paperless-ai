/**
 * The declarative settings model. Adding or retiring a config key is a change to this file
 * alone; the screen components are generic.
 */

import type { SettingsSection } from './types';
import { effortControl, effortVisibleWhen, searchStageFields } from './helpers';

/**
 * Model choices for the planner/answer/judge selects, cheapest first.
 */
export const MODEL_OPTIONS = [
  { value: 'gpt-6-luna', label: 'gpt-6-luna' },
  { value: 'gpt-6.1-terra', label: 'gpt-6.1-terra' },
  { value: 'gpt-6.2-sol', label: 'gpt-6.2-sol' },
];

/**
 * OpenAI reasoning-effort tiers, matching the live API's supported set (verified 2026-07-15;
 * the SDK's `ReasoningEffort` literal lags it). Ignored when the provider is Ollama.
 */
export const REASONING_EFFORT_OPTIONS = [
  { value: 'none', label: 'None' },
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
  { value: 'xhigh', label: 'XHigh' },
];

/**
 * Claude effort levels. "none" runs at Low with thinking off, which only some models allow; the
 * settings screen offers it only on a step with such a model (see `claudeEffortOptions`).
 */
export const CLAUDE_EFFORT_OPTIONS = [
  { value: 'none', label: 'Low, thinking off' },
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
  { value: 'xhigh', label: 'Extra high' },
  { value: 'max', label: 'Max' },
];

/** The providers whose steps take a reasoning effort; Ollama has none. */
export const EFFORT_VISIBLE_ON = ['openai', 'anthropic'];

export const EFFORT_HINT =
  'Higher tiers think longer and cost more. Not available on Ollama.';

/**
 * The per-step provider toggle, so each pipeline step picks OpenAI, Anthropic or Ollama
 * independently. Ollama is locked until `OLLAMA_BASE_URL` is configured.
 */
export const PROVIDER_OPTIONS = [
  { value: 'openai', label: 'OpenAI' },
  { value: 'anthropic', label: 'Anthropic' },
  { value: 'ollama', label: 'Ollama', disabledWhenEmpty: 'OLLAMA_BASE_URL' },
];

/** Embeddings run on OpenAI or Ollama only; Anthropic has no embeddings API. */
export const EMBEDDING_PROVIDER_OPTIONS = PROVIDER_OPTIONS.filter((o) => o.value !== 'anthropic');

const PROVIDER_HINT =
  'Where this step runs. Changing it resets the step to that provider\'s recommended models and effort. Ollama needs its URL under Connections.';

/** The settings sections in pipeline order. */
export const SETTINGS_SECTIONS: SettingsSection[] = [
  {
    id: 'connections',
    title: 'Connections',
    subtitle: 'External services this app talks to.',
    groups: [
      {
        id: 'paperless',
        title: 'Paperless-ngx',
        subtitle: 'Where the daemons reach Paperless, and where the browser opens documents.',
        fields: [
          {
            key: 'PAPERLESS_URL',
            label: 'Server URL',
            hint: 'API base URL of your Paperless-ngx instance, reachable from this container.',
            control: { kind: 'text', mono: true },
          },
          {
            key: 'PAPERLESS_PUBLIC_URL',
            label: 'Public URL',
            hint: 'Browser-facing base URL for document deep-links. Falls back to the server URL.',
            control: { kind: 'text', mono: true },
          },
          {
            key: 'PAPERLESS_TOKEN',
            label: 'API token',
            hint: 'Found in Paperless under Settings → Users & Groups → API Token.',
            control: { kind: 'secret' },
            secret: true,
          },
          {
            key: 'ALLOW_INSECURE_HTTP',
            label: 'Allow plaintext HTTP',
            hint: 'Accept http:// to a public host for the Paperless and Ollama URLs, sending the token unencrypted. Local and private-network hosts never need this.',
            control: { kind: 'toggle' },
          },
        ],
      },
      {
        id: 'openai',
        title: 'OpenAI',
        subtitle: "OpenAI's hosted chat, vision and embedding API.",
        fields: [
          {
            key: 'OPENAI_API_KEY',
            label: 'OpenAI API key',
            hint: 'Required whenever OpenAI handles chat or embeddings.',
            control: { kind: 'secret' },
            secret: true,
          },
          {
            key: 'OPENAI_FLEX_TIER',
            label: 'Flex processing',
            hint: 'Applies to OpenAI steps only. Run OCR and classification on the ~50%-cheaper Flex tier. Slower; waits out capacity shortages. Search always uses the standard tier.',
            control: { kind: 'toggle' },
          },
        ],
      },
      {
        id: 'anthropic',
        title: 'Anthropic',
        subtitle: "Anthropic's hosted Claude API.",
        fields: [
          {
            key: 'ANTHROPIC_API_KEY',
            label: 'Anthropic API key',
            hint: 'From the Claude Console, under API keys. Required whenever Anthropic handles a step. Stored encrypted when APP_SECRET_KEY or APP_SECRET_KEY_FILE is set; otherwise in plain text in the app database.',
            control: { kind: 'secret' },
            secret: true,
          },
        ],
      },
      {
        id: 'ollama',
        title: 'Ollama',
        subtitle: 'A local Ollama server (OpenAI-compatible endpoint).',
        fields: [
          {
            key: 'OLLAMA_BASE_URL',
            label: 'Ollama base URL',
            hint: 'Must end with /v1/. Used when Ollama handles chat or embeddings.',
            control: { kind: 'text', mono: true, placeholder: 'http://ollama.lan:11434/v1/' },
          },
        ],
      },
    ],
  },

  {
    id: 'ocr',
    title: 'OCR',
    subtitle: 'Vision-model transcription of scanned pages.',
    groups: [
      {
        id: 'model',
        title: 'Model',
        subtitle: 'Pick the provider, then the models. Tried in order; first success wins.',
        fields: [
          {
            key: 'OCR_PROVIDER',
            label: 'Provider',
            hint: PROVIDER_HINT,
            control: { kind: 'segmented', options: PROVIDER_OPTIONS },
          },
          {
            key: 'OCR_MODELS',
            label: 'Model fallback chain',
            hint: 'Model ids tried in order until one accepts the request. OpenAI, Claude or Ollama ids, matching the provider.',
            control: { kind: 'list', claudeModels: { providerKey: 'OCR_PROVIDER', step: 'ocr' } },
          },
          {
            key: 'OCR_REASONING_EFFORT',
            label: 'Reasoning effort',
            hint: EFFORT_HINT,
            control: effortControl('OCR_PROVIDER'),
            visibleWhen: effortVisibleWhen('OCR_PROVIDER'),
          },
        ],
      },
      {
        id: 'imaging',
        title: 'Imaging & throughput',
        subtitle: 'Resolution, image size, and page-level parallelism.',
        fields: [
          {
            key: 'OCR_DPI',
            label: 'OCR DPI',
            hint: 'Higher DPI gives better accuracy and larger images. 300 is a good default.',
            control: { kind: 'number', min: 1 },
          },
          {
            key: 'OCR_MAX_SIDE',
            label: 'Max image side',
            hint: 'Pages are thumbnailed to fit this longest-edge size before submission.',
            control: { kind: 'number', min: 1, suffix: 'px' },
          },
          {
            key: 'OCR_MAX_PAGES',
            label: 'Max pages',
            hint: 'Documents longer than this are flagged with the error tag instead of being OCR-d. 0 means no limit.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'MAX_DOCUMENT_MB',
            label: 'Max document size',
            hint: 'Larger downloads are stopped and the document is flagged with the error tag. 0 means no limit.',
            control: { kind: 'number', min: 0, suffix: 'MB' },
          },
          {
            key: 'PAGE_WORKERS',
            label: 'Page workers',
            hint: 'Pages OCR-d in parallel within a document. Drop to 1–2 on Ollama single-GPU.',
            control: { kind: 'number', min: 1 },
          },
        ],
        advanced: [
          {
            key: 'OCR_INCLUDE_PAGE_MODELS',
            label: 'Include model in page headers',
            hint: 'Tag each OCR-d page with the model that transcribed it.',
            control: { kind: 'toggle' },
          },
          {
            key: 'OCR_REFUSAL_MARKERS',
            label: 'Refusal markers',
            hint: 'Comma-separated phrases (case-insensitive). If detected, the next model is tried.',
            control: { kind: 'list' },
          },
        ],
      },
      {
        id: 'born-digital',
        title: 'Born-digital skip',
        subtitle: 'Skip AI OCR on PDFs that already have a real text layer.',
        fields: [
          {
            key: 'OCR_SKIP_BORN_DIGITAL',
            label: 'Skip AI OCR on born-digital PDFs',
            hint: 'Detect PDFs with a genuine text layer and skip the vision model. Scans, images and searchable scans still get AI OCR.',
            control: { kind: 'toggle' },
          },
          {
            key: 'OCR_BORN_DIGITAL_MIN_CHARS',
            label: 'Born-digital min characters/page',
            hint: 'A page that carries an image needs at least this many characters of real text to count as born-digital; imageless pages are exempt.',
            control: { kind: 'number', min: 1 },
          },
        ],
      },
    ],
  },

  {
    id: 'classification',
    title: 'Classification',
    subtitle: 'Metadata enrichment — title, correspondent, type, tags.',
    groups: [
      {
        id: 'model',
        title: 'Model',
        subtitle: 'Pick the provider, then the models. Tried in order; first success wins.',
        fields: [
          {
            key: 'CLASSIFY_PROVIDER',
            label: 'Provider',
            hint: PROVIDER_HINT,
            control: { kind: 'segmented', options: PROVIDER_OPTIONS },
          },
          {
            key: 'CLASSIFY_MODELS',
            label: 'Model fallback chain',
            hint: 'Model ids tried in order until one accepts the request. OpenAI, Claude or Ollama ids, matching the provider.',
            control: { kind: 'list', claudeModels: { providerKey: 'CLASSIFY_PROVIDER', step: 'classify' } },
          },
          {
            key: 'CLASSIFY_REASONING_EFFORT',
            label: 'Reasoning effort',
            hint: EFFORT_HINT,
            control: effortControl('CLASSIFY_PROVIDER'),
            visibleWhen: effortVisibleWhen('CLASSIFY_PROVIDER'),
          },
        ],
      },
      {
        id: 'tagging',
        title: 'Tagging',
        subtitle: 'Limits and taxonomy context for classification output.',
        fields: [
          {
            key: 'CLASSIFY_TAG_LIMIT',
            label: 'Tag limit',
            hint: 'Max optional tags to keep. Required tags (year, country) do not count.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_DEFAULT_COUNTRY_TAG',
            label: 'Default country tag',
            hint: 'A country name always added to every classified document. Empty to skip.',
            control: { kind: 'text' },
          },
        ],
        advanced: [
          {
            key: 'CLASSIFY_MAX_PAGES',
            label: 'Max pages sent to classifier',
            hint: 'Keeps the first N pages of OCR text. 0 means no limit.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_TAIL_PAGES',
            label: 'Tail pages',
            hint: 'Extra pages from the end of the document, included when truncating.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_MAX_CHARS',
            label: 'Max characters',
            hint: 'Hard character cap on the classifier prompt. 0 means no cap.',
            control: { kind: 'number', min: 0, suffix: 'chars' },
          },
          {
            key: 'CLASSIFY_MAX_TOKENS',
            label: 'Max tokens',
            hint: 'Hard token cap on the classifier prompt. 0 means no cap.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_HEADERLESS_CHAR_LIMIT',
            label: 'Headerless character limit',
            hint: 'Character budget when a document has no page headers.',
            control: { kind: 'number', min: 0, suffix: 'chars' },
          },
          {
            key: 'CLASSIFY_TAXONOMY_LIMIT',
            label: 'Taxonomy context limit',
            hint: 'Max correspondents / types / tags included in the LLM prompt as context.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_PERSON_FIELD_ID',
            label: 'Person custom-field ID',
            hint: 'A text custom field where the classifier stores the inferred person name.',
            control: { kind: 'number', min: 0 },
          },
        ],
      },
    ],
  },

  {
    id: 'indexing',
    title: 'Indexing',
    subtitle: 'How the indexer chunks, embeds and reconciles your library.',
    groups: [
      {
        id: 'embeddings',
        title: 'Embeddings',
        subtitle: 'Provider and model sit together.',
        note: 'Changing the provider or the model clears the search index and embeds every document again. Until that finishes, answers draw only on the documents done so far.',
        fields: [
          {
            key: 'EMBEDDING_PROVIDER',
            label: 'Provider',
            hint: 'Where embeddings run. Ollama needs its URL under Connections.',
            control: { kind: 'segmented', options: EMBEDDING_PROVIDER_OPTIONS },
          },
          {
            key: 'EMBEDDING_MODEL',
            label: 'Embedding model',
            hint: 'OpenAI: pick a model. Ollama: type a pulled embedding model (e.g. nomic-embed-text). Changing this re-embeds the library.',
            control: {
              kind: 'conditional',
              on: 'EMBEDDING_PROVIDER',
              variants: {
                openai: {
                  kind: 'select',
                  options: [
                    { value: 'text-embedding-3-small', label: 'text-embedding-3-small' },
                    { value: 'text-embedding-3-large', label: 'text-embedding-3-large' },
                  ],
                },
              },
              fallback: { kind: 'text', mono: true, placeholder: 'nomic-embed-text' },
            },
          },
          {
            key: 'EMBEDDING_DIMENSIONS',
            label: 'Embedding dimensions',
            hint: 'Must match the model exactly (e.g. text-embedding-3-large = 3072, nomic-embed-text = 768).',
            control: { kind: 'number', min: 1 },
          },
        ],
      },
      {
        id: 'chunking',
        title: 'Chunking & schedule',
        subtitle: 'How long each text chunk is, how much overlap, and when the indexer runs.',
        fields: [
          {
            key: 'CHUNK_SIZE',
            label: 'Chunk size',
            hint: 'Characters per text chunk fed to embedding.',
            control: { kind: 'number', min: 1, suffix: 'chars' },
          },
          {
            key: 'CHUNK_OVERLAP',
            label: 'Chunk overlap',
            hint: 'Adjacent-chunk overlap, so boundaries do not split context. Must be < chunk size.',
            control: { kind: 'number', min: 0, suffix: 'chars' },
          },
          {
            key: 'RECONCILE_INTERVAL',
            label: 'Reconcile interval',
            hint: 'Seconds between incremental sync cycles.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
        ],
        advanced: [
          {
            key: 'DELETION_SWEEP_INTERVAL',
            label: 'Deletion sweep interval',
            hint: 'Seconds between full deletion sweeps.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
          {
            key: 'EMBEDDING_MAX_CONCURRENT',
            label: 'Embedding max concurrent',
            hint: 'Global cap on concurrent embedding calls. 0 is unbounded.',
            control: { kind: 'number', min: 0 },
          },
        ],
      },
    ],
  },

  {
    id: 'search',
    title: 'Search',
    subtitle: 'Tune the agentic search pipeline — planning, retrieval, synthesis.',
    groups: [
      {
        id: 'models',
        title: 'Models',
        subtitle:
          'Planner, Judge and Answer each pick their own provider and model. ' +
          'Mix freely — e.g. a local judge with a cloud answer.',
        fields: [
          ...searchStageFields({
            key: 'PLANNER',
            step: 'planner',
            label: 'Planner',
            hint: 'Cheap model for structured query extraction.',
            ollamaPlaceholder: 'gemma3:12b',
          }),
          ...searchStageFields({
            key: 'JUDGE',
            step: 'judge',
            label: 'Judge',
            hint: 'Screens retrieved documents. Defaults to the planner.',
            ollamaPlaceholder: 'gemma3:12b',
          }),
          ...searchStageFields({
            key: 'ANSWER',
            step: 'answer',
            label: 'Answer',
            hint: 'Stronger model for the user-facing synthesis.',
            ollamaPlaceholder: 'gemma3:27b',
          }),
        ],
      },
      {
        id: 'retrieval',
        title: 'Retrieval & relevance',
        subtitle:
          'How many documents the synthesiser sees and how results are gated and tiered.',
        fields: [
          {
            key: 'SEARCH_TOP_K',
            label: 'Top K',
            hint: 'How many documents are fed to the synthesiser.',
            control: { kind: 'number', min: 1 },
          },
          {
            key: 'SEARCH_RELEVANCE_MIN_SIMILARITY',
            label: 'Gate floor',
            hint: 'Results whose best similarity falls below this — and that have no keyword hit — are rejected as "no matches" before synthesis. 0 shows everything; default 0.60.',
            control: { kind: 'number', min: 0, max: 1, step: 0.01 },
          },
          {
            key: 'SEARCH_RELEVANCE_TIER_STRONG',
            label: 'Strong match ≥',
            hint: 'A shown result at or above this similarity badges "Strong match". Default 0.70.',
            control: { kind: 'number', min: 0, max: 1, step: 0.01 },
          },
        ],
      },
      {
        id: 'behaviour',
        title: 'Behaviour',
        subtitle: 'Judge gating and identity-aware resolution.',
        fields: [
          {
            key: 'SEARCH_GATE_JUDGE',
            label: 'Enable judge',
            hint: 'Screen documents on the cheap judge model before the expensive answer model. Default on.',
            control: { kind: 'toggle' },
          },
          {
            key: 'SEARCH_IDENTITY_AWARE',
            label: 'Identity-aware search',
            hint: 'Resolve first-person references to the signed-in user\'s display name. Requires the account to have a display name set. Default on.',
            control: { kind: 'toggle' },
          },
        ],
        advanced: [
          {
            key: 'SEARCH_MAX_REFINEMENTS',
            label: 'Max refinements',
            hint: 'Agentic refinement passes. Each adds one LLM call per query, so cost and latency scale with it. No hard cap; default 1.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'SEARCH_RELEVANCE_TIER_GOOD',
            label: 'Good match ≥',
            hint: 'Badges "Good match" at or above this. Must sit between the Partial and Strong cut-points. Default 0.66.',
            control: { kind: 'number', min: 0, max: 1, step: 0.01 },
          },
          {
            key: 'SEARCH_RELEVANCE_TIER_PARTIAL',
            label: 'Partial match ≥',
            hint: 'Badges "Partial match" at or above this; anything lower badges "Weak match". Default 0.60.',
            control: { kind: 'number', min: 0, max: 1, step: 0.01 },
          },
          {
            key: 'SEARCH_JUDGE_RATIONALES',
            label: 'Judge rationales',
            hint: 'Have the relevance judge write a one-line reason per document. Costs a few extra tokens per query; turn off to save them.',
            control: { kind: 'toggle' },
          },
          {
            key: 'SEARCH_SERVER_HOST',
            label: 'Server host',
            hint: '0.0.0.0 binds all interfaces.',
            control: { kind: 'text', mono: true },
          },
          {
            key: 'SEARCH_SERVER_PORT',
            label: 'Server port',
            hint: 'The TCP port the search server listens on.',
            control: { kind: 'number', min: 1, max: 65535 },
          },
          {
            key: 'SEARCH_MAX_CONCURRENT',
            label: 'Max concurrent requests',
            hint: 'Bounds in-flight /api/search work via a global semaphore. 0 is unbounded.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'SEARCH_SESSION_TTL',
            label: 'Session TTL',
            hint: 'How long a signed session cookie stays valid after login.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
        ],
      },
    ],
  },

  {
    id: 'automation',
    title: 'Automation & Daemons',
    subtitle: 'Pipeline tag IDs, worker concurrency, and polling behaviour.',
    groups: [
      {
        id: 'tags',
        title: 'Pipeline tags',
        subtitle: 'The numeric tag IDs that drive document state. Set 0 to disable a tag.',
        fields: [
          {
            key: 'PRE_TAG_ID',
            label: 'OCR queue',
            hint: 'Documents tagged with this ID get picked up by the OCR daemon.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'POST_TAG_ID',
            label: 'OCR complete',
            hint: 'Tag applied after a successful OCR pass. Defaults to the classifier queue tag.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'ERROR_TAG_ID',
            label: 'Error tag',
            hint: 'Applied when OCR or classification fails. Pipeline tags are removed.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'OCR_BORN_DIGITAL_TAG_ID',
            label: 'Born-digital marker',
            hint: 'Optional. Tag applied to documents skipped as born-digital, so you can audit and force a re-OCR. 0 to disable.',
            control: { kind: 'number', min: 0 },
          },
        ],
      },
      {
        id: 'workers',
        title: 'Workers & polling',
        subtitle: 'Parallelism within each daemon and how often they check for work.',
        fields: [
          {
            key: 'DOCUMENT_WORKERS',
            label: 'Document workers',
            hint: 'How many documents each daemon processes in parallel.',
            control: { kind: 'number', min: 1 },
          },
          {
            key: 'LLM_MAX_CONCURRENT',
            label: 'LLM max concurrent',
            hint: 'Global cap on LLM calls. 0 is unbounded.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'POLL_INTERVAL',
            label: 'Poll interval',
            hint: 'Seconds between polling Paperless for new work.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
        ],
        advanced: [
          {
            key: 'CLASSIFY_PRE_TAG_ID',
            label: 'Classifier queue',
            hint: 'Tag marking documents that need classification. Defaults to OCR complete.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_POST_TAG_ID',
            label: 'Classification complete',
            hint: 'Optional tag applied after success. If unset, pipeline tags are simply removed.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'OCR_PROCESSING_TAG_ID',
            label: 'OCR in-progress lock',
            hint: 'Optional. Needed only for multi-instance deployments to claim a document.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_PROCESSING_TAG_ID',
            label: 'Classifier in-progress lock',
            hint: 'Optional. Multi-instance deployments use this to claim a document.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'REQUEST_TIMEOUT',
            label: 'Request timeout',
            hint: 'HTTP timeout for model API calls.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
          {
            key: 'MAX_RETRIES',
            label: 'Max retries',
            hint: 'How many times a failing operation is retried before giving up.',
            control: { kind: 'number', min: 1 },
          },
          {
            key: 'MAX_RETRY_BACKOFF_SECONDS',
            label: 'Max retry backoff',
            hint: 'Upper bound on the exponential-backoff delay between retries.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
          {
            key: 'SELF_HOSTED_TLS_MIN_VERSION',
            label: 'Self-hosted TLS minimum',
            hint: 'Lowest TLS version accepted from Paperless, Ollama and the price list over HTTPS. OpenAI always requires 1.3.',
            control: {
              kind: 'segmented',
              options: [
                { value: '1.2', label: 'TLS 1.2' },
                { value: '1.3', label: 'TLS 1.3' },
              ],
            },
          },
        ],
      },
    ],
  },

  {
    id: 'logging',
    title: 'Logging',
    subtitle: 'What gets logged and how.',
    groups: [
      {
        id: 'output',
        title: 'Output',
        subtitle: 'Severity threshold and emit format.',
        fields: [
          {
            key: 'LOG_LEVEL',
            label: 'Log level',
            hint: 'Minimum severity to emit.',
            control: {
              kind: 'segmented',
              options: [
                { value: 'DEBUG', label: 'DEBUG' },
                { value: 'INFO', label: 'INFO' },
                { value: 'WARNING', label: 'WARNING' },
                { value: 'ERROR', label: 'ERROR' },
              ],
            },
          },
          {
            key: 'LOG_FORMAT',
            label: 'Log format',
            hint: 'JSON when you ship logs to an aggregator; console for local debugging.',
            control: {
              kind: 'segmented',
              options: [
                { value: 'console', label: 'Console' },
                { value: 'json', label: 'JSON' },
              ],
            },
          },
        ],
      },
    ],
  },
];
