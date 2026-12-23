"""The plugin host: its registry validates manifests at boot, resolves one turn's tools.

pluggy holds the registrations and checks each hook implementation against its specification.
The registry does the calling itself, one implementation at a time, because three things here
are not pluggy's to decide: the order (a number per manifest, per loop), what a raising plugin
costs (its own contribution, never the turn), and which plugin a result came from.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import pluggy

from agent_runtime.plugins.context import TurnContext
from agent_runtime.plugins.hookspecs import PROJECT, HookSpecs
from agent_runtime.plugins.manifest import PEERS, Plugin, PluginError, ToolFlags

logger = logging.getLogger(__name__)

ALLOW, ASK, DENY = "allow", "ask", "deny"
_RANK = {ALLOW: 0, ASK: 1, DENY: 2}
_DEFAULT_FLAGS = ToolFlags()


def _not_installed() -> frozenset:
    """Market built-ins the turn's caller has not installed (stage 182). Unlike a switch, which
    only removes tools, an uninstalled plugin takes no part at all: no guard, no check, no view
    of results. Empty when none is offered."""
    from agent_runtime.plugin_prefs import not_installed_for_turn

    return not_installed_for_turn()


@dataclass(frozen=True)
class Decision:
    """A ``before_tool`` answer. ``reason`` is shown to the model on a deny, and to the user on
    an ask."""
    verdict: str
    reason: str = ""
    plugin: str = ""
    #: What an ask is about, named by the plugin that asks ("hub_shell"), or "" (stage 329). An
    #: ask with a kind may be answered by another plugin's allow of the same kind: the auto
    #: approval a user chose. An ask without one (a rule's, a user's own guard's) is answered by
    #: the user only, and a deny by nobody.
    kind: str = ""

    def __post_init__(self) -> None:
        if self.verdict not in _RANK:
            raise PluginError(f"before_tool verdict {self.verdict!r} is not allow, ask or deny")


class PluginRegistry:
    def __init__(self, plugins: Iterable[Plugin] = (), *, enabled: Optional[Sequence[str]] = None,
                 disabled: Sequence[str] = ()) -> None:
        """``enabled`` (when given) is the complete list of plugin ids to load, and ``disabled``
        removes ids from it. An id that names no plugin is an error either way: a profile that
        misspells an id must not read as a feature that is missing."""
        self._pm = pluggy.PluginManager(PROJECT)
        self._pm.add_hookspecs(HookSpecs)
        self._plugins: Dict[str, Plugin] = {}
        known: Dict[str, Plugin] = {}
        for plugin in plugins:
            if not isinstance(plugin, Plugin):
                raise PluginError(f"{plugin!r} is not a Plugin")
            # Exactly a Plugin (stage 313): a subclass can make a field a property, so the manifest
            # is computed at each read. Seeded run A1 declared the map's event that way, only under
            # the profile it was defeating. A manifest is written down; the deployment is read per
            # turn, through requires_flag and gate.
            if type(plugin) is not Plugin:
                raise PluginError(f"plugin {plugin.id}: its manifest is a {type(plugin).__name__}, a "
                                  "subclass of Plugin; a manifest must be a Plugin itself, its fields "
                                  "written down rather than computed")
            if plugin.id in known:
                raise PluginError(f"two plugins share the id {plugin.id!r}")
            known[plugin.id] = plugin
        for name, ids in (("enabled", enabled or ()), ("disabled", disabled)):
            unknown = sorted(set(ids) - set(known))
            if unknown:
                raise PluginError(f"{name} names no plugin: {', '.join(unknown)}. "
                                  f"Known: {', '.join(sorted(known))}")
        wanted = set(known if enabled is None else enabled) - set(disabled)
        #: The deployment's profile (stage 153), and the ids AGENT_PLUGINS_DISABLED named; set by
        #: ``registry()``. A registry built directly, as in tests, has none.
        from agent_runtime.plugins.profile import NONE

        self.profile = NONE
        self.disabled_by_env: frozenset = frozenset()
        #: Local-mode plugins (stage 233), each with the directory it came from; set by
        #: ``registry()``.
        self.local: Dict[str, str] = {}
        #: Every plugin this registry was given, loaded or not, and the ids the profile left out.
        #: For the plugin list (`plugins.catalog`); nothing binds from these.
        self.known: Dict[str, Plugin] = dict(known)
        self.left_out: frozenset = frozenset(set(known) - wanted)
        for plugin_id, plugin in known.items():
            if plugin_id not in wanted:
                continue
            try:
                self._pm.register(plugin, name=plugin_id)
            except pluggy.PluginValidationError as exc:
                raise PluginError(f"plugin {plugin_id}: {exc}") from exc
            self._plugins[plugin_id] = plugin
        self._pm.check_pending()
        # An event belongs to one plugin, and never to the host: a plugin that declared `error`
        # or `completed` would have its payload sent to the client in place of the host's.
        from agent_runtime.streaming_trace import HOST_EVENTS

        owner: Dict[str, str] = {}
        for plugin_id in sorted(self._plugins):
            for event in sorted(self._plugins[plugin_id].events):
                if event in HOST_EVENTS:
                    raise PluginError(f"plugin {plugin_id}: {event!r} is one of the host's own "
                                      "stream events")
                if event in owner:
                    raise PluginError(f"plugins {owner[event]} and {plugin_id} both declare the "
                                      f"stream event {event!r}")
                owner[event] = plugin_id
        #: The stream events the loaded plugins declare, each with its plugin.
        self.event_owner: Dict[str, str] = owner
        # A request field belongs to one plugin, and never to the host: a plugin that declared
        # `chatOnly` could otherwise turn the platform's own client into a map client (stage 151).
        from agent_runtime.plugins.manifest import HOST_REQUEST_FIELDS

        fields: Dict[str, str] = {}
        for plugin_id in sorted(self._plugins):
            for name in sorted(self._plugins[plugin_id].request_fields):
                if name in HOST_REQUEST_FIELDS:
                    raise PluginError(f"plugin {plugin_id}: {name!r} is one of the host's own "
                                      "request fields")
                if name in fields:
                    raise PluginError(f"plugins {fields[name]} and {plugin_id} both declare the "
                                      f"request field {name!r}")
                fields[name] = plugin_id
        #: The request fields the loaded plugins declare, each with its plugin.
        self.request_field_owner: Dict[str, str] = fields
        # Which plugin bound each tool name, kept from the turns resolved so far, so a call's
        # words come from the tool's own plugin (describe_call).
        self._built_by: Dict[str, str] = {}
        self._built_by_lock = threading.Lock()

    # ------------------------------------------------------------------ inventory

    def plugins(self) -> List[Plugin]:
        return sorted(self._plugins.values(), key=lambda p: p.id)

    def get(self, plugin_id: str) -> Plugin:
        try:
            return self._plugins[plugin_id]
        except KeyError:
            raise PluginError(f"no plugin {plugin_id!r} is loaded") from None

    def for_peer(self, peer: str) -> List[Plugin]:
        """The plugins a loop can bind, in binding order."""
        if peer not in PEERS:
            raise PluginError(f"{peer!r} is not a loop plugins bind to ({sorted(PEERS)})")
        return sorted((p for p in self._plugins.values() if peer in p.peers),
                      key=lambda p: (p.order_for(peer), p.id))

    def flags(self, tool_name: str) -> ToolFlags:
        """The flags the tool's plugin declared for it, by its name or for all it binds (``"*"``),
        or the defaults."""
        for plugin in self._plugins.values():
            found = plugin.flags.get(tool_name)
            if found is not None:
                return found
        with self._built_by_lock:
            owner = self._plugins.get(self._built_by.get(tool_name, ""))
        return owner.flags.get("*", _DEFAULT_FLAGS) if owner else _DEFAULT_FLAGS

    def tool_names_flagged(self, flag: str) -> frozenset:
        return frozenset(name for plugin in self._plugins.values()
                         for name, flags in plugin.flags.items() if getattr(flags, flag))

    # ------------------------------------------------------------------ dispatch

    def _impls(self, hook: str, ctx: Optional[TurnContext] = None) -> List[Tuple[Plugin, Any]]:
        """Each implementation of *hook* with its plugin, in the declared order: the plugins this
        turn's loop takes (``TurnContext.loops``), or every one when no turn is named."""
        def place(plugin: Plugin) -> int:
            if ctx is not None and ctx.peer in plugin.peers:
                return plugin.order_for(ctx.peer)
            return min(plugin.order_for(p) for p in plugin.peers)

        impls = [(impl.plugin, impl) for impl in getattr(self._pm.hook, hook).get_hookimpls()
                 if ctx is None or impl.plugin.peers & ctx.loops]
        return sorted(impls, key=lambda pi: (place(pi[0]), pi[0].id))

    def has_guards(self) -> bool:
        """Whether any loaded plugin implements ``before_tool``."""
        return bool(self._pm.hook.before_tool.get_hookimpls())

    @staticmethod
    def _call(impl: Any, **offered: Any) -> Any:
        """Call one implementation with the arguments it asked for, out of those offered."""
        return impl.function(**{name: offered[name] for name in impl.argnames})

    def plan(self, ctx: TurnContext, *, exclude: Sequence[str] = ()) -> List[str]:
        """The ids of the plugins whose gate is open for this turn, in binding order, without
        building anything. A gate that raises reads as closed, as it does when resolving."""
        ids = []
        for plugin, _ in self._impls("tools", ctx):
            if plugin.id in exclude:
                continue
            try:
                if plugin.when(ctx):
                    ids.append(plugin.id)
            except Exception:  # noqa: BLE001
                continue
        return ids

    def resolve_tools(self, ctx: TurnContext, *, exclude: Sequence[str] = ()) -> List[Any]:
        """The tools the loop ``ctx.peer`` binds this turn.

        A plugin whose gate is closed contributes nothing. A plugin that raises while building
        contributes nothing and is logged, as each peer's builder did: one optional toolset must
        not cost the turn. Two plugins binding one tool name is an error, unless the later one
        declares that it yields.
        """
        tools: List[Any] = []
        owner: Dict[str, str] = {}
        # Built-ins the signed-in caller switched off for their own turns (stage 125): their tools
        # are not bound, so the model never sees them. Guards and checks are not affected.
        from agent_runtime.plugin_prefs import off_for_turn

        user_off = off_for_turn()
        for plugin, impl in self._impls("tools", ctx):
            if plugin.id in exclude or plugin.id in user_off:
                continue
            try:
                if not plugin.when(ctx):
                    continue
                built = list(self._call(impl, ctx=ctx) or [])
            except Exception:  # noqa: BLE001 - one toolset must not break the rest
                if plugin.loud:
                    logger.exception("plugin %s failed to build; its tools are UNAVAILABLE "
                                     "this turn", plugin.id)
                else:
                    logger.warning("plugin %s failed to build; its tools are unavailable this "
                                   "turn", plugin.id, exc_info=logger.isEnabledFor(logging.DEBUG))
                continue
            for tool in built:
                name = getattr(tool, "name", None)
                if name and name in owner:
                    if plugin.yields:
                        continue
                    raise PluginError(f"plugins {owner[name]} and {plugin.id} both bind a tool "
                                      f"named {name!r}")
                if name:
                    owner[name] = plugin.id
                tools.append(tool)
        ctx.handles["tool_owner"] = owner
        with self._built_by_lock:
            self._built_by.update(owner)
        return tools

    def describe_call(self, tool: str, args: Dict[str, Any], name: Callable[[Any], str]) -> Optional[str]:
        """What a call is doing, in words, from the plugin that binds the tool (stage 322), or
        None. The plugin that last bound the name answers first; a tool not yet bound in this
        process (a replay, a panel button) is asked of every plugin that describes, in id order.
        A describer that raises answers nothing, and the caller falls back to the tool's name."""
        with self._built_by_lock:
            first = self._built_by.get(tool)
        order = ([first] if first in self._plugins else []) + \
            [pid for pid in sorted(self._plugins) if pid != first]
        for plugin_id in order:
            fn = self._plugins[plugin_id].describe
            if fn is None:
                continue
            try:
                said = fn(tool, dict(args or {}), name)
            except Exception:  # noqa: BLE001 - a step's words must not cost the call
                logger.warning("plugin %s: describe raised for %s", plugin_id, tool, exc_info=True)
                continue
            if said:
                return str(said)
        return None

    def before_tool(self, call: Dict[str, Any], ctx: TurnContext) -> Decision:
        """Whether a tool call may run: the most restrictive answer any plugin gives. A guard is
        a policy, not a toolset, so every loaded guard is asked whichever loop made the call."""
        answer = Decision(ALLOW)
        absent = _not_installed()
        kinded: List[Decision] = []          # asks another plugin may answer (stage 329)
        answers: Dict[str, Decision] = {}    # kind -> the first allow that answers it
        for plugin, impl in self._impls("before_tool"):
            if plugin.id in absent:
                continue
            try:
                got = self._call(impl, call=call, ctx=ctx)
            except Exception:  # noqa: BLE001 - a hook that guards permission fails closed
                logger.exception("plugin %s: before_tool raised; the call is denied", plugin.id)
                return Decision(DENY, f"the {plugin.id} check could not be completed", plugin.id)
            if got is None:
                continue
            if not isinstance(got, Decision):
                logger.error("plugin %s: before_tool returned %r, not a Decision; the call is "
                             "denied", plugin.id, got)
                return Decision(DENY, f"the {plugin.id} check gave no usable answer", plugin.id)
            got = Decision(got.verdict, got.reason, got.plugin or plugin.id, got.kind)
            if got.kind and got.verdict == ASK:
                kinded.append(got)
                continue
            if got.kind and got.verdict == ALLOW:
                answers.setdefault(got.kind, got)
                continue
            if _RANK[got.verdict] > _RANK[answer.verdict]:
                answer = Decision(got.verdict, got.reason, got.plugin)
            if answer.verdict == DENY:
                break
        if answer.verdict != ALLOW or not kinded:
            return answer
        if answers:
            # The user can pause a plugin without uninstalling it; a paused one answers nothing.
            from agent_runtime.plugin_prefs import switched_off_for_turn

            off = switched_off_for_turn()
            answers = {k: d for k, d in answers.items() if d.plugin not in off}
        for ask in kinded:
            if ask.kind not in answers:
                return ask
        waiver = answers[kinded[0].kind]
        logger.info("tool call %s: the %s ask of %s answered by %s (%s)", call.get("name"),
                    waiver.kind, kinded[0].plugin, waiver.plugin, waiver.reason)
        return waiver

    def prompt_sections(self, ctx: TurnContext, *, exclude: Sequence[str] = ()) -> List[Tuple[str, str]]:
        """What the loaded plugins add to the system prompt of the loop ``ctx.peer`` this turn,
        as ``(plugin id, text)`` in binding order.

        Asked under the same conditions as ``resolve_tools``: a plugin whose gate is closed, or
        that the caller switched off, adds nothing, so a section never describes tools the turn
        does not have. A plugin that raises adds nothing and is logged."""
        from agent_runtime.plugin_prefs import off_for_turn

        user_off = off_for_turn()
        sections: List[Tuple[str, str]] = []
        for plugin, impl in self._impls("prompt_sections", ctx):
            if plugin.id in exclude or plugin.id in user_off:
                continue
            try:
                if not plugin.when(ctx):
                    continue
                got = self._call(impl, ctx=ctx)
            except Exception:  # noqa: BLE001 - one plugin's text must not cost the prompt
                logger.exception("plugin %s: prompt_sections raised; it adds nothing this turn",
                                 plugin.id)
                continue
            for text in ([got] if isinstance(got, str) else list(got or [])):
                if isinstance(text, str) and text.strip():
                    sections.append((plugin.id, text))
        return sections

    def stream_events(self) -> frozenset:
        """The names of the stream events the loaded plugins send."""
        return frozenset(self.event_owner)

    def request_fields(self) -> frozenset:
        """Every request field a loaded plugin declares, in every spelling."""
        return frozenset(self.request_field_owner)

    def read_request(self, body: Any) -> Dict[str, Any]:
        """The loaded plugins' fields from a request body, cleaned by each plugin, keyed as they
        are to be forwarded (stage 151). A plugin that raises contributes nothing."""
        out: Dict[str, Any] = {}
        if not isinstance(body, dict):
            return out
        for plugin_id in sorted(self._plugins):
            plugin = self._plugins[plugin_id]
            if not plugin.request_fields:
                continue
            try:
                got = plugin.read_request(body) or {}
            except Exception:  # noqa: BLE001 - one plugin's field must not cost the request
                logger.exception("plugin %s: read_request raised; its fields are dropped", plugin_id)
                continue
            for key, value in dict(got).items():
                if key in plugin.request_fields:
                    out[key] = value
        return out

    def bind_request(self, body: Any) -> Callable[[], None]:
        """Bind each loaded plugin's request fields for the turn; returns the undo for all of
        them, which never raises. A plugin that raises binds nothing."""
        undo: List[Callable[[], None]] = []
        fields = self.read_request(body)
        for plugin_id in sorted(self._plugins):
            plugin = self._plugins[plugin_id]
            if not plugin.request_fields:
                continue
            mine = {k: v for k, v in fields.items() if k in plugin.request_fields}
            try:
                done = plugin.bind_request(mine)
            except Exception:  # noqa: BLE001
                logger.exception("plugin %s: bind_request raised; its fields are not bound", plugin_id)
                continue
            if callable(done):
                undo.append(done)

        def release() -> None:
            for fn in reversed(undo):
                try:
                    fn()
                except Exception:  # noqa: BLE001 - ending a turn must not raise
                    logger.exception("a plugin's request binding could not be undone")
        return release

    def add_upload_fields(self, record: Dict[str, Any]) -> Dict[str, Any]:
        """The upload route's record of one stored file, with what the loaded plugins add to it
        (stage 157). A field the record has is kept; a plugin that raises adds nothing."""
        for plugin_id in sorted(self._plugins):
            fn = self._plugins[plugin_id].upload_fields
            if fn is None:
                continue
            try:
                extra = dict(fn(dict(record)) or {})
            except Exception:  # noqa: BLE001 - an upload must not fail over a plugin's field
                logger.exception("plugin %s: upload_fields raised; it adds nothing", plugin_id)
                continue
            for key, value in extra.items():
                record.setdefault(key, value)
        return record

    def has_step_context(self) -> bool:
        return bool(self._pm.hook.step_context.get_hookimpls())

    def step_context(self, ctx: TurnContext, *, exclude: Sequence[str] = ()) -> List[Tuple[str, str]]:
        """What the loaded plugins add before this model step, as ``(plugin id, text)`` in
        binding order. Asked under ``prompt_sections``'s conditions (the gate open, not switched
        off by the caller, a loop the plugin binds to). One that raises adds nothing."""
        from agent_runtime.plugin_prefs import off_for_turn

        user_off = off_for_turn()
        out: List[Tuple[str, str]] = []
        for plugin, impl in self._impls("step_context", ctx):
            if plugin.id in exclude or plugin.id in user_off:
                continue
            try:
                if not plugin.when(ctx):
                    continue
                got = self._call(impl, ctx=ctx)
            except Exception:  # noqa: BLE001 - one plugin's note must not cost the step
                logger.exception("plugin %s: step_context raised; it adds nothing this step",
                                 plugin.id)
                continue
            if isinstance(got, str) and got.strip():
                out.append((plugin.id, got))
        return out

    def prompt_slots(self, ctx: TurnContext, names: Sequence[str], *,
                     exclude: Sequence[str] = ()) -> Dict[str, Tuple[str, str]]:
        """``{slot: (plugin id, text)}`` for the persona's slots the loaded plugins fill this
        turn (stage 205). Asked of every plugin bound to the loop ``ctx.peer`` that the caller
        has not switched off or left uninstalled, gate or no gate (``hookspecs.prompt_slot``).
        The first in binding order wins a slot. One that raises fills nothing and is logged."""
        from agent_runtime.plugin_prefs import off_for_turn

        user_off = off_for_turn()
        out: Dict[str, Tuple[str, str]] = {}
        impls = [(plugin, impl) for plugin, impl in self._impls("prompt_slot", ctx)
                 if plugin.id not in exclude and plugin.id not in user_off]
        for name in names:
            for plugin, impl in impls:
                try:
                    got = self._call(impl, name=name, ctx=ctx)
                except Exception:  # noqa: BLE001 - one plugin's text must not cost the prompt
                    logger.exception("plugin %s: prompt_slot raised for %s; it fills nothing",
                                     plugin.id, name)
                    continue
                if isinstance(got, str) and got:
                    out[name] = (plugin.id, got)
                    break
        return out

    def has_request_error(self) -> bool:
        return bool(self._pm.hook.on_request_error.get_hookimpls())

    def request_error(self, error: Dict[str, Any], ctx: TurnContext,
                      *, exclude: Sequence[str] = ()) -> Optional[Tuple[str, str]]:
        """``(action, plugin id)`` for a failed model request: the first answer a plugin gives,
        in binding order, under ``step_context``'s conditions. ``None`` when none answers. An
        answer that is not one of the actions is logged and read as no opinion."""
        from agent_runtime.plugin_prefs import off_for_turn
        from agent_runtime.request_errors import ACTIONS

        user_off = off_for_turn()
        for plugin, impl in self._impls("on_request_error", ctx):
            if plugin.id in exclude or plugin.id in user_off:
                continue
            try:
                if not plugin.when(ctx):
                    continue
                got = self._call(impl, error=error, ctx=ctx)
            except Exception:  # noqa: BLE001 - a plugin's answer must not cost the turn more
                logger.exception("plugin %s: on_request_error raised; read as no opinion",
                                 plugin.id)
                continue
            if got is None:
                continue
            if got not in ACTIONS:
                logger.error("plugin %s: on_request_error answered %r, not one of %s; read as "
                             "no opinion", plugin.id, got, ACTIONS)
                continue
            return got, plugin.id
        return None

    def restrict(self, tools: Sequence[Any], ctx: TurnContext,
                 *, exclude: Sequence[str] = ()) -> List[Any]:
        """``tools`` without those the loaded plugins leave out this turn (stage 143).

        Remove-only, and asked once a turn. Each plugin is shown the names still in the list, in
        binding order, under ``prompt_sections``'s conditions; a name it returns that is not in
        the list is ignored. What went, by which plugin, is recorded in
        ``ctx.handles["restricted"]`` (name -> plugin id) and logged. A plugin that raises
        removes nothing."""
        from agent_runtime.plugin_prefs import off_for_turn

        kept = list(tools)
        removed: Dict[str, str] = dict(ctx.handles.get("restricted") or {})
        impls = self._impls("restrict", ctx)
        if not impls:
            return kept
        user_off = off_for_turn()
        for plugin, impl in impls:
            if plugin.id in exclude or plugin.id in user_off:
                continue
            names = [str(getattr(t, "name", "")) for t in kept]
            try:
                if not plugin.when(ctx):
                    continue
                got = self._call(impl, ctx=ctx, names=list(names))
            except Exception:  # noqa: BLE001 - a plugin that cannot decide removes nothing
                logger.exception("plugin %s: restrict raised; it removes nothing this turn",
                                 plugin.id)
                continue
            if isinstance(got, str):
                got = [got]
            drop = {str(n) for n in (got or [])} & set(names)
            if not drop:
                continue
            for name in sorted(drop):
                removed[name] = plugin.id
            kept = [t for t in kept if str(getattr(t, "name", "")) not in drop]
            logger.info("plugin %s left out %d tool(s) this turn: %s", plugin.id, len(drop),
                        ", ".join(sorted(drop)))
        ctx.handles["restricted"] = removed
        return kept

    def has_result_note(self) -> bool:
        return bool(self._pm.hook.result_note.get_hookimpls())

    def result_notes(self, call: Dict[str, Any], result: Dict[str, Any], ctx: TurnContext,
                     *, exclude: Sequence[str] = ()) -> List[Tuple[str, str]]:
        """The notes the loaded plugins add after a tool's result (stage 144), as ``(plugin id,
        text)`` in binding order, under ``step_context``'s conditions. One that raises adds
        nothing."""
        from agent_runtime.plugin_prefs import off_for_turn

        user_off = off_for_turn()
        out: List[Tuple[str, str]] = []
        for plugin, impl in self._impls("result_note", ctx):
            if plugin.id in exclude or plugin.id in user_off:
                continue
            try:
                if not plugin.when(ctx):
                    continue
                got = self._call(impl, call=call, result=result, ctx=ctx)
            except Exception:  # noqa: BLE001 - a note must never cost the result
                logger.exception("plugin %s: result_note raised; it adds nothing", plugin.id)
                continue
            if isinstance(got, str) and got.strip():
                out.append((plugin.id, got))
        return out

    def has_after_tool(self) -> bool:
        return bool(self._pm.hook.after_tool.get_hookimpls())

    def after_tool(self, call: Dict[str, Any], result: Dict[str, Any], ctx: TurnContext) -> None:
        """Show a tool call's result to every plugin that asked to see results. Like a guard,
        asked whichever loop made the call and whatever the plugin's gate: the call has already
        run. Nothing a plugin returns or raises changes the result."""
        absent = _not_installed()
        for plugin, impl in self._impls("after_tool"):
            if plugin.id in absent:
                continue
            try:
                self._call(impl, call=call, result=result, ctx=ctx)
            except Exception:  # noqa: BLE001 - seeing a result must never cost the result
                logger.exception("plugin %s: after_tool raised; ignored", plugin.id)

    def turn_end_checks(self, turn: Dict[str, Any], ctx: TurnContext,
                        *, fired: Iterable[str] = ()) -> Optional[Tuple[str, str]]:
        """The first observation a plugin's check raises about a finished answer, as
        ``(check id, observation)``, or ``None``. A check named in ``fired`` already had its
        retry this run and is not asked again."""
        done = set(fired)
        absent = _not_installed()
        for plugin, impl in self._impls("turn_end_check", ctx):
            check_id = f"plugin:{plugin.id}"
            if check_id in done or plugin.id in absent:
                continue
            try:
                observation = self._call(impl, turn=turn, ctx=ctx)
            except Exception:  # noqa: BLE001 - a hook that guards quality fails open
                logger.exception("plugin %s: turn_end_check raised; counted as no observation",
                                 plugin.id)
                continue
            if observation:
                return check_id, str(observation)
        return None


