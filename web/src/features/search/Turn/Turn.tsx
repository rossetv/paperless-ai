import React from 'react';
import { useNavigate } from 'react-router-dom';
import { Button } from '../../../components/primitives/Button/Button';
import { Icon, type IconName } from '../../../components/primitives/Icon/Icon';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { CopyButton } from '../../../components/patterns/CopyButton/CopyButton';
import type { PhaseProgress, PhaseRecord, SearchPhase } from '../../../api/types';
import { cn } from '../../../lib/cn';
import { prefersReducedMotion, readDurationToken } from '../../../lib/motion';
import { AnswerBlocks, AnswerFigure, lastBlockDelay } from '../AnswerBlocks/AnswerBlocks';
import { AnswerText, revealStep } from '../AnswerText/AnswerText';
import { readBlocks } from '../blocks';
import { IndexNotReadyScreen } from '../IndexNotReadyScreen/IndexNotReadyScreen';
import { SourceNotes } from '../SourceNotes/SourceNotes';
import { formatSummaryCostLabel } from '../trace/costFormat';
import {
  answerUnits,
  plainAnswer,
  plural,
  progressSteps,
  readAnswer,
  shownSources,
  turnOutcome,
  type TurnOutcome,
} from '../ask';
import type { AskResponse, AskSource, ContinuationReason } from '../../../api/ask';
import type { StreamFailure } from '../useStreamingSearch';
import styles from './Turn.module.css';

export type TurnState =
  | { status: 'streaming'; phaseRecords: PhaseRecord[]; activePhase: SearchPhase | null; progress?: PhaseProgress | null }
  | { status: 'done'; result: AskResponse }
  | { status: 'error'; error: StreamFailure }
  | { status: 'stopped' };

/** What the index was doing when a search found it not ready: its first read of the archive, a rebuild, or a sync catching up. */
export type IndexWork = 'first-read' | 'rebuild' | 'update';

export interface TurnProps {
  question: string;
  /** What the question was limited to ("About the lease", "Filtered by Invoice"), or null. */
  context: string | null;
  state: TurnState;
  /** Whether this is the thread's newest turn, which offers a new question. */
  last: boolean;
  /** Reveals the answer as it arrives; a kept or older answer shows at once. */
  live: boolean;
  /** How many documents the archive holds, for the first progress line. */
  documentCount: number | null;
  /** Whether the question was limited to some documents, so asking every one could find more. */
  narrowed: boolean;
  /** What kept the index from answering, for a search it was not ready for. */
  indexWork?: IndexWork;
  /** Whether a search the index was not ready for will be asked again by itself once it is. */
  asksAgain?: boolean;
  /** An admin can open the AI settings when the AI account is out of credit. */
  admin?: boolean;
  onOpenSource: (source: AskSource, n: number) => void;
  onRetry: () => void;
  /** Reads more of the matching documents, sending this read limit; absent where it is not offered. */
  onReadRest?: (readLimit: number) => void;
  /** Keeps the turn at least this tall while it reads more in place, so nothing below it moves up. */
  holdHeight?: number | null;
  onNewQuestion: () => void;
  /** Keeps the next question to these documents. */
  onAskAbout: (documentIds: number[]) => void;
  /** Asks the same question of every document, without filters or scope. */
  onAskEverything: () => void;
}

const STATUS_ICON: Record<TurnOutcome, IconName> = {
  direct: 'check',
  partial: 'info',
  not_found: 'search',
  clarify: 'info',
};

const isCount = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);

/** How many documents an answer came from: for a set answer, those its figures come from; else, or when that is none, its shown sources. */
export function documentsAnsweredFrom(result: AskResponse): number {
  // Read off the wire unchecked.
  const relevant = (result.coverage as { relevant?: unknown } | null | undefined)?.relevant;
  return isCount(relevant) && relevant > 0 ? relevant : shownSources(result).length;
}

/** What a turn that asks for more detail says it is. */
export const NEEDS_DETAIL = 'Needs a little more detail';

/** A direct reply that names no document, such as one asking what the question means, is not shown as answered. */
const citesNothing = (outcome: TurnOutcome, result: AskResponse): boolean => outcome === 'direct' && documentsAnsweredFrom(result) === 0;

