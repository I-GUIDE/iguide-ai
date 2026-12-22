"""One listing rule and one review queue for skills, tools, subagents and workflows (architecture stage 367).

What is held here, for an item of either store:
- everyone sees the version a moderator approved, and nothing before one did;
- a newer version changes nothing for others until it is approved too: not what the listing says, not what
  they installed, and not its files;
- a moderator's answer is about the version they read;
- what a moderator decides reaches the owner, and who reported something reaches nobody;
- an item from before the rule stays listed and waits in the queue;
- a package says which format it is in, and one from a newer release is refused with that as the reason.
"""
from __future__ import annotations

import io
import json
import threading
import time

import pytest

from agent_runtime import access, catalogue, identity, sandboxed_plugins as sp, user_examples, user_skills
from rag_pipeline.tests.moderation import MODERATOR, approve, listed, taken_down

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
BOB = identity.User(id="http://cilogon.org/serverE/users/999999", role=4)
CAROL = identity.User(id="http://cilogon.org/serverE/users/424242", role=4)
SHA = "0123456789abcdef"


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setattr(sp, "run_tests", lambda files, **k: {"ok": True, "grade": 2, "results": []})
    for right in ("SHARE", "CREATE"):
        monkeypatch.delenv(f"AGENT_{right}_ROLE", raising=False)
    return tmp_path / "store"


def skill_md(text, name="flood-depth", front=""):
    return f"---\nname: {name}\ndescription: {text}\nlicense: MIT\n{front}---\nSteps for {text}\n"


class Skill:
    module = user_skills

    @staticmethod
    def make(owner, text="one", name="flood-depth"):
        return user_skills.create(owner, user_skills.files_from_skill_md(skill_md(text, name)))["id"]

    @staticmethod
    def edit(owner, item_id, text, name="flood-depth"):
        return user_skills.update(owner, item_id, user_skills.files_from_skill_md(skill_md(text, name)))

    @staticmethod
    def everyone(user):
        return [r["description"] for r in user_skills.list_for(user)["market"]]


class Workflow:
    module = user_examples

    @staticmethod
    def definition(text, **over):
        return {"title": "Flood depth", "description": text, "category": "Water", "tags": [],
                "steps": [{"label": "Map", "prompt": "Map the depth."}], **over}

    @classmethod
    def make(cls, owner, text="one", name=""):
        return user_examples.create(owner, cls.definition(text), [("depth.csv", io.BytesIO(text.encode()))])["id"]

    @classmethod
    def edit(cls, owner, item_id, text, name=""):
        return user_examples.update(owner, item_id, cls.definition(text), None,
                                    [("depth.csv", io.BytesIO(text.encode()))])

    @staticmethod
    def everyone(user):
        return [r["description"] for r in user_examples.list_for(user)["published"]]


@pytest.fixture(params=[Skill, Workflow], ids=["skill", "workflow"])
def kind(request):
    return request.param


def seen(kind, user, item_id, version=None):
    """What *user* reads of the item, or None where it does not exist for them."""
    try:
        return kind.module.get(user, item_id, version)["description"]
    except catalogue.NotFound:
        return None


def standing(kind, item_id):
    return kind.module.view(kind.module.get(ALICE, item_id), ALICE)["listing"]


def row(item_id):
    return next((r for r in catalogue.queue(MODERATOR)["items"] if r["id"] == item_id), None)


def texts(user):
    return [(n["kind"], n["text"], n["reason"]) for n in catalogue.notices(user)["notices"]]


# --- the rule ---------------------------------------------------------------------------------------

def test_what_an_owner_asks_for_is_listed_only_when_a_moderator_approved_it(kind):
    item = kind.make(ALICE)
    assert row(item) is None and standing(kind, item) == {"listed": False, "current": False}
    catalogue.ask(ALICE, item)
    assert kind.everyone(BOB) == [] and seen(kind, BOB, item) is None
    assert standing(kind, item)["asked"]["current"] is True and row(item)["wants"] == "listing"
    assert seen(kind, MODERATOR, item) == "one"                  # who has to read it
    approve(item)
    assert kind.everyone(BOB) == ["one"] and seen(kind, BOB, item) == "one" and seen(kind, None, item) == "one"
    assert standing(kind, item) == {"listed": True, "current": True} and row(item) is None


def test_an_edit_changes_nothing_for_others_until_it_is_approved_too(kind):
    item = kind.make(ALICE)
    listed(ALICE, item)
    kind.edit(ALICE, item, "two")
    assert kind.everyone(BOB) == ["one"] and seen(kind, BOB, item) == "one" and seen(kind, ALICE, item) == "two"
    assert standing(kind, item) == {"listed": True, "current": False} and row(item) is None
    catalogue.ask(ALICE, item)
    assert kind.everyone(BOB) == ["one"] and row(item)["wants"] == "update"
    approve(item)
    assert kind.everyone(BOB) == ["two"] and standing(kind, item)["current"] is True


def test_a_moderators_answer_is_about_the_version_they_read(kind):
    item = kind.make(ALICE)
    read = catalogue.ask(ALICE, item)["version"]
    kind.edit(ALICE, item, "two")
    assert row(item)["description"] == "one"                     # still what was asked for
    asked_at = row(item)["since"]
    catalogue.ask(ALICE, item)                                   # and now the newer one, in its place
    assert row(item)["description"] == "two" and row(item)["since"] == asked_at
    for action in ("approve", "send_back"):
        for version in (read, "", None):
            with pytest.raises(catalogue.Conflict, match="read the item again"):
                catalogue.decide(MODERATOR, item, action, version=version, reason="why")
    assert kind.everyone(BOB) == []
    approve(item)
    assert kind.everyone(BOB) == ["two"]
    with pytest.raises(catalogue.Conflict):                      # nothing waits any more
        catalogue.decide(MODERATOR, item, "approve", version=row(item) or "x")


