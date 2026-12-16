/**
 * The declarative settings model: every editable key, on the one page that is its home. Adding or
 * retiring a config key is a change to this file alone; the page components are generic.
 */

import type { SettingsField, SettingsPageModel } from './types';

/**
 * OpenAI reasoning-effort tiers, matching the live API's supported set (verified 2026-07-15;
 * the SDK's `ReasoningEffort` literal lags it). Ignored when the provider is Ollama.
 */
export const REASONING_EFFORT_OPTIONS = [
  { value: 'none', label: 'Off' },
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
  { value: 'xhigh', label: 'Extra high' },
];

/**
 * Claude effort levels. "none" runs at Low with thinking off, which only some models allow; the
 * AI page offers it only on a job with such a model (see `claudeEffortOptions`).
 */
export const CLAUDE_EFFORT_OPTIONS = [
  { value: 'none', label: 'Off' },
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
  { value: 'xhigh', label: 'Extra high' },
  { value: 'max', label: 'Max' },
];

export const PROVIDER_OPTIONS = [
  { value: 'openai', label: 'OpenAI' },
  { value: 'anthropic', label: 'Anthropic' },
  { value: 'ollama', label: 'Ollama' },
];

/** The search index runs on OpenAI or Ollama only; Anthropic has no embeddings API. */
export const EMBEDDING_PROVIDER_OPTIONS = PROVIDER_OPTIONS.filter((o) => o.value !== 'anthropic');

/** The widest search index vector a save allows; the largest models are a few thousand wide. */
export const EMBEDDING_DIMENSIONS_MAX = 8192;

const effort = (key: string): SettingsField => ({
  key,
  label: 'Thinking',
  hint: 'More thinking gives better results, slower and at a higher cost.',
  control: { kind: 'segmented', options: REASONING_EFFORT_OPTIONS },
});

const provider = (key: string): SettingsField => ({
  key,
  label: 'Provider',
  hint: '',
  control: { kind: 'segmented', options: PROVIDER_OPTIONS },
});

const listModel = (key: string): SettingsField => ({
  key,
  label: 'Model',
  hint: 'If it fails, the next model is tried.',
  control: { kind: 'list' },
});

const oneModel = (key: string): SettingsField => ({
  key,
  label: 'Model',
  hint: '',
  control: { kind: 'text', mono: true },
});

const tag = (key: string, label: string, hint: string): SettingsField => ({
  key,
  label,
  hint,
  control: { kind: 'tag' },
});

const AGENT_LIMIT_HINT =
  'When the limit is reached, the answer is given from what was found and says what was not checked.';

const TAG_ONLY_IF_SHARED = 'Only needed when more than one copy of this app shares a Paperless.';

