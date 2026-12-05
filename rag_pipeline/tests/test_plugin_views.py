"""A user's plugin can carry a view: a page of its author's, for the map UI to show in a
sandboxed frame (architecture stage 139).

What is held here is the server's half: the declaration is checked so the install card tells the
truth, the page is served as JSON and never as a document, to its author at any version and to
anyone else only at a version a moderator reviewed (stage 297), and create mode can start, check
and submit one. What the
frame blocks is the browser's to show and is measured there (the stage's entry); what one message
from the frame may do is `npm run check:views`.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from agent_runtime import create_mode, identity, sandboxed_plugins as sp, user_skills

ALICE = identity.User(id="http://cilogon.org/serverE/users/137206", role=4)
BOB = identity.User(id="http://cilogon.org/serverE/users/999999", role=4)
MOD = identity.User(id="http://cilogon.org/serverE/users/111111", role=1)
PAGE = b"<!doctype html><body><table id=t></table><script>iguide.call('files.list')</script>"
SESSION = "conv::codeexec"


def package(view=None, page=PAGE, **manifest):
    m = {"name": "csv-editor", "description": "Shows a CSV as a table and saves an edited copy.",
         "license": "MIT", "view": {"title": "CSV editor", "capabilities": ["files.read", "files.save"]}}
    if view is not None:
        m["view"] = view
    m.update(manifest)
    files = {"plugin.json": json.dumps(m).encode()}
    if page is not None:
        files["view.html"] = page
    return files


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    (tmp_path / "work").mkdir()

    def never(*a, **k):
        raise AssertionError("a view is a page the host does not run: the sandbox must not be asked")

    monkeypatch.setattr(sp, "_executor", never)
    create_mode._LAST_FAILURE.clear()


def errors(files):
    return [i["message"] for i in sp.check(files)["issues"] if i["level"] == "error"]


# --- the declaration ----------------------------------------------------------------------------

def test_a_package_may_be_only_a_view():
    checked = sp.check(package())
    assert checked["ok"] and checked["issues"] == []
    assert checked["view"] == {"title": "CSV editor", "entry": "view.html",
                               "capabilities": ["files.read", "files.save"]}
    assert checked["tool"] is None and checked["runs_code"] is False


def test_a_package_with_nothing_in_it_is_still_refused():
    assert "needs a tool object" in errors({"plugin.json": json.dumps(
        {"name": "empty", "description": "Nothing."}).encode()})[0]


@pytest.mark.parametrize("view,page,needle", [
    ("a page", PAGE, "view must be an object"),
    ({"title": "", "capabilities": []}, PAGE, "title needs 1 to 60"),
    ({"title": "T", "entry": "other.html"}, PAGE, "'other.html' is not in the plugin"),
    ({"title": "T", "entry": "view.js"}, PAGE, "one .html file"),
    ({"title": "T"}, None, "'view.html' is not in the plugin"),
    ({"title": "T", "capabilities": ["files.read", "page.cookies"]}, PAGE, "unknown view capabilities: page.cookies"),
    ({"title": "T", "capabilities": "files.read"}, PAGE, "must be a list of names"),
    ({"title": "T"}, b"x" * (sp.MAX_VIEW_BYTES + 1), f"at most {sp.MAX_VIEW_BYTES // 1024} KB"),
])
def test_a_bad_declaration_names_what_is_wrong(view, page, needle):
    assert any(needle in e for e in errors(package(view=view, page=page))), errors(package(view=view, page=page))


@pytest.mark.parametrize("tag", [
    '<script src="https://cdn.example.org/lib.js"></script>',
    "<img src=//example.org/pixel.png>",
    '<link rel="stylesheet" href="http://example.org/a.css">',
    '<iframe src="https://example.org/"></iframe>',
])
def test_a_page_that_loads_something_from_an_address_is_refused(tag):
    found = errors(package(page=PAGE + tag.encode()))
    assert found and "one self-contained file" in found[0]


def test_inline_script_data_images_and_a_link_to_click_are_fine():
    page = PAGE + b'<img src="data:image/png;base64,AAAA"><a href="https://example.org">docs</a><style>b{}</style>'
    assert sp.check(package(page=page))["ok"]


def test_a_view_with_no_capability_is_kept_with_a_warning():
    checked = sp.check(package(view={"title": "Notes"}))
    assert checked["ok"] and "declares no capability" in checked["issues"][0]["message"]


def test_a_view_beside_a_tool_keeps_the_tools_rules():
    files = package(tool={"name": "csv_rows", "description": "Counts rows.", "parameters": {}})
    found = errors(files)
    assert any("entry file 'tool.py' is not in the plugin" in e for e in found)
    assert any("tests.json" in e for e in found)


def test_the_installed_versions_own_manifest_says_what_its_page_may_do():
    found = sp.view_of(package(view={"title": "T", "capabilities": ["files.read", "nope", "files.read"]}))
    assert found["capabilities"] == ["files.read"] and found["html"] == PAGE.decode()
    assert sp.view_of({"plugin.json": b'{"name": "x"}'}) is None
    assert sp.view_of(package(page=None)) is None


# --- the store ----------------------------------------------------------------------------------

def test_a_view_is_kept_ungraded_and_its_card_says_what_installing_allows():
    record = user_skills.create(ALICE, package())
    assert record["verification"]["view_only"] is True and record["verification"]["grade"] == 3
    card = user_skills.view(record, ALICE, full=True)
    assert card["view"] == {"title": "CSV editor", "entry": "view.html", "capabilities": [
        {"id": "files.read", "allows": sp.VIEW_CAPABILITIES["files.read"]},
        {"id": "files.save", "allows": sp.VIEW_CAPABILITIES["files.save"]}], "reviewed": False}
    assert card["viewSource"] == PAGE.decode(), "the card shows the page that will run"


def test_only_its_author_is_given_the_page_and_before_installing_it_is_a_preview():
    """Stage 167 (decided 2026-12-02): the author may look at an uninstalled draft's page, marked
    a preview, before installing it. Nobody else sees it, installed or not."""
    record = user_skills.create(ALICE, package(), install=False, draft=True)
    preview = user_skills.view_page(ALICE, record["id"])
    assert preview["preview"] is True and preview["version"] == record["version"]
    assert preview["html"] == PAGE.decode() and preview["capabilities"] == ["files.read", "files.save"]
    user_skills.install(ALICE, record["id"])
    page = user_skills.view_page(ALICE, record["id"])
    assert page["preview"] is False
    assert page["html"] == PAGE.decode() and page["capabilities"] == ["files.read", "files.save"]
    assert page["title"] == "CSV editor" and page["version"] == record["version"]
    with pytest.raises(user_skills.NotFound):
        user_skills.view_page(BOB, record["id"])
    with pytest.raises(user_skills.SignInRequired):
        user_skills.view_page(None, record["id"])


def test_the_page_and_what_it_may_do_come_from_the_same_installed_version():
    """The capabilities are read from the manifest of the version being served, never from the
    record's latest: a page must not be paired with another version's permissions."""
    record = user_skills.create(ALICE, package())
    first = record["version"]
    newer = package(page=PAGE + b"<p>v2</p>", view={"title": "CSV editor", "capabilities": ["files.read"]})
    # The author's own edit moves their own install (user_skills.update), so they get the pair
    # they just wrote.
    user_skills.update(ALICE, record["id"], newer)
    page = user_skills.view_page(ALICE, record["id"])
    assert "v2" in page["html"] and page["capabilities"] == ["files.read"] and page["version"] != first
    # Pinned back to the first version, they get that version's page with that version's list.
    entries = user_skills._installs(ALICE.id)
    entries[0]["version"] = first
    user_skills._save_installs(ALICE.id, entries)
    try:
        page = user_skills.view_page(ALICE, record["id"])
    except user_skills.NotFound:
        return          # the first version was pruned once nobody had it installed: nothing to serve
    assert "v2" not in page["html"] and page["capabilities"] == ["files.read", "files.save"]


def test_a_plugin_with_a_view_can_be_shared_and_listed_with_its_view_held():
    """Stage 297. Before, sharing or listing one was refused outright, so a view could never reach
    anyone but its author. A view-only plugin runs no code to test, so its grade 3 does not stop
    the listing: the moderator's review is its check."""
    record = user_skills.create(ALICE, package())
    token = user_skills.share(ALICE, record["id"])
    assert user_skills.set_public(ALICE, record["id"], True)["public"] is True
    user_skills.open_shared(BOB, token)
    user_skills.install(BOB, record["id"])
    # Installed, but its version is not reviewed: the page does not open in Bob's browser.
    with pytest.raises(user_skills.NotFound, match="moderator reviewed"):
        user_skills.view_page(BOB, record["id"])
    seen = user_skills.view(user_skills._read_def(record["id"]), BOB)["view"]
    assert seen["held"] is True and seen["reviewed"] is False and seen["reviewable"] is False
    # The author's own page is never held.
    assert user_skills.view_page(ALICE, record["id"])["html"] == PAGE.decode()
    assert "held" not in user_skills.view(user_skills._read_def(record["id"]), ALICE)["view"]