def test_a_version_sent_back_says_why_and_can_be_asked_for_again(kind):
    item = kind.make(ALICE)
    version = catalogue.ask(ALICE, item)["version"]
    with pytest.raises(catalogue.Invalid, match="what its owner has to change"):
        catalogue.decide(MODERATOR, item, "send_back", version=version, reason="  ")
    catalogue.decide(MODERATOR, item, "send_back", version=version, reason="Name the\n  data source.")
    assert standing(kind, item)["sentBack"]["reason"] == "Name the data source." and row(item) is None
    assert [(k, r) for k, _, r in texts(ALICE)] == [("sent_back", "Name the data source.")]
    kind.edit(ALICE, item, "two")
    assert standing(kind, item)["sentBack"]["current"] is False and row(item) is None
    catalogue.ask(ALICE, item)
    assert "sentBack" not in standing(kind, item) and row(item)["wants"] == "listing"
    kind.edit(ALICE, item, "three")
    catalogue.ask(ALICE, item)
    assert row(item)["sentBack"] == "Name the data source."      # for whoever reads it this time
    approve(item)
    kind.edit(ALICE, item, "four")
    catalogue.ask(ALICE, item)
    assert row(item)["sentBack"] == ""


def test_what_is_changed_while_it_waits_keeps_its_place(kind, monkeypatch):
    seconds = iter(range(60))
    monkeypatch.setattr(catalogue, "now", lambda: f"2026-12-22T10:00:{next(seconds):02d}Z")
    first, second = kind.make(ALICE), kind.make(ALICE, "other", "another-name")
    catalogue.ask(ALICE, first)
    catalogue.ask(ALICE, second)
    kind.edit(ALICE, first, "two")
    catalogue.ask(ALICE, first)
    assert [r["id"] for r in catalogue.queue(MODERATOR)["items"]] == [first, second]


def test_sending_back_an_update_leaves_what_everyone_has(kind):
    item = kind.make(ALICE)
    listed(ALICE, item)
    kind.edit(ALICE, item, "two")
    catalogue.decide(MODERATOR, item, "send_back", version=catalogue.ask(ALICE, item)["version"], reason="No.")
    assert kind.everyone(BOB) == ["one"] and standing(kind, item)["listed"] is True


def test_two_requests_need_no_wait(kind):
    item = kind.make(ALICE)
    listed(ALICE, item)
    catalogue.withdraw(ALICE, item)
    assert kind.everyone(BOB) == []
    catalogue.ask(ALICE, item)                                   # a version that was approved before
    assert kind.everyone(BOB) == ["one"] and row(item) is None
    theirs = kind.make(MODERATOR, "theirs", "another-name")      # and a moderator's own
    catalogue.ask(MODERATOR, theirs)
    assert sorted(kind.everyone(BOB)) == ["one", "theirs"]


def test_an_owner_takes_back_a_request_first_and_the_listing_after_that(kind):
    item = kind.make(ALICE)
    listed(ALICE, item)
    kind.edit(ALICE, item, "two")
    catalogue.ask(ALICE, item)
    catalogue.withdraw(ALICE, item)
    assert kind.everyone(BOB) == ["one"] and row(item) is None
    catalogue.withdraw(ALICE, item)
    assert kind.everyone(BOB) == [] and seen(kind, BOB, item) is None and seen(kind, ALICE, item) == "two"


def test_a_link_shows_the_latest_version_and_reads_no_other(kind):
    item = kind.make(ALICE)
    first = listed(ALICE, item)["version"]
    kind.module.open_shared(BOB, kind.module.share(ALICE, item))
    second = kind.edit(ALICE, item, "two")["version"]
    assert seen(kind, BOB, item) == "two" and seen(kind, CAROL, item) == "one"
    assert seen(kind, CAROL, item, second) is None               # not by naming it either
    assert seen(kind, BOB, item, first) is None and seen(kind, ALICE, item, first) == "one"
    kind.module.unshare(ALICE, item)
    assert seen(kind, BOB, item) == "one"


def test_a_moderator_reads_what_waits_or_was_reported_and_nothing_else(kind):
    item = kind.make(ALICE)
    assert seen(kind, MODERATOR, item) is None                   # nobody asked: it is hers alone
    first = catalogue.ask(ALICE, item)["version"]
    assert seen(kind, MODERATOR, item) == "one"
    second = kind.edit(ALICE, item, "two")["version"]
    assert seen(kind, MODERATOR, item) == "one" and seen(kind, MODERATOR, item, second) is None
    catalogue.withdraw(ALICE, item)
    assert seen(kind, MODERATOR, item) is None and seen(kind, MODERATOR, item, first) is None
    kind.module.open_shared(BOB, kind.module.share(ALICE, item))
    catalogue.report(BOB, item, "It copies my work.")
    assert seen(kind, MODERATOR, item) == "two" and row(item)["wants"] == "" and row(item)["reports"]