/** What the screen says an answer is; `brief` leaves out the time it took and the documents left out, for a spoken line. */
export function statusLine(outcome: TurnOutcome, result: AskResponse, brief = false): string {
  // A remembered answer takes no time, and "in 0.0 s" would read as a fault.
  const took = brief ? '' : result.stats.latency_ms >= 100 ? ` in ${(result.stats.latency_ms / 1000).toFixed(1)} s` : '';
  // Read off the wire unchecked.
  const { matched, read, unconfirmed, excluded, excluded_as: excludedAs } = (result.coverage ?? {}) as Record<string, unknown>;
  const count = documentsAnsweredFrom(result);
  // Documents read and left out are always said, so the count above never looks like the whole find.
  const left =
    !brief && isCount(excluded) && excluded > 0
      ? ` · ${excluded.toLocaleString('en-GB')} judged not to ${typeof excludedAs === 'string' && excludedAs.trim() ? `be ${excludedAs.trim()}` : 'count'}`
      : '';
  switch (outcome) {
    case 'direct':
      return count > 0 ? `Answered from ${plural(count, 'document')}${took}${left}` : `Replied${took} · no documents cited${left}`;
    case 'partial': {
      // Model-written text off the wire: anything but a non-blank string says nothing.
      const reason = typeof result.status_reason === 'string' ? result.status_reason.trim().replace(/\.$/, '') : '';
      if (reason !== '') return `Partly answered: ${reason}`;
      if (read === 0) return 'Not answered yet';
      const readAll = isCount(matched) && isCount(read) && read >= matched;
      const why = readAll && isCount(unconfirmed) && unconfirmed > 0 ? `; ${plural(unconfirmed, 'amount')} could not be confirmed` : '';
      return count > 0 ? `Partly answered from ${plural(count, 'document')}${took}${why}${left}` : `Partly answered${took}${why}${left}`;
    }
    case 'not_found':
      return result.no_match_reason === 'index_building' ? 'Not searchable yet' : 'Not found in your documents';
    case 'clarify':
      return NEEDS_DETAIL;
  }
}

/** Why reading stopped short, as said after how much was read. */
const STOPPED_BY: Record<ContinuationReason, string> = {
  limit: '',
  time: ' before it took too long',
  errors: '; the rest could not be read just now',
  quota: " before today's allowance ran out",
  busy: ': other questions that read many documents are running. Try again in a moment.',
};

/** The most documents one set question reads, over every "Read the rest". */
const MOST_READ = 2000;

/**
 * How much of the matching set a partial answer read, or null when every match
 * was read or noted, or the set was not counted.
 */
function coverageLine(result: AskResponse): string | null {
  if (result.answer_status !== 'partial') return null;
  // Read off the wire unchecked: anything but two finite counts draws no line.
  const { read, matched, noted: wireNoted } = (result.coverage ?? {}) as { read?: unknown; matched?: unknown; noted?: unknown };
  const noted = isCount(wireNoted) && wireNoted > 0 ? wireNoted : 0;
  if (!isCount(read) || !isCount(matched) || read + noted >= matched) return null;
  const reason = (result.continuation as { reason?: unknown } | null | undefined)?.reason;
  const stoppedBy = typeof reason === 'string' && Object.hasOwn(STOPPED_BY, reason) ? STOPPED_BY[reason as ContinuationReason] : '';
  const ofMatched = `Read ${read === 0 ? 'none' : read.toLocaleString('en-GB')} of ${plural(matched, 'matching document')}`;
  // No way on from here: the question has read as many as one question may.
  if (result.continuation == null && read >= MOST_READ) {
    return `${ofMatched}, the most one question reads. Ask about a shorter period to cover the rest.`;
  }
  const andNoted = noted > 0 ? ` and noted ${noted.toLocaleString('en-GB')} more` : '';
  return `${ofMatched}${andNoted}${stoppedBy}`;
}

/** The offer to read more of a partial answer's matching documents, or null when there is none. */
function readMore(result: AskResponse): { readLimit: number; label: string; again: boolean } | null {
  if (result.answer_status !== 'partial') return null;
  const { read_limit: readLimit, remaining, reason } = (result.continuation ?? {}) as { read_limit?: unknown; remaining?: unknown; reason?: unknown };
  if (!isCount(readLimit) || !isCount(remaining) || readLimit < 1 || remaining < 1) return null;
  // Turned away while others read: the same question is asked again, not more of it.
  if (reason === 'busy') return { readLimit, label: 'Ask again', again: true };
  const read = (result.coverage as { read?: unknown } | null | undefined)?.read;
  // What the next read covers: up to the new limit, or every one left when the count read is unknown.
  const next = isCount(read) && readLimit > read ? Math.min(readLimit - read, remaining) : remaining;
  const n = next.toLocaleString('en-GB');
  return { readLimit, label: next < remaining ? `Read the next ${n}` : `Read the other ${n}`, again: false };
}

