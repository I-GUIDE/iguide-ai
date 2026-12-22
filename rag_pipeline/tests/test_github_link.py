"""Each admin's own GitHub account for admin mode's pull requests (architecture stage 207).

Asked 2026-12-04: "Can each admin use their own github credential to manage the assets and author
their pull requests?" Every pull request admin mode opened had been pushed and opened with one shared
token. Under test: linking is off unless a GitHub App is configured; the return from GitHub is
finished by the caller who started it and no one else; the tokens are sealed at rest and never
shown; a run out access token is refreshed, once, with the rotated refresh token kept; a connected
admin's change is committed as them, with the agent as co-author, and pushed and opened with their
own token rather than the shared one. GitHub itself is faked at the three calls the module makes.
"""
from __future__ import annotations

import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.fernet import Fernet

from agent_runtime import admin_run as ar
from agent_runtime import github_link as gl

from .test_admin_run import PLUGIN, engine_writing, git, source  # noqa: F401 - the fixture

RETURN = "https://agent.example.org/?admin=1"


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body, self.text = status, body or {}, json.dumps(body or {})

    def json(self):
        return self._body


@pytest.fixture
def github(tmp_path, monkeypatch):
    """A configured App, an empty link store, and a fake GitHub that issues numbered tokens."""
    monkeypatch.setenv(gl.CLIENT_ID_ENV, "Iv1.client")
    monkeypatch.setenv(gl.CLIENT_SECRET_ENV, "app-secret")
    monkeypatch.setenv(gl.KEY_ENV, Fernet.generate_key().decode())
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    fake = {"posts": [], "deletes": [], "issued": 0, "refuse": False, "login": "ada", "id": 4242}

    def post(url, headers=None, data=None, **kw):
        fake["posts"].append(dict(data or {}))
        if fake["refuse"]:
            return Resp(200, {"error": "bad_refresh_token", "error_description": "The refresh token is invalid."})
        fake["issued"] += 1
        n = fake["issued"]
        return Resp(200, {"access_token": f"ghu_access_{n}", "expires_in": 28800,
                          "refresh_token": f"ghr_refresh_{n}", "refresh_token_expires_in": 15897600})

    def get(url, headers=None, **kw):
        assert url == "https://api.github.com/user"
        return Resp(200, {"login": fake["login"], "id": fake["id"], "name": "Ada L."})

    def delete(url, **kw):
        fake["deletes"].append((url, kw))
        return Resp(204)

    monkeypatch.setattr(gl, "_post", post)
    monkeypatch.setattr(gl, "_get", get)
    monkeypatch.setattr(gl, "_delete", delete)
    return fake


def _state(url):
    return parse_qs(urlsplit(url).query)["state"][0]


def _link(owner="admin-1"):
    return gl.finish(owner, "the-code", _state(gl.start(owner, RETURN)))


# --- off unless configured --------------------------------------------------------------------


def test_without_an_app_linking_is_off_and_says_what_is_missing(monkeypatch):
    for name in (gl.CLIENT_ID_ENV, gl.CLIENT_SECRET_ENV, gl.KEY_ENV):
        monkeypatch.delenv(name, raising=False)
    got = gl.status("admin-1")
    assert got["available"] is False and got["linked"] is False
    assert gl.CLIENT_ID_ENV in got["reason"] and gl.KEY_ENV in got["reason"]
    with pytest.raises(gl.GitHubLinkError, match="GitHub App"):
        gl.start("admin-1", RETURN)
    assert gl.token_for("admin-1") is None and gl.identity("admin-1") is None


def test_a_key_that_is_not_a_fernet_key_is_named(github, monkeypatch):
    monkeypatch.setenv(gl.KEY_ENV, "not-a-key")
    assert "not a valid key" in gl.status("admin-1")["reason"]


