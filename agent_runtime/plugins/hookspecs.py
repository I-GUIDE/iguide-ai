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
        as a deny. The one exception (stage 329): an ask that names a ``kind`` is answered by
        another plugin's allow of the same ``kind`` (a user's auto approval), unless the caller
        has switched that plugin off. An ask without a kind is the user's to answer."""

    @hookspec
    def prompt_sections(self, ctx):
        """Text this plugin adds to the loop's system prompt for the turn ``ctx`` describes: a
        string, a list of strings, or ``None``. Asked only while the plugin's gate is open, so a
        section never describes tools the turn does not have. The base prompt comes first and is
        not a plugin's to change. A raising implementation adds nothing."""

    @hookspec
    def prompt_slot(self, name, ctx):
        """The text of the slot ``name`` in the single loop's persona, or ``None`` (stage 205;
        the slots are ``supervisor.prompts.PERSONA_SLOT_NAMES``). The persona is the start of
        every request, so it is asked of every plugin that is loaded and on for the caller,
        whatever its gate says this turn: a gate that follows the turn (a file attached) would
        move those bytes from one turn to the next. A plugin whose text depends on the turn reads
        ``ctx``. The first plugin in binding order to fill a slot fills it. A raising
        implementation fills nothing."""

    @hookspec
    def step_context(self, ctx):
        """Text this plugin adds before a model step of the single loop: a string or ``None``.
        ``ctx.handles["step"]`` is the step's number in the run and ``ctx.handles["calls"]`` the
        run's tool calls so far (``{"name", "args", "ok"}``). The text goes in as a marked message
        at the end of the history, which is stored and logged, and only when it differs from what
        this plugin last added. Asked while the plugin's gate is open. A raising implementation
        adds nothing."""

    @hookspec
    def on_request_error(self, error, ctx):
        """A model request of the single loop failed. Answer ``"retry"``, ``"compact"``,
        ``"fail"`` or ``None`` for no opinion. ``error`` is ``{"type", "status", "code",
        "message"}``; ``ctx.handles["attempt"]`` counts the recoveries already made for this
        request. The first answer in binding order wins. The host caps the attempts, never asks
        about a time-out or a proxy refusal, and keeps the model and its effort: a plugin answers
        with a word and changes nothing itself. A raising implementation counts as ``None``."""

    @hookspec
    def restrict(self, ctx, names):
        """Names of tools to leave out of this turn, out of ``names``, the tools the turn
        resolved: an iterable of names, or ``None``. Asked once a turn, after the tools are
        resolved and before the prompt is built, in the single loop, while the plugin's gate is
        open. Remove-only: a name not in ``names`` is ignored, and nothing can be added. What was
        left out, and by which plugin, is in ``ctx.handles["restricted"]`` for the prompt
        sections that follow. A raising implementation removes nothing."""

    @hookspec
    def result_note(self, call, result, ctx):
        """A note the model reads after a tool's result in the single loop: a string or ``None``.
        ``call`` is ``{"name", "args", "id"}`` and ``result`` ``{"content", "status"}``. The
        note is appended, marked as this plugin's, when the request is built; the result in the
        history, the turn's log and every check is the tool's own, unchanged. Asked while the
        plugin's gate is open, for reviewed plugins only. A raising implementation adds
        nothing."""

    @hookspec
    def after_tool(self, call, result, ctx):
        """Called once after a tool call ran and returned: ``call`` is ``{"name", "args", "id"}``
        and ``result`` is ``{"content", "status"}`` as the model will read it. For what a plugin
        does WITH a result (the map draws a layer from one). The return value is ignored: a
        plugin cannot change what the model reads. Not called for a call that was refused, or
        answered from the turn's log without running. A raising implementation costs nothing."""

    @hookspec
    def turn_end_check(self, turn, ctx):
        """Called when the model has written its answer. Return an observation (text handed back
        to the model for one retry) or ``None``. ``turn`` is ``{"answer", "tool_calls",
        "tool_results", "task"}``. A raising implementation counts as ``None``."""
