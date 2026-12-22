"""A skill fetched from a GitHub repository (architecture stage 116).

Offline: GitHub is a fake behind ``skill_sources._http_get``, the one function that touches the
network, serving commits, repository metadata and tarballs built here. The rules under test:
- the address forms a user pastes are read, and anything that is not GitHub over HTTPS is refused;
- a fetch is pinned to one commit, and its source is recorded;
- a directory holding several skills is refused with their paths;
- a newer commit is offered, never applied, and installers keep their version;
- an unlicensed repository's skill can be used privately but not shared;
- archive members that are links, or that leave the directory, are skipped;
- redirects off GitHub's hosts are refused, and the rate limit says when it resets.
"""
from __future__ import annotations

import io
import json
import sys
import tarfile
import time
from pathlib import Path

import jwt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import api.server as server  # noqa: E402
from agent_runtime import catalogue, identity, skill_sources, user_skills  # noqa: E402
from rag_pipeline.tests.moderation import listed  # noqa: E402

SECRET = "s" * 64
COOKIE = "jwt-access-token-dev"
ALICE = "http://cilogon.org/serverE/users/137206"
BOB = "http://cilogon.org/serverE/users/999999"
SHA1 = "1" * 40
SHA2 = "2" * 40

FLOOD = """---
name: flood-depth
description: Estimates flood depth from a DEM. Use for inundation questions.
---
Steps v{n}.
"""


