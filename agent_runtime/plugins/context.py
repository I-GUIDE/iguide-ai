"""What a plugin is told about the turn it is asked to contribute to."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional

from agent_runtime.plugins.manifest import PEERS


@dataclass
class TurnContext:
    """One turn, as the gates see it.

    Everything a ``when`` or ``tools`` needs is here, so no plugin reads a request or the
    supervisor's state itself. ``handles`` carries per-turn objects back to the loop: a tool that
    collects something for its caller (``request_capability``'s list) leaves it there.
    """
    #: Which loop is asking: ``analyze`` or ``code``.
    peer: str
    #: The conversation's thread id, already scoped to the caller (``thread_scope``).
    thread_id: Optional[str] = None
    #: Files attached to the conversation. Empty when none.
    input_file_ids: List[str] = field(default_factory=list)
    #: The request's code-execution switch; ``None`` leaves the deployment's default.
    code_exec: Optional[bool] = None
    include_mcp_tools: bool = False
    mcp_modules: Optional[List[str]] = None
    skill_roots: Optional[List[str]] = None
    enabled_search_methods: Optional[List[str]] = None
    #: Search and analyze run as one agent (``unified_peer_enabled``).
    unified: bool = False
    #: 0 for the turn's own loop, 1 for a subagent it started (agent_runtime/subagents.py). The
    #: subagents plugin's gate closes at 1, so a subagent cannot start another.
    depth: int = 0
    handles: Dict[str, Any] = field(default_factory=dict)

    @property
    def has_files(self) -> bool:
        return bool(self.input_file_ids)

    @property
    def loops(self) -> FrozenSet[str]:
        """Whose plugins this turn takes. The single loop does the work of both peers, so it takes
        a plugin either of them binds. Read as the analyze peer's alone, it never had the staging
        tools, which only the code peer binds (stage 336)."""
        return PEERS if self.handles.get("single_loop") else frozenset({self.peer})

    def child_thread(self, role: str) -> str:
        """The thread id of one of this conversation's own sub-resources (a sandbox workspace,
        a QGIS session). The role strings are load-bearing: two toolsets that must share a
        workspace must name the same role."""
        from agent_runtime.executor_factory import child_thread_id

        return child_thread_id(self.thread_id, role)

    def file_ids_or_none(self) -> Optional[List[str]]:
        """``input_file_ids`` in the shape the factories were written for (``None`` when empty)."""
        return list(self.input_file_ids) or None
