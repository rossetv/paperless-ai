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
  'More thinking gives better results, slower and at a higher cost. Not on Ollama.';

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
  'Where this step runs. Changing it sets the step to that provider\'s recommended models. Ollama needs its address, above.';

/** The settings sections in pipeline order. */
export const SETTINGS_SECTIONS: SettingsSection[] = [
  {
    id: 'connections',
    title: 'Services',
    subtitle: 'The rest of each connection. The address, token, provider and key are on Connections.',
    groups: [
      {
        id: 'paperless',
        title: 'Paperless',
        subtitle: 'Where your documents come from, and where they open.',
        fields: [
          {
            key: 'PAPERLESS_URL',
            label: 'Address',
            hint: 'The address of your Paperless, as this server reaches it.',
            control: { kind: 'text', mono: true },
          },
          {
            key: 'PAPERLESS_PUBLIC_URL',
            label: 'Address for links',
            hint: 'Where a link to a document opens, if your browser reaches Paperless at another address. Empty uses the address above.',
            control: { kind: 'text', mono: true },
          },
          {
            key: 'PAPERLESS_TOKEN',
            label: 'API token',
            hint: 'In Paperless, under Settings → Users & Groups → API Token.',
            control: { kind: 'secret' },
            secret: true,
          },
          {
            key: 'ALLOW_INSECURE_HTTP',
            label: 'Allow unencrypted connections',
            hint: 'Lets Paperless and Ollama use an http:// address on the internet, which sends the token in the clear. Addresses on your own network never need this.',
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
            hint: 'Needed while anything runs on OpenAI.',
            control: { kind: 'secret' },
            secret: true,
          },
          {
            key: 'OPENAI_FLEX_TIER',
            label: 'Cheaper, slower processing',
            hint: 'Only for what runs on OpenAI: reads and sorts new documents for about half the price, more slowly, waiting when OpenAI is busy. Questions always run at full speed.',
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
            hint: 'From the Claude Console, under API keys. Needed while anything runs on Anthropic. Stored encrypted when APP_SECRET_KEY or APP_SECRET_KEY_FILE is set; otherwise in plain text in the app database.',
            control: { kind: 'secret' },
            secret: true,
          },
        ],
      },
      {
        id: 'ollama',
        title: 'Ollama',
        subtitle: 'An AI server you run yourself.',
        fields: [
          {
            key: 'OLLAMA_BASE_URL',
            label: 'Ollama address',
            hint: 'Ends with /v1/. Needed while anything runs on Ollama.',
            control: { kind: 'text', mono: true, placeholder: 'http://ollama.lan:11434/v1/' },
          },
        ],
      },
    ],
  },

  {
    id: 'ocr',
    title: 'Reading scans',
    subtitle: 'How scanned pages are turned into text you can search.',
    groups: [
      {
        id: 'model',
        title: 'Model',
        subtitle: 'Where this runs, and the models it tries, one after another, until one succeeds.',
        fields: [
          {
            key: 'OCR_PROVIDER',
            label: 'Provider',
            hint: PROVIDER_HINT,
            control: { kind: 'segmented', options: PROVIDER_OPTIONS },
          },
          {
            key: 'OCR_MODELS',
            label: 'Models, in order',
            hint: 'If the first model fails, the next one is tried.',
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
        title: 'Image quality and limits',
        subtitle: 'How sharp each page is, and how much is read at once.',
        fields: [
          {
            key: 'OCR_DPI',
            label: 'Scan resolution',
            hint: 'Higher reads small print better and costs more. 300 suits most documents.',
            control: { kind: 'number', min: 1 },
          },
          {
            key: 'OCR_MAX_SIDE',
            label: 'Largest page image',
            hint: 'Each page is shrunk to fit this size before it is read.',
            control: { kind: 'number', min: 1, suffix: 'px' },
          },
          {
            key: 'OCR_MAX_PAGES',
            label: 'Page limit',
            hint: 'Longer documents are not read and get the error tag. 0 means no limit.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'MAX_DOCUMENT_MB',
            label: 'Size limit',
            hint: 'Larger files are not read and get the error tag. 0 means no limit.',
            control: { kind: 'number', min: 0, suffix: 'MB' },
          },
          {
            key: 'PAGE_WORKERS',
            label: 'Pages at once',
            hint: 'How many pages of one document are read at the same time. Use 1 or 2 with Ollama on one graphics card.',
            control: { kind: 'number', min: 1 },
          },
        ],
        advanced: [
          {
            key: 'OCR_INCLUDE_PAGE_MODELS',
            label: 'Name the model on each page',
            hint: 'Notes which model read each page above its text.',
            control: { kind: 'toggle' },
          },
          {
            key: 'OCR_REFUSAL_MARKERS',
            label: 'Refusal phrases',
            hint: 'Phrases, separated by commas, that mean a model declined to read the page. The next model is tried.',
            control: { kind: 'list' },
          },
        ],
      },
      {
        id: 'born-digital',
        title: 'Documents that already have text',
        subtitle: 'PDFs made on a computer carry their own text and need no reading.',
        fields: [
          {
            key: 'OCR_SKIP_BORN_DIGITAL',
            label: 'Skip PDFs that already have text',
            hint: 'Saves the cost of reading them. Scans and photos are still read.',
            control: { kind: 'toggle' },
          },
          {
            key: 'OCR_BORN_DIGITAL_MIN_CHARS',
            label: 'Text needed per page',
            hint: 'A page with an image needs at least this many characters of real text to be skipped. Pages without images always are.',
            control: { kind: 'number', min: 1 },
          },
        ],
      },
    ],
  },

  {
    id: 'classification',
    title: 'Sorting and tagging',
    subtitle: 'How each document gets its title, sender, type and tags.',
    groups: [
      {
        id: 'model',
        title: 'Model',
        subtitle: 'Where this runs, and the models it tries, one after another, until one succeeds.',
        fields: [
          {
            key: 'CLASSIFY_PROVIDER',
            label: 'Provider',
            hint: PROVIDER_HINT,
            control: { kind: 'segmented', options: PROVIDER_OPTIONS },
          },
          {
            key: 'CLASSIFY_MODELS',
            label: 'Models, in order',
            hint: 'If the first model fails, the next one is tried.',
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
        title: 'Tags and limits',
        subtitle: 'How many tags a document gets, and how much of it is read.',
        fields: [
          {
            key: 'CLASSIFY_TAG_LIMIT',
            label: 'Tags per document',
            hint: 'The most tags a document gets. The year and country tags do not count.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_DEFAULT_COUNTRY_TAG',
            label: 'Default country tag',
            hint: 'A country tag added to every document. Leave empty for none.',
            control: { kind: 'text' },
          },
        ],
        advanced: [
          {
            key: 'CLASSIFY_MAX_PAGES',
            label: 'Pages read',
            hint: 'Only this many pages from the start are read. 0 means all of them.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_TAIL_PAGES',
            label: 'Pages from the end',
            hint: 'Also read this many pages from the end of a long document.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_MAX_CHARS',
            label: 'Most characters read',
            hint: 'A cap on how much text is read. 0 means no cap.',
            control: { kind: 'number', min: 0, suffix: 'chars' },
          },
          {
            key: 'CLASSIFY_MAX_TOKENS',
            label: 'Most tokens read',
            hint: 'The same cap, counted in tokens. 0 means no cap.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_HEADERLESS_CHAR_LIMIT',
            label: 'Characters without page breaks',
            hint: 'How much text is read when a document has no page markers.',
            control: { kind: 'number', min: 0, suffix: 'chars' },
          },
          {
            key: 'CLASSIFY_TAXONOMY_LIMIT',
            label: 'Known names shown to the AI',
            hint: 'How many of your senders, types and tags the AI sees to choose from.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_PERSON_FIELD_ID',
            label: 'Person field ID',
            hint: 'The ID of a text custom field in Paperless where the person a document is about is written.',
            control: { kind: 'number', min: 0 },
          },
        ],
      },
    ],
  },

  {
    id: 'indexing',
    title: 'Search index',
    subtitle: 'How documents are stored for search, and how often new ones are picked up.',
    groups: [
      {
        id: 'embeddings',
        title: 'Embeddings',
        subtitle: 'The model that turns text into something search can compare.',
        note: 'Changing the provider or the model clears the search index and embeds every document again. Until that finishes, answers draw only on the documents done so far.',
        fields: [
          {
            key: 'EMBEDDING_PROVIDER',
            label: 'Provider',
            hint: 'Where this runs. Ollama needs its address, above.',
            control: { kind: 'segmented', options: EMBEDDING_PROVIDER_OPTIONS },
          },
          {
            key: 'EMBEDDING_MODEL',
            label: 'Embedding model',
            hint: 'On Ollama, type the name of a model you have pulled, such as nomic-embed-text. Changing it rebuilds the whole index.',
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
            hint: 'Must match the model: 3072 for text-embedding-3-large, 768 for nomic-embed-text.',
            control: { kind: 'number', min: 1 },
          },
        ],
      },
      {
        id: 'chunking',
        title: 'Pieces and schedule',
        subtitle: 'How text is cut into pieces for search, and how often the library is checked.',
        fields: [
          {
            key: 'CHUNK_SIZE',
            label: 'Piece size',
            hint: 'Characters in each piece of text.',
            control: { kind: 'number', min: 1, suffix: 'chars' },
          },
          {
            key: 'CHUNK_OVERLAP',
            label: 'Overlap',
            hint: 'Characters shared by neighbouring pieces, so a sentence is never cut off. Smaller than the piece size.',
            control: { kind: 'number', min: 0, suffix: 'chars' },
          },
          {
            key: 'RECONCILE_INTERVAL',
            label: 'Check for changes every',
            hint: 'How often new and changed documents are picked up.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
        ],
        advanced: [
          {
            key: 'DELETION_SWEEP_INTERVAL',
            label: 'Check for deletions every',
            hint: 'How often documents deleted in Paperless are dropped from search.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
          {
            key: 'EMBEDDING_MAX_CONCURRENT',
            label: 'Pieces at once',
            hint: 'How many pieces are sent for indexing at the same time. 0 means no limit.',
            control: { kind: 'number', min: 0 },
          },
        ],
      },
    ],
  },

  {
    id: 'search',
    title: 'Answers',
    subtitle: 'How a question is understood, which documents are used, and how the answer is written.',
    groups: [
      {
        id: 'models',
        title: 'Models',
        subtitle:
          'Three steps answer a question: one reads it, one checks which documents fit, one writes the answer. ' +
          'Each can run on its own provider.',
        fields: [
          ...searchStageFields({
            key: 'PLANNER',
            step: 'planner',
            label: 'Question reader',
            hint: 'Works out what the question asks for. A cheap model is enough.',
            ollamaPlaceholder: 'gemma3:12b',
          }),
          ...searchStageFields({
            key: 'JUDGE',
            step: 'judge',
            label: 'Document checker',
            hint: 'Checks which documents found fit the question. Follows the question reader unless set.',
            ollamaPlaceholder: 'gemma3:12b',
          }),
          ...searchStageFields({
            key: 'ANSWER',
            step: 'answer',
            label: 'Answer writer',
            hint: 'Writes the answer you read. A stronger model writes better answers.',
            ollamaPlaceholder: 'gemma3:27b',
          }),
        ],
      },
      {
        id: 'retrieval',
        title: 'Which documents are used',
        subtitle:
          'How many documents an answer draws on, and how close a match must be.',
        fields: [
          {
            key: 'SEARCH_TOP_K',
            label: 'Documents per answer',
            hint: 'The most documents an answer is written from.',
            control: { kind: 'number', min: 1 },
          },
          {
            key: 'SEARCH_RELEVANCE_MIN_SIMILARITY',
            label: 'Closest match needed',
            hint: 'With nothing this close and no word matching, the answer says nothing was found. 0 shows everything; default 0.60.',
            control: { kind: 'number', min: 0, max: 1, step: 0.01 },
          },
          {
            key: 'SEARCH_RELEVANCE_TIER_STRONG',
            label: 'Strong match from',
            hint: 'A result this close or closer is marked "Strong match". Default 0.70.',
            control: { kind: 'number', min: 0, max: 1, step: 0.01 },
          },
        ],
      },
      {
        id: 'behaviour',
        title: 'Behaviour',
        subtitle: 'Checking documents before answering, and knowing who is asking.',
        fields: [
          {
            key: 'SEARCH_GATE_JUDGE',
            label: 'Check documents first',
            hint: 'The document checker drops poor matches before the answer writer sees them, which saves cost. Default on.',
            control: { kind: 'toggle' },
          },
          {
            key: 'SEARCH_IDENTITY_AWARE',
            label: 'Know who is asking',
            hint: 'Reads "my" and "I" as the person signed in, by their display name. Needs a display name on the account. Default on.',
            control: { kind: 'toggle' },
          },
        ],
        advanced: [
          {
            key: 'SEARCH_MAX_REFINEMENTS',
            label: 'Extra searches',
            hint: 'How many more times a question may search when the first try finds too little. Each one adds cost and time. Default 1.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'SEARCH_RELEVANCE_TIER_GOOD',
            label: 'Good match from',
            hint: 'Marked "Good match" from here. Between the partial and strong values. Default 0.66.',
            control: { kind: 'number', min: 0, max: 1, step: 0.01 },
          },
          {
            key: 'SEARCH_RELEVANCE_TIER_PARTIAL',
            label: 'Partial match from',
            hint: 'Marked "Partial match" from here; anything lower is a "Weak match". Default 0.60.',
            control: { kind: 'number', min: 0, max: 1, step: 0.01 },
          },
          {
            key: 'SEARCH_JUDGE_RATIONALES',
            label: 'Explain each document',
            hint: 'The document checker writes a line on why each document fits. Costs a little more per question.',
            control: { kind: 'toggle' },
          },
          {
            key: 'SEARCH_SERVER_HOST',
            label: 'Listen on address',
            hint: 'The network address this server answers on. 0.0.0.0 means every address.',
            control: { kind: 'text', mono: true },
          },
          {
            key: 'SEARCH_SERVER_PORT',
            label: 'Port',
            hint: 'The port this server answers on.',
            control: { kind: 'number', min: 1, max: 65535 },
          },
          {
            key: 'SEARCH_MAX_CONCURRENT',
            label: 'Questions at once',
            hint: 'How many questions are answered at the same time; others wait. 0 means no limit.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'SEARCH_SESSION_TTL',
            label: 'Stay signed in for',
            hint: 'How long a sign-in lasts.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
        ],
      },
    ],
  },

  {
    id: 'automation',
    title: 'Background work',
    subtitle: 'The tags that move documents along, and how much runs at once.',
    groups: [
      {
        id: 'tags',
        title: 'Tags that move documents along',
        subtitle: 'The ID of each tag in Paperless. 0 turns a tag off.',
        fields: [
          {
            key: 'PRE_TAG_ID',
            label: 'To be read',
            hint: 'Documents with this tag are read next.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'POST_TAG_ID',
            label: 'Read',
            hint: 'Added once a document has been read. Unless set, the same as To be sorted.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'ERROR_TAG_ID',
            label: 'Failed',
            hint: 'Added when reading or sorting fails, in place of the tags above.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'OCR_BORN_DIGITAL_TAG_ID',
            label: 'Already had text',
            hint: 'Optional. Added to PDFs skipped because they had text, so you can find them and have them read anyway. 0 turns it off.',
            control: { kind: 'number', min: 0 },
          },
        ],
      },
      {
        id: 'workers',
        title: 'Pace',
        subtitle: 'How much runs at once, and how often Paperless is checked for new documents.',
        fields: [
          {
            key: 'DOCUMENT_WORKERS',
            label: 'Documents at once',
            hint: 'How many documents are read or sorted at the same time.',
            control: { kind: 'number', min: 1 },
          },
          {
            key: 'LLM_MAX_CONCURRENT',
            label: 'AI requests at once',
            hint: 'A cap on AI requests running at the same time. 0 means no limit.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'POLL_INTERVAL',
            label: 'Check Paperless every',
            hint: 'How often Paperless is checked for documents to read or sort.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
        ],
        advanced: [
          {
            key: 'CLASSIFY_PRE_TAG_ID',
            label: 'To be sorted',
            hint: 'Documents with this tag are sorted next. Unless set, the same as Read.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_POST_TAG_ID',
            label: 'Sorted',
            hint: 'Optional. Added once a document is sorted. Unless set, the tags above are just removed.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'OCR_PROCESSING_TAG_ID',
            label: 'Being read',
            hint: 'Optional. Only needed when more than one copy of this app shares a Paperless.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'CLASSIFY_PROCESSING_TAG_ID',
            label: 'Being sorted',
            hint: 'Optional. Only needed when more than one copy of this app shares a Paperless.',
            control: { kind: 'number', min: 0 },
          },
          {
            key: 'REQUEST_TIMEOUT',
            label: 'Wait for an AI answer',
            hint: 'How long to wait for a reply from an AI provider before giving up.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
          {
            key: 'MAX_RETRIES',
            label: 'Tries after a failure',
            hint: 'How many more times something that failed is tried.',
            control: { kind: 'number', min: 1 },
          },
          {
            key: 'MAX_RETRY_BACKOFF_SECONDS',
            label: 'Longest wait between tries',
            hint: 'Each wait is longer than the last, up to this.',
            control: { kind: 'number', min: 1, suffix: 's' },
          },
          {
            key: 'SELF_HOSTED_TLS_MIN_VERSION',
            label: 'Oldest encryption allowed',
            hint: 'The oldest TLS version accepted from Paperless and Ollama over https. OpenAI always needs 1.3.',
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
    title: 'Logs',
    subtitle: 'What the server writes to its log, for finding problems.',
    groups: [
      {
        id: 'output',
        title: 'Log output',
        subtitle: 'How much is written, and in what form.',
        fields: [
          {
            key: 'LOG_LEVEL',
            label: 'Detail',
            hint: 'DEBUG writes the most, ERROR only failures.',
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
            label: 'Format',
            hint: 'JSON for a log collector; Console to read it yourself.',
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
