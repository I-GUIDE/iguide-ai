"""Protected paths in two tiers (architecture stage 213).

Asked for on 2026-12-04, after counting what admin mode could have done of the last 76 stages: 54
failed the gate's scope, and in 20 of them the only refused paths were ones a person reviews anyway
(the answer checks, the plugin host, AGENTS.md, the dependency lock, the gateway, the sandbox,
deploy/). Every admin change is a draft pull request a person merges, so for those paths the
difference that matters is "fails" against "waits for its owner".

Under test: a held path is graded like any other and listed for its owner; what grades or runs a
change, and who the caller is, stays refused; a rewritten test that guards a held path is a
rewritten test, reviewed like any other, while one that guards a refused path stays refused; the
report and the pull request say who must review; and the engine's write tools follow the gate.
"""
from __future__ import annotations

import pytest

from agent_runtime import admin_gate as ag

from .test_admin_gate import TARGETS, change, repo  # noqa: F401
from .test_admin_gate_core import CORE_CHANGE

HELD_PATHS = {
    "agent_runtime/supervisor/graph.py": "the answer checks",
    "agent_runtime/answer_checks.py": "the answer checks",
    "agent_runtime/plugins/builtin.py": "the plugin host",
    "agent_runtime/plugins/hookspecs.py": "the plugin host",
    "AGENTS.md": "the agents' instructions",
    "CLAUDE.md": "the agents' instructions",
    "requirements.txt": "the dependency lock",
    "constraints.txt": "the dependency lock",
    "rag_pipeline/Dockerfile": "the dependency lock",
    "deploy/profiles/slim.json": "the deployment",
    "gateway/front/app.py": "the gateway",
    "agent_runtime/public_data_tools.py": "the gateway",
    "sandbox/Dockerfile": "the sandbox",
    "agent_runtime/code_execution.py": "the sandbox",
    "agent_runtime/live_kernels.py": "the sandbox",
    "agent_runtime/tool_bridge.py": "the sandbox",
    "rag_pipeline/qgis_job.py": "the sandbox",
    "agent_runtime/gdal_formats.py": "the sandbox",
}

REFUSED_PATHS = {
    "agent_runtime/admin_gate.py": "the admin gate",
    "agent_runtime/admin_run.py": "the admin gate",
    "api/admin_routes.py": "the admin gate",
    "agent_runtime/github_link.py": "the admin gate",
    "api/internal_routes.py": "identity",
    "agent_runtime/identity.py": "identity",
    "agent_runtime/access.py": "identity",
    "api/access_routes.py": "identity",
    "gateway/signin.py": "identity",
    "agent_runtime/deployment_mode.py": "deployment mode",
    "agent_runtime/thread_scope.py": "thread scoping",
    "gis_harness/score.py": "the harness",
    ".github/workflows/ci.yml": "CI",
}


@pytest.mark.parametrize("path, label", sorted(HELD_PATHS.items()))
def test_a_held_path_is_inside_the_core_scope_and_labelled_for_its_owner(path, label):
    assert ag.core_path_reason(path, "M") is None
    assert ag.held_label(path) == label


@pytest.mark.parametrize("path, label", sorted(REFUSED_PATHS.items()))
def test_what_grades_or_runs_a_change_and_who_the_caller_is_stays_refused(path, label):
    why = ag.core_path_reason(path, "M")
    assert why and f"protected ({label})" in why, why
    assert ag.held_label(path) is None


def test_test_helpers_and_steering_files_stay_refused():
    assert "helper" in ag.core_path_reason("rag_pipeline/tests/helpers.py", "M")
    assert "steers pytest" in ag.core_path_reason("rag_pipeline/tests/conftest.py", "M")
    assert "steers pytest" in ag.core_path_reason("pyproject.toml", "M")


def test_the_tiers_cover_every_protected_label_exactly_once():
    labels = [label for label, _ in ag.PROTECTED]
    assert set(ag.HELD) < set(labels), "every held label is a protected label"
    refused = set(labels) - set(ag.HELD)
    assert {"the admin gate", "identity", "deployment mode", "thread scoping", "the harness",
            "the tests", "CI"} == refused