def test_without_a_link_the_shared_token_still_opens(monkeypatch, github):
    monkeypatch.delenv(ar.TOKEN_ENV, raising=False)
    assert ar.can_open("admin-1") is False
    monkeypatch.setenv(ar.TOKEN_ENV, "ghp_shared")
    assert ar.can_open("admin-1") is True and ar._opening_token("admin-1") == "ghp_shared"


# --- linking ------------------------------------------------------------------------------------


def test_linking_keeps_the_account_sealed_and_shows_no_token(github, tmp_path):
    url = gl.start("admin-1", RETURN)
    q = parse_qs(urlsplit(url).query)
    assert url.startswith("https://github.com/login/oauth/authorize?")
    assert q["client_id"] == ["Iv1.client"] and q["redirect_uri"] == [RETURN]
    got = gl.finish("admin-1", "the-code", q["state"][0])
    assert got == {"available": True, "linked": True, "login": "ada", "linkedAt": got["linkedAt"],
                   "refreshExpires": got["refreshExpires"]}
    assert github["posts"][0]["code"] == "the-code" and github["posts"][0]["redirect_uri"] == RETURN
    stored = list((tmp_path / "store" / "github_links").glob("*.json"))
    assert len(stored) == 1
    text = stored[0].read_text()
    assert "ghu_access_1" not in text and "ghr_refresh_1" not in text, "sealed at rest"
    assert oct(stored[0].stat().st_mode & 0o777) == "0o600"
    assert "ghu_" not in json.dumps(gl.status("admin-1"))
    assert gl.identity("admin-1") == {"login": "ada", "name": "Ada L.",
                                      "email": "4242+ada@users.noreply.github.com"}
    assert gl.token_for("admin-1") == "ghu_access_1"
    assert gl.status("admin-2")["linked"] is False, "an account is its admin's"


def test_a_sign_in_another_admin_started_is_refused(github):
    """One admin sends another their sign-in address; the second person's token must not be kept
    under the first one's name."""
    state = _state(gl.start("admin-1", RETURN))
    with pytest.raises(gl.GitHubLinkError, match="started by someone else"):
        gl.finish("admin-2", "the-code", state)
    assert github["posts"] == [], "no code was exchanged"
    assert gl.status("admin-1")["linked"] is False and gl.status("admin-2")["linked"] is False


def test_a_tampered_or_stale_state_is_refused(github, monkeypatch):
    state = _state(gl.start("admin-1", RETURN))
    raw, mac = state.split(".")
    with pytest.raises(gl.GitHubLinkError, match="could not be verified"):
        gl.finish("admin-1", "c", raw + "." + "0" * len(mac))
    with pytest.raises(gl.GitHubLinkError, match="could not be verified"):
        gl.finish("admin-1", "c", "")
    later = time.time() + gl.STATE_SECONDS + 1
    monkeypatch.setattr(gl.time, "time", lambda: later)
    with pytest.raises(gl.GitHubLinkError, match="too long"):
        gl.finish("admin-1", "c", state)
    assert github["posts"] == []


@pytest.mark.parametrize("redirect", ["javascript:alert(1)", "http://agent.example.org/", "",
                                      "https://" + "a" * 600])
def test_the_return_address_must_be_https_or_localhost(github, redirect):
    with pytest.raises(gl.GitHubLinkError):
        gl.start("admin-1", redirect)


def test_localhost_may_return_over_http(github):
    assert gl.start("local-admin", "http://localhost:5173/")


def test_a_code_github_refuses_keeps_nothing(github):
    github["refuse"] = True
    with pytest.raises(gl.GitHubLinkError, match="did not issue a token: The refresh token is invalid"):
        _link()
    assert gl.status("admin-1")["linked"] is False


# --- refreshing ---------------------------------------------------------------------------------


def _age(monkeypatch, seconds):
    real = time.time
    monkeypatch.setattr(gl.time, "time", lambda: real() + seconds)


