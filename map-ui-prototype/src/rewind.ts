// What editing an earlier message does to the page's record of the conversation (architecture
// stage 183). Pure, so a check script can hold it: App.tsx's runLive applies the plan.
import type { Attachment, ChatMessage } from './components/ChatPanel';

export interface EditPlan {
  /** The turns the server keeps: user messages before the edited one (`rewindTo`). */
  rewindTo: number;
  kept: ChatMessage[];
  dropped: ChatMessage[];
  /** Every file of the conversation after the edit (the page re-attaches these on restore). */
  sessionFileIds: string[];
  /** Files the edited turn attaches: those already waiting, and the kept files of the original,
   *  which the server forgot with the turn it dropped. */
  pendingFileIds: string[];
}

export function planEdit(messages: ChatMessage[], index: number, keep: Attachment[],
                         sessionFileIds: string[], pendingFileIds: string[]): EditPlan {
  const kept = messages.slice(0, index), dropped = messages.slice(index);
  const keepIds = new Set(keep.map((a) => a.file_id).filter((id): id is string => !!id));
  const droppedIds = new Set(dropped.flatMap((m) => (m.attachments || []).map((a) => a.file_id))
    .filter((id): id is string => !!id && !keepIds.has(id)));
  return {
    rewindTo: kept.filter((m) => m.role === 'user').length,
    kept, dropped,
    sessionFileIds: sessionFileIds.filter((id) => !droppedIds.has(id)),
    pendingFileIds: [...new Set([...pendingFileIds.filter((id) => !droppedIds.has(id)), ...keepIds])],
  };
}