def test_everyone_else_is_answered_as_if_there_were_nothing(kind):
    item = kind.make(ALICE)
    version = catalogue.ask(ALICE, item)["version"]
    for refused in (lambda: catalogue.queue(BOB), lambda: catalogue.review(BOB, item),
                    lambda: catalogue.decide(BOB, item, "approve", version=version),
                    lambda: catalogue.ask(BOB, item), lambda: catalogue.withdraw(BOB, item),
                    lambda: catalogue.report(BOB, item, "I found this id."),
                    lambda: catalogue.ask(MODERATOR, item), lambda: catalogue.review(MODERATOR, item[:3] + "0" * 40)):
        with pytest.raises(catalogue.NotFound):
            refused()
    for signed_out in (lambda: catalogue.ask(None, item), lambda: catalogue.queue(None),
                       lambda: catalogue.report(None, item, "x")):
        with pytest.raises(catalogue.SignInRequired):
            signed_out()


# --- taking down --------------------------------------------------------------------------------------

def test_a_takedown_leaves_the_item_to_its_owner_and_forgets_its_approvals(kind):
    item = kind.make(ALICE)
    listed(ALICE, item)
    kind.module.open_shared(CAROL, kind.module.share(ALICE, item))
    taken_down(item, "It fetches from a host that is gone.")
    assert [seen(kind, u, item) for u in (ALICE, BOB, CAROL)] == ["one", None, None] and kind.everyone(BOB) == []
    assert texts(ALICE)[0][0] == "taken_down" and texts(ALICE)[0][2] == "It fetches from a host that is gone."
    assert kind.module.view(kind.module.get(ALICE, item), ALICE)["takenDown"] is True
    assert standing(kind, item)["sentBack"]["reason"] == "It fetches from a host that is gone."
    with pytest.raises(catalogue.Invalid, match="took this down"):
        catalogue.ask(ALICE, item)
    assert [r["id"] for r in catalogue.queue(MODERATOR)["takenDown"]] == [item] and row(item) is None
    catalogue.decide(MODERATOR, item, "restore")
    assert seen(kind, CAROL, item) == "one" and kind.everyone(BOB) == []
    assert "host that is gone" in standing(kind, item)["sentBack"]["reason"]     # what to change before asking
    catalogue.ask(ALICE, item)
    assert kind.everyone(BOB) == [] and row(item)["wants"] == "listing"      # it is read again
    assert "sentBack" not in standing(kind, item)
    assert [k for k, *_ in texts(ALICE)] == ["restored", "taken_down", "listed"]


def test_a_decision_that_changes_nothing_says_nothing(kind):
    item = kind.make(ALICE)
    listed(ALICE, item)
    taken_down(item)
    taken_down(item)
    catalogue.decide(MODERATOR, item, "restore")
    catalogue.decide(MODERATOR, item, "restore")
    assert [k for k, *_ in texts(ALICE)] == ["restored", "taken_down", "listed"]
    with pytest.raises(catalogue.Invalid, match="action must be one of"):
        catalogue.decide(MODERATOR, item, "delete")


# --- reports and notices ---------------------------------------------------------------------------------

def test_reports_come_first_and_never_say_who_sent_them(kind):
    waiting, reported = kind.make(ALICE), kind.make(ALICE, "two", "another-name")
    listed(ALICE, reported)
    catalogue.ask(ALICE, waiting)
    catalogue.report(BOB, reported, "It gives wrong numbers.")
    catalogue.report(BOB, reported, "It gives wrong depths.")         # replaces the first
    catalogue.report(CAROL, reported, "Broken.")
    queue = catalogue.queue(MODERATOR)["items"]
    assert [r["id"] for r in queue] == [reported, waiting]
    assert [r["reason"] for r in queue[0]["reports"]] == ["It gives wrong depths.", "Broken."]
    for body in (queue, catalogue.review(MODERATOR, reported)):
        assert catalogue.digest(BOB.id) not in json.dumps(body, default=str) and BOB.id not in json.dumps(body, default=str)
    said = lambda user: catalogue.view(kind.module.get(user, reported), user).get("reportedByMe")  # noqa: E731
    assert (said(BOB), said(MODERATOR), said(ALICE)) == (True, False, None)       # to who did it, and nobody else
    catalogue.decide(MODERATOR, reported, "dismiss")
    assert row(reported) is None and kind.everyone(BOB) == ["two"] and said(BOB) is False
    assert [k for k, *_ in texts(ALICE)] == ["listed"]                # a dismissed report is not news
    catalogue.report(BOB, reported, "It is wrong again.")
    assert [r["reason"] for r in row(reported)["reports"]] == ["It is wrong again."]


def test_a_report_needs_a_reason_and_is_about_someone_elses(kind):
    item = kind.make(ALICE)
    listed(ALICE, item)
    with pytest.raises(catalogue.Invalid, match="say why"):
        catalogue.report(BOB, item, "  ")
    with pytest.raises(catalogue.Invalid, match="at most 500"):
        catalogue.report(BOB, item, "x" * 501)
    with pytest.raises(catalogue.Invalid, match="your own"):
        catalogue.report(ALICE, item, "Mine.")


def test_a_takedown_after_reports_says_so_and_not_what_they_said(kind, store):
    item, other = kind.make(ALICE), kind.make(ALICE, "two", "another-name")
    listed(ALICE, item)
    catalogue.report(BOB, item, "Bob from the flood group: it copies my work.")
    taken_down(item)
    taken_down(other)
    (_, without, _), (what, text, reason), *_ = texts(ALICE)
    assert what == "taken_down" and "after reports from other users" in text and reason == ""
    assert "reports" not in without
    kept, = (store / "skills" / "notices").glob("*.json")             # nor is it on the disk with the notice
    assert "after reports" in kept.read_text() and "flood group" not in kept.read_text()
    assert not any(who.id in kept.read_text() for who in (ALICE, BOB, MODERATOR))
    assert catalogue.notices(MODERATOR)["toReview"] == 0              # the reports are answered with it