const TURNED_DOWN = 'The AI service turned this request down.';

/** How many sources show before the rest are folded away (below the answer) or scrolled to (beside it). */
const FOLD = 5;

/** By when a new answer's actions are fully in, however long the answer takes to reveal. */
const ACTIONS_IN_MS = 400;

const INDEX_WORK: Record<IndexWork, string> = {
  'first-read': 'Your documents are still being read for the first time',
  rebuild: 'The index is being rebuilt',
  update: 'The index was still catching up',
};
const WILL_ASK_AGAIN: Record<IndexWork, string> = {
  'first-read': 'It will be asked again when that finishes.',
  rebuild: 'It will be asked again when that finishes.',
  update: 'It will be asked again in a moment.',
};
const TRY_AGAIN: Record<IndexWork, string> = {
  'first-read': 'Try again when it finishes.',
  rebuild: 'Try again when it finishes.',
  update: 'Try again in a moment.',
};

/** Why nothing came back, in the person's terms, for a search that found no match. */
function noMatchLine(result: AskResponse, narrowed: boolean, indexWork: IndexWork, asksAgain: boolean): string {
  switch (result.no_match_reason) {
    case 'index_building':
      return `${INDEX_WORK[indexWork]}, so what you asked about may not be searchable yet. ${asksAgain ? WILL_ASK_AGAIN[indexWork] : TRY_AGAIN[indexWork]}`;
    case 'judge_rejected': {
      const n = result.candidate_count;
      return n != null
        ? `I read ${plural(n, 'document')} that looked close, but none of them answers this. Try asking it another way.`
        : 'I read the documents that looked close, but none of them answers this. Try asking it another way.';
    }
    case 'weak_relevance':
      return 'The closest matches were not close enough to answer this. Try asking it another way.';
    default:
      return narrowed
        ? 'Nothing matched within what this question was limited to.'
        : 'Nothing in your documents matched this.';
  }
}

/** One question of the thread and everything that came of it. */
/** The server's own clarify text already names what to add, so the screen need not say it again. */
const ASKS_FOR_DETAIL = /\bsender\b[\s\S]*\bdate\b/i;

