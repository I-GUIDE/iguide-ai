export interface DiffLine { kind: 'add' | 'del' | 'ctx' | 'hunk' | 'meta'; text: string }

const SIGN: Record<DiffLine['kind'], string> = { add: '+', del: '−', ctx: ' ', hunk: '', meta: '' };

/** The lines of one file's change: of an admin's change, and of a new version a moderator reads. */
export function DiffLines({ lines }: { lines: DiffLine[] }) {
  return (
    <pre className="df-lines">{lines.map((l, i) => (
      <span key={i} className={`df-${l.kind}`}>{SIGN[l.kind]}{l.text}{'\n'}</span>
    ))}</pre>
  );
}