def test_notices_wait_until_they_are_read_and_are_ones_own(kind):
    item = kind.make(ALICE)
    listed(ALICE, item)
    taken_down(item)
    latest, first = catalogue.notices(ALICE)["notices"]
    assert first["item"]["id"] == item and "approved your" in first["text"] and catalogue.notices(BOB)["unread"] == 0
    assert catalogue.mark_notices_read(BOB) == 0 and catalogue.mark_notices_read(ALICE, [latest["id"]]) == 1
    assert [n["id"] for n in catalogue.notices(ALICE)["notices"]] == [first["id"]]
    assert catalogue.mark_notices_read(ALICE) == 1 and catalogue.notices(ALICE) == {"notices": [], "unread": 0}
    assert catalogue.notices(None) == {"notices": [], "unread": 0} and catalogue.mark_notices_read(None) == 0


def test_only_so_many_notices_are_kept(monkeypatch):
    monkeypatch.setattr(catalogue, "NOTICES_KEPT", 3)
    item = Skill.make(ALICE)
    for _ in range(3):
        taken_down(item)
        catalogue.decide(MODERATOR, item, "restore")
    assert [k for k, *_ in texts(ALICE)] == ["restored", "taken_down", "restored"]


def test_a_notice_from_before_is_still_read(store):
    old = {"id": "nt_1", "at": "2026-11-01T00:00:00Z", "kind": "taken_down", "text": "Your skill was taken down.",
           "skill": {"id": "sk_1", "name": "flood-depth", "kind": "skill"}}
    catalogue.write_json(catalogue._notices_path(ALICE.id), [old])
    assert catalogue.notices(ALICE)["notices"][0]["item"]["name"] == "flood-depth"


def test_a_moderator_is_told_how_many_items_wait(kind):
    assert "toReview" not in catalogue.notices(BOB) and catalogue.notices(MODERATOR)["toReview"] == 0
    item = kind.make(ALICE)
    catalogue.ask(ALICE, item)
    assert catalogue.notices(MODERATOR)["toReview"] == 1


# --- what a moderator reads -----------------------------------------------------------------------------

def test_a_review_shows_the_item_whole_and_what_changed_since_the_listed_version(kind):
    item = kind.make(ALICE)
    catalogue.ask(ALICE, item)
    first = catalogue.review(MODERATOR, item)
    assert "changes" not in first and first["item"]["version"] == first["version"]
    assert ALICE.id not in json.dumps(first, default=str)
    approve(item)
    kind.edit(ALICE, item, "two")
    catalogue.ask(ALICE, item)
    changed = {c["path"]: c for c in catalogue.review(MODERATOR, item)["changes"]}
    assert "-Steps for one" in changed["SKILL.md"]["diff"] if kind is Skill else set(changed) == {"the workflow", "depth.csv"}
    if kind is Workflow:
        assert "-one" in changed["depth.csv"]["diff"] and "+two" in changed["the workflow"]["diff"]
        assert catalogue.review(MODERATOR, item)["item"]["steps"][0]["prompt"] == "Map the depth."


def test_changes_name_every_file_that_differs(tmp_path):
    (tmp_path / "a").write_bytes(b"same")
    (tmp_path / "b").write_bytes(b"same")
    (tmp_path / "data").write_bytes(b"\x00\x01")
    before = {"same": tmp_path / "a", "gone.txt": b"was here", "data.bin": b"\x00\x02", "long.txt": b"a\n" * 5000}
    after = {"same": tmp_path / "b", "new.txt": b"here", "data.bin": tmp_path / "data", "long.txt": b"b\n" * 5000}
    out = {c["path"]: c for c in catalogue.changes(before, after)}
    assert {p: c["change"] for p, c in out.items()} == {"gone.txt": "removed", "new.txt": "added",
                                                       "data.bin": "changed", "long.txt": "changed"}
    assert out["new.txt"]["diff"].endswith("+here") and out["gone.txt"]["diff"].endswith("-was here")
    assert out["data.bin"]["diff"] is None and out["long.txt"]["diff"] is None       # said, not shown


# --- items from before the rule ----------------------------------------------------------------------------

def test_a_skill_listed_before_stays_listed_and_waits_to_be_read():
    item = Skill.make(ALICE)
    record = user_skills._read_def(item)
    user_skills._write_def({**record, "public": True})                # as the owner's own click left it
    assert Skill.everyone(BOB) == ["one"] and row(item)["wants"] == "review"
    assert user_skills.view(user_skills.get(BOB, item), BOB)["reviewed"] is False
    Skill.edit(ALICE, item, "two")
    assert Skill.everyone(BOB) == ["one"] and row(item)["wants"] == "review"
    approve(item)
    assert Skill.everyone(BOB) == ["one"] and row(item) is None
    assert user_skills.view(user_skills.get(BOB, item), BOB)["reviewed"] is True


def test_one_from_before_that_is_sent_back_is_not_listed_any_more():
    item = Skill.make(ALICE)
    record = user_skills._read_def(item)
    user_skills._write_def({**record, "public": True})
    catalogue.decide(MODERATOR, item, "send_back", version=record["version"], reason="Say which DEM.")
    assert Skill.everyone(BOB) == [] and standing(Skill, item)["sentBack"]["reason"] == "Say which DEM."


