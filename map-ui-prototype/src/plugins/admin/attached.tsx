// Files that go along with what an admin says (architecture stage 358): picked, dropped on the box or pasted
// into it. They are sent with the message, not before it.
import { type ClipboardEvent, type DragEvent, useState } from 'react';
import { AttachButton, AttachChip } from '../../components/Attach';

/** `sees`: a model of the server's can look at a picture (stage 408). */
export function useAttached(sees = false) {
  const [files, setFiles] = useState<File[]>([]);
  const add = (more: File[]) => setFiles((had) => [...had, ...more]);
  const take = (e: ClipboardEvent | DragEvent, from: DataTransfer) => {
    if (from.files.length) { e.preventDefault(); add(Array.from(from.files)); }
  };
  return {
    files,
    clear: () => setFiles([]),
    button: <AttachButton onFiles={add} />,
    /** Goes on the box, so that a file can be dropped anywhere on it. */
    box: {
      onDragOver: (e: DragEvent) => e.preventDefault(),
      onDrop: (e: DragEvent) => take(e, e.dataTransfer),
      onPaste: (e: ClipboardEvent) => take(e, e.clipboardData),
    },
    list: files.length > 0 && (
      <div className="attach-row" aria-label="Files that go along">
        {files.map((f, i) => (
          <AttachChip key={`${f.name}:${i}`} name={f.name} size={f.size} onRemove={() => setFiles((had) => had.filter((_, j) => j !== i))} />
        ))}
        {!sees && files.some((f) => /^image\/(?!tiff)/.test(f.type)) && <p className="adm-note">It cannot look at a picture. Say in words what is on it.</p>}
      </div>
    ),
  };
}
