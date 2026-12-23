"""The page at /apidocs/ builds, and what it says about the chat routes is what the server does.

flasgger builds the page from the routes' docstrings: the first line is a route's summary, and what
follows `---` is YAML. One docstring that does not parse makes `/apispec_1.json` a 500 and leaves the
page empty. That happened on 2026-11-11: `/agent/examples` (Stage 73) documented a response as
`description: Not signed in (reason: examples_need_sign_in ...)`, and the unquoted `: ` inside it
is not valid YAML. It was live in production with nothing reporting it.

A description that parses can still be wrong, and nothing reports that either. Before stage 378 the
two chat routes described five fields that are of no use, left out nine that the server reads, and
named an event that nothing sends. So here the request's fields are taken from the routes as they
run, and the events and error codes from the code that writes them.
"""
from __future__ import annotations

import ast
import inspect
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import api.server as server  # noqa: E402
from agent_runtime import client_profile, plugins, search_methods, single_loop  # noqa: E402
from agent_runtime.executor_factory import REASONING_EFFORTS  # noqa: E402
from agent_runtime.plugins.manifest import HOST_REQUEST_FIELDS  # noqa: E402
from gateway import pause  # noqa: E402

#: Fields that the chat routes read and the page leaves out on purpose.
LEFT_OUT = {
    "filePaths": "refused, with the way on",
    "toolStrategy": "`granular` is the only one left",
    "unifiedPeer": "read by the supervisor's peers alone, which are frozen",
    "smartToolRouting": "changes nothing; older clients still send it",
    "forcedIntent": "changes nothing; older clients still send it",
    "verbose": "changes nothing; older clients still send it",
}
#: Second names of a field that are not its snake_case spelling.
ALSO = {"user_input": "userQuery", "validate": "validation", "llmProvider": "provider",
        "llmModel": "model", "skillRoots": "skillPaths"}
#: Routes that only this repository's own page calls. The page says that they are not on it.
OUR_PAGE_ONLY = ("/agent/access/", "/agent/admin/", "/agent/catalogue/", "/agent/compute-env",
                 "/agent/dashboard", "/agent/plugins/", "/agent/rules", "/agent/skills",
                 "/agent/tool-", "/agent/ui-config", "/agent/usage")


def _spec() -> dict:
    response = server.app.test_client().get("/apispec_1.json")
    assert response.status_code == 200
    return response.get_json()


def _chat_text() -> str:
    return _spec()["paths"]["/agent/chat/stream"]["post"]["description"]


def _snake(name: str) -> str:
    return re.sub(r"(?=[A-Z])", "_", name).lower()


def test_every_documented_route_parses_as_yaml():
    broken = []
    for rule in server.app.url_map.iter_rules():
        doc = inspect.getdoc(server.app.view_functions.get(rule.endpoint)) or ""
        if "---" not in doc:
            continue
        try:
            yaml.safe_load(doc.split("---", 1)[1])
        except yaml.YAMLError as exc:
            broken.append(f"{rule.rule}: {str(exc).splitlines()[0]}")
    assert not broken, "route docs that break /apispec_1.json:\n" + "\n".join(broken)


def test_the_swagger_spec_builds():
    assert "/agent/chat/stream" in _spec()["paths"]


def test_a_summary_is_a_whole_sentence_and_the_text_keeps_its_lines():
    """The summary is the docstring's first line and nothing more, so a sentence that runs on into
    the second is cut on the page, and it is plain text. The rest is Markdown: with line breaks turned
    into <br/>, as flasgger does unless told otherwise, its lists and paragraphs come apart."""
    cut, broken = [], []
    for path, operations in _spec()["paths"].items():
        for verb, operation in operations.items():
            if not re.fullmatch(r"[^`]+[.?!]\)?", operation["summary"].strip()):
                cut.append(f"{verb} {path}: {operation['summary']}")
            if "<br/>" in operation.get("description", ""):
                broken.append(f"{verb} {path}")
    assert (cut, broken) == ([], [])