def test_a_moderator_reviews_the_view_and_then_it_opens_for_installers():
    record = user_skills.create(ALICE, package())
    user_skills.set_public(ALICE, record["id"], True)
    user_skills.install(BOB, record["id"])
    # The moderator opens the latest version to review it, without installing it.
    seen = user_skills.view(user_skills._read_def(record["id"]), MOD)["view"]
    assert seen["reviewable"] is True
    page = user_skills.view_page(MOD, record["id"])
    assert page["review"] is True and page["html"] == PAGE.decode()
    user_skills.set_verified(MOD, record["id"], True)
    page = user_skills.view_page(BOB, record["id"])
    assert page["html"] == PAGE.decode() and page["review"] is False
    # An edit is a new version: the badge goes, but Bob keeps the reviewed version he installed.
    user_skills.update(ALICE, record["id"], package(page=PAGE + b"<p>v2</p>"))
    assert "v2" not in user_skills.view_page(BOB, record["id"])["html"]
    # Updating moves him to the unreviewed version, and the view is held again.
    user_skills.install(BOB, record["id"])
    with pytest.raises(user_skills.NotFound, match="moderator reviewed"):
        user_skills.view_page(BOB, record["id"])


def test_removing_the_badge_or_a_takedown_withdraws_the_review():
    record = user_skills.create(ALICE, package())
    user_skills.set_public(ALICE, record["id"], True)
    user_skills.install(BOB, record["id"])
    user_skills.set_verified(MOD, record["id"], True)
    assert user_skills.view_page(BOB, record["id"])
    user_skills.set_verified(MOD, record["id"], False)
    with pytest.raises(user_skills.NotFound):
        user_skills.view_page(BOB, record["id"])
    user_skills.set_verified(MOD, record["id"], True)
    user_skills.set_taken_down(MOD, record["id"], True)
    user_skills.set_taken_down(MOD, record["id"], False)
    assert not user_skills._read_def(record["id"]).get("view_reviewed"), "a restore is not a review"
    with pytest.raises(user_skills.NotFound):
        user_skills.view_page(BOB, record["id"])