@pytest.mark.parametrize("before", [{"verified_version": True}, {"view_reviewed": True}])
def test_what_a_moderator_verified_or_reviewed_before_is_approved(before):
    item = Skill.make(ALICE)
    record = user_skills._read_def(item)
    vouched = record["version"] if "verified_version" in before else [record["version"]]
    user_skills._write_def({**record, "public": True, next(iter(before)): vouched})
    assert row(item) is None and user_skills.view(user_skills.get(BOB, item), BOB)["reviewed"] is True


def old_workflow(store, item, **over):
    """The stored definition as a release from before versions wrote it."""
    path = store / "examples" / "defs" / f"{item}.json"
    record = {k: v for k, v in json.loads(path.read_text()).items()
              if k not in ("version", "format", "kind", "public", "listed_version", "approved")}
    path.write_text(json.dumps({**record, **over}))


def test_a_workflow_an_admin_published_before_is_listed_and_approved(store):
    item, private = Workflow.make(ALICE), Workflow.make(ALICE, "private")
    old_workflow(store, item, published=True)
    old_workflow(store, private, published=False)
    assert Workflow.everyone(BOB) == ["one"] and row(item) is None and row(private) is None
    Workflow.edit(ALICE, item, "two")
    assert Workflow.everyone(BOB) == ["one"] and seen(Workflow, ALICE, item) == "two"


def test_an_older_release_never_shows_an_edit_nobody_approved(store):
    def published(item):                                              # the field it reads, for the latest version
        return json.loads((store / "examples" / "defs" / f"{item}.json").read_text())["published"]
    item = Workflow.make(ALICE)
    assert published(item) is False
    listed(ALICE, item)
    assert published(item) is True
    Workflow.edit(ALICE, item, "two")
    assert published(item) is False
    listed(ALICE, item)
    assert published(item) is True


# --- someone else's installed version --------------------------------------------------------------------------

def test_a_rename_does_not_take_a_skill_from_who_installed_it():
    item = Skill.make(ALICE)
    listed(ALICE, item)
    user_skills.install(BOB, item)
    before = user_skills.installed_roots(BOB)
    Skill.edit(ALICE, item, "two", name="flood-extent")
    assert user_skills.installed_roots(BOB) == before and [p.name for p in before[0].iterdir() if p.is_dir()] == ["flood-depth"]
    listed(ALICE, item)
    row_ = user_skills.view(user_skills.get(BOB, item), BOB)
    assert (row_["name"], row_["installedAs"], row_["updateAvailable"]) == ("flood-extent", "flood-depth", True)
    with pytest.raises(catalogue.Conflict, match="flood-depth"):      # the name Bob has is the installed one
        user_skills.install(BOB, Skill.make(BOB, "his"))
    user_skills.install(BOB, item)
    assert "installedAs" not in user_skills.view(user_skills.get(BOB, item), BOB)


def guard(guarded, own_tool=True, **over):
    """A plugin that asks before the tool *guarded*, with a tool of its own or without."""
    manifest = {"name": "my-guard", "description": f"Asks before {guarded}.",
                "hooks": {"before_tool": {"function": "guard", "tools": [guarded]}}}
    code = "def guard(call):\n    return {'verdict': 'allow'}\n"
    cases = [{"name": "g", "hook": "before_tool", "call": {"name": guarded, "args": {}}, "expect": {"verdict": "allow"}}]
    if own_tool:
        manifest["tool"] = {"name": "my_tool", "description": "Adds one.", "parameters": {}}
        code += "def run(args, files):\n    return {'x': 1}\n"
        cases.append({"name": "t", "args": {}, "expect": {"x": 1}})
    return {"plugin.json": json.dumps({**manifest, **over}).encode(), "tool.py": code.encode(),
            "tests.json": json.dumps(cases).encode()}


def test_an_edit_does_not_change_what_an_installed_plugin_guards_or_does():
    item = user_skills.create(ALICE, guard("web_search"))["id"]
    listed(ALICE, item)
    user_skills.install(BOB, item)
    user_skills.update(ALICE, item, guard("web_fetch", own_tool=False))
    listed(ALICE, item)
    (record, files), = user_skills.installed_plugins(BOB)
    assert record["hooks"]["before_tool"]["tools"] == ["web_search"] and record["tool"] == "my_tool"
    assert record["verification"]["grade"] == 2 and json.loads(files["plugin.json"])["description"] == "Asks before web_search."
    assert user_skills.view(user_skills.get(BOB, item), BOB)["tool"] == ""       # what an update would bring
    (record, _), = user_skills.installed_plugins(ALICE)                          # the owner's own moved on
    assert record["hooks"]["before_tool"]["tools"] == ["web_fetch"] and record["tool"] == ""


def test_who_reads_a_version_in_full_reads_its_hosts_and_its_view_and_not_the_installed_ones():
    def with_view(host, *may):
        return {**guard("web_search", network={"hosts": [host]}, view={"title": "Table", "capabilities": list(may)}),
                "view.html": b"<!doctype html><title>Table</title><p>rows</p>"}

    def may(item):
        return [c["id"] for c in item["view"]["capabilities"]]

    item = user_skills.create(ALICE, with_view("one.example.org", "files.read"))["id"]
    listed(ALICE, item)
    user_skills.install(MODERATOR, item)
    user_skills.update(ALICE, item, with_view("two.example.org", "files.read", "files.save"))
    catalogue.ask(ALICE, item)
    new = catalogue.review(MODERATOR, item)["item"]
    assert new["network"]["hosts"] == ["two.example.org"] and may(new) == ["files.read", "files.save"]
    assert new["network"]["installed"] == ["one.example.org"]                    # what their settings switch
    approve(item)
    record, = user_skills.list_for(MODERATOR)["installed"]
    row, whole = (user_skills.view(record, MODERATOR, full=full) for full in (False, True))
    assert row["updateAvailable"] and may(row) == ["files.read"]                 # the view that would open
    assert may(whole) == ["files.read", "files.save"]                            # what an update would bring


