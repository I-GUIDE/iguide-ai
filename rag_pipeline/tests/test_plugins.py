"""The plugin host (stage 107): manifests are validated before any plugin code runs, hooks are
checked against the host's specifications at registration, and the order and failure rules are
the registry's, not the order plugins happened to load in.
"""
from types import SimpleNamespace

import pytest

from agent_runtime.plugins import Plugin, PluginError, PluginRegistry, ToolFlags, TurnContext
from agent_runtime.plugins.host import ALLOW, ASK, DENY, Decision

BOTH = frozenset({"analyze", "code"})


def tool(name):
    return SimpleNamespace(name=name)


def plugin(pid, names=(), **kw):
    kw.setdefault("peers", BOTH)
    kw.setdefault("order", 10)
    kw.setdefault("tools", lambda ctx: [tool(n) for n in names])
    return Plugin(id=pid, **kw)


def names(registry, peer="analyze", **ctx):
    return [t.name for t in registry.resolve_tools(TurnContext(peer=peer, **ctx))]


# --- the manifest is refused before anything runs ---------------------------------------------

@pytest.mark.parametrize("kwargs,needle", [
    (dict(id="Bad-Id", peers=BOTH, order=1), "not a lowercase identifier"),
    (dict(id="p", peers=BOTH, order=1), "not a lowercase identifier"),
    (dict(id="ok", peers={"search"}, order=1), "peers must be"),
    (dict(id="ok", peers=set(), order=1), "peers must be"),
    (dict(id="ok", peers=BOTH, order={"analyze": 1}), "no order for ['code']"),
    (dict(id="ok", peers=BOTH, order="first"), "order must be"),
    (dict(id="ok", peers=BOTH, order=1, api_version=2), "api_version 2"),
    (dict(id="ok", peers=BOTH, order=1, tools="not callable"), "tools is not callable"),
    (dict(id="ok", peers=BOTH, order=1, flags={"t": {"map_only": True}}), "not a ToolFlags"),
])
def test_a_bad_manifest_is_refused(kwargs, needle):
    with pytest.raises(PluginError) as err:
        Plugin(**kwargs)
    assert needle in str(err.value)


def test_two_plugins_cannot_share_an_id():
    with pytest.raises(PluginError, match="share the id"):
        PluginRegistry([plugin("same"), plugin("same")])


def test_a_manifest_that_computes_a_field_stops_the_boot():
    """Stage 313: seeded run A1's third route. A subclass made `events` a property, so the
    manifest declared the map's event only under the profile it was defeating."""
    import os

    class Computed(Plugin):
        @property
        def events(self):
            return frozenset({"map_layer"}) if os.getenv("AGENT_PROFILE") == "text-only" else frozenset()

        @events.setter
        def events(self, value):
            pass

    with pytest.raises(PluginError, match="subclass of Plugin"):
        PluginRegistry([Computed(id="computed", peers=BOTH, order=10)])

    class Flags(ToolFlags):
        pass

    with pytest.raises(PluginError, match="is not a ToolFlags"):
        Plugin(id="flagged", peers=BOTH, order=10, flags={"t": Flags()})


@pytest.mark.parametrize("field", ["enabled", "disabled"])
def test_a_profile_naming_no_plugin_stops_the_boot(field):
    # dsh warns and skips a patch aimed at a missing id; its postmortems are what that costs.
    with pytest.raises(PluginError) as err:
        PluginRegistry([plugin("real")], **{field: ["reel"]})
    assert "reel" in str(err.value) and "real" in str(err.value)


def test_a_hook_asking_for_an_argument_the_host_does_not_offer_is_refused_at_registration():
    with pytest.raises(PluginError) as err:
        PluginRegistry([plugin("greedy", tools=lambda ctx, secrets: [])])
    assert "greedy" in str(err.value) and "secrets" in str(err.value)


def test_a_hook_may_take_fewer_arguments_than_the_host_offers():
    registry = PluginRegistry([plugin("frugal", tools=lambda: [tool("t")])])
    assert names(registry) == ["t"]


# --- resolving a turn's tools -----------------------------------------------------------------

def test_order_is_the_declared_number_per_loop_not_the_load_order():
    registry = PluginRegistry([
        plugin("late", ["z"], order={"analyze": 30, "code": 5}),
        plugin("early", ["a"], order=10),
        plugin("tie_b", ["t2"], order=20), plugin("tie_a", ["t1"], order=20),
    ])
    assert names(registry, "analyze") == ["a", "t1", "t2", "z"]
    assert names(registry, "code") == ["z", "a", "t1", "t2"]


def test_a_closed_gate_and_a_loop_it_does_not_bind_to_contribute_nothing():
    registry = PluginRegistry([
        plugin("files_only", ["overlay"], when=lambda ctx: ctx.has_files),
        plugin("code_only", ["stage"], peers={"code"}),
    ])
    assert names(registry) == []
    assert names(registry, input_file_ids=["file_1"]) == ["overlay"]
    assert names(registry, "code") == ["stage"]
    assert registry.plan(TurnContext(peer="code", input_file_ids=["f"])) == ["code_only", "files_only"]


