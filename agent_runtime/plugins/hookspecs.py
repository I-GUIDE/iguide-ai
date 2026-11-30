"""The hooks a plugin may implement. The host owns these signatures.

pluggy checks an implementation against its specification when the plugin registers: an
implementation naming an argument the specification does not offer is refused there, with the
plugin's name, not at the first turn that reaches it. An implementation may take FEWER arguments
than the specification offers, so a specification can gain one without breaking a plugin.

How the answers are ordered and combined, and what a raising plugin costs, is the registry's
job (``host.PluginRegistry``): pluggy's own call order is last-registered-first, and the
order here is a number each manifest declares, which differs per loop.
"""
from __future__ import annotations

import pluggy

PROJECT = "iguide_agent"

hookspec = pluggy.HookspecMarker(PROJECT)
hookimpl = pluggy.HookimplMarker(PROJECT)


class HookSpecs:
    @hookspec
    def tools(self, ctx):
        """The tools this plugin binds for the turn ``ctx`` describes. Called every turn."""

    @hookspec
    def before_tool(self, call, ctx):
        """Whether ``call`` (``{"name", "args", "id"}``) may run: a ``Decision``, or ``None`` for
        no opinion. Any deny wins over ask, and ask over allow. A raising implementation counts
        as a deny."""

    @hookspec
    def turn_end_check(self, turn, ctx):
        """Called when the model has written its answer. Return an observation (text handed back
        to the model for one retry) or ``None``. ``turn`` is ``{"answer", "tool_calls",
        "tool_results", "task"}``. A raising implementation counts as ``None``."""