def test_a_version_replaced_before_this_was_written_down_is_read_from_its_files():
    item = user_skills.create(ALICE, guard("web_search"))["id"]
    listed(ALICE, item)
    first = user_skills.install(BOB, item)["version"]
    user_skills.update(ALICE, item, guard("web_fetch", own_tool=False))
    (user_skills._version_dir(item, first) / "about.json").unlink()
    (record, _), = user_skills.installed_plugins(BOB)
    assert record["hooks"]["before_tool"]["tools"] == ["web_search"] and record["tool"] == "my_tool"
    assert record["owner_id"] == ALICE.id and record["version"] == first


def test_nothing_of_a_replaced_version_stays_on_the_item():
    item = user_skills.create(ALICE, guard("web_search"), source={"kind": "github", "repo": "a/b", "license": "MIT"})["id"]
    record = Skill.edit(ALICE, item, "a skill now")
    assert record["kind"] == "skill" and not {"tool", "hooks", "verification", "network"} & set(record)
    assert record["source"]["repo"] == "a/b"


def test_a_version_that_was_taken_down_does_not_come_back_with_its_replacement():
    item = Skill.make(ALICE)
    listed(ALICE, item)
    user_skills.install(BOB, item)
    taken_down(item)
    assert user_skills.installed_roots(BOB) == []
    catalogue.decide(MODERATOR, item, "restore")
    Skill.edit(ALICE, item, "two")
    listed(ALICE, item)
    assert user_skills.installed_roots(BOB) == [] and user_skills.installed_roots(ALICE)
    row_ = user_skills.view(user_skills.get(BOB, item), BOB)
    assert (row_["stopped"], row_["on"], row_["updateAvailable"]) == (True, False, True)
    user_skills.install(BOB, item)
    assert user_skills.installed_roots(BOB) and "stopped" not in user_skills.view(user_skills.get(BOB, item), BOB)


def test_who_installed_something_is_told_when_they_can_have_it_no_more():
    item = Skill.make(ALICE)
    listed(ALICE, item)
    user_skills.install(BOB, item)
    assert user_skills.lost(BOB) == [] == user_skills.lost(None)
    Skill.edit(ALICE, item, "two", name="renamed")
    taken_down(item, "Unsafe.")
    gone = {"id": item, "name": "flood-depth"}      # as they knew it, and not why a moderator did it
    assert user_skills.lost(BOB) == [{**gone, "takenDown": True}] and user_skills.lost(ALICE) == []
    catalogue.decide(MODERATOR, item, "restore")
    assert user_skills.lost(BOB) == [{**gone, "takenDown": False}]
    listed(ALICE, item)
    assert user_skills.lost(BOB) == []
    catalogue.withdraw(ALICE, item)
    assert user_skills.lost(BOB) == [{**gone, "takenDown": False}]
    user_skills.delete(ALICE, item)
    assert user_skills.lost(BOB) == [{**gone, "takenDown": False}]
    user_skills.uninstall(BOB, item)
    assert user_skills.lost(BOB) == []


def test_an_install_from_before_names_were_kept_is_told_by_its_versions_name(store):
    item = Skill.make(ALICE)
    listed(ALICE, item)
    user_skills.install(BOB, item)
    path = next(p for p in (store / "skills" / "installs").glob("*.json") if '"own": false' in p.read_text())
    path.write_text(json.dumps([{k: v for k, v in e.items() if k != "name"} for e in json.loads(path.read_text())]))
    Skill.edit(ALICE, item, "two", name="renamed")
    taken_down(item)
    assert [x["name"] for x in user_skills.lost(BOB)] == ["flood-depth"]
    user_skills.delete(ALICE, item)
    assert user_skills.lost(BOB) == []      # nothing left that says what it was


def test_a_moderator_can_try_what_waits_and_loses_it_when_it_is_sent_back():
    item = Skill.make(ALICE)
    version = catalogue.ask(ALICE, item)["version"]
    with pytest.raises(catalogue.NotFound):
        user_skills.install(BOB, item)
    user_skills.install(MODERATOR, item)
    assert user_skills.installed_roots(MODERATOR)
    catalogue.decide(MODERATOR, item, "send_back", version=version, reason="No.")
    assert user_skills.installed_roots(MODERATOR) == []


def test_versions_nobody_needs_are_removed():
    item = Skill.make(ALICE)
    kept = [listed(ALICE, item)["version"]]
    Skill.edit(ALICE, item, "two")
    Skill.edit(ALICE, item, "three")
    kept.append(catalogue.ask(ALICE, item)["version"])
    kept.append(Skill.edit(ALICE, item, "four")["version"])
    folder = user_skills._root() / "versions" / item
    assert sorted(p.name for p in folder.iterdir()) == sorted(kept)        # listed, asked for, latest
    approve(item)
    assert sorted(p.name for p in folder.iterdir()) == sorted(kept[1:])
    user_skills.delete(ALICE, item)
    assert not folder.exists()