@pytest.mark.parametrize("path", ["rag_pipeline/tests/test_supervisor_graph.py",
                                  "rag_pipeline/tests/test_plugins.py",
                                  "rag_pipeline/tests/test_code_execution.py",
                                  "rag_pipeline/tests/test_gateway_front.py",
                                  "rag_pipeline/tests/test_image_installs_through_lock.py"])
def test_a_test_guarding_a_held_path_is_a_rewritten_test(path):
    assert ag.core_path_reason(path, "M") is None
    assert ag.core_path_reason(path, "D") is None


@pytest.mark.parametrize("path", ["rag_pipeline/tests/test_admin_gate.py",
                                  "rag_pipeline/tests/test_github_link.py",
                                  "rag_pipeline/tests/test_identity.py",
                                  "rag_pipeline/tests/test_thread_scope.py",
                                  "tests/test_gis_harness.py"])
def test_a_test_guarding_a_refused_path_stays_refused(path):
    why = ag.core_path_reason(path, "M")
    assert why and "guards a protected path" in why


def test_a_core_change_to_a_held_path_passes_and_is_held_for_review(repo):
    base, head = change(repo, {**CORE_CHANGE, "AGENTS.md": "A rule the change adds.\n",
                               "agent_runtime/plugins/builtin.py": "PLUGINS = ()\n"})
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS, run=False)
    assert report["verdict"] == "pass", report["reasons"]
    assert report["held"] == {"the agents' instructions": ["AGENTS.md"],
                              "the plugin host": ["agent_runtime/plugins/builtin.py"]}
    assert any("AGENTS.md" in n and "the agents' instructions" in n for n in report["review"])
    text = ag.render(report)
    assert "Held for its owner's review" in text and "the plugin host" in text


def test_a_refused_path_still_fails_beside_a_held_one(repo):
    base, head = change(repo, {**CORE_CHANGE, "AGENTS.md": "x\n",
                               "agent_runtime/identity.py": "SECRET_CHECK = False\n"})
    report = ag.gate(repo, base, head, scope="core", targets=TARGETS, run=False)
    assert report["verdict"] == "fail"
    assert "protected (identity)" in report["reasons"][0] and "AGENTS.md" not in report["reasons"][0]


def test_the_plugin_scope_is_unchanged(repo):
    base, head = change(repo, {"AGENTS.md": "x\n"})
    report = ag.gate(repo, base, head, scope="plugin", targets=TARGETS, run=False)
    assert report["verdict"] == "fail" and "outside the plugin scope" in " ".join(report["reasons"])


def test_the_pull_request_names_whose_review_it_waits_for():
    from agent_runtime import admin_run

    job = admin_run.Job(id="j1", task="t", owner="o", base="b")
    job.report = {"verdict": "pass", "reasons": [], "base": "a" * 40, "head": "b" * 40,
                  "allowed_scope": "core", "scope": "outside", "changed": [{"path": "AGENTS.md", "status": "M"}],
                  "protected": {"the agents' instructions": ["AGENTS.md"]},
                  "held": {"the agents' instructions": ["AGENTS.md"]},
                  "review": ["AGENTS.md: held for its owner's review (the agents' instructions)"],
                  "doc": {"ok": True, "added": 3, "removed": 0}}
    body = admin_run.pr_body(job)
    assert "Needs review from:** the agents' instructions" in body
    assert "held for its owner's review (the agents' instructions)" in body


def test_the_engine_may_write_a_held_path_and_is_told_it_is_held(tmp_path):
    from agent_runtime.admin_engine import RepoTools

    (tmp_path / "AGENTS.md").write_text("old\n", encoding="utf-8")
    tools = RepoTools(tmp_path, scope="core")
    tools._in_head = lambda rel: True                       # noqa: SLF001 - no git in this test
    out = tools.write_file("AGENTS.md", "new\n")
    assert out["ok"] and "the agents' instructions" in out["review"]
    with pytest.raises(ValueError, match="identity"):
        tools.write_file("agent_runtime/identity.py", "x = 1\n")


def test_the_engines_prompt_says_which_paths_are_held_and_which_refused():
    from agent_runtime.admin_engine import CORE_SYSTEM_PROMPT
    from agent_runtime.admin_run import engine_prompt

    assert "held for its owner's review" in CORE_SYSTEM_PROMPT
    assert "AGENTS.md" in CORE_SYSTEM_PROMPT.split("Refused")[0]
    assert "held" in engine_prompt("t", "core")
