import { renderMarkdown } from '../../markdown';

/** The pull request body as the page shows it. GitHub folds its <details> blocks; the page's
 *  renderer escapes every tag, so each becomes a heading instead of showing as literal text. */
export function previewHtml(body: string): string {
  const md = body
    .replace(/<details><summary>([^<]*)<\/summary>/g, '**$1**')
    .replace(/<\/details>/g, '');
  return renderMarkdown(md, (u) => u);
}

export const markdownHtml = (text: string): string => renderMarkdown(text, (u) => u);

export const STATE_TEXT: Record<string, string> = {
  queued: 'Queued', cloning: 'Cloning the repository', working: 'The engine is making the change',
  grading: 'The gate is grading it', opening: 'Opening the draft pull request',
  opened: 'Opened as a draft pull request', graded: 'Passed the gate (dry run, nothing opened)',
  rejected: 'Rejected by the gate', failed: 'Failed', stopped: 'Stopped',
  needs_input: 'Needs your input: the engine got stuck',
};