# --- a workflow's files ---------------------------------------------------------------------------------------

def test_a_listed_workflow_keeps_its_files_when_its_owner_changes_them(store):
    item = Workflow.make(ALICE)
    listed(ALICE, item)
    Workflow.edit(ALICE, item, "two")
    read = lambda user, version=None: user_examples.file_path(item, "depth.csv", user, version).read_text()  # noqa: E731
    assert (read(BOB), read(ALICE), read(None)) == ("one", "two", "one")
    (file,), (mine,) = (user_examples.view(user_examples.get(u, item), u)["files"] for u in (BOB, ALICE))
    assert file["url"].endswith("/files/depth.csv?version=1") and mine["url"].endswith("/files/depth.csv")
    assert read(BOB, "1") == "one"
    for version in ("2", "../1", "9"):
        with pytest.raises(catalogue.NotFound):
            read(BOB, version)
    copied = user_examples.copy(BOB, item)
    assert user_examples.file_path(copied["id"], "depth.csv", BOB).read_text() == "one"
    listed(ALICE, item)
    assert read(BOB) == "two" and not (store / "examples" / "versions" / item / "1").exists()
    user_examples.delete(ALICE, item)
    assert not (store / "examples" / "versions" / item).exists()


def test_a_moderator_copies_the_version_they_decide_about_to_run_it():
    item = Workflow.make(ALICE)
    listed(ALICE, item)
    Workflow.edit(ALICE, item, "two")
    version = catalogue.ask(ALICE, item)["version"]
    copied = user_examples.copy(MODERATOR, item, version)
    assert copied["description"] == "two"
    assert user_examples.file_path(copied["id"], "depth.csv", MODERATOR).read_text() == "two"
    assert user_examples.copy(BOB, item)["description"] == "one"
    with pytest.raises(catalogue.NotFound):
        user_examples.copy(BOB, item, version)


def test_saving_a_workflow_without_a_change_is_not_a_new_version():
    item = Workflow.make(ALICE)
    listed(ALICE, item)
    same = user_examples.update(ALICE, item, Workflow.definition("one"))
    assert same["version"] == "1" and standing(Workflow, item)["current"] is True
    fewer = user_examples.update(ALICE, item, Workflow.definition("one"), [])
    assert fewer["version"] == "2" and fewer["files"] == []


# --- sharing switched off ------------------------------------------------------------------------------------

def test_where_sharing_is_off_only_a_moderators_workflow_is_listed(monkeypatch):
    skill, theirs = Skill.make(ALICE), Workflow.make(ALICE)
    catalogue.ask(ALICE, skill)
    monkeypatch.setenv(access.RIGHTS["share"], str(access.NOBODY))
    for item in (skill, theirs):
        with pytest.raises(catalogue.NotOpen, match="switched off"):
            catalogue.ask(ALICE, item)
    assert catalogue.queue(MODERATOR)["items"] == []                  # nobody else could be shown it
    with pytest.raises(catalogue.NotOpen):
        catalogue.ask(MODERATOR, Skill.make(MODERATOR, "theirs", "another-name"))
    catalogue.ask(MODERATOR, Workflow.make(MODERATOR, "for everyone"))
    assert Workflow.everyone(BOB) == ["for everyone"] and Skill.everyone(BOB) == []


# --- the host's checks ---------------------------------------------------------------------------------------

def test_the_checks_run_when_it_is_asked_for_and_again_when_it_is_approved(monkeypatch):
    monkeypatch.setattr(sp, "run_tests", lambda files, **k: {"ok": True, "grade": 3, "results": []})
    unchecked = user_skills.create(ALICE, guard("web_search"))["id"]
    with pytest.raises(catalogue.Invalid, match="grade 3"):
        catalogue.ask(ALICE, unchecked)
    item = Skill.make(ALICE)
    version = catalogue.ask(ALICE, item)["version"]
    monkeypatch.setattr(user_skills, "MAX_DESCRIPTION", 2)
    with pytest.raises(catalogue.Invalid, match="description has 3 characters"):
        catalogue.decide(MODERATOR, item, "approve", version=version)
    assert Skill.everyone(BOB) == [] and row(item)["wants"] == "listing"


# --- the format of a package -----------------------------------------------------------------------------------

@pytest.mark.parametrize("value,problem", [
    (None, ""), ("", ""), (1, ""), ("1", ""), (2, "newer agent: it is of format 2"), ("12", "format 12"),
    (0, "is not a format number"), (True, "is not a format number"), ("one", "is not a format number"),
    (1.5, "is not a format number"), ([1], "is not a format number")])
def test_a_format_number(value, problem):
    assert problem in catalogue.format_problem(value) and bool(problem) == bool(catalogue.format_problem(value))


def test_a_package_from_a_newer_release_is_refused_with_that_as_the_only_reason():
    newer = [guard("web_search", format=2, tool="a tool, as that release writes one"),
             {"SKILL.md": skill_md("one", front="metadata:\n  iguide-format: \"2\"\n").encode()},
             {"AGENT.md": b"---\nname: my-reader\ndescription: Reads.\nformat: 2\nmax_steps: [1]\n---\nRead it.\n"}]
    for files in newer:
        checked = user_skills.check(files)
        assert [i["message"] for i in checked["issues"]] == [catalogue.format_problem(2)] and not checked["ok"]
    with pytest.raises(catalogue.Invalid, match="newer agent"):
        user_examples.create(ALICE, {"format": 2, "title": 5})


