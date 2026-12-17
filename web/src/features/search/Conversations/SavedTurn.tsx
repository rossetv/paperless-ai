import React from 'react';
import { Button } from '../../../components/primitives/Button/Button';
import { AnswerText } from '../AnswerText/AnswerText';
import styles from './Conversations.module.css';

export interface SavedTurnProps {
  question: string;
  answer: string;
  /** Whether this is the thread's newest turn, which offers a new question. */
  last: boolean;
  onNewQuestion: () => void;
}

/** A turn kept as its text alone: the question and the answer's words, with nothing to cite. */
export function SavedTurn({ question, answer, last, onNewQuestion }: SavedTurnProps): React.ReactElement {
  const headingId = React.useId();
  return (
    <article className={styles['saved']} aria-labelledby={headingId}>
      <div className={styles['saved-main']}>
        <h2 id={headingId} className={styles['saved-question']}>
          {question}
        </h2>
        <div className={styles['saved-answer']}>
          <AnswerText answer={answer} sources={[]} />
        </div>
        {last && (
          <div className={styles['saved-actions']}>
            <Button variant="secondary" icon="edit" onClick={onNewQuestion}>
              New question
            </Button>
          </div>
        )}
      </div>
    </article>
  );
}