def test_a_route_is_described_or_serves_our_own_page_alone():
    described = {re.sub(r"\{[^}]+\}", "{}", path): set(operations)
                 for path, operations in _spec()["paths"].items()}
    missing = []
    for rule in server.app.url_map.iter_rules():
        path = re.sub(r"<[^>]+>", "{}", rule.rule)
        verbs = {verb.lower() for verb in rule.methods} - {"head", "options"}
        if path.startswith("/agent/") and not path.startswith(OUR_PAGE_ONLY):
            missing += [f"{verb} {rule.rule}" for verb in sorted(verbs - described.get(path, set()))]
    assert missing == [], "describe these, or name them in OUR_PAGE_ONLY"


class _Asked(dict):
    """A request body that notes the names it is asked for."""

    def __init__(self, **fields):
        super().__init__(**fields)
        self.names = set()

    def get(self, name, default=None):
        self.names.add(name)
        return super().get(name, default)

    def __getitem__(self, name):
        self.names.add(name)
        return super().__getitem__(name)

    def __contains__(self, name):
        self.names.add(name)
        return super().__contains__(name)


@pytest.fixture
def read(monkeypatch) -> set:
    """The names that the two chat routes ask a request for, a plugin's own left out."""
    body = _Asked(userQuery="Which counties have the most dams?")
    monkeypatch.setattr(server.app.request_class, "get_json", lambda self, *a, **k: body)
    monkeypatch.setattr(server, "run_agent_chat", lambda **kwargs: {"answer": "Two do."})
    monkeypatch.setattr(server, "stream_agent_chat_events", lambda **kwargs: iter(
        [{"event": "response", "data": {"answer": "Two do."}}]))
    client = server.app.test_client()
    for path in ("/agent/chat", "/agent/chat/stream"):
        assert "Two do." in client.post(path).get_data(as_text=True), path
    return body.names - set(plugins.registry().request_fields())


def test_the_request_is_described_as_the_routes_read_it(read):
    fields = set(_spec()["definitions"]["AgentChatRequest"]["properties"])
    main = {name for name in read if "_" not in name} - set(ALSO)
    assert main - fields == set(LEFT_OUT), "describe a new field, or say in LEFT_OUT why not"
    assert fields - main == set(), "described, and no route reads them"


def test_both_spellings_of_a_field_are_read_as_the_page_says(read):
    fields = _spec()["definitions"]["AgentChatRequest"]["properties"]
    assert {_snake(name) for name in fields if name != "userQuery"} <= read
    for other, name in ALSO.items():
        assert other in read and f"`{other}`" in fields[name]["description"], other


def test_no_plugin_can_declare_a_field_that_the_routes_read(read):
    assert read - HOST_REQUEST_FIELDS == set(), "name them in manifest.HOST_REQUEST_FIELDS"


def test_the_two_chat_routes_take_one_request():
    for path in ("/agent/chat", "/agent/chat/stream"):
        parameters = _spec()["paths"][path]["post"]["parameters"]
        assert [p["schema"] for p in parameters if p["in"] == "body"] == [
            {"$ref": "#/definitions/AgentChatRequest"}], path


def test_the_result_is_described_as_the_server_builds_it():
    """With everything in it that a turn may add: what its model calls cost, a warning, and that it was
    chat-only or not audited."""
    marks = client_profile.set_chat_only(True), client_profile.set_validation(False)
    try:
        built = server._format_agent_chat_result({"usage": {"llm_calls": 3}, "warning": "It was not saved."})
    finally:
        client_profile.reset_chat_only(marks[0])
        client_profile.reset_validation(marks[1])
    assert set(_spec()["definitions"]["AgentChatResult"]["properties"]) == set(built)