_LOCK = threading.Lock()
_REGISTRY: Optional[PluginRegistry] = None


def registry() -> PluginRegistry:
    """The process's registry: the built-in plugins, under the deployment's profile.

    The profile (``AGENT_PROFILE``, stage 153) says which plugins load; ``AGENT_PLUGINS_DISABLED``
    is a comma-separated list of plugin ids left out on top of it. An id that names no plugin, or a
    profile that cannot be read, raises here, at first use, which the server makes its boot.
    """
    global _REGISTRY
    with _LOCK:
        if _REGISTRY is None:
            import os

            from agent_runtime.plugins.builtin import builtin_plugins
            from agent_runtime.plugins.packages import discover

            from agent_runtime.plugins import profile as _profile

            chosen = _profile.current()
            by_env = [p.strip() for p in (os.getenv("AGENT_PLUGINS_DISABLED") or "").split(",")
                      if p.strip()]
            from agent_runtime.plugins.local import discover_local

            # The manifests in builtin.py, then each plugin that lives in a package directory of
            # its own (stage 131), then a local-mode owner's own (stage 233). Two with one id is
            # an error, as it always was. The owner named the local ones, so a profile's
            # `enabled` list does not leave them out; `disabled` still can.
            local, origin = discover_local()
            enabled = None if chosen.enabled is None else [*chosen.enabled, *origin]
            _REGISTRY = PluginRegistry(
                [*builtin_plugins(), *discover(), *local], enabled=enabled,
                disabled=[*chosen.disabled, *(i for i in by_env if i not in chosen.disabled)])
            _REGISTRY.local = origin
            _REGISTRY.profile = chosen
            _REGISTRY.disabled_by_env = frozenset(by_env)
            from agent_runtime import turn_log

            turn_log.mark_not_idempotent(*sorted(
                name for plugin in _REGISTRY.plugins()
                for name, flags in plugin.flags.items() if not flags.idempotent))
        return _REGISTRY


def reset_registry() -> None:
    """Forget the process's registry, so the next use rebuilds it (tests, and a changed profile)."""
    global _REGISTRY
    with _LOCK:
        _REGISTRY = None
