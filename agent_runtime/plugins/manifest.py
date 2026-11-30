"""A plugin's manifest: what it is, where it binds, and what its tools are allowed to mean.

The manifest is data. It is validated before any of the plugin's code runs, so a bad one stops
the boot with its id instead of surfacing as a missing tool mid-turn.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, FrozenSet, Mapping, Optional, Union

from agent_runtime.plugins.hookspecs import hookimpl

API_VERSION = 1
PEERS = frozenset({"analyze", "code"})
_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")


class PluginError(Exception):
    """A plugin that cannot be loaded, or a tool list that cannot be resolved."""


@dataclass(frozen=True)
class ToolFlags:
    """What the host needs to know about one tool beyond its schema.

    These replace sets of tool names kept beside the code that reads them. A flag is declared by
    the plugin that owns the tool, so a new tool takes part in a behaviour by saying so.
    """
    #: A repeat of an identical call may be answered from the turn's log (stage 42). False for a
    #: call with an effect beyond its result.
    idempotent: bool = True
    #: The tool's only output is a layer on the client's map: not offered to a chat-only client.
    map_only: bool = False
    #: Not offered to a chat-only client for another reason (its hits do not fit that client).
    chat_only_blocked: bool = False
    #: Needs a vector file: dropped when every upload is tabular.
    vector_only: bool = False


def _always(ctx: Any) -> bool:
    return True


@dataclass(eq=False)
class Plugin:
    """One toolset, as the host sees it.

    ``order`` is the position its tools take in the list a loop binds, lowest first, ties broken
    by id. It may differ per loop (``{"analyze": 10, "code": 70}``): the two peers grew their
    lists in different orders, and the order a model is shown is not changed by a refactor.
    """
    id: str
    #: Which loops bind it.
    peers: FrozenSet[str]
    order: Union[int, Mapping[str, int]]
    #: ``tools(ctx) -> list``. Called every turn; may close over per-turn state.
    tools: Optional[Callable[[Any], Any]] = None
    #: ``when(ctx) -> bool``. The gate. Not asked for a loop outside ``peers``.
    when: Callable[[Any], bool] = _always
    #: What the plugin is, in one line, for a person reading the plugin list. Left empty where
    #: ``summary`` already says it.
    about: str = ""
    #: What switches it on, for a person reading the plugin list, when its gate depends on a
    #: setting or on the kind of turn (``when`` is code and cannot be shown).
    enabled_by: str = ""
    #: The ``make_*_tools`` factory behind it, for the capability registry and its drift test.
    factory: str = ""
    #: The clause the supervisor reads for this toolset; empty when it is told nothing.
    summary: str = ""
    #: Where that clause stands among a peer's clauses, lowest first.
    summary_order: int = 0
    extraction_summary: str = ""
    requires_extraction: bool = False
    requires_skills: bool = False
    requires_flag: str = ""
    #: Per-tool flags, by tool name.
    flags: Dict[str, ToolFlags] = field(default_factory=dict)
    #: A tool of this plugin whose name is already bound is dropped, where otherwise a duplicate
    #: name is an error. For a toolset merged over others on purpose, and for tools listed by a
    #: remote server.
    yields: bool = False
    #: Log a failure to build with its traceback (``True``) or one line (``False``).
    loud: bool = False
    before_tool: Optional[Callable[..., Any]] = None
    turn_end_check: Optional[Callable[..., Any]] = None
    api_version: int = API_VERSION

    def __post_init__(self) -> None:
        if not _ID_RE.match(str(self.id or "")):
            raise PluginError(f"plugin id {self.id!r} is not a lowercase identifier")
        if self.api_version != API_VERSION:
            raise PluginError(f"plugin {self.id}: api_version {self.api_version} is not "
                              f"{API_VERSION}, the version this host implements")
        self.peers = frozenset(self.peers)
        unknown = self.peers - PEERS
        if not self.peers or unknown:
            raise PluginError(f"plugin {self.id}: peers must be a non-empty subset of "
                              f"{sorted(PEERS)}, got {sorted(self.peers)}")
        if isinstance(self.order, Mapping):
            missing = self.peers - set(self.order)
            if missing:
                raise PluginError(f"plugin {self.id}: no order for {sorted(missing)}")
        elif not isinstance(self.order, int) or isinstance(self.order, bool):
            raise PluginError(f"plugin {self.id}: order must be a number or one per peer")
        for name, flags in self.flags.items():
            if not isinstance(flags, ToolFlags):
                raise PluginError(f"plugin {self.id}: flags[{name!r}] is not a ToolFlags")
        # pluggy finds an implementation by its marker, so the hooks a manifest supplies are
        # marked here and the ones it does not supply are simply absent from the object.
        for hook in ("tools", "before_tool", "turn_end_check"):
            fn = getattr(self, hook)
            if fn is None:      # pluggy skips an attribute that is not a routine
                continue
            if not callable(fn):
                raise PluginError(f"plugin {self.id}: {hook} is not callable")
            hookimpl(fn)

    def order_for(self, peer: str) -> int:
        return int(self.order[peer]) if isinstance(self.order, Mapping) else int(self.order)
