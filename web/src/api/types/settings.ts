/** Settings and test-connection wire types. */

/**
 * One configuration key as the server returns it. For a secret key `value` is
 * the fixed mask, never the real secret; `features/settings` parses it to the real type.
 */
export interface SettingItem {
  /** The canonical config-key name (a `Settings`-dataclass field name). */
  key: string;
  /** The effective value as a string, or null when on the coded default. */
  value: string | null;
  /** Where the value came from: 'database' | 'environment' | 'default'. */
  source: string;
  /** True for secret keys — `value` is masked; the UI offers a reveal. */
  is_secret: boolean;
  /** True when changing this key requires a full document re-index. */
  requires_reindex: boolean;
  /** The coded default as a string; null for secrets and keys without a meaningful one. */
  default_value: string | null;
}

/** Response body for GET and PUT /api/settings; PUT returns the re-read state. */
export interface SettingsResponse {
  settings: SettingItem[];
  /** True when a PUT changed a re-index key and forced a full rebuild; always false on GET. */
  reindex_triggered: boolean;
}

/**
 * Body for PUT /api/settings: only the changed keys, each serialised to a string
 * because the config table is string-only. An unchanged masked secret is omitted.
 */
export interface UpdateSettingsRequest {
  changes: Record<string, string>;
}

/**
 * The mask the backend puts in place of a stored secret (`_SECRET_MASK` in
 * `src/search/settings_routes.py`). Compare with exact equality, never containment.
 */
export const SECRET_MASK = '********';

/** Body for POST /api/settings/test-connection — the current form values. */
export interface TestConnectionRequest {
  /** The Paperless server URL to probe — the live form value, not the saved one. */
  paperless_url: string;
  /** The live form token; an empty string means "probe with the stored token". */
  paperless_token: string;
  /** The service to probe; omitted means Paperless. */
  service?: 'paperless' | 'openai' | 'anthropic' | 'ollama';
  /** Sent only for `service === 'openai'` when the user has replaced the masked key. */
  openai_api_key?: string;
  /** Sent only for `service === 'anthropic'` when the user has replaced the masked key. */
  anthropic_api_key?: string;
  /** Sent only for `service === 'ollama'` when the URL is not masked. */
  ollama_base_url?: string;
  /** The live ALLOW_INSECURE_HTTP toggle; omitted means "use the stored value". */
  allow_insecure_http?: boolean;
}

/**
 * Response body for POST /api/settings/test-connection. On failure (rejected or
 * unreachable) `ok` is false, `document_count` is 0 and `detail` explains.
 */
export interface TestConnectionResponse {
  ok: boolean;
  document_count: number;
  detail: string;
}

/** An LLM provider a pipeline step can run on. */
export type LlmProvider = 'openai' | 'anthropic' | 'ollama';

/** Default models and reasoning effort for the list-valued steps (OCR, classify). */
export interface ListStepDefaults {
  models: string[];
  effort: string;
}

/** Default model and reasoning effort for the single-model steps (search). */
export interface SingleStepDefaults {
  model: string;
  effort: string;
}

/** One model in a provider's catalogue; prices are USD per million tokens, null when unpriced. */
export interface ProviderModel {
  id: string;
  label: string;
  input_per_mtok: number | null;
  output_per_mtok: number | null;
  cache_read_per_mtok: number | null;
  current: boolean;
  /** False for a model that cannot call tools, so cannot be the answering agent; null when unknown. */
  can_answer?: boolean | null;
}

/** One provider's per-step defaults and model list. */
export interface ProviderCatalogueEntry {
  defaults: {
    ocr: ListStepDefaults;
    classify: ListStepDefaults;
    planner: SingleStepDefaults;
    /** Noting each candidate document: a model only, as it has no thinking setting. */
    notes: { model: string };
    /** Reading every document of a set question: a model only, as it has no thinking setting. */
    reader: { model: string };
    answer: SingleStepDefaults;
  };
  models: ProviderModel[];
  /** The search index models it offers; empty for a provider that cannot build the index. */
  embedding_models?: EmbeddingModel[];
  /** The search index model a switch to this provider picks; null when it has none. */
  embedding_default?: string | null;
}

/** A search index (embedding) model and the width of its vectors, null when unknown. */
export interface EmbeddingModel {
  id: string;
  label: string;
  dimensions: number | null;
  input_per_mtok: number | null;
}

/** Response body for GET /api/settings/providers. */
export interface ProviderCatalogue {
  providers: Record<LlmProvider, ProviderCatalogueEntry>;
}