def test_every_kind_says_its_format():
    for files in (guard("web_search", format=1), guard("web_search", name="no-format"),
                  {"SKILL.md": skill_md("one", front="metadata:\n  iguide-format: 1\n").encode()},
                  {"AGENT.md": b"---\nname: my-reader\ndescription: Reads.\nformat: 1\n---\nRead it.\n"}):
        record = user_skills.create(ALICE, files)
        assert record["format"] == 1 and user_skills.view(record, ALICE)["format"] == 1
    assert user_examples.view(user_examples.get(ALICE, Workflow.make(ALICE)), ALICE)["format"] == 1


def test_what_a_newer_release_stored_is_shown_and_not_run():
    item = Skill.make(ALICE)                                          # and then the release was rolled back
    user_skills._write_def({**user_skills._read_def(item), "format": 2})
    assert user_skills.installed_roots(ALICE) == []
    assert "newer agent" in user_skills.view(user_skills.get(ALICE, item), ALICE)["problem"]


# --- one writer ------------------------------------------------------------------------------------------------

def test_one_thread_enters_twice_and_another_waits(tmp_path):
    locked, order, inside = catalogue.OneWriter(lambda: tmp_path / ".lock"), [], threading.Event()

    def twice():
        with locked():
            with locked():
                order.append("inner")
            inside.set()
            time.sleep(0.05)
            order.append("outer")

    def other():
        inside.wait(5)
        with locked():
            order.append("other")

    threads = [threading.Thread(target=run, daemon=True) for run in (twice, other)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert order == ["inner", "outer", "other"]
    with pytest.raises(RuntimeError), locked():
        raise RuntimeError
    with locked():                                                    # let go of, whatever happened inside
        order.append("again")
    assert order[-1] == "again"


# --- over HTTP --------------------------------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    """A client for a caller, without the sign-in, which test_user_skills.py and the gateway's tests hold."""
    import api.server as server

    def as_(user):
        monkeypatch.setattr(server, "_examples_caller", lambda: (user, None))
        return server.app.test_client()
    return as_


def test_the_routes_take_an_item_from_its_owner_to_everyone(client, kind):
    item = kind.make(ALICE)
    out = client(ALICE).post(f"/agent/catalogue/{item}/listing")
    assert out.status_code == 200 and out.get_json()["listing"]["asked"]["current"] is True
    assert client(BOB).get("/agent/catalogue/review").status_code == 404
    assert client(BOB).post(f"/agent/catalogue/{item}/listing").status_code == 404
    waiting, = client(MODERATOR).get("/agent/catalogue/review").get_json()["items"]
    full = client(MODERATOR).get(f"/agent/catalogue/{item}/review").get_json()
    assert waiting["id"] == item and full["item"]["version"] == waiting["version"]
    answer = f"/agent/catalogue/{item}/review"
    assert client(MODERATOR).post(answer, json={"action": "approve", "version": "f" * 16}).status_code == 409
    assert client(MODERATOR).post(answer, json={"action": "send_back", "version": waiting["version"]}).status_code == 400
    out = client(MODERATOR).post(answer, json={"action": "approve", "version": waiting["version"]})
    assert out.get_json() == {"items": [], "takenDown": []} and kind.everyone(BOB) == ["one"]
    assert client(BOB).post(f"/agent/catalogue/{item}/report", json={"reason": "Wrong."}).get_json()["reportedByMe"] is True
    assert client(BOB).post(f"/agent/catalogue/{item}/report", json=["x"]).status_code == 400
    out = client(ALICE).delete(f"/agent/catalogue/{item}/listing")
    assert out.get_json()["listing"] == {"listed": False, "current": False} and kind.everyone(BOB) == []


def test_a_refusal_carries_what_the_page_acts_on(client, monkeypatch):
    item = Skill.make(ALICE)
    out = client(None).post(f"/agent/catalogue/{item}/listing")
    assert (out.status_code, out.get_json()["reason"]) == (403, "skills_need_sign_in")
    monkeypatch.setattr(user_skills, "MAX_DESCRIPTION", 2)
    out = client(ALICE).post(f"/agent/catalogue/{item}/listing")
    assert out.status_code == 400 and out.get_json()["issues"][0]["level"] == "error"
    monkeypatch.setenv(access.RIGHTS["share"], str(access.NOBODY))
    out = client(ALICE).post(f"/agent/catalogue/{item}/listing")
    assert (out.status_code, out.get_json()["reason"]) == (403, "not_open_to_you")


def test_the_list_carries_the_owners_notices_until_they_are_read(client, kind):
    listed(ALICE, kind.make(ALICE))
    (notice,) = client(ALICE).get("/agent/skills").get_json()["notices"]
    assert notice["kind"] == "listed" and client(BOB).get("/agent/skills").get_json()["notices"] == []
    assert client(ALICE).post("/agent/skills/notices/read", json={"ids": [notice["id"]]}).get_json() == {"read": 1}
    assert client(ALICE).get("/agent/skills").get_json()["notices"] == []
    assert client(None).post("/agent/skills/notices/read", json={}).status_code == 403


def test_the_lists_say_who_moderates_and_how_much_waits(client):
    catalogue.ask(ALICE, Workflow.make(ALICE))
    out = client(MODERATOR).get("/agent/skills").get_json()
    assert out["canModerate"] is True and out["toReview"] == 1
    assert client(MODERATOR).get("/agent/examples").get_json()["canModerate"] is True
    out = client(BOB).get("/agent/skills").get_json()
    assert out["canModerate"] is False and "toReview" not in out
