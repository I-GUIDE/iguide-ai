import { renderMarkdown } from '../../markdown';

export const markdownHtml = (text: string): string => renderMarkdown(text, (u) => u);

/** The pull request body as the page shows it. GitHub folds its <details> blocks; the page's
 *  renderer escapes every tag, so each becomes a heading instead of showing as literal text. */
export const previewHtml = (body: string): string => markdownHtml(body
  .replace(/<details><summary>([^<]*)<\/summary>/g, '**$1**')
  .replace(/<\/details>/g, ''));
