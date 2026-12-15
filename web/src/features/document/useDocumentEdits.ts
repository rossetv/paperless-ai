/**
 * The document's edits: what the page shows over the fetched document, and
 * the queue that saves them one PATCH at a time.
 */
import React from 'react';
import { useQueryClient } from '@tanstack/react-query';
import type { DocumentPatch, LibraryDocument, TaxonomyItem } from '../../api/types';
import {
  useUpdateDocument,
  useCorrespondents,
  useDocumentTypes,
  useTags,
  useCreateCorrespondent,
  useCreateDocumentType,
  useCreateTag,
} from '../../api/hooks';
import { queryKeys } from '../../api/hooks/keys';
import { errorDetail } from '../../api/client';
import { isoDateOnly } from '../../lib/formatDate';
import type { SaveStatus } from './SaveStatusPill/SaveStatusPill';

/** Ids for every name, or null if any name is not in `tags`. */
function resolveTagIds(names: string[], tags: TaxonomyItem[]): number[] | null {
  const byName = new Map(tags.map((t) => [t.name, t.id]));
  const ids: number[] = [];
  for (const name of names) {
    const id = byName.get(name);
    if (id === undefined) return null;
    ids.push(id);
  }
  return ids;
}

/** The item's name; null for no item, undefined when the id is not in `items`. */
function nameOf(items: TaxonomyItem[], id: number | null | undefined): string | null | undefined {
  return id === null ? null : items.find((i) => i.id === id)?.name;
}

type Field = 'title' | 'correspondent_id' | 'document_type_id' | 'document_date';

/** What the fetched document shows for a field, as it shows it. */
function fetchedValue(doc: LibraryDocument, field: Field): string | null {
  switch (field) {
    case 'title': return doc.title;
    case 'correspondent_id': return doc.correspondent;
    case 'document_type_id': return doc.document_type;
    case 'document_date': return isoDateOnly(doc.created);
  }
}

/**
 * Edits the fetched document does not show yet. A field keeps the value it had
 * when edited and is dropped once the fetched value moves off it, to ours or to
 * someone else's. Tags are kept as additions and removals over the fetched tags,
 * so a tag another change adds or removes meanwhile is neither hidden nor undone.
 */
interface Layer {
  fields: Partial<Record<Field, { patch: DocumentPatch; base: string | null }>>;
  /**
   * `armed` once the fetched tags have differed from the edit: a tag removed and
   * added back is only settled after a read shows the state in between.
   */
  tags: Map<number, { name: string; add: boolean; armed: boolean }>;
}

const EMPTY_LAYER: Layer = { fields: {}, tags: new Map() };

/** `layer` less what `doc` now shows; the same object when nothing changed. */
function settle(layer: Layer, doc: LibraryDocument): Layer {
  let changed = false;
  const fields = { ...layer.fields };
  for (const field of Object.keys(fields) as Field[]) {
    if (fetchedValue(doc, field) !== fields[field]?.base) {
      delete fields[field];
      changed = true;
    }
  }
  const tags = new Map(layer.tags);
  for (const [id, op] of tags) {
    const shown = doc.tags.includes(op.name) === op.add;
    if (shown && op.armed) {
      tags.delete(id);
      changed = true;
    } else if (!shown && !op.armed) {
      tags.set(id, { ...op, armed: true });
      changed = true;
    }
  }
  return changed ? { fields, tags } : layer;
}

/** `ids` with the layer's removals taken out and its additions put in. */
function applyTagOps(ids: number[], ops: Layer['tags']): number[] {
  const kept = ids.filter((id) => ops.get(id)?.add !== false);
  for (const [id, op] of ops) if (op.add && !kept.includes(id)) kept.push(id);
  return kept;
}

export interface Notifier {
  info: (message: string) => void;
  error: (message: string) => void;
}

export interface DocumentEdits {
  /** The fetched document with the edits not yet read back laid over it. */
  shown: LibraryDocument;
  shownTagIds: number[];
  correspondents: TaxonomyItem[];
  documentTypes: TaxonomyItem[];
  /** Undefined until the tag list has loaded; tags cannot be edited before. */
  tags: TaxonomyItem[] | undefined;
  /** The tag list failed to load and holds nothing to show. */
  tagsFailed: boolean;
  tagsReloading: boolean;
  reloadTags: () => void;
  saveStatus: SaveStatus;
  retry: () => void;
  editFields: (patch: DocumentPatch) => void;
  addTag: (id: number) => void;
  removeTag: (id: number) => void;
  createTag: (name: string) => void;
  createCorrespondent: (name: string) => void;
  createDocumentType: (name: string) => void;
}