export function Turn({
  question,
  context,
  state,
  last,
  live,
  documentCount,
  narrowed,
  indexWork = 'rebuild',
  asksAgain = false,
  admin = false,
  onOpenSource,
  onRetry,
  onReadRest,
  holdHeight = null,
  onNewQuestion,
  onAskAbout,
  onAskEverything,
}: TurnProps): React.ReactElement {
  const navigate = useNavigate();
  const [pointed, setPointed] = React.useState<number | null>(null);
  const [allSources, setAllSources] = React.useState(false);
  const notesRef = React.useRef<HTMLDivElement>(null);
  const headingId = React.useId();

  const result = state.status === 'done' ? state.result : null;
  const outcome = result !== null ? turnOutcome(result) : null;
  const sources = React.useMemo(() => (result !== null ? shownSources(result) : []), [result]);
  const blocks = React.useMemo(
    () => (result !== null && (outcome === 'direct' || outcome === 'partial') ? readBlocks(result.blocks, sources) : []),
    [result, outcome, sources],
  );
  const figure = blocks.find((block) => block.type === 'figure');

  // The actions wait until the answer is in, so nothing moves under the reader.
  const words = result !== null && live ? answerUnits(readAnswer(result.answer, sources)).length : 0;
  const proseMs = Math.round(words * revealStep(words));
  const fade = readDurationToken('--duration-standard', 240);
  const lastBlock = lastBlockDelay(blocks, proseMs);
  // Prose alone: a long answer would otherwise hold them back so long they read as disabled.
  const settle = lastBlock !== null ? lastBlock + fade : Math.min(proseMs, ACTIONS_IN_MS - fade);
  const settleStyle = live ? ({ '--settle': `${Math.max(0, Math.round(settle))}ms` } as React.CSSProperties) : undefined;

  // A long rail scrolls on its own beside the answer: a citation pointed at brings its source into the rail's view, never moving the page.
  React.useEffect(() => {
    const rail = notesRef.current;
    const card = pointed !== null ? rail?.querySelectorAll('li')[pointed - 1] : undefined;
    if (rail == null || card === undefined || rail.scrollHeight <= rail.clientHeight) return;
    // Only the part of the rail on screen counts: a card in its box but past the screen's edge is not in view.
    const rect = rail.getBoundingClientRect();
    // The rail's own sticky offset is the top row's foot: a card never lands beneath it.
    const top = Math.max(rect.top, Number.parseFloat(getComputedStyle(rail).top) || 0);
    const bottom = Math.min(rect.bottom, window.innerHeight);
    const box = card.getBoundingClientRect();
    if (box.top >= top && box.bottom <= bottom) return;
    rail.scrollTo({ top: rail.scrollTop + box.top - top - (bottom - top - box.height) / 2, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
  }, [pointed]);

  // The button that showed the rest is gone, so focus moves on to the first source it showed.
  React.useEffect(() => {
    if (allSources) notesRef.current?.querySelectorAll<HTMLElement>('li button')[FOLD]?.focus();
  }, [allSources]);

  const openCite = (n: number): void => {
    const source = sources[n - 1];
    if (source !== undefined) onOpenSource(source, n);
  };

  function body(): React.ReactNode {
    if (state.status === 'streaming') {
      return (
        <ul className={styles['steps']} aria-live="polite">
          {progressSteps(state.phaseRecords, state.activePhase, documentCount, state.progress ?? null).map((step) => (
            <li key={step.key} className={cn(styles['step'], step.done && styles['done'])}>
              <span className={styles['icon']} aria-hidden="true">
                {step.done ? <Icon name="check" size="small" /> : <span className={styles['spin']} />}
              </span>
              {step.label}
            </li>
          ))}
        </ul>
      );
    }
    if (state.status === 'stopped') {
      return (
        <>
          <p className={styles['status']}>
            <Icon name="close" size="small" />
            Stopped
          </p>
          <div className={styles['actions']}>
            <Button className={styles['action']} variant="secondary" icon="arrows-rotate" onClick={onRetry}>
              Ask again
            </Button>
            {last && (
              <Button className={styles['action']} variant="secondary" icon="edit" onClick={onNewQuestion}>
                New question
              </Button>
            )}
          </div>
        </>
      );
    }
    if (state.status === 'error') {
      if (state.error.status === 422) {
        // The server's own words name its fields; the person only needs a way on.
        return (
          <ErrorState
            message="This question's filters can't be used together."
            detail="Ask it again without them."
            retryLabel="Ask without filters"
            onRetry={onAskEverything}
            className={styles['error']}
          />
        );
      }
      if (state.error.status === 503) return <IndexNotReadyScreen onRetry={onRetry} className={styles['error']} />;
      // The server's own words for a failed AI call are the service's, so each known reason has plain ones here.
      const { reason } = state.error;
      const turnedDown = reason === 'turned_down';
      if (turnedDown && !admin) {
        return (
          <ErrorState message={TURNED_DOWN} detail="An admin needs to check the AI settings." onRetry={onRetry} className={styles['error']} />
        );
      }
      if (reason === 'refused') {
        // The Ask bar stays available, and retyping there keeps the conversation as context.
        return (
          <ErrorState
            message="The AI declined to answer this question."
            detail="Try asking it in other words below."
            className={styles['error']}
          />
        );
      }
      if (reason === 'too_long') {
        return (
          <>
            <ErrorState
              message="This was more than the AI can read in one go."
              detail="Start a new question, or ask about something narrower."
              className={styles['error']}
            />
            {last && (
              <div className={cn(styles['actions'], styles['error-actions'])}>
                <Button className={styles['action']} variant="secondary" icon="edit" onClick={onNewQuestion}>
                  Start a new question
                </Button>
              </div>
            )}
          </>
        );
      }
      if (admin && (turnedDown || state.error.kind === 'provider')) {
        return (
          <>
            <ErrorState
              message={turnedDown ? TURNED_DOWN : 'The search did not finish.'}
              detail={turnedDown ? 'Check the AI settings.' : state.error.message}
              className={styles['error']}
            />
            <div className={cn(styles['actions'], styles['error-actions'])}>
              <Button className={styles['action']} variant="secondary" onClick={onRetry}>
                Try again
              </Button>
              <Button className={styles['action']} variant="secondary" icon="settings" onClick={() => navigate('/settings/ai')}>
                Open AI settings
              </Button>
            </div>
          </>
        );
      }
      return <ErrorState message="The search did not finish." detail={state.error.message} onRetry={onRetry} className={styles['error']} />;
    }

    const done = state.result;
    const kind = outcome ?? 'direct';
    const coverage = coverageLine(done);
    const more = onReadRest !== undefined ? readMore(done) : null;
    return (
      <>
        <p className={cn(styles['status'], styles[kind])}>
          <Icon name={citesNothing(kind, done) ? 'info' : STATUS_ICON[kind]} size="small" />
          {statusLine(kind, done)}
        </p>
        {(coverage !== null || more !== null) && (
          <div className={styles['coverage']}>
            {coverage !== null && <p>{coverage}</p>}
            {more !== null && (
              <Button variant="secondary" size="small" icon={more.again ? 'arrows-rotate' : 'search'} onClick={() => onReadRest?.(more.readLimit)}>
                {more.label}
              </Button>
            )}
          </div>
        )}
        {done.outcome_kind === 'no_match' ? (
          <p className={styles['note']}>{noMatchLine(done, narrowed, indexWork, asksAgain)}</p>
        ) : (
          <>
            {figure !== undefined && (
              <div className={cn(live && styles['rise'])}>
                <AnswerFigure block={figure} sources={sources} onCite={openCite} onPointCite={setPointed} />
              </div>
            )}
            <AnswerText
              answer={done.answer}
              sources={sources}
              reveal={live}
              onCite={openCite}
              onPointCite={setPointed}
            />
            <AnswerBlocks
              blocks={blocks}
              sources={sources}
              revealAfter={live ? proseMs : null}
              onCite={openCite}
              onPointCite={setPointed}
            />
          </>
        )}
        {kind === 'clarify' && !ASKS_FOR_DETAIL.test(done.answer) && <p className={styles['hint']}>Ask again with a date, a sender or a kind of document in the question.</p>}
        <div className={cn(styles['actions'], live && styles['settle'])}>
          {(kind === 'direct' || kind === 'partial') && <CopyButton className={styles['action']} text={plainAnswer(done.answer, sources)} />}
          {done.no_match_reason === 'index_building' && (
            <Button className={styles['action']} variant="secondary" icon="arrows-rotate" onClick={onRetry}>
              Ask again
            </Button>
          )}
          {kind === 'not_found' && narrowed && (
            <Button className={styles['action']} variant="secondary" icon="search" onClick={onAskEverything}>
              Ask every document
            </Button>
          )}
          {sources.length > 0 && (
            <Button className={styles['action']} variant="secondary" icon="document" onClick={() => onAskAbout(sources.map((s) => s.document_id))}>
              {sources.length === 1 ? 'Ask about this' : 'Ask about these'}
            </Button>
          )}
          {last && (
            <Button className={styles['action']} variant="secondary" icon="edit" onClick={onNewQuestion}>
              New question
            </Button>
          )}
        </div>
      </>
    );
  }

  const usage = result?.cost != null ? formatSummaryCostLabel(result.cost) : undefined;

  return (
    <article
      className={styles['turn']}
      aria-labelledby={headingId}
      style={holdHeight !== null ? { ...settleStyle, minHeight: `${holdHeight}px` } : settleStyle}
    >
      <div className={styles['main']}>
        {context !== null && <p className={styles['scope']}>{context}</p>}
        <h2 id={headingId} className={styles['question']}>
          {question}
        </h2>
        {body()}
        {usage !== undefined && <p className={cn(styles['usage'], live && styles['settle'])}>{usage}</p>}
      </div>
      {sources.length > 0 && (
        <div ref={notesRef} className={cn(styles['notes'], sources.length > FOLD && styles['many'], allSources && styles['all'])}>
          <SourceNotes sources={sources} pointed={pointed} reveal={live} onOpen={(n) => onOpenSource(sources[n - 1] as AskSource, n)} />
          {sources.length > FOLD && !allSources && (
            <Button className={styles['more']} variant="secondary" size="small" onClick={() => setAllSources(true)}>
              {`Show all ${sources.length} sources`}
            </Button>
          )}
        </div>
      )}
    </article>
  );
}