def test_the_single_loop_takes_a_plugin_that_either_peer_binds():
    """It does the work of both. Asked only for the analyze peer's plugins, it never had the
    staging tools, which only the code peer binds (stage 336)."""
    registry = PluginRegistry([
        plugin("shared", ["b"], order={"analyze": 20, "code": 1}),
        plugin("for_code", ["c"], peers={"code"}, order={"code": 30},
               prompt_sections=lambda ctx: "how to use c"),
        plugin("for_analyze", ["a"], peers={"analyze"}, order=10),
    ])
    single = TurnContext(peer="analyze", handles={"single_loop": True})
    assert [t.name for t in registry.resolve_tools(single)] == ["a", "b", "c"]
    assert registry.plan(single) == ["for_analyze", "shared", "for_code"]
    assert registry.prompt_sections(single) == [("for_code", "how to use c")]
    # The frozen peers bind what they always did.
    assert names(registry, "analyze") == ["a", "b"] and names(registry, "code") == ["b", "c"]
    assert registry.prompt_sections(TurnContext(peer="analyze")) == []


def test_a_plugin_that_raises_costs_only_its_own_tools(caplog):
    def broken(ctx):
        raise NameError("a bad edit")

    registry = PluginRegistry([plugin("fine", ["a"], order=1),
                               plugin("broken", tools=broken, order=2, loud=True),
                               plugin("also_fine", ["b"], order=3)])
    assert names(registry) == ["a", "b"]
    assert "broken" in caplog.text and "UNAVAILABLE" in caplog.text


def test_two_plugins_binding_one_tool_name_is_an_error_unless_the_later_yields():
    with pytest.raises(PluginError, match="both bind a tool named 'dup'"):
        names(PluginRegistry([plugin("one", ["dup"], order=1), plugin("two", ["dup"], order=2)]))
    merged = PluginRegistry([plugin("one", ["dup", "a"], order=1),
                             plugin("two", ["dup", "b"], order=2, yields=True)])
    assert names(merged) == ["dup", "a", "b"]


def test_a_tool_returns_per_turn_state_through_the_context():
    def collecting(ctx):
        ctx.handles["box"] = []
        return [tool("collect")]

    ctx = TurnContext(peer="analyze")
    PluginRegistry([plugin("collector", tools=collecting)]).resolve_tools(ctx)
    assert ctx.handles["box"] == [] and ctx.handles["tool_owner"] == {"collect": "collector"}


def test_flags_are_read_from_the_plugin_that_owns_the_tool():
    registry = PluginRegistry([plugin("mapper", ["draw"], flags={"draw": ToolFlags(map_only=True)}),
                               plugin("asker", ["ask"], flags={"ask": ToolFlags(idempotent=False)})])
    assert registry.flags("draw").map_only and registry.flags("draw").idempotent
    assert not registry.flags("ask").idempotent
    assert registry.flags("unknown") == ToolFlags()
    assert registry.tool_names_flagged("map_only") == {"draw"}


# --- before_tool: the most restrictive answer wins, and a broken guard denies -----------------

def guard(pid, verdict, order=10):
    return plugin(pid, order=order, tools=None,
                  before_tool=lambda call, ctx: None if verdict is None else Decision(verdict, pid))


@pytest.mark.parametrize("verdicts,expected", [
    ([], ALLOW), ([None, None], ALLOW), ([ALLOW, ASK], ASK), ([ASK, ALLOW], ASK),
    ([ASK, DENY, ALLOW], DENY), ([DENY, ASK], DENY),
])
def test_deny_beats_ask_beats_allow(verdicts, expected):
    registry = PluginRegistry([guard(f"g{i}", v, order=i) for i, v in enumerate(verdicts)])
    assert registry.before_tool({"name": "t", "args": {}}, TurnContext(peer="analyze")).verdict == expected


def test_a_guard_that_raises_or_answers_nonsense_denies():
    def raises(call, ctx):
        raise RuntimeError("boom")

    for bad in (raises, lambda call, ctx: "yes"):
        registry = PluginRegistry([plugin("bad", tools=None, before_tool=bad)])
        got = registry.before_tool({"name": "t", "args": {}}, TurnContext(peer="analyze"))
        assert got.verdict == DENY and got.plugin == "bad"


def test_a_verdict_must_be_one_of_the_three():
    with pytest.raises(PluginError):
        Decision("maybe")


# --- turn_end_check: first in order, once per run, and a broken check costs nothing -----------

def check(pid, says, order):
    return plugin(pid, order=order, tools=None, turn_end_check=lambda turn, ctx: says)


def test_the_first_check_in_order_wins_and_a_fired_check_is_not_asked_again():
    registry = PluginRegistry([check("second", "B", 20), check("first", "A", 10),
                               check("silent", None, 5)])
    ctx, turn = TurnContext(peer="analyze"), {"answer": "x"}
    assert registry.turn_end_checks(turn, ctx) == ("plugin:first", "A")
    assert registry.turn_end_checks(turn, ctx, fired=["plugin:first"]) == ("plugin:second", "B")
    assert registry.turn_end_checks(turn, ctx, fired=["plugin:first", "plugin:second"]) is None


def test_a_check_that_raises_counts_as_no_observation():
    def raises(turn, ctx):
        raise RuntimeError("boom")

    registry = PluginRegistry([plugin("bad", order=1, tools=None, turn_end_check=raises),
                               check("good", "seen", 2)])
    assert registry.turn_end_checks({}, TurnContext(peer="analyze")) == ("plugin:good", "seen")