def test_nobody_else_opens_an_unlisted_view_and_a_moderator_only_a_listed_one():
    record = user_skills.create(ALICE, package())
    for who in (BOB, MOD):
        with pytest.raises(user_skills.NotFound):
            user_skills.view_page(who, record["id"])
    token = user_skills.share(ALICE, record["id"])
    user_skills.open_shared(MOD, token)
    with pytest.raises(user_skills.NotFound):
        user_skills.view_page(MOD, record["id"])        # reached by a link is not listed


def test_a_plugin_without_a_view_has_no_page():
    md = "---\nname: notes\ndescription: Notes to read.\n---\n\nRead these.\n"
    record = user_skills.create(ALICE, user_skills.files_from_skill_md(md))
    with pytest.raises(user_skills.NotFound, match="has no view"):
        user_skills.view_page(ALICE, record["id"])


# --- the route ----------------------------------------------------------------------------------

def test_the_page_is_served_as_json_and_never_as_a_document():
    """Served as HTML it would have an address on this origin, where it would run signed in."""
    from flask import Flask

    from api.skill_routes import make_blueprint

    record = user_skills.create(ALICE, package())
    app = Flask(__name__)
    caller = {"user": ALICE}
    app.register_blueprint(make_blueprint(lambda: (caller["user"], None)))
    client = app.test_client()
    res = client.get(f"/agent/skills/{record['id']}/view")
    assert res.status_code == 200 and res.mimetype == "application/json"
    assert res.get_json()["html"] == PAGE.decode()
    caller["user"] = BOB
    assert client.get(f"/agent/skills/{record['id']}/view").status_code == 404
    # The file route, which serves a skill's files to read, does not hand a page out as HTML either.
    caller["user"] = ALICE
    raw = client.get(f"/agent/skills/{record['id']}/files/view.html")
    assert raw.mimetype != "text/html", raw.mimetype