def tarball(files, top="acme-skills-abc1234"):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for path, content in files.items():
            if content is None:   # a symlink pointing out of the tree
                info = tarfile.TarInfo(f"{top}/{path}")
                info.type = tarfile.SYMTYPE
                info.linkname = "../../etc/passwd"
                tar.addfile(info)
                continue
            data = content.encode() if isinstance(content, str) else content
            info = tarfile.TarInfo(f"{top}/{path}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class FakeGitHub:
    def __init__(self):
        self.head = SHA1
        self.trees = {SHA1: {"skills/flood-depth/SKILL.md": FLOOD.format(n=1),
                             "skills/flood-depth/scripts/run.py": "print(1)\n",
                             "skills/other/SKILL.md": FLOOD.format(n=1).replace("flood-depth", "other"),
                             ".agents/skills/hidden-one/SKILL.md": FLOOD.format(n=1).replace("flood-depth", "hidden-one"),
                             "README.md": "repo"}}
        self.license = "MIT"
        self.calls = []

    def __call__(self, url, *, stream=False, max_bytes=None):
        self.calls.append(url)
        path = url.replace("https://api.github.com", "")
        if path.startswith("/repos/acme/skills/commits/"):
            ref = path.rsplit("/", 1)[1]
            if ref in ("HEAD", "main"):
                return 200, {}, json.dumps({"sha": self.head}).encode()
            return 422, {}, b"{}"
        if path == "/repos/acme/skills":
            lic = {"spdx_id": self.license} if self.license else None
            return 200, {}, json.dumps({"license": lic}).encode()
        if path.startswith("/repos/acme/skills/tarball/"):
            sha = path.rsplit("/", 1)[1]
            return 200, {}, tarball(self.trees[sha])
        return 404, {}, b"{}"


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_NAME", COOKIE)
    for var in ("DEMO_MODE", "AGENT_CHAT_API_KEY", "AGENT_TOKEN_STRICT", "AGENT_TOKEN_VERIFY",
                "AGENT_MIN_ROLE", "AGENT_GITHUB_TOKEN", "AGENT_SKILLS_GITHUB_MAX_MB"):
        monkeypatch.delenv(var, raising=False)
    skill_sources._CACHE.clear()


@pytest.fixture
def github(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(skill_sources, "_http_get", fake)
    return fake


def client_as(user_id=None, role=4):
    client = server.app.test_client()
    if user_id:
        token = jwt.encode({"id": user_id, "role": role, "exp": int(time.time()) + 3600},
                           SECRET, algorithm="HS256")
        client.set_cookie(COOKIE, token, domain="localhost")
    return client


# --- reading the address --------------------------------------------------------------------

@pytest.mark.parametrize("url,path,ref,want", [
    ("acme/skills", "", "", ("acme", "skills", "", "")),
    ("https://github.com/acme/skills", "", "", ("acme", "skills", "", "")),
    ("github.com/acme/skills.git", "", "", ("acme", "skills", "", "")),
    ("https://github.com/acme/skills/tree/main/skills/flood-depth", "", "", ("acme", "skills", "skills/flood-depth", "main")),
    ("https://github.com/acme/skills/blob/v1.2/skills/flood-depth/SKILL.md", "", "", ("acme", "skills", "skills/flood-depth", "v1.2")),
    ("https://github.com/acme/skills/tree/main/x", "skills/y", "feature/a", ("acme", "skills", "skills/y", "feature/a")),
])
def test_the_address_forms_a_user_pastes(url, path, ref, want):
    r = skill_sources.parse_repo(url, path=path, ref=ref)
    assert (r.owner, r.repo, r.path, r.ref) == want


@pytest.mark.parametrize("url,path", [
    ("https://gitlab.com/acme/skills", ""), ("http://github.com/acme/skills", ""),
    ("https://github.com/acme", ""), ("acme/skills", "skills/../../etc"), ("", ""),
    ("https://github.com.evil.example/acme/skills", ""),
])
def test_anything_but_a_github_repository_is_refused(url, path):
    with pytest.raises(skill_sources.SourceError):
        skill_sources.parse_repo(url, path=path)


# --- fetching -------------------------------------------------------------------------------

def test_preview_lists_the_skills_at_a_directory_with_their_checks(github):
    p = skill_sources.preview(skill_sources.parse_repo("acme/skills", path="skills"))
    assert p["commit"] == SHA1 and p["license"] == "MIT"
    assert [(r["path"], r["name"], r["ok"]) for r in p["skills"]] == [
        ("skills/flood-depth", "flood-depth", True), ("skills/other", "other", True)]


def test_a_hidden_directory_the_user_names_is_read(github):
    p = skill_sources.preview(skill_sources.parse_repo("acme/skills", path=".agents/skills"))
    assert [r["name"] for r in p["skills"]] == ["hidden-one"]


def test_a_directory_with_several_skills_is_refused_with_their_paths(github):
    with pytest.raises(skill_sources.SourceError, match="skills/flood-depth, skills/other"):
        skill_sources.fetch_skill(skill_sources.parse_repo("acme/skills", path="skills"))


def test_a_fetch_is_pinned_to_its_commit_and_records_its_source(github):
    u = identity.User(id=ALICE, role=4)
    record = user_skills.create_from_github(u, "https://github.com/acme/skills/tree/main/skills/flood-depth")
    src = record["source"]
    assert src["kind"] == "github" and src["repo"] == "acme/skills" and src["commit"] == SHA1
    assert src["path"] == "skills/flood-depth" and src["ref"] == "main" and src["license"] == "MIT"
    assert SHA1 in src["url"]
    assert sorted(f["path"] for f in record["files"]) == ["SKILL.md", "scripts/run.py"]


def test_links_and_escaping_members_in_the_archive_are_skipped(github):
    github.trees[SHA1]["skills/flood-depth/evil-link"] = None
    github.trees[SHA1]["skills/flood-depth/../../outside.txt"] = "x"
    github.trees[SHA1]["skills/flood-depth/.env"] = "SECRET=1"
    record = user_skills.create_from_github(identity.User(id=ALICE, role=4), "acme/skills",
                                            path="skills/flood-depth")
    assert sorted(f["path"] for f in record["files"]) == ["SKILL.md", "scripts/run.py"]


def test_an_unknown_ref_and_a_missing_skill_name_the_problem(github):
    with pytest.raises(skill_sources.NotFound, match="branch, tag or commit"):
        skill_sources.fetch_skill(skill_sources.parse_repo("acme/skills", path="skills/flood-depth", ref="nope"))
    with pytest.raises(skill_sources.NotFound, match="no SKILL.md"):
        skill_sources.fetch_skill(skill_sources.parse_repo("acme/skills", path="docs"))


def test_a_preview_and_the_import_after_it_download_once(github):
    repo = skill_sources.parse_repo("acme/skills", path="skills/flood-depth")
    skill_sources.preview(repo)
    skill_sources.fetch_skill(repo)
    assert sum("/tarball/" in c for c in github.calls) == 1


# --- updates and installers -----------------------------------------------------------------

def test_a_newer_commit_is_offered_never_applied_and_installers_keep_theirs(github):
    alice = identity.User(id=ALICE, role=4)
    bob = identity.User(id=BOB, role=4)
    record = user_skills.create_from_github(alice, "acme/skills", path="skills/flood-depth")
    listed(alice, record["id"])
    user_skills.install(bob, record["id"])
    assert user_skills.github_check(alice, record["id"])["changed"] is False

    github.trees[SHA2] = {**github.trees[SHA1], "skills/flood-depth/SKILL.md": FLOOD.format(n=2)}
    github.head = SHA2
    check = user_skills.github_check(alice, record["id"])
    assert check["changed"] is True and check["latest"] == SHA2
    assert user_skills.get(alice, record["id"])["version"] == record["version"], "a check changes nothing"

    updated = user_skills.github_update(alice, record["id"])
    assert updated["source"]["commit"] == SHA2 and updated["version"] != record["version"]
    assert user_skills.installed_roots(bob)[0].name == record["version"], "Bob keeps what he installed"
    assert user_skills.installed_roots(alice)[0].name == updated["version"]


def test_a_skill_fetched_at_a_fixed_commit_has_nothing_newer(github):
    record = user_skills.create_from_github(identity.User(id=ALICE, role=4), "acme/skills",
                                            path="skills/flood-depth", ref=SHA1)
    github.head = SHA2
    check = user_skills.github_check(identity.User(id=ALICE, role=4), record["id"])
    assert check["changed"] is False and "fixed commit" in check["note"]


# --- licences -------------------------------------------------------------------------------

def test_an_unlicensed_repositorys_skill_is_private_only(github):
    github.license = ""
    alice = identity.User(id=ALICE, role=4)
    record = user_skills.create_from_github(alice, "acme/skills", path="skills/flood-depth")
    with pytest.raises(user_skills.Invalid, match="no licence"):
        user_skills.share(alice, record["id"])
    with pytest.raises(user_skills.Invalid, match="no licence"):
        catalogue.ask(alice, record["id"])
    assert user_skills.installed_roots(alice), "it still works for its owner"


def test_a_skill_that_names_its_own_licence_can_be_shared(github):
    github.license = ""
    github.trees[SHA1]["skills/flood-depth/SKILL.md"] = FLOOD.format(n=1).replace(
        "description:", "license: CC-BY-4.0\ndescription:")
    alice = identity.User(id=ALICE, role=4)
    record = user_skills.create_from_github(alice, "acme/skills", path="skills/flood-depth")
    assert user_skills.share(alice, record["id"])


# --- the network edge -----------------------------------------------------------------------

class _Resp:
    def __init__(self, status, headers=None, body=b""):
        self.status_code, self.headers, self.content = status, headers or {}, body

    def close(self):
        pass

    def iter_content(self, chunk_size=1):
        yield self.content


def test_a_redirect_off_githubs_hosts_is_refused(monkeypatch):
    import requests

    monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp(302, {"location": "https://evil.example/x"}))
    with pytest.raises(skill_sources.Unavailable, match="evil.example"):
        skill_sources._http_get("https://api.github.com/repos/acme/skills/tarball/" + SHA1)


def test_the_rate_limit_says_when_it_resets(monkeypatch):
    import requests

    monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp(
        403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1796000000"}))
    with pytest.raises(skill_sources.Unavailable, match=r"resets at \d\d:\d\d UTC"):
        skill_sources._http_get("https://api.github.com/repos/acme/skills")


def test_an_archive_over_the_cap_is_refused(monkeypatch):
    import requests

    monkeypatch.setenv("AGENT_SKILLS_GITHUB_MAX_MB", "1")
    monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp(200, {"content-length": str(5 * 1024 * 1024)}))
    with pytest.raises(skill_sources.SourceError, match="larger than 1 MB"):
        skill_sources._http_get("https://api.github.com/repos/acme/skills/tarball/x", stream=True)


def test_the_token_is_sent_to_the_api_host_only(monkeypatch):
    monkeypatch.setenv("AGENT_GITHUB_TOKEN", "t0ken")
    assert skill_sources._headers("api.github.com")["Authorization"] == "Bearer t0ken"
    assert "Authorization" not in skill_sources._headers("codeload.github.com")


# --- the routes -----------------------------------------------------------------------------

def test_the_routes_preview_import_check_and_update(github):
    alice = client_as(ALICE)
    p = alice.post("/agent/skills/github/preview", json={"url": "acme/skills", "path": "skills"})
    assert p.status_code == 200 and len(p.get_json()["skills"]) == 2
    res = alice.post("/agent/skills/github", json={"url": "acme/skills", "path": "skills/flood-depth"})
    assert res.status_code == 201, res.get_json()
    skill = res.get_json()
    assert skill["source"]["commit"] == SHA1 and skill["source"]["kind"] == "github"
    assert alice.post(f"/agent/skills/{skill['id']}/github/check").get_json()["changed"] is False
    assert client_as(BOB).post(f"/agent/skills/{skill['id']}/github/check").status_code == 404
    several = alice.post("/agent/skills/github", json={"url": "acme/skills", "path": "skills"})
    assert several.status_code == 400 and "choose one" in several.get_json()["error"]
    bad = alice.post("/agent/skills/github", json={"url": "https://gitlab.com/a/b"})
    assert bad.status_code == 400 and bad.get_json()["reason"] == "github"


APACHE = "                                 Apache License\n                           Version 2.0, January 2004\n"
PROPRIETARY = "© 2025 Acme. All rights reserved. Use is limited to the Acme service.\n"


def test_a_skill_s_own_licence_file_is_read_when_the_repository_has_none(github):
    """Stage 257: anthropics/skills has no licence at its top and one LICENSE.txt per skill; the
    preview's licence was empty for every skill, and a fetched copy stayed private."""
    github.license = ""
    github.trees[SHA1]["skills/flood-depth/LICENSE.txt"] = APACHE
    p = skill_sources.preview(skill_sources.parse_repo("acme/skills", path="skills"))
    rows = {r["name"]: r for r in p["skills"]}
    assert rows["flood-depth"]["license"] == "Apache-2.0" and rows["flood-depth"]["shareable"]
    assert rows["flood-depth"]["license_file"] == "LICENSE.txt"
    assert rows["other"]["license"] == "" and not rows["other"]["shareable"]
    alice = identity.User(id=ALICE, role=4)
    record = user_skills.create_from_github(alice, "acme/skills", path="skills/flood-depth")
    assert record["source"]["license"] == "Apache-2.0"
    assert user_skills.share(alice, record["id"])


def test_a_licence_that_is_not_open_keeps_the_copy_private(github):
    """Words in the front matter and an unrecognised licence file used to make a copy shareable;
    the document skills of anthropics/skills say "Proprietary. LICENSE.txt has complete terms"."""
    github.license = ""
    github.trees[SHA1]["skills/flood-depth/LICENSE.txt"] = PROPRIETARY
    github.trees[SHA1]["skills/flood-depth/SKILL.md"] = FLOOD.format(n=1).replace(
        "description:", "license: Proprietary. LICENSE.txt has complete terms\ndescription:")
    p = skill_sources.preview(skill_sources.parse_repo("acme/skills", path="skills/flood-depth"))
    assert not p["skills"][0]["shareable"] and p["skills"][0]["license_file"] == "LICENSE.txt"
    alice = identity.User(id=ALICE, role=4)
    record = user_skills.create_from_github(alice, "acme/skills", path="skills/flood-depth")
    assert record["source"]["license"] == ""
    with pytest.raises(user_skills.Invalid, match="no licence"):
        user_skills.share(alice, record["id"])
    github.license = "NOASSERTION"
    bob = identity.User(id=BOB, role=4)
    record = user_skills.create_from_github(bob, "acme/skills", path="skills/flood-depth")
    with pytest.raises(user_skills.Invalid, match="no licence"):
        user_skills.share(bob, record["id"])