def test_the_values_that_a_field_takes_are_the_ones_the_code_knows():
    fields = _spec()["definitions"]["AgentChatRequest"]["properties"]
    assert set(fields["enabledSearchMethods"]["items"]["enum"]) == set(search_methods.KNOWN_SEARCH_METHODS)
    assert set(fields["agentLoop"]["enum"]) == set(single_loop.CHOICES)
    assert set(fields["reasoningEffort"]["enum"]) == set(REASONING_EFFORTS)


#: Where the events of a turn's stream are written.
WRITERS = ("api/server.py", "gateway/turn_jobs.py", "gateway/front/server.py")


def _events_written(path: str) -> set:
    """The names that calls of ``_sse_event`` write. In the server some are variables: ``category``
    is what `_category_for_agent_role` makes of a role, and ``event_name`` one of those that the
    `if` around the call lists, or an event that a plugin declares."""
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    parent = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    names = set()
    for call in ast.walk(tree):
        if not (isinstance(call, ast.Call) and ast.unparse(call.func).endswith("_sse_event")):
            continue
        name = ast.unparse(call.args[0])
        if isinstance(call.args[0], ast.Constant):
            names.add(call.args[0].value)
        elif name == "category":
            names |= {server._category_for_agent_role(role) for role in ("search_agent", "orchestrator_agent")}
        else:
            assert name == "event_name", f"{path}: this test cannot tell what `{name}` writes"
            around = parent[call]
            while not (isinstance(around, ast.If) and "event_name in" in ast.unparse(around.test)):
                around = parent[around]
            listed = around.test.comparators[0]
            if isinstance(listed, ast.Set):
                names |= {item.value for item in listed.elts}
            else:
                assert ast.unparse(listed) == "_plugins.stream_events()"
    return names


def test_the_events_are_described_as_the_server_writes_them():
    lines = re.findall(r"^- (`[a-z_`, ]+`):", _chat_text(), re.M)
    described = {name for line in lines for name in re.findall(r"[a-z_]+", line)}
    assert described == set().union(*map(_events_written, WRITERS))


def test_the_codes_of_an_error_are_described():
    written = set()
    for path in WRITERS:
        written |= set(re.findall(r'"code": "([a-z_]+)"', (ROOT / path).read_text(encoding="utf-8")))
    assert written >= {"busy", "turn_cut"}          # the pattern still finds them
    assert {code for code in written if f"`{code}`" not in _chat_text()} == set()


@pytest.mark.parametrize("path", ["/agent/chat", "/agent/chat/stream"])
def test_the_answer_of_an_agent_that_is_being_updated_is_described(path):
    said = _spec()["paths"][path]["post"]["responses"]["503"]["description"]
    assert f"`{pause.SAID['code']}`" in said and "`Retry-After`" in said


@pytest.mark.parametrize("path", ["/agent/chat", "/agent/chat/stream"])
def test_files_named_by_their_path_are_refused_with_the_way_on(path):
    """No tool opens a path since stage 372, so a turn that was given some sent the model looking for
    files it could not have."""
    answer = server.app.test_client().post(path, json={"userQuery": "hi", "filePaths": ["data/crimes.csv"]})
    assert answer.status_code == 400
    assert "/agent/files/upload" in answer.get_json()["error"] and "fileIds" in answer.get_json()["error"]


@pytest.mark.parametrize("path", ["/agent/chat", "/agent/chat/stream"])
@pytest.mark.parametrize("body", ["", "userQuery=hi", '"hi"', "[1]", "null"])
def test_a_body_that_is_no_json_object_is_the_callers_fault(path, body):
    answer = server.app.test_client().post(path, data=body, content_type="application/json")
    assert answer.status_code == 400 and "JSON object" in answer.get_json()["error"]


@pytest.mark.parametrize("none", [None, [], ""])
def test_a_request_that_names_no_path_is_not_refused(none):
    request = server._normalize_agent_chat_request({"userQuery": "hi", "filePaths": none})
    assert request["user_query"] == "hi" and "file_paths" not in request
