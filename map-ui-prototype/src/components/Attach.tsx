// Files that go along with a message: the button that picks them and how one looks while it waits. The
// chat's box and admin mode's use them.

/** Extension-aware file glyph. Inline SVG rather than an emoji or an icon font: it inherits
 *  currentColor, so it stays legible in both themes without a second asset to load. */
export function FileIcon({ name }: { name: string }) {
  const ext = (name.split('.').pop() || '').toLowerCase();
  const tag = ({ tif: 'TIF', tiff: 'TIF', png: 'PNG', jpg: 'JPG', jpeg: 'JPG', csv: 'CSV',
                 geojson: 'GEO', json: 'JSON', npz: 'NPZ', zip: 'ZIP', pdf: 'PDF',
                 txt: 'TXT', md: 'MD', html: 'HTM' } as Record<string, string>)[ext] || '';
  return (
    <svg className="dl-ico" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"
         focusable="false">
      {/* A page with its corner turned. Two paths so the fold reads at 18px, where a single
          outline with a diagonal notch turns to mush. */}
      <path d="M14 2.5H7A1.5 1.5 0 0 0 5.5 4v16A1.5 1.5 0 0 0 7 21.5h10a1.5 1.5 0 0 0 1.5-1.5V7z"
            fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
      <path d="M14 2.5V7h4.5" fill="none" stroke="currentColor" strokeWidth="1.4"
            strokeLinejoin="round" />
      {tag && <text x="12" y="17.4" textAnchor="middle" className="dl-ext">{tag}</text>}
    </svg>
  );
}

export function sizeText(n?: number): string {
  if (n == null) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** One file waiting in the composer: an image as a thumbnail, anything else as a chip. */
export function AttachChip({ name, size, preview, onRemove }: { name: string; size?: number; preview?: string; onRemove: () => void }) {
  return (
    <div className={`attach-chip${preview ? ' img' : ''}`} title={name}>
      {preview ? <img src={preview} alt={name} /> : (
        <>
          <FileIcon name={name} />
          <span className="attach-text"><span className="attach-name">{name}</span>
            {size != null && <span className="attach-size">{sizeText(size)}</span>}</span>
        </>
      )}
      <button type="button" className="attach-x" onClick={onRemove} aria-label={`Remove ${name}`} title="Remove">×</button>
    </div>
  );
}

export const AttachButton = ({ onFiles }: { onFiles(files: File[]): void }) => (
  <label className="circle attach" title="Attach files">
    <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 12.5l-8.5 8.5a5 5 0 01-7-7l9-9a3.5 3.5 0 015 5l-9 9a2 2 0 01-3-3l8-8" /></svg>
    <input type="file" multiple style={{ display: 'none' }} onChange={(e) => { onFiles(Array.from(e.target.files || [])); e.target.value = ''; }} />
  </label>
);