/**
 * Every edit goes through one `useUpdateDocument` mutation, one save at a
 * time. Edits made meanwhile are merged and sent next; a failed save is kept
 * and sent with the next edit or the retry. The page shows the edits over the
 * fetched document, since a save's response and a read right after it come
 * from the search index and may still hold the old values.
 */
export function useDocumentEdits(document: LibraryDocument, canEdit: boolean, notify: Notifier): DocumentEdits {
  const update = useUpdateDocument();
  const correspondents = useCorrespondents();
  const documentTypes = useDocumentTypes();
  const tags = useTags();
  const createCorrespondentMutation = useCreateCorrespondent();
  const createDocumentTypeMutation = useCreateDocumentType();
  const createTagMutation = useCreateTag();
  const qc = useQueryClient();

  const notifyError = (fallback: string) => (err: Error): void => notify.error(errorDetail(err, fallback));

  // The patch of a failed save; the retry, or the next edit, sends it again,
  // its tags rebuilt from the latest ones.
  const failedRef = React.useRef<DocumentPatch | null>(null);
  const inFlightRef = React.useRef(false);
  // Edits made while a save is in flight, merged so later edits to a field win.
  const pendingRef = React.useRef<DocumentPatch | null>(null);
  const layerRef = React.useRef<Layer>(EMPTY_LAYER);
  const [layer, setLayer] = React.useState<Layer>(EMPTY_LAYER);
  const keepLayer = (next: Layer): void => {
    layerRef.current = next;
    setLayer(next);
  };
  // The latest cached document, not the render-time prop: an edit made right
  // after another must build on what the cache holds now.
  const latestDoc = (): LibraryDocument =>
    qc.getQueryData<LibraryDocument>(queryKeys.document(document.id)) ?? document;

  function editFields(patch: DocumentPatch): void {
    const fields = { ...layerRef.current.fields };
    for (const field of Object.keys(patch) as Field[]) {
      fields[field] = { patch: { [field]: patch[field] }, base: fields[field]?.base ?? fetchedValue(latestDoc(), field) };
    }
    keepLayer({ ...layerRef.current, fields });
    save(patch);
  }

  function save(patch: DocumentPatch): void {
    const merged = { ...failedRef.current, ...pendingRef.current, ...patch };
    failedRef.current = null;
    if (inFlightRef.current) {
      pendingRef.current = merged;
      return;
    }
    send(merged);
  }

  /** The latest fetched tags with the layer's tag edits applied; null if a name is unknown. */
  function latestTagIds(): number[] | null {
    const ops = layerRef.current.tags;
    const known = [...(tags.data ?? []), ...[...ops].map(([id, op]) => ({ id, name: op.name, document_count: 0 }))];
    const ids = resolveTagIds(latestDoc().tags, known);
    return ids && applyTagOps(ids, ops);
  }

  // mutateAsync, not mutate's callbacks: TanStack skips those after unmount, and
  // an edit queued behind a save must still be sent if the user leaves the page.
  // A tag list stored for later is rebuilt now, so a tag another change made
  // meanwhile is not undone.
  function send(stored: DocumentPatch): void {
    const patch = stored.tags === undefined ? stored : { ...stored, tags: latestTagIds() ?? stored.tags };
    inFlightRef.current = true;
    update.mutateAsync({ id: document.id, patch }).then(
      () => {
        inFlightRef.current = false;
        const next = pendingRef.current;
        pendingRef.current = null;
        if (next !== null) send(next);
      },
      () => {
        inFlightRef.current = false;
        failedRef.current = { ...patch, ...pendingRef.current };
        pendingRef.current = null;
      },
    );
  }

  // Return the pill to idle 2 s after a successful save.
  React.useEffect(() => {
    if (!update.isSuccess) return;
    const id = window.setTimeout(() => update.reset(), 2_000);
    return () => window.clearTimeout(id);
  }, [update.isSuccess, update]);

  const saveStatus: SaveStatus = !canEdit
    ? 'readonly'
    : update.isPending ? 'saving'
    : update.isError   ? 'error'
    : update.isSuccess ? 'saved'
    : 'idle';

  // `document.tags` holds names; the tag editor works on ids.
  const currentTagIds = React.useMemo(() => {
    const byName = new Map((tags.data ?? []).map((t) => [t.name, t.id]));
    return document.tags.map((name) => byName.get(name)).filter((id): id is number => id !== undefined);
  }, [document.tags, tags.data]);

  // Once nothing is being saved, drop the edits the fetched document now shows.
  React.useEffect(() => {
    if (inFlightRef.current) return;
    const next = settle(layerRef.current, document);
    if (next !== layerRef.current) keepLayer(next);
  }, [document, update.status]);

  const edited = (field: Field): DocumentPatch | undefined => layer.fields[field]?.patch;
  const title = edited('title');
  const correspondent = edited('correspondent_id');
  const documentType = edited('document_type_id');
  const documentDate = edited('document_date');
  const shown: LibraryDocument = {
    ...document,
    ...(title ? { title: title.title ?? null } : {}),
    ...(correspondent
      ? { correspondent: nameOf(correspondents.data ?? [], correspondent.correspondent_id) ?? null }
      : {}),
    ...(documentType
      ? { document_type: nameOf(documentTypes.data ?? [], documentType.document_type_id) ?? null }
      : {}),
    ...(documentDate ? { created: documentDate.document_date ?? null } : {}),
  };

  /**
   * A tag patch replaces the whole set, so every tag the document has must
   * resolve to an id first; a stale list is refetched once, and if a name is
   * still unknown nothing is sent rather than dropping that tag.
   */
  function changeTag(tag: TaxonomyItem, add: boolean): void {
    const sendTags = (ids: number[]): void => {
      const ops = new Map(layerRef.current.tags);
      ops.delete(tag.id);
      const armed = latestDoc().tags.includes(tag.name) !== add;
      // A removal that undoes an addition leaves the fetched tags in charge: the
      // index may jump straight to the end, so waiting for a read of the tag would
      // hide it for good once another change adds it. A tag added back after a
      // removal still waits, since a read may yet show the removal alone.
      if (armed || add) ops.set(tag.id, { name: tag.name, add, armed });
      keepLayer({ ...layerRef.current, tags: ops });
      save({ tags: applyTagOps(ids, ops) });
    };

    const ids = resolveTagIds(latestDoc().tags, [...(tags.data ?? []), tag]);
    if (ids !== null) {
      sendTags(ids);
      return;
    }
    void tags.refetch().then((result) => {
      if (result.status === 'error') {
        notify.error("Couldn't load the tag list, so the tags weren't changed. Try again.");
        return;
      }
      const fresh = resolveTagIds(latestDoc().tags, [...(result.data ?? []), tag]);
      if (fresh === null) {
        notify.error("Couldn't update tags: some of this document's tags are unknown. Reload and try again.");
        return;
      }
      sendTags(fresh);
    });
  }

  // A tag just created may be on the page before the tag list has it.
  const tagById = (id: number): TaxonomyItem | undefined => {
    const op = layerRef.current.tags.get(id);
    return tags.data?.find((t) => t.id === id) ?? (op && { id, name: op.name, document_count: 0 });
  };

  // A create already running ignores another press, so a double press makes one.
  function createTag(name: string): void {
    if (createTagMutation.isPending) return;
    createTagMutation.mutate(name, {
      onSuccess: (created) => {
        notify.info(`Created tag “${created.name}”.`);
        changeTag(created, true);
      },
      onError: notifyError("Couldn't create the tag."),
    });
  }

  function createCorrespondent(name: string): void {
    if (createCorrespondentMutation.isPending) return;
    createCorrespondentMutation.mutate(name, {
      onSuccess: (created) => {
        notify.info(`Created sender “${created.name}”.`);
        editFields({ correspondent_id: created.id });
      },
      onError: notifyError("Couldn't create the sender."),
    });
  }

  function createDocumentType(name: string): void {
    if (createDocumentTypeMutation.isPending) return;
    createDocumentTypeMutation.mutate(name, {
      onSuccess: (created) => {
        notify.info(`Created document type “${created.name}”.`);
        editFields({ document_type_id: created.id });
      },
      onError: notifyError("Couldn't create the document type."),
    });
  }

  return {
    shown,
    shownTagIds: applyTagOps(currentTagIds, layer.tags),
    correspondents: correspondents.data ?? [],
    documentTypes: documentTypes.data ?? [],
    tags: tags.data,
    tagsFailed: tags.data === undefined && tags.isError,
    tagsReloading: tags.isFetching,
    reloadTags: () => void tags.refetch(),
    saveStatus,
    retry: () => save({}),
    editFields,
    addTag: (id) => {
      const tag = tagById(id);
      if (tag) changeTag(tag, true);
    },
    removeTag: (id) => {
      const tag = tagById(id);
      if (tag) changeTag(tag, false);
    },
    createTag,
    createCorrespondent,
    createDocumentType,
  };
}
