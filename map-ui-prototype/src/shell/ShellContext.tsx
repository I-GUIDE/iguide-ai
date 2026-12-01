import { createContext, useContext, type ReactNode } from 'react';
import { host } from './host';
import type { Shell, SlotTypes } from './plugin';

const Ctx = createContext<Shell | null>(null);

export function ShellProvider({ shell, children }: { shell: Shell; children: ReactNode }) {
  return <Ctx.Provider value={shell}>{children}</Ctx.Provider>;
}

/** The shell, for a plugin's component. */
export function useShell(): Shell {
  const shell = useContext(Ctx);
  if (!shell) throw new Error('useShell() outside the shell');
  return shell;
}

type ComponentSlot = { [K in keyof SlotTypes]: SlotTypes[K] extends { Component: React.ComponentType } ? K : never }[keyof SlotTypes];

/** Every component a list slot holds, in order. Draws nothing when the slot is empty. */
export function SlotList({ name }: { name: ComponentSlot }) {
  const entries = host.slots.entries(name);
  return (
    <>
      {entries.map((e, i) => {
        const C = (e.item as { Component: React.ComponentType }).Component;
        return <C key={`${e.plugin}:${i}`} />;
      })}
    </>
  );
}