def test_a_run_out_token_is_refreshed_once_and_the_rotated_refresh_token_kept(github, monkeypatch):
    _link()
    _age(monkeypatch, 28800 - gl.REFRESH_MARGIN + 1)
    assert gl.token_for("admin-1") == "ghu_access_2"
    assert github["posts"][-1] == {"client_id": "Iv1.client", "client_secret": "app-secret",
                                   "grant_type": "refresh_token", "refresh_token": "ghr_refresh_1"}
    assert gl.token_for("admin-1") == "ghu_access_2" and len(github["posts"]) == 2, \
        "the refreshed token is kept, not refreshed again"
    _age(monkeypatch, 2 * 28800)
    gl.token_for("admin-1")
    assert github["posts"][-1]["refresh_token"] == "ghr_refresh_2", "the rotated refresh token"


def test_a_refresh_github_refuses_or_an_expired_refresh_token_gives_none(github, monkeypatch):
    _link()
    _age(monkeypatch, 28800)
    github["refuse"] = True
    assert gl.token_for("admin-1") is None
    with pytest.raises(ar.AdminRunError, match="connect it again"):
        ar._opening_token("admin-1")
    github["refuse"] = False
    posts = len(github["posts"])
    _age(monkeypatch, 15897600 + 1)
    assert gl.token_for("admin-1") is None and len(github["posts"]) == posts, \
        "a dead refresh token is not sent"


def test_an_account_kept_under_another_key_is_not_used_and_can_be_connected_again(github, monkeypatch):
    _link()
    monkeypatch.setenv(gl.KEY_ENV, Fernet.generate_key().decode())
    assert gl.token_for("admin-1") is None and gl.along("admin-1")["token"] is None
    with pytest.raises(ar.AdminRunError, match="connect it again"):
        ar._opening_token("admin-1")
    assert gl.unlink("admin-1")["linked"] is False and _link()["linked"] is True
    assert gl.token_for("admin-1") == "ghu_access_2"


def test_unlinking_revokes_and_forgets(github):
    _link()
    assert gl.unlink("admin-1")["linked"] is False
    (url, kw), = github["deletes"]
    assert url == "https://api.github.com/applications/Iv1.client/token"
    assert kw["auth"] == ("Iv1.client", "app-secret") and kw["json"] == {"access_token": "ghu_access_1"}
    assert gl.token_for("admin-1") is None and gl.identity("admin-1") is None


def test_a_record_that_names_another_owner_is_not_read(github, tmp_path):
    _link("admin-1")
    path = gl._path("admin-1")
    gl._path("admin-2").write_text(path.read_text())          # copied under another name
    assert gl.token_for("admin-2") is None and gl.status("admin-2")["linked"] is False


# --- the run --------------------------------------------------------------------------------------


