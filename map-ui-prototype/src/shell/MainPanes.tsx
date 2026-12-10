// The pane beside the chat, as tabs (architecture stage 209). Asked for on 2026-12-04: "Can we add
// tabs for the panels and allow multiple panels to be opened at the same time." The map, a
// plugin's view, the notebook and a run being followed each have an entry in the `main` slot;
// any of them can be open at once, one in front.
//
// A panel behind another stays MOUNTED, so what it holds survives the switch: the map's camera
// and layers, a notebook's cells, a run's live timeline. It is hidden by `visibility`, at full
// size, and never by display:none: MapLibre mounted in a display:none box never fires `load` and
// freezes its canvas, which the pane once did (AGENTS.md, "Verifying UI and delivery changes").
import type { MenuEntry } from '../contextMenu';
import { isMenuKey, openMenu } from '../contextMenu';
import { host } from './host';
import { useShell } from './ShellContext';
import { baseKey, instanceOf, tabsToClose } from './tabs';

function TabName({ k }: { k: string }) {
  const entry = host.keyed('main', baseKey(k));
  const live = entry?.useLabel?.(instanceOf(k));
  return <>{live || entry?.label || k}</>;
}

// Read inside the component, so a plugin's label hook runs where hooks may run. A separate
// component per tab keeps each hook's call order fixed.
function Tab({ k, on, onPick, onClose, menu }: { k: string; on: boolean; onPick(): void; onClose(): void; menu(): MenuEntry[] }) {
  return (
    <div className={`maintab${on ? ' on' : ''}`} role="presentation"
         onContextMenu={(e) => openMenu(e, 'Panel tab', menu)}>
      <button type="button" role="tab" aria-selected={on} className="maintab-name" onClick={onPick}
              onKeyDown={(e) => {
                if (isMenuKey(e)) { openMenu(e, 'Panel tab', menu); return; }
                // Arrow keys move between tabs and bring the next one forward (a tab list with
                // automatic activation: switching costs nothing, every panel is mounted).
                if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
                const tabs = Array.from(e.currentTarget.closest('[role=tablist]')?.querySelectorAll<HTMLElement>('[role=tab]') || []);
                const at = tabs.indexOf(e.currentTarget);
                const next = tabs[(at + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length];
                next?.focus();
                next?.click();
              }}>
        <TabName k={k} />
      </button>
      <button type="button" className="maintab-close" onClick={onClose}
              aria-label="Close this panel" title="Close this panel">×</button>
    </div>
  );
}

export function MainPanes({ keys, active, onPick, onClose, onHide }: {
  keys: string[]; active: string | null; onPick(k: string): void; onClose(k: string): void; onHide(): void;
}) {
  // One entry on the page (a build with only the map) needs no strip: there is nothing to switch to.
  const strip = host.slots.entries('main').length > 1;
  const shell = useShell();
  // A tab's right-click menu (stage 327): what its panel offers, then closing tabs.
  const tabMenu = (k: string): MenuEntry[] => {
    const own = host.keyed('main', baseKey(k))?.tabMenu?.(instanceOf(k), shell) ?? [];
    const others = tabsToClose(keys, k, 'others');
    const right = tabsToClose(keys, k, 'right');
    return [...own, 'sep',
      { label: 'Close', run: () => onClose(k) },
      { label: 'Close other tabs', disabled: others.length ? undefined : 'No other tab is open', run: () => others.forEach(onClose) },
      { label: 'Close tabs to the right', disabled: right.length ? undefined : 'No tab is to its right', run: () => right.forEach(onClose) },
      'sep',
      { label: 'Hide the panels', hint: '⟩', run: onHide }];
  };
  return (
    <div className="mainpanes">
      {strip && (
        <div className="maintabs">
          <div role="tablist" aria-label="Panels" className="maintabs-list">
            {keys.map((k) => (
              <Tab key={k} k={k} on={k === active} onPick={() => onPick(k)} onClose={() => onClose(k)} menu={() => tabMenu(k)} />
            ))}
          </div>
          <button type="button" className="maintabs-hide" onClick={onHide}
                  aria-label="Hide the panels" title="Hide the panels; their tabs stay open">⟩</button>
        </div>
      )}
      <div className="mainpanes-body">
        {keys.map((k) => {
          // A tab of one thing an entry shows (`notebook#<path>`, stage 212) mounts the entry's
          // component with that thing.
          const entry = host.keyed('main', baseKey(k));
          if (!entry) return null;
          const on = k === active;
          return (
            <div key={k} className={`mainpane${on ? ' on' : ''}`} role={strip ? 'tabpanel' : undefined}
                 aria-hidden={on ? undefined : true}>
              <entry.Component instance={instanceOf(k)} />
            </div>
          );
        })}
      </div>
    </div>
  );
}