/** Every settings page that edits keys, in the order the navigation lists them. */
export const SETTINGS_PAGES: SettingsPageModel[] = [
  {
    id: 'paperless',
    path: '/settings/paperless',
    title: 'Paperless',
    lede: 'Where your documents come from, and the tags that move them along.',
    groups: [
      {
        id: 'connection',
        title: 'Connection',
        fields: [
          {
            key: 'PAPERLESS_URL',
            label: 'Address',
            hint: 'The address of your Paperless, as this server reaches it.',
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
            key: 'PAPERLESS_PUBLIC_URL',
            label: 'Address for links',
            hint: 'Where a link to a document opens, if your browser reaches Paperless at another address. Empty uses the address above.',
            control: { kind: 'text', mono: true, placeholder: 'Same as the Paperless address' },
          },
        ],
      },
      {
        id: 'security',
        title: 'Connection security',
        subtitle: 'These apply to Ollama too.',
        fields: [
          {
            key: 'ALLOW_INSECURE_HTTP',
            label: 'Allow unencrypted connections',
            hint: 'Lets Paperless and Ollama use an http:// address on the internet, which sends the token in the clear. Addresses on your own network never need this.',
            control: { kind: 'toggle' },
          },
          {
            key: 'SELF_HOSTED_TLS_MIN_VERSION',
            label: 'Oldest encryption allowed',
            hint: 'The oldest TLS version accepted from Paperless and Ollama over https. OpenAI and Anthropic always need 1.3.',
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
      {
        id: 'tags',
        title: 'Tags in Paperless',
        subtitle: 'The tags that queue a document and say how it went.',
        fields: [
          tag('PRE_TAG_ID', 'To read', 'Documents with this tag are read next.'),
          tag('POST_TAG_ID', 'Read', 'Added once a document has been read. Unless set, the same as To be sorted.'),
          tag('ERROR_TAG_ID', 'Could not read', 'Added when reading or sorting fails, in place of the tags above.'),
          tag(
            'OCR_BORN_DIGITAL_TAG_ID',
            'Already had text',
            'Added to PDFs skipped because they had text, so you can find them and have them read anyway.',
          ),
        ],
        advanced: [
          tag('CLASSIFY_PRE_TAG_ID', 'To be sorted', 'Documents with this tag are sorted next. Unless set, the same as Read.'),
          tag('CLASSIFY_POST_TAG_ID', 'Sorted', 'Added once a document is sorted. Unless set, the tags above are just removed.'),
          tag('OCR_PROCESSING_TAG_ID', 'Being read', TAG_ONLY_IF_SHARED),
          tag('CLASSIFY_PROCESSING_TAG_ID', 'Being sorted', TAG_ONLY_IF_SHARED),
        ],
      },
    ],
  },

  {
    id: 'ai',
    path: '/settings/ai',
    title: 'AI',
    lede: 'Which AI does each job, and the keys it needs.',
    groups: [
      {
        id: 'keys',
        title: 'Keys and addresses',
        fields: [
          {
            key: 'OPENAI_API_KEY',
            label: 'API key',
            hint: 'Kept in the app database, encrypted when the app has a secret key.',
            control: { kind: 'secret' },
            secret: true,
          },
          {
            key: 'OPENAI_FLEX_TIER',
            label: 'Cheaper, slower processing',
            hint: 'Reads and sorts new documents for about half the price, more slowly, waiting when OpenAI is busy. Questions always run at full speed.',
            control: { kind: 'toggle' },
          },
          {
            key: 'ANTHROPIC_API_KEY',
            label: 'API key',
            hint: 'From the Claude Console, under API keys. Kept in the app database, encrypted when the app has a secret key.',
            control: { kind: 'secret' },
            secret: true,
          },
          {
            key: 'OLLAMA_BASE_URL',
            label: 'Address',
            hint: 'Ends with /v1/.',
            control: { kind: 'text', mono: true, placeholder: 'http://ollama.lan:11434/v1/' },
          },
        ],
      },
      {
        id: 'jobs',
        title: 'What each job uses',
        fields: [
          provider('OCR_PROVIDER'),
          listModel('OCR_MODELS'),
          effort('OCR_REASONING_EFFORT'),
          provider('CLASSIFY_PROVIDER'),
          listModel('CLASSIFY_MODELS'),
          effort('CLASSIFY_REASONING_EFFORT'),
          provider('SEARCH_ANSWER_PROVIDER'),
          {
            ...oneModel('SEARCH_ANSWER_MODEL'),
            hint: 'The answering agent: one AI model searches and reads your archive to answer each question. It must be able to call tools.',
          },
          effort('SEARCH_ANSWER_REASONING_EFFORT'),
          {
            key: 'EMBEDDING_PROVIDER',
            label: 'Provider',
            hint: '',
            control: { kind: 'segmented', options: EMBEDDING_PROVIDER_OPTIONS },
          },
          oneModel('EMBEDDING_MODEL'),
          {
            key: 'EMBEDDING_DIMENSIONS',
            label: 'Dimensions',
            hint: 'The width of the model’s vectors, from its documentation.',
            control: { kind: 'number', min: 1, max: EMBEDDING_DIMENSIONS_MAX },
          },
        ],
      },
    ],
  },

  {
    id: 'reading',
    path: '/settings/reading',
    title: 'Reading scans',
    lede: 'How scanned pages are turned into text you can search.',
    jobs: ['ocr'],
    groups: [
      {
        id: 'imaging',
        title: 'Image quality and limits',
        subtitle: 'How sharp each page is, and how much is read at once.',
        fields: [
          {
            key: 'OCR_DPI',
            label: 'Scan resolution',
            hint: 'Higher reads small print better and costs more. 300 suits most documents.',
            control: { kind: 'number', min: 1, max: 1200 },
          },
          {
            key: 'OCR_MAX_SIDE',
            label: 'Largest page image',
            hint: 'Each page is shrunk to fit this size before it is read.',
            control: { kind: 'number', min: 1, max: 10_000, suffix: 'px' },
          },
          {
            key: 'OCR_MAX_PAGES',
            label: 'Page limit',
            hint: 'Longer documents are not read and get the Could not read tag. 0 means no limit.',
            control: { kind: 'number', min: 0, max: 10_000 },
          },
          {
            key: 'MAX_DOCUMENT_MB',
            label: 'Size limit',
            hint: 'Larger files are not read and get the Could not read tag. 0 means no limit.',
            control: { kind: 'number', min: 0, max: 10_000, suffix: 'MB' },
          },
          {
            key: 'PAGE_WORKERS',
            label: 'Pages at once',
            hint: 'How many pages of one document are read at the same time. Use 1 or 2 with Ollama on one graphics card.',
            control: { kind: 'number', min: 1, max: 64 },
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
            control: { kind: 'number', min: 1, max: 100_000 },
          },
        ],
      },
      {
        id: 'more',
        fields: [],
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
            hint: 'Phrases that mean a model declined to read the page. The next model is tried.',
            control: { kind: 'list' },
          },
        ],
      },
    ],
  },

  {
    id: 'sorting',
    path: '/settings/sorting',
    title: 'Sorting and tagging',
    lede: 'How each document gets its title, sender, type and tags.',
    jobs: ['classify'],
    groups: [
      {
        id: 'tagging',
        title: 'Tags',
        subtitle: 'How many tags a document gets.',
        fields: [
          {
            key: 'CLASSIFY_TAG_LIMIT',
            label: 'Tags per document',
            hint: 'The most tags a document gets. The year and country tags do not count.',
            control: { kind: 'number', min: 0, max: 100 },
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
            control: { kind: 'number', min: 0, max: 10_000 },
          },
          {
            key: 'CLASSIFY_TAIL_PAGES',
            label: 'Pages from the end',
            hint: 'Also read this many pages from the end of a long document.',
            control: { kind: 'number', min: 0, max: 10_000 },
          },
          {
            key: 'CLASSIFY_MAX_CHARS',
            label: 'Most characters read',
            hint: 'A cap on how much text is read. 0 means no cap.',
            control: { kind: 'number', min: 0, max: 5_000_000, suffix: 'chars' },
          },
          {
            key: 'CLASSIFY_MAX_TOKENS',
            label: 'Most tokens read',
            hint: 'The same cap, counted in tokens. 0 means no cap.',
            control: { kind: 'number', min: 0, max: 2_000_000 },
          },
          {
            key: 'CLASSIFY_HEADERLESS_CHAR_LIMIT',
            label: 'Characters without page breaks',
            hint: 'How much text is read when a document has no page markers.',
            control: { kind: 'number', min: 0, max: 5_000_000, suffix: 'chars' },
          },
          {
            key: 'CLASSIFY_TAXONOMY_LIMIT',
            label: 'Known names shown to the AI',
            hint: 'How many of your senders, types and tags the AI sees to choose from.',
            control: { kind: 'number', min: 0, max: 10_000 },
          },
          {
            key: 'CLASSIFY_PERSON_FIELD_ID',
            label: 'Person field ID',
            hint: 'The ID of a text custom field in Paperless where the person a document is about is written.',
            control: { kind: 'number', min: 0, max: 2_147_483_647 },
          },
        ],
      },
    ],
  },

  {
    id: 'search',
    path: '/settings/search',
    title: 'Search and answers',
    lede: 'Which documents an answer draws on, how it is made, and how the search index is kept.',
    jobs: ['answer', 'index'],
    groups: [
      {
        id: 'retrieval',
        title: 'Which documents are used',
        subtitle: 'How many documents an answer draws on, and how close a match must be.',
        fields: [
          {
            key: 'SEARCH_TOP_K',
            label: 'Documents per answer',
            hint: 'The most documents an answer is written from.',
            control: { kind: 'number', min: 1, max: 100 },
          },
          {
            key: 'SEARCH_RELEVANCE_MIN_SIMILARITY',
            label: 'Closest match needed',
            hint: 'When nothing is this close, the answer is told the match is weak and looks at fewer documents; it still decides for itself whether any answers. Default 0.60.',
            control: { kind: 'number', min: 0, max: 1, step: 0.01 },
          },
          {
            key: 'SEARCH_RELEVANCE_TIER_STRONG',
            label: 'Strong match from',
            hint: 'A result this close or closer is marked "Strong match". Default 0.70.',
            control: { kind: 'number', min: 0, max: 1, step: 0.01 },
          },
        ],
        advanced: [
          {
            key: 'SEARCH_LOOKUP_CANDIDATES',
            label: 'Documents looked at',
            hint: 'How many documents a question gathers and notes before it answers. More finds more, and costs more. Default 50.',
            control: { kind: 'number', min: 10, max: 200 },
          },
          {
            key: 'SEARCH_LOOKUP_READ_TOKENS',
            label: 'Reading in full',
            hint: 'How much text, in tokens, a question reads word for word; the rest it knows from their notes. Default 48,000.',
            control: { kind: 'number', min: 8_000, max: 100_000, suffix: 'tokens' },
          },
        ],
      },
      {
        id: 'answering',
        title: 'How answers are made',
        subtitle: 'Knowing who is asking, and how much an answer may search and read before it must give one.',
        fields: [
          {
            key: 'SEARCH_IDENTITY_AWARE',
            label: 'Know who is asking',
            hint: 'Reads "my" and "I" as the person signed in, by their display name. Needs a display name on the account. Default on.',
            control: { kind: 'toggle' },
          },
        ],
        advanced: [
          {
            key: 'SEARCH_AGENT_MAX_STEPS',
            label: 'Most searches and reads per answer',
            hint: `${AGENT_LIMIT_HINT} Default 30.`,
            control: { kind: 'number', min: 5, max: 100 },
          },
          {
            key: 'SEARCH_AGENT_MAX_TOOL_CHARS',
            label: 'Most text an answer may read',
            hint: `${AGENT_LIMIT_HINT} Counted in characters, 600,000 by default.`,
            control: { kind: 'number', min: 50_000, max: 3_000_000, step: 50_000, suffix: 'characters' },
          },
          {
            key: 'SEARCH_AGENT_MAX_SECONDS',
            label: 'Longest an answer may take',
            hint: `${AGENT_LIMIT_HINT} Default 4 minutes.`,
            control: { kind: 'duration', min: 30, max: 900, units: ['seconds', 'minutes'] },
          },
          {
            key: 'SEARCH_MAX_REFINEMENTS',
            label: 'Extra searches',
            hint: 'How many more times a question may search when the first try finds too little. Each one adds cost and time. Default 1.',
            control: { kind: 'number', min: 0, max: 10 },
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
        ],
      },
      {
        id: 'index',
        title: 'Search index',
        subtitle: 'How text is cut into pieces for search, and how often the library is checked.',
        fields: [
          {
            key: 'CHUNK_SIZE',
            label: 'Piece size',
            hint: 'Characters in each piece of text.',
            control: { kind: 'number', min: 1, max: 6000, suffix: 'chars' },
          },
          {
            key: 'CHUNK_OVERLAP',
            label: 'Overlap',
            hint: 'Characters shared by neighbouring pieces, so a sentence is never cut off. Smaller than the piece size.',
            control: { kind: 'number', min: 0, max: 6000, suffix: 'chars' },
          },
          {
            key: 'RECONCILE_INTERVAL',
            label: 'Check for changes every',
            hint: 'How often new and changed documents are picked up.',
            control: { kind: 'duration', min: 1, max: 604_800, units: ['minutes', 'hours', 'days'] },
          },
        ],
        advanced: [
          {
            key: 'DELETION_SWEEP_INTERVAL',
            label: 'Check for deletions every',
            hint: 'How often documents deleted in Paperless are dropped from search.',
            control: { kind: 'duration', min: 1, max: 604_800, units: ['minutes', 'hours', 'days'] },
          },
          {
            key: 'EMBEDDING_MAX_CONCURRENT',
            label: 'Pieces at once',
            hint: 'How many pieces are sent for indexing at the same time. 0 means no limit.',
            control: { kind: 'number', min: 0, max: 256 },
          },
        ],
      },
    ],
  },

  {
    id: 'system',
    path: '/settings/system',
    title: 'System',
    lede: 'How much runs at once, where the server listens, and what it logs.',
    groups: [
      {
        id: 'work',
        title: 'Background work',
        subtitle: 'How much runs at once, and how often Paperless is checked.',
        fields: [
          {
            key: 'DOCUMENT_WORKERS',
            label: 'Documents at once',
            hint: 'How many documents are read or sorted at the same time.',
            control: { kind: 'number', min: 1, max: 64 },
          },
          {
            key: 'LLM_MAX_CONCURRENT',
            label: 'AI requests at once',
            hint: 'A cap on AI requests running at the same time. 0 means no limit.',
            control: { kind: 'number', min: 0, max: 256 },
          },
          {
            key: 'POLL_INTERVAL',
            label: 'Check Paperless every',
            hint: 'How often Paperless is checked for documents to read or sort.',
            control: { kind: 'duration', min: 1, max: 86_400, units: ['seconds', 'minutes', 'hours'] },
          },
        ],
        advanced: [
          {
            key: 'REQUEST_TIMEOUT',
            label: 'Wait for an AI answer',
            hint: 'How long to wait for a reply from an AI provider before giving up.',
            control: { kind: 'duration', min: 1, max: 3600, units: ['seconds', 'minutes'] },
          },
          {
            key: 'MAX_RETRIES',
            label: 'Tries after a failure',
            hint: 'How many more times something that failed is tried.',
            control: { kind: 'number', min: 1, max: 50 },
          },
          {
            key: 'MAX_RETRY_BACKOFF_SECONDS',
            label: 'Longest wait between tries',
            hint: 'Each wait is longer than the last, up to this.',
            control: { kind: 'duration', min: 1, max: 3600, units: ['seconds', 'minutes'] },
          },
        ],
      },
      {
        id: 'server',
        title: 'Server',
        subtitle: 'Where this app answers, and how many questions it takes at once.',
        note: 'The address and port apply only after the server restarts. A wrong value can make this app unreachable, and then only a change in its database puts it right.',
        fields: [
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
            control: { kind: 'number', min: 1, max: 65_535 },
          },
          {
            key: 'SEARCH_MAX_CONCURRENT',
            label: 'Questions at once',
            hint: 'How many questions are answered at the same time; others wait. 0 means no limit.',
            control: { kind: 'number', min: 0, max: 256 },
          },
          {
            key: 'SEARCH_SESSION_TTL',
            label: 'Stay signed in for',
            hint: 'How long a sign-in with "Keep me signed in" lasts.',
            control: { kind: 'duration', min: 1, max: 315_360_000, units: ['hours', 'days'] },
          },
        ],
      },
      {
        id: 'logs',
        title: 'Logs',
        subtitle: 'What the server writes to its log, for finding problems.',
        fields: [
          {
            key: 'LOG_LEVEL',
            label: 'Detail',
            hint: 'Debug writes the most, Error only failures.',
            control: {
              kind: 'segmented',
              options: [
                { value: 'DEBUG', label: 'Debug' },
                { value: 'INFO', label: 'Info' },
                { value: 'WARNING', label: 'Warning' },
                { value: 'ERROR', label: 'Error' },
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

/** A page by its id. */
export function pageById(id: SettingsPageModel['id']): SettingsPageModel {
  const page = SETTINGS_PAGES.find((candidate) => candidate.id === id);
  if (page === undefined) throw new Error(`No settings page "${id}"`);
  return page;
}

/** The keys a page holds, its "More" fields included. */
export function pageKeys(page: SettingsPageModel): string[] {
  return page.groups.flatMap((group) => [...group.fields, ...(group.advanced ?? [])].map((field) => field.key));
}
