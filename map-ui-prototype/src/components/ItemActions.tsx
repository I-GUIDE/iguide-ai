import { host } from '../shell/host';
import { useShell } from '../shell/ShellContext';
import type { Shell } from '../shell/plugin';
import type { SkillView } from '../skills';

/** What other page plugins can do with an item: the views plugin opens a tool's view. Each action's label
 *  decides whether it is offered for this one. */
export function ItemActions({ item, busy, attempt }: {
  item: SkillView; busy: boolean; attempt: (run: () => Promise<void>) => Promise<void>;
}) {
  const shell = useShell();
  return (
    <>
      {host.slots.entries('tools.item.actions').map((e, i) => {
        const action = e.item as { label(s: SkillView): string | null; run(s: SkillView, shell: Shell): Promise<void> | void };
        const label = action.label(item);
        return label && (
          <button key={`${e.plugin}:${i}`} type="button" className="demoback" disabled={busy}
                  onClick={() => void attempt(async () => { await action.run(item, shell); })}>{label}</button>
        );
      })}
    </>
  );
}
