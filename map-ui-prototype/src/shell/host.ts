// The plugin host: the slot registry, the plugins installed into it, and the live shell.
import { SHELL_SLOTS, type FrontendPlugin, type PluginHost, type Shell, type SlotTypes } from './plugin';
import { SlotRegistry } from './slots';

export class ShellHost {
  readonly slots = new SlotRegistry();
  readonly installed: string[] = [];
  /** Plugins that were asked for and are not on the page, with the reason. */
  readonly leftOut: { id: string; why: string }[] = [];
  private live: Shell | null = null;

  constructor() {
    for (const [name, decl] of Object.entries(SHELL_SLOTS)) this.slots.declare('shell', name, decl);
  }

  /** Install a plugin. All of it or none: a registration that fails takes the rest back out. */
  install(plugin: FrontendPlugin): void {
    if (this.installed.includes(plugin.id)) throw new Error(`plugin "${plugin.id}" is already installed`);
    const host: PluginHost = {
      id: plugin.id,
      add: (slot, item, opts) => this.slots.add(plugin.id, slot, item, opts),
      declare: (slot, decl) => this.slots.declare(plugin.id, slot, decl),
      shell: () => this.shell(),
    };
    try {
      plugin.setup(host);
    } catch (e) {
      this.slots.remove(plugin.id);
      throw e;
    }
    this.installed.push(plugin.id);
  }

  remove(id: string): void {
    this.slots.remove(id);
    const at = this.installed.indexOf(id);
    if (at !== -1) this.installed.splice(at, 1);
  }

  /** The shell renders, then hands itself over; a plugin's handlers read it from here. */
  publish(shell: Shell): void { this.live = shell; }

  shell(): Shell {
    if (!this.live) throw new Error('the shell has not rendered yet');
    return this.live;
  }

  list<K extends keyof SlotTypes>(slot: K): SlotTypes[K][] { return this.slots.list(slot); }
  single<K extends keyof SlotTypes>(slot: K): SlotTypes[K] | null { return this.slots.single(slot); }
  keyed<K extends keyof SlotTypes>(slot: K, key: string | null | undefined): SlotTypes[K] | null {
    return this.slots.keyed(slot, key);
  }
}

/** The page's one host. */
export const host = new ShellHost();