def test_a_connected_admins_change_is_theirs_and_opened_with_their_token(source, github, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv(ar.TOKEN_ENV, "ghp_shared")
    _link("admin-1")
    seen = {}

    def opener(job, work):
        seen["author"] = git(work, "log", "-1", "--format=%an <%ae>")
        seen["message"] = git(work, "log", "-1", "--format=%B")
        seen["token"] = ar._opening_token(job.owner)
        return "https://github.com/example/repo/pull/8"

    job = ar.start("Add a doubler plugin", "admin-1", engine=engine_writing(PLUGIN), opener=opener,
                   background=False)
    assert job["state"] == "opened"
    assert seen["author"] == "Ada L. <4242+ada@users.noreply.github.com>"
    assert seen["message"].rstrip().endswith(f"Co-authored-by: {ar.AUTHOR[0]} <{ar.AUTHOR[1]}>")
    assert seen["token"] == "ghu_access_1", "their own token, not the shared one"
    assert "ghu_" not in json.dumps(ar.get(job["id"], "admin-1")), "no token on the job"


def test_an_admin_who_connected_nothing_commits_as_the_agent(source, github):  # noqa: F811
    seen = {}

    def opener(job, work):
        seen["author"] = git(work, "log", "-1", "--format=%an <%ae>")
        seen["message"] = git(work, "log", "-1", "--format=%B")
        return "https://github.com/example/repo/pull/9"

    ar.start("Add a doubler plugin", "admin-2", engine=engine_writing(PLUGIN), opener=opener,
             background=False)
    assert seen["author"] == f"{ar.AUTHOR[0]} <{ar.AUTHOR[1]}>"
    assert "Co-authored-by" not in seen["message"]


def test_a_connected_admin_may_start_without_the_shared_token(source, github, monkeypatch):  # noqa: F811
    monkeypatch.delenv(ar.TOKEN_ENV, raising=False)
    with pytest.raises(ar.AdminRunError, match="no GitHub account is connected"):
        ar.start("t", "admin-1", engine=engine_writing(PLUGIN), background=False)
    _link("admin-1")
    job = ar.start("Add a doubler plugin", "admin-1", engine=engine_writing(PLUGIN),
                   opener=lambda job, work: "https://github.com/example/repo/pull/10", background=False)
    assert job["state"] == "opened"


def test_the_opener_pushes_and_opens_with_the_admins_own_token(github, monkeypatch, tmp_path):
    monkeypatch.setenv(ar.TOKEN_ENV, "ghp_shared")
    monkeypatch.setenv(ar.REPO_ENV, "example/repo")
    _link("admin-1")
    pushed, posted = [], {}
    monkeypatch.setattr(ar, "_git", lambda repo, *args, env=None, check=True: pushed.append(env) or "")

    import requests

    monkeypatch.setattr(requests, "post", lambda url, json=None, headers=None, timeout=None:
                        posted.update(headers=headers) or Resp(201, {"html_url": "u"}))
    monkeypatch.setattr(ar.admin_gate, "render", lambda report: "")
    ar.github_opener(ar.Job(id="abcdef123456", task="t", owner="admin-1", branch="b",
                            report={"verdict": "pass"}), tmp_path)
    import base64

    header = pushed[0]["GIT_CONFIG_VALUE_0"]
    assert base64.b64decode(header.split()[-1]).decode() == "x-access-token:ghu_access_1"
    assert posted["headers"]["Authorization"] == "Bearer ghu_access_1"


# --- the routes and the gateway ---------------------------------------------------------------


def test_the_routes_link_status_and_unlink_for_the_caller(github, monkeypatch):
    import api.server as server

    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.delenv(ar.TOKEN_ENV, raising=False)
    client = server.app.test_client()
    got = client.get("/agent/admin/github").get_json()
    assert got["available"] is True and got["linked"] is False
    assert client.get("/agent/admin/changes").get_json()["about"]["shared_token"] is False
    monkeypatch.setenv(ar.TOKEN_ENV, "ghp_shared")
    assert client.get("/agent/admin/changes").get_json()["about"]["shared_token"] is True
    url = client.post("/agent/admin/github/start", json={"redirect": RETURN}).get_json()["url"]
    done = client.post("/agent/admin/github/finish", json={"code": "c", "state": _state(url)})
    assert done.status_code == 200 and done.get_json()["login"] == "ada"
    other = _state(gl.start("admin-9", RETURN))
    refused = client.post("/agent/admin/github/finish", json={"code": "c", "state": other})
    assert refused.status_code == 400 and "someone else" in refused.get_json()["error"]
    assert client.post("/agent/admin/github/start", json={"redirect": "ftp://x"}).status_code == 400
    assert client.delete("/agent/admin/github").get_json()["linked"] is False


def test_demo_mode_reaches_none_of_it(github, monkeypatch):
    import api.server as server

    monkeypatch.setenv("AGENT_MODE", "demo")
    client = server.app.test_client()
    assert client.get("/agent/admin/github").status_code == 403
    assert client.post("/agent/admin/github/start", json={"redirect": RETURN}).status_code == 403


def test_an_agent_that_holds_no_secrets_holds_neither_of_these():
    from api import internal_routes

    assert {gl.CLIENT_SECRET_ENV, gl.KEY_ENV} <= set(internal_routes.SECRET_NAMES)