# --- create mode --------------------------------------------------------------------------------

def tools():
    return {t.name: t for t in create_mode.make_create_tools(SESSION)}


def call(t, **kw):
    return json.loads(t.invoke(kw))


def test_the_shipped_view_template_passes_the_hosts_checks():
    checked = sp.check(create_mode.template_files("view"))
    assert checked["ok"] and checked["issues"] == [] and checked["runs_code"] is False
    page = create_mode.template_files("view")["view.html"].decode()
    # It uses each capability it declares, and none it does not.
    used = set(re.findall(r"iguide\.call\('([a-z.]+)'", page))
    assert used == {"files.list", "files.read", "files.save", "composer.stage"}


def test_create_mode_starts_checks_and_submits_a_view_without_running_anything():
    t = tools()
    token = identity.set_user(ALICE)
    try:
        started = call(t["plugin_draft_start"], template="view")
        assert started["ok"] and started["draft_files"] == ["plugin.json", "view.html"]
        assert call(t["plugin_draft_submit"])["ok"] is False, "the unchanged template is not submitted"
        files = package()
        for path, content in files.items():
            assert call(t["plugin_draft_write"], path=path, content=content.decode())["ok"]
        tested = call(t["plugin_draft_test"])
        assert tested["ok"] and tested["kind"] == "view" and "no test and no grade" in tested["note"]
        assert "has not been opened yet" in tested["next"]
        submitted = call(t["plugin_draft_submit"])
        assert submitted["ok"], submitted
    finally:
        identity.reset_user(token)
    record = user_skills.get(ALICE, submitted["submitted"])
    assert record["draft"] is True and record["view"]["title"] == "CSV editor"
    assert user_skills.installed_plugins(ALICE) == [], "a draft is not active until its owner installs it"


def test_a_draft_view_that_asks_for_too_much_is_told_which_capability():
    t = tools()
    call(t["plugin_draft_start"], template="view")
    bad = package(view={"title": "T", "capabilities": ["files.read", "tool.run"]})
    call(t["plugin_draft_write"], path="plugin.json", content=bad["plugin.json"].decode())
    out = call(t["plugin_draft_test"])
    assert out["ok"] is False and any("unknown view capabilities: tool.run" in i["message"] for i in out["issues"])


