"""Reaching the platform's JupyterHub as each signed-in user, with the platform's own JWT (stage
193.7): sign in at the hub with the caller's token, mint a hub token for that user, keep it. Behind the
gateway (stage 362) the front does it, and the agent asks it: ``test_gateway_hub.py`` has the two together.

Offline against a fake hub session. Against a hub with ``jupyterhub-jwtauthenticator-v2``, opt in
with ``AGENT_TEST_JUPYTERHUB_JWT_URL`` and ``AGENT_TEST_JUPYTERHUB_JWT_SECRET`` (the secret the
hub verifies with; ``scripts/local_jupyterhub/`` shows the configuration)."""
from __future__ import annotations

import json
import os
import time

import pytest

from agent_runtime import file_store, identity, live_kernels
from agent_runtime.code_execution import session_workspace_dir
from agent_runtime.plugins import TurnContext
from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.platform_jupyter import hub_auth, hub_files, hub_kernel
from agent_runtime.plugins.packages.platform_jupyter.hub import HubError

SESSION = "conv-hubauth"
URL = "http://127.0.0.1:8020"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_MODE", "token")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", URL)
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_AUTH", "jwt")
    for name in ("AGENT_PLATFORM_JUPYTER_USER", "AGENT_PLATFORM_JUPYTER_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    hub_auth.forget()
    session = file_store.set_session(SESSION)
    yield tmp_path
    hub_auth.forget()
    file_store.reset_session(session)


def as_caller(credential="header.payload.sig", uid="http://cilogon.org/serverE/users/7"):
    return identity.set_user(identity.User(id=uid, role=4, credential=credential))


class Resp:
    def __init__(self, status, body=None, location=None):
        self.status_code, self._body, self.headers = status, body, ({"location": location} if location else {})

    def json(self):
        return self._body


class FakeHub:
    """The three requests of the sign-in, as a requests.Session would make them."""

    def __init__(self, accept=True, name="carol", xsrf_at_login=True):
        self.accept, self.name, self.calls, self.minted = accept, name, [], 0
        self.xsrf_at_login = xsrf_at_login
        self.cookies = {}

    def __call__(self):
        return self

    def get(self, url, cookies=None, headers=None, **kw):
        self.calls.append(("GET", url, dict(cookies or {})))
        if url.endswith("/hub/login"):
            if self.accept and cookies:
                self.cookies.update({"jupyterhub-session-id": "s", **({"_xsrf": "x"} if self.xsrf_at_login else {})})
                return Resp(302, location="/hub/home")
            return Resp(302, location="https://platform.example/docs/jupyterhub-login")
        if url.endswith("/hub/home"):
            self.cookies["_xsrf"] = "x"
            return Resp(200)
        # As JupyterHub 4 does: a cookie-authenticated API call without the session's _xsrf is a 403.
        if (headers or {}).get("X-XSRFToken") != self.cookies.get("_xsrf") or "Referer" not in (headers or {}):
            return Resp(403, {"message": "'_xsrf' argument missing from GET"})
        return Resp(200, {"name": self.name})

    def post(self, url, json=None, headers=None, **kw):
        self.calls.append(("POST", url, {"json": json, "xsrf": (headers or {}).get("X-XSRFToken")}))
        self.minted += 1
        return Resp(201, {"token": f"hubtoken-{self.minted}"})


def test_the_caller_signs_in_with_their_platform_token_and_gets_their_own_hub_token():
    fake = FakeHub()
    token = as_caller()
    try:
        got = hub_auth.for_caller(URL, session_factory=fake)
    finally:
        identity.reset_user(token)
    assert got == ("carol", "hubtoken-1")
    login = fake.calls[0]
    assert login[1] == f"{URL}/hub/login" and login[2] == {hub_auth.cookie_name(): "header.payload.sig"}, \
        "the platform's token goes in the cookie the hub reads, to the configured hub only"
    mint = fake.calls[-1]
    assert mint[1] == f"{URL}/hub/api/users/carol/tokens" and mint[2]["xsrf"] == "x"
    assert mint[2]["json"]["expires_in"] == 3600
    assert mint[2]["json"]["scopes"] == ["read:users!user", "servers!user", "access:servers!user"], \
        "their own server and nothing else, whatever they may do on the hub"


def test_a_hub_that_sets_no_xsrf_at_login_is_asked_for_its_home_page_first():
    """The platform's hub (JupyterHub 4.x) sets _xsrf only on a page it serves, and refuses the
    cookie-authenticated /hub/api/user without it (measured on jupyter.i-guide.io: 403)."""
    fake = FakeHub(xsrf_at_login=False)
    token = as_caller()
    try:
        assert hub_auth.for_caller(URL, session_factory=fake) == ("carol", "hubtoken-1")
    finally:
        identity.reset_user(token)
    assert [c[1].rsplit("/hub", 1)[1] for c in fake.calls] == ["/login", "/home", "/api/user", "/api/users/carol/tokens"]


def test_a_hub_token_is_kept_per_user_and_renewed_before_it_expires():
    fake = FakeHub()
    now = [1000.0]
    token = as_caller()
    try:
        assert hub_auth.for_caller(URL, session_factory=fake, clock=lambda: now[0])[1] == "hubtoken-1"
        now[0] += 20 * 60
        assert hub_auth.for_caller(URL, session_factory=fake, clock=lambda: now[0])[1] == "hubtoken-1", "kept"
        now[0] += 10 * 60
        assert hub_auth.for_caller(URL, session_factory=fake, clock=lambda: now[0])[1] == "hubtoken-2", \
            "renewed while 30 minutes are left, because a run that begins now may take as long"
    finally:
        identity.reset_user(token)
    other = as_caller(uid="http://cilogon.org/serverE/users/8")
    try:
        assert hub_auth.for_caller(URL, session_factory=fake, clock=lambda: now[0])[1] == "hubtoken-3", \
            "another platform user never gets the first one's token"
    finally:
        identity.reset_user(other)


def test_a_token_past_its_time_is_not_kept():
    """The front holds one for everyone who used the hub, and it runs for weeks."""
    now = [0.0]
    for person, at in (("ann", 0), ("ben", 60), ("cyd", hub_auth.TOKEN_SECONDS)):
        now[0] = at
        hub_auth.held(URL, person, f"jwt-{person}", session_factory=FakeHub(name=person), clock=lambda: now[0])
    assert [name for name, _, _ in hub_auth._CACHE.values()] == ["ben", "cyd"]


def test_a_token_that_is_still_good_is_used_when_the_platform_sign_in_has_ended():
    fake, now = FakeHub(), [1000.0]
    token = as_caller()
    ask = lambda: hub_auth.for_caller(URL, session_factory=fake, clock=lambda: now[0])[1]  # noqa: E731
    try:
        assert ask() == "hubtoken-1"
        fake.accept = False
        fake.cookies.clear()
        now[0] += 50 * 60
        assert ask() == "hubtoken-1"
        now[0] += 9.5 * 60
        with pytest.raises(HubError, match="did not accept the platform sign-in"):
            ask()
    finally:
        identity.reset_user(token)


def test_behind_the_gateway_the_agent_signs_in_nowhere_itself(monkeypatch):
    fake = FakeHub()
    token = identity.set_user(identity.User(id="u", role=4, ticket="sealed"))
    try:
        assert hub_kernel.allowed() is None
        monkeypatch.delenv(hub_auth.FRONT_ENV, raising=False)
        with pytest.raises(HubError, match="AGENT_GATEWAY_URL does not say where"):
            hub_auth.for_caller(URL, session_factory=fake)
        monkeypatch.setenv(hub_auth.FRONT_ENV, "http://127.0.0.1:9")
        with pytest.raises(HubError, match="did not answer"):
            hub_auth.for_caller(URL, session_factory=fake)
    finally:
        identity.reset_user(token)
    assert fake.calls == []


def test_the_cookie_is_the_platform_tiers_unless_the_deployment_names_the_hubs(monkeypatch):
    assert hub_auth.cookie_name() == identity.cookie_name()
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_JWT_COOKIE", "hub-reads-this")
    assert hub_auth.cookie_name() == "hub-reads-this"


def test_a_refused_sign_in_says_so_and_names_no_token():
    fake = FakeHub(accept=False)
    token = as_caller(credential="secret.jwt.value")
    try:
        with pytest.raises(HubError) as err:
            hub_auth.for_caller(URL, session_factory=fake)
    finally:
        identity.reset_user(token)
    assert "did not accept the platform sign-in" in str(err.value)
    assert "secret.jwt.value" not in str(err.value)


def test_whom_the_hub_turns_away_has_none_for_ten_minutes(monkeypatch):
    """They were offered its tools on every turn, and had no notebook kernel at all where kernels run on the
    hub (stage 368)."""
    turn = TurnContext(peer="analyze", thread_id=SESSION, code_exec=True, handles={"single_loop": True})
    offered = lambda: "hub_run_code" in {t.name for t in pj.PLUGIN.tools(turn)}  # noqa: E731
    monkeypatch.setenv(live_kernels.BACKEND_ENV, "hub")
    fake, now = FakeHub(accept=False), [1000.0]
    ask = lambda: hub_auth.for_caller(URL, session_factory=fake, clock=lambda: now[0])  # noqa: E731
    monkeypatch.setattr(hub_auth.time, "time", lambda: now[0])
    monkeypatch.setattr(hub_auth.refused, "__defaults__", (lambda: now[0],))
    token = as_caller()
    try:
        assert hub_kernel.allowed() is None and live_kernels.chosen_backend() == "hub" and offered()
        with pytest.raises(hub_auth.Refused, match="did not accept the platform sign-in") as said:
            ask()
        assert hub_kernel.allowed() == str(said.value) and not offered()
        assert live_kernels.chosen_backend() == "sandbox"
        now[0] += hub_auth.REFUSED_SECONDS - 1
        assert hub_kernel.allowed() is not None
        now[0] += 2
        assert hub_kernel.allowed() is None and offered(), "and then it is asked again"
        with pytest.raises(hub_auth.Refused):
            ask()
    finally:
        identity.reset_user(token)
    # Signed in to the platform again, or someone else.
    for sign_in in (("another.payload.sig",), ("theirs.payload.sig", "http://cilogon.org/serverE/users/8")):
        other = as_caller(*sign_in)
        assert hub_kernel.allowed() is None and live_kernels.chosen_backend() == "hub"
        identity.reset_user(other)
    kept = repr(hub_auth._REFUSED)
    assert "header.payload.sig" not in kept and "users/7" not in kept


#: One of each kind of call that the user is asked about.
ASKED = [{"name": "hub_run_code", "args": {"code": "1"}}, {"name": "hub_shell", "args": {"command": "ls"}},
         {"name": pj.TOOL, "args": {"path": "a.ipynb"}}, {"name": "hub_manage", "args": {"action": "delete", "path": "a"}},
         {"name": "hub_conda_kernel", "args": {"name": "geo", "packages": ["gdal"]}}]


def test_nobody_is_asked_to_approve_what_the_hub_does_not_let_them_do(monkeypatch):
    """They approved a run, and were then told that the hub does not know them (stage 368)."""
    import requests

    fake = FakeHub(accept=False)
    monkeypatch.setattr(requests, "Session", fake)
    token = as_caller()
    try:
        assert pj._before_tool({"name": "hub_files", "args": {}}, None) is None and fake.calls == [], \
            "what asks nothing does not wait for the hub"
        for call in ASKED:
            d = pj._before_tool(call, None)
            assert d.verdict == "deny" and "did not accept the platform sign-in" in d.reason
        fake.accept = True
        verdicts = [pj._before_tool(call, None) for call in ASKED]
        assert {d.verdict for d in verdicts} == {"ask"} and fake.minted == 1, "one sign-in, which the run then uses"
        assert [d.kind for d in verdicts] == ["", pj.SHELL_KIND, "", "", ""], "only a command may be answered for them"
    finally:
        identity.reset_user(token)


@pytest.mark.parametrize("trouble, said", [
    (503, "could not sign you in (HTTP 503)"),
    # What jupyterhub-jwtauthenticator-v2 answers for a token without the claim that it takes the name from.
    (500, "could not sign you in (HTTP 500)"),
    (None, "could not be reached"), ("later", "would not say who as (HTTP 503)")])
def test_a_hub_with_trouble_of_its_own_turned_nobody_away(monkeypatch, trouble, said):
    import requests

    class Troubled(FakeHub):
        def get(self, url, **kw):
            if trouble is None:
                raise requests.ConnectionError("refused")
            if trouble == "later" and url.endswith("/hub/login"):
                return super().get(url, **kw)
            return Resp(503 if trouble == "later" else trouble)

    token = as_caller()
    try:
        with pytest.raises(HubError) as error:
            hub_auth.for_caller(URL, session_factory=Troubled())
        assert said in str(error.value) and not isinstance(error.value, hub_auth.Refused) and hub_kernel.allowed() is None
    finally:
        identity.reset_user(token)


def test_no_signed_in_caller_means_no_hub_and_says_why():
    assert hub_auth.for_caller(URL, session_factory=FakeHub()) is None
    assert "no platform sign-in" in hub_kernel.allowed()
    t = {x.name: x for x in hub_files.tools(SESSION)}
    got = json.loads(t["hub_files"].invoke({"path": ""}))
    assert not got["ok"] and "sign in to the platform" in got["error"]


def test_jwt_mode_is_for_any_mode_with_a_signed_in_caller_and_the_gate_is_the_same_for_everyone():
    assert pj.configured() and pj.jwt_mode()
    token = as_caller()
    try:
        assert hub_kernel.allowed() is None, "token mode, a signed-in caller: each user as themselves"
    finally:
        identity.reset_user(token)
    # The gate asks only whether the hub is configured: the catalog is built as nobody.
    ctx = type("C", (), {"code_exec": True, "thread_id": "t", "handles": {"single_loop": True}})()
    assert pj.PLUGIN.when(ctx)


def test_the_token_never_shows_in_a_user_s_repr_equality_or_dict():
    u = identity.User(id="u", role=4, credential="secret.jwt.value", ticket="secret-ticket")
    assert "secret" not in repr(u) and "secret" not in json.dumps(u.to_dict())
    assert u == identity.User(id="u", role=4), "the same caller with or without the token"


def test_sign_in_keeps_the_presented_token_on_the_caller(monkeypatch):
    import flask

    from gateway import signin

    monkeypatch.setattr(signin.identity, "identify", lambda tok: identity.User(id="u", role=4))
    monkeypatch.setattr(signin.identity, "authorize", lambda user: None)
    app = flask.Flask(__name__)
    with app.test_request_context("/", headers={"Cookie": f"{identity.cookie_name()}=a.b.c"}):
        user = signin._require_user()
    assert user.id == "u" and user.credential == "a.b.c"


REAL = {k: os.environ.get(f"AGENT_TEST_JUPYTERHUB_JWT_{k}", "") for k in ("URL", "SECRET")}


@pytest.mark.integration
@pytest.mark.skipif(not all(REAL.values()), reason="set AGENT_TEST_JUPYTERHUB_JWT_URL and _SECRET")
def test_a_real_jwt_hub_signs_the_caller_in_and_the_hub_tools_act_as_them(monkeypatch):
    import jwt

    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", REAL["URL"])
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    # The cookie the local hub reads; the platform's name differs by tier (identity.cookie_name).
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_JWT_COOKIE", "jwt-access-token")
    platform_jwt = jwt.encode({"id": "http://cilogon.org/serverE/users/4242", "role": 4, "username": "dora",
                               "exp": int(time.time()) + 3600}, REAL["SECRET"], algorithm="HS256")
    token = as_caller(credential=platform_jwt, uid="http://cilogon.org/serverE/users/4242")
    try:
        assert pj.settings()[1] == "dora"
        t = {x.name: x for x in hub_files.tools(SESSION)}
        got = json.loads(t["hub_manage"].invoke({"action": "mkdir", "path": "from-the-agent"}))
        assert got["ok"] or "already on the hub" in got.get("error", ""), got
        listed = json.loads(t["hub_files"].invoke({"path": ""}))
        assert "from-the-agent" in {e["name"] for e in listed["entries"]}
        ws = session_workspace_dir(SESSION)
        assert ws is not None
        ch = hub_kernel.launch(ws, "hub/from-the-agent/k.ipynb")
        assert live_kernels._wait_ready(ch, 30)["bridge"] == "ready" and ch.where == "from-the-agent"
        ch.close()
        bad = jwt.encode({"username": "dora", "exp": int(time.time()) + 60}, "not-the-secret-" * 3, algorithm="HS256")
        hub_auth.forget()
        identity.reset_user(token)
        token = as_caller(credential=bad, uid="someone-else")
        with pytest.raises(HubError, match="did not accept the platform sign-in"):
            pj.settings()
    finally:
        identity.reset_user(token)
