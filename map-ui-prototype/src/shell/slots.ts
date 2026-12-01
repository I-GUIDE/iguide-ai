// The shell's slots (plugin-system-plan.md, "A small core, and everything else a plugin", step 1;
// architecture stage 134).
//
// A slot is a named place the shell (or a plugin) declares, and plugins put entries into: a
// component for a region of the page, or a function the shell calls at a point in a turn. The
// rules are the ones that keep a page assembled this way debuggable:
//
// - An entry for a slot nobody declared FAILS when the plugin is installed. A misspelt slot name
//   that was silently kept would be a button that never appears, with nothing to say why.
// - A slot says how many entries it takes: one (`single`), any number in order (`list`), or one
//   per key (`keyed`). A second entry for a single slot, or a repeated key, fails the same way.
// - Removing a plugin removes everything it added and every slot it declared.
//
// Pure, so `npm run check:slots` holds these rules without a browser.

export type SlotKind = 'single' | 'list' | 'keyed';

export interface SlotDecl { kind: SlotKind; about: string }

export interface SlotEntry<T = unknown> { plugin: string; item: T; order: number; key?: string }

export class SlotError extends Error {}

export class SlotRegistry {
  private decls = new Map<string, SlotDecl & { owner: string }>();
  private held = new Map<string, SlotEntry[]>();

  declare(owner: string, name: string, decl: SlotDecl): void {
    const prior = this.decls.get(name);
    if (prior) throw new SlotError(`${owner}: slot "${name}" is already declared by ${prior.owner}`);
    this.decls.set(name, { ...decl, owner });
    this.held.set(name, []);
  }

  add(plugin: string, name: string, item: unknown, opts: { order?: number; key?: string } = {}): void {
    const decl = this.decls.get(name);
    if (!decl) {
      throw new SlotError(`${plugin}: no slot named "${name}". Declared: ${[...this.decls.keys()].sort().join(', ')}`);
    }
    const list = this.held.get(name)!;
    if (decl.kind === 'single' && list.length) {
      throw new SlotError(`${plugin}: slot "${name}" takes one entry and ${list[0].plugin} already filled it`);
    }
    if (decl.kind === 'keyed') {
      if (!opts.key) throw new SlotError(`${plugin}: slot "${name}" is keyed, so an entry needs a key`);
      const prior = list.find((e) => e.key === opts.key);
      if (prior) throw new SlotError(`${plugin}: slot "${name}" already has "${opts.key}", from ${prior.plugin}`);
    }
    const entry: SlotEntry = { plugin, item, order: opts.order ?? 100, key: opts.key };
    // Stable: entries with the same order stay in the order they were added.
    const at = list.findIndex((e) => e.order > entry.order);
    if (at === -1) list.push(entry); else list.splice(at, 0, entry);
  }

  entries(name: string): SlotEntry[] {
    const list = this.held.get(name);
    if (!list) throw new SlotError(`no slot named "${name}"`);
    return list;
  }

  list<T>(name: string): T[] { return this.entries(name).map((e) => e.item as T); }

  single<T>(name: string): T | null { return (this.entries(name)[0]?.item as T) ?? null; }

  keyed<T>(name: string, key: string | null | undefined): T | null {
    if (!key) return null;
    return (this.entries(name).find((e) => e.key === key)?.item as T) ?? null;
  }

  /** Take a plugin out: its entries everywhere, and the slots it declared (with whatever other
   *  plugins had put in them). Returns how many entries went. */
  remove(plugin: string): number {
    let gone = 0;
    for (const [name, decl] of [...this.decls]) {
      if (decl.owner === plugin) {
        gone += this.held.get(name)!.length;
        this.decls.delete(name);
        this.held.delete(name);
      }
    }
    for (const [name, list] of this.held) {
      const kept = list.filter((e) => e.plugin !== plugin);
      gone += list.length - kept.length;
      this.held.set(name, kept);
    }
    return gone;
  }

  /** Every slot with who declared it and who filled it, for a debug listing. */
  describe(): { name: string; kind: SlotKind; owner: string; about: string; filledBy: string[] }[] {
    return [...this.decls].sort(([a], [b]) => a.localeCompare(b)).map(([name, d]) => ({
      name, kind: d.kind, owner: d.owner, about: d.about,
      filledBy: this.held.get(name)!.map((e) => (e.key ? `${e.plugin}:${e.key}` : e.plugin)),
    }));
  }
}