def test_the_guide_states_what_the_host_and_the_page_enforce():
    """Prose about code: these are the facts that would go stale silently."""
    guide = create_mode.guide_text("views")
    assert f"At most {sp.MAX_VIEW_BYTES // 1024} KB" in guide
    for capability in sp.VIEW_CAPABILITIES:
        assert f"`{capability}`" in guide
    bridge = (Path(__file__).resolve().parents[2] / "map-ui-prototype/src/plugins/views/bridge.ts").read_text("utf-8")
    listed = re.search(r"export const CAPABILITIES = \[(.*?)\]", bridge).group(1)
    assert sorted(re.findall(r"'([a-z.]+)'", listed)) == sorted(sp.VIEW_CAPABILITIES), \
        "the page's list of capabilities and the server's are one list"
    megabytes = int(re.search(r"MAX_FILE_BYTES = (\d+) \* 1024 \* 1024", bridge).group(1))
    assert f"at most {megabytes} MB" in guide
    extensions = re.findall(r"'([a-z]+)'", re.search(r"SAVE_EXTENSIONS = \[(.*?)\]", bridge).group(1))
    assert all(f"`.{e}`" in guide for e in extensions)


# --- fixing a tool the user already installed ----------------------------------------------------

def test_a_version_the_owner_did_not_write_waits_for_their_update():
    record = user_skills.create(ALICE, package())
    first = record["version"]
    fixed = package(page=PAGE + b"<p>fixed</p>")
    user_skills.update(ALICE, record["id"], fixed, keep_own_install=True)
    card = user_skills.view(user_skills.get(ALICE, record["id"]), ALICE, full=True)
    assert card["installedVersion"] == first and card["updateAvailable"] is True
    assert "fixed" in card["viewSource"], "the card shows the new version, to read before updating"
    assert "fixed" not in user_skills.view_page(ALICE, record["id"])["html"], "the frame still runs the old one"
    user_skills.install(ALICE, record["id"])                       # the Update button
    assert "fixed" in user_skills.view_page(ALICE, record["id"])["html"]


def test_create_modes_fix_to_an_installed_tool_is_a_new_version_the_user_updates_to():
    t = tools()
    token = identity.set_user(ALICE)
    try:
        for path, content in package().items():
            call(t["plugin_draft_write"], path=path, content=content.decode())
        submitted = call(t["plugin_draft_submit"])
        user_skills.install(ALICE, submitted["submitted"])           # the user read it and installed it
        first = user_skills.get(ALICE, submitted["submitted"])["version"]
        # A later conversation: nothing in its draft, so it starts from the user's own tool.
        later = {x.name: x for x in create_mode.make_create_tools("another::codeexec")}
        started = call(later["plugin_draft_start"], existing="csv-editor")
        assert started["ok"] and started["draft_files"] == ["plugin.json", "view.html"]
        assert started["files"]["view.html"] == PAGE.decode() and "new version" in started["next"]
        unknown = call(later["plugin_draft_start"], existing="no-such-tool", replace=True)
        assert unknown["ok"] is False and "csv-editor" in unknown["error"]
        call(later["plugin_draft_write"], path="view.html", content=PAGE.decode() + "<p>fixed</p>")
        again = call(later["plugin_draft_submit"])
        assert again["ok"] and again.get("new_version_of_installed") is True, again
        assert again["submitted"] == submitted["submitted"]
        assert "UNCHANGED until they press Update" in again["next"]
        assert call(later["plugin_draft_submit"])["unchanged"] is True
    finally:
        identity.reset_user(token)
    assert len(user_skills.list_for(ALICE)["mine"]) == 1, "one tool, not a renamed second one"
    assert user_skills._install_of(ALICE.id, submitted["submitted"])["version"] == first
    assert "fixed" not in user_skills.view_page(ALICE, submitted["submitted"])["html"]


def test_starting_a_view_shows_its_page_and_the_views_guide():
    out = call(tools()["plugin_draft_start"], template="view")
    assert "iguide.call('files.list')" in out["files"]["view.html"]
    assert "iguide.call" in out["guide"] and "never defines" in out["next"]
