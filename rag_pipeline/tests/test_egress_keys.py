"""Users' keys added by the egress proxy, and GET-only runs (plugin-system-plan.md, "Per-user
compute environment", step 4; architecture stage 294).

The rules under test:
- a key is sealed to the proxy the moment it arrives; the agent's store, its responses, its logs
  and the run's profile hold only the sealed form, and a sealed key opens only for the host it was
  saved for, with the proxy's private key;
- the proxy adds a key only over HTTPS, only to the exact host, replacing the client's own header
  or query parameter of that name;
- only a run with a key for the host (or a GET-only run) is decrypted; every other connection is
  spliced as before, and with keys off Squid's configuration is the bytes it was;
- a GET-only run may send GET, HEAD and OPTIONS, nothing else;
- the install phase and a plugin's run never carry keys; a decrypted run gets the proxy's CA bundle;
- the model is told which hosts have keys, never a key.

Offline. What Squid does with this configuration was shown live (stage 294): Squid 6.14 locally
and the image's own Squid, against an echo server.
"""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from flask import Flask

from agent_runtime import code_execution as cex
from agent_runtime import compute_env, identity
from gateway.egress import keys, policy

REPO = Path(__file__).resolve().parents[2]
USER = identity.User(id="http://cilogon.org/serverE/users/5", role=4)
VALUE = "CENSUS-KEY-a1b2c3d4e5"


@pytest.fixture
def pair(monkeypatch):
    public, private = keys.new_pair()
    monkeypatch.setenv(keys.PUBLIC_ENV, public)
    monkeypatch.setenv(keys.PRIVATE_ENV, private)
    return public, private


@pytest.fixture
def per_user(monkeypatch, tmp_path, pair):
    for name in (policy.HOSTS_ENV, policy.ALLOW_ALL_ENV, policy.BLOCK_ENV, cex.EXEC_NETWORK_ENV,
                 cex.SERVICE_ENV, "AGENT_CODE_EXEC_EXTRA_CA", keys.CA_ENV, compute_env.BLOCK_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(policy.LEVEL_ENV, "geodata")
    monkeypatch.setenv(policy.SECRET_ENV, "s3cret-for-tests")
    monkeypatch.setenv(policy.PROFILES_ENV, str(tmp_path / "profiles"))
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    return tmp_path


def as_user(fn, user=USER):
    tok = identity.set_user(user)
    try:
        return fn()
    finally:
        identity.reset_user(tok)


# --- the seal ------------------------------------------------------------------------------------

def test_a_sealed_key_opens_only_for_its_host_and_with_the_private_key(pair):
    public, private = pair
    sealed = keys.seal(VALUE, "api.census.gov")
    assert VALUE not in sealed
    assert keys.open_sealed(sealed, "api.census.gov") == VALUE
    assert keys.open_sealed(sealed, "evil.example.org") is None, "copied to another host's entry"
    assert keys.open_sealed(sealed, "api.census.gov", keys.new_pair()[1]) is None
    assert keys.seal(VALUE, "api.census.gov") != sealed, "a fresh ephemeral key each time"


def test_sealing_needs_the_proxys_public_key(monkeypatch):
    monkeypatch.delenv(keys.PUBLIC_ENV, raising=False)
    with pytest.raises(keys.KeyError_, match=keys.PUBLIC_ENV):
        keys.seal(VALUE, "api.census.gov")


@pytest.mark.parametrize("raw", [
    {"host": ".census.gov", "sealed": "A" * 80},                      # a domain, not one host
    {"host": "api.census.gov", "sealed": "short"},
    {"host": "api.census.gov", "sealed": "A" * 80, "header": "Cookie"},
    {"host": "api.census.gov", "sealed": "A" * 80, "prefix": "Basic"},
    {"host": "api.census.gov", "sealed": "A" * 80, "param": "key&x=1"},
    {"host": "10.0.0.5", "sealed": "A" * 80},
])
def test_an_entry_names_one_host_a_listed_header_and_a_sealed_value(raw):
    assert keys.clean_entry(raw) is None


def test_entries_are_bounded_and_one_per_host():
    one = {"host": "api.census.gov", "sealed": "A" * 80}
    assert keys.clean_entries([one, dict(one)]) is None
    many = [{"host": f"h{i}.example.org", "sealed": "A" * 80} for i in range(keys.MAX_KEYS + 1)]
    assert keys.clean_entries(many) is None
    assert keys.clean_entries([one]) == [{"host": "api.census.gov", "header": "Authorization",
                                          "prefix": "", "sealed": "A" * 80}]


# --- what the proxy adds --------------------------------------------------------------------------

def _entries():
    return [{"host": "api.census.gov", "param": "key", "sealed": keys.seal(VALUE, "api.census.gov")},
            {"host": "pc.example.org", "header": "Ocp-Apim-Subscription-Key", "prefix": "",
             "sealed": keys.seal("SUBKEY-9", "pc.example.org")},
            {"host": "tok.example.org", "header": "Authorization", "prefix": "Bearer",
             "sealed": keys.seal("TOK-1", "tok.example.org")}]


def test_a_query_key_replaces_the_clients_own(pair):
    out = keys.injection("https://api.census.gov/data/2020?get=NAME&key=FROM-CODE", _entries())
    assert out == {"rewrite-url": f"https://api.census.gov/data/2020?get=NAME&key={VALUE}"}


def test_a_header_key_is_a_note_whose_name_ends_in_an_underscore(pair):
    assert keys.injection("https://tok.example.org/x", _entries()) == {"iguide_h0_": "Bearer TOK-1"}
    index = keys.KEY_HEADERS.index("Ocp-Apim-Subscription-Key")
    assert keys.injection("https://pc.example.org/x", _entries()) == {f"iguide_h{index}_": "SUBKEY-9"}


@pytest.mark.parametrize("url", ["http://api.census.gov/data?get=NAME",          # plain HTTP
                                 "https://x.api.census.gov/data",               # a subdomain
                                 "https://census.gov/data",
                                 "https://other.example.org/"])
def test_no_key_over_plain_http_or_to_another_host(pair, url):
    assert keys.injection(url, _entries()) == {}


def test_a_key_that_does_not_open_adds_nothing(pair):
    entries = _entries()
    entries[2]["sealed"] = keys.seal("TOK-1", "tok.example.org", keys.new_pair()[0])
    assert keys.injection("https://tok.example.org/x", entries) == {}


# --- the profile and Squid's configuration --------------------------------------------------------

def test_a_profile_keeps_keys_and_get_only_only_when_set(pair):
    plain = {"level": "geodata", "hosts": ["api.census.gov"]}
    assert policy.clean_profile(plain) == plain
    assert policy.clean_profile({**plain, "keys": [], "get_only": False}) == plain
    entries = _entries()
    assert policy.clean_profile({**plain, "keys": entries, "get_only": True}) == {
        **plain, "keys": entries, "get_only": True}
    assert policy.clean_profile({**plain, "keys": [{"host": "x.org", "sealed": "nope"}]}) is None
    assert policy.clean_profile({**plain, "keys": [{"host": "api.census.gov", "value": VALUE,
                                                     "sealed": "A" * 80}]}) == {
        **plain, "keys": [{"host": "api.census.gov", "header": "Authorization", "prefix": "",
                           "sealed": "A" * 80}]}, "a stray clear value is not carried"


def _conf(**kw):
    return policy.squid_conf(lvl="geodata", hosts_file="/h", nonpublic_file="/n", cert="/c",
                             log="/l", helpers="/opt/egress", max_body_mb=500, **kw)


def test_with_keys_off_the_configuration_is_unchanged():
    assert _conf(per_user=True, keys=False) == _conf(per_user=True)
    assert _conf(keys=True, ca_key="/k") == _conf(), "keys need per-user profiles"
    assert "ssl_bump bump" not in _conf(per_user=True)


def test_with_keys_only_a_keyed_or_get_only_run_is_decrypted():
    conf = _conf(per_user=True, keys=True, ca_key="/k", ssl_db="/db")
    bump = [ln for ln in conf.splitlines() if ln.startswith("ssl_bump")]
    assert bump == ["ssl_bump peek step1", "ssl_bump terminate !allowed_sni",
                    "ssl_bump bump bump_sni", "ssl_bump splice all"]
    access = [ln for ln in conf.splitlines() if ln.startswith("http_access")]
    assert access.index("http_access deny !method_ok") < access.index("http_access allow run")
    assert "tls-cert=/c tls-key=/k generate-host-certificates=on" in conf
    assert "allow_helper.py bump" in conf and "allow_helper.py method" in conf
    assert "strip_query_terms on" in conf, "a query key must not reach the access log"


def test_each_header_note_is_written_as_it_is_and_replaces_the_clients_header():
    conf = _conf(per_user=True, keys=True, ca_key="/k")
    for i, name in enumerate(keys.KEY_HEADERS):
        assert f"acl key_h{i} note iguide_h{i}_" in conf
        assert f"request_header_access {name} deny key_h{i}" in conf
        # %' is "as it is": the default URL-encodes the space after "Bearer" (measured, stage 294)
        assert f"request_header_add {name} \"%'{{iguide_h{i}_}}note\" key_h{i}" in conf


# --- the helpers, as the image runs them ----------------------------------------------------------

@pytest.fixture
def helpers(tmp_path, per_user):
    opt = tmp_path / "opt"
    opt.mkdir()
    for src in ("gateway/egress/policy.py", "gateway/egress/keys.py",
                "gateway/egress/image/allow_helper.py", "gateway/egress/image/key_helper.py",
                "agent_runtime/public_data_tools.py"):
        shutil.copy(REPO / src, opt)
    profiles = tmp_path / "profiles"
    entries = _entries()
    policy.write_profile(str(profiles), "aaaa", {"level": "geodata", "hosts": [], "keys": entries})
    policy.write_profile(str(profiles), "bbbb", {"level": "geodata", "hosts": [], "get_only": True})
    policy.write_profile(str(profiles), "cccc", {"level": "geodata", "hosts": []})
    return opt


def _ask(opt, script, *args, lines):
    out = subprocess.run([sys.executable, str(opt / script), *args], input="".join(lines),
                         capture_output=True, text=True, timeout=30, check=True)
    return out.stdout.splitlines()


def test_bump_is_asked_per_run_and_host(helpers):
    got = _ask(helpers, "allow_helper.py", "bump", lines=[
        "raaaa.tt1 api.census.gov\n", "raaaa.tt1 other.example.org\n",
        "rbbbb.tt1 other.example.org\n", "rcccc.tt1 api.census.gov\n", "rzzzz.tt1 api.census.gov\n"])
    assert got == ["OK", "ERR", "OK", "ERR", "ERR"]


def test_a_get_only_run_sends_only_reads(helpers):
    got = _ask(helpers, "allow_helper.py", "method", lines=[
        "rbbbb.tt1 GET\n", "rbbbb.tt1 HEAD\n", "rbbbb.tt1 POST\n", "rbbbb.tt1 PUT\n",
        "raaaa.tt1 POST\n"])
    assert got == ["OK", "OK", "ERR message=get_only log=get_only",
                   "ERR message=get_only log=get_only", "OK"]


def test_the_key_helper_answers_with_the_key_only_for_its_run_and_host(helpers):
    got = _ask(helpers, "key_helper.py", lines=[
        "https://api.census.gov/data?get=NAME raaaa.tt1\n",
        "https://tok.example.org/v1 raaaa.tt1\n",
        "https://api.census.gov/data?get=NAME rcccc.tt1\n",
        "http://api.census.gov/data raaaa.tt1\n"])
    assert got == [f'OK rewrite-url="https://api.census.gov/data?get=NAME&key={VALUE}"',
                   'OK iguide_h0_="Bearer TOK-1"', "ERR", "ERR"]


# --- the user's record ---------------------------------------------------------------------------

def test_a_saved_key_is_stored_sealed_and_shown_without_its_value(per_user):
    compute_env.add_key(USER, "api.census.gov", VALUE, param="key")
    blob = b"".join(p.read_bytes() for p in (per_user / "store").rglob("*") if p.is_file())
    assert VALUE.encode() not in blob
    record = compute_env.get(USER)
    assert record["hosts"] == ["api.census.gov"], "saving a key adds its host"
    assert keys.open_sealed(record["keys"][0]["sealed"], "api.census.gov") == VALUE
    view = compute_env.view(USER)
    assert view["keys"] == [{"host": "api.census.gov", "param": "key"}]
    assert VALUE not in json.dumps(view) and "sealed" not in json.dumps(view)


def test_a_second_key_for_a_host_replaces_the_first_and_removing_it_keeps_the_host(per_user):
    compute_env.add_key(USER, "api.census.gov", VALUE, param="key")
    compute_env.add_key(USER, "api.census.gov", "NEW-KEY", header="X-Api-Key")
    [entry] = compute_env.get(USER)["keys"]
    assert entry["header"] == "X-Api-Key" and keys.open_sealed(entry["sealed"], entry["host"]) == "NEW-KEY"
    compute_env.remove_key(USER, "api.census.gov")
    assert compute_env.get(USER)["keys"] == [] and compute_env.get(USER)["hosts"] == ["api.census.gov"]


def test_saving_the_level_or_hosts_keeps_the_keys(per_user):
    compute_env.add_key(USER, "api.census.gov", VALUE, param="key")
    compute_env.save(USER, level="packages", hosts=["api.census.gov", "data.example.org"])
    assert len(compute_env.get(USER)["keys"]) == 1


@pytest.mark.parametrize("host, value, kw, why", [
    (".census.gov", VALUE, {}, "one exact host"),
    ("api.census.gov", "has a space", {}, "no spaces"),
    ("api.census.gov", "", {}, "empty"),
    ("api.census.gov", VALUE, {"header": "Cookie"}, "header must be one of"),
    ("localhost", VALUE, {}, "local"),
])
def test_a_bad_key_is_refused_with_the_reason(per_user, host, value, kw, why):
    with pytest.raises(compute_env.EnvError, match=why):
        compute_env.add_key(USER, host, value, **kw)


def test_without_the_proxys_public_key_no_key_is_kept(per_user, monkeypatch):
    monkeypatch.delenv(keys.PUBLIC_ENV)
    with pytest.raises(compute_env.EnvError, match="does not add keys"):
        compute_env.add_key(USER, "api.census.gov", VALUE)
    assert compute_env.view(USER)["keysOffered"] is False


def test_a_host_blocked_later_drops_its_key(per_user, monkeypatch):
    compute_env.add_key(USER, "api.census.gov", VALUE)
    monkeypatch.setenv(compute_env.BLOCK_ENV, "api.census.gov")
    assert compute_env.get(USER)["keys"] == []


def test_keys_and_get_only_reach_runs_only_where_the_proxy_applies_them(per_user, monkeypatch):
    compute_env.add_key(USER, "api.census.gov", VALUE, param="key")
    compute_env.save(USER, get_only=True)
    eff = compute_env.effective(USER)
    assert eff["get_only"] is True and eff["keys"][0]["host"] == "api.census.gov"
    monkeypatch.delenv(policy.PROFILES_ENV)               # the proxy does not read profiles
    assert "keys" not in compute_env.effective(USER) and "get_only" not in compute_env.effective(USER)
    with pytest.raises(compute_env.EnvError, match="true or false"):
        compute_env.save(USER, get_only="yes")


# --- the run --------------------------------------------------------------------------------------

def test_a_run_carries_the_sealed_keys_and_the_proxys_ca(per_user, monkeypatch):
    bundle = per_user / "egress-ca.pem"
    bundle.write_text("-----BEGIN CERTIFICATE-----\n")
    monkeypatch.setenv(keys.CA_ENV, str(bundle))
    as_user(lambda: compute_env.add_key(USER, "api.census.gov", VALUE, param="key"))
    ex = cex.DockerCodeExecutor(image="img")
    argv = as_user(lambda: ex.build_argv(per_user, "agentexec_aaaaaaaaaaaa", turn="t1"))
    profile = (per_user / "profiles" / "agentexecaaaaaaaaaaaa.json").read_text()
    assert VALUE not in profile and VALUE not in " ".join(argv)
    assert json.loads(profile)["keys"][0]["host"] == "api.census.gov"
    assert f"{bundle}:{cex.EGRESS_CA_MOUNT}:ro" in argv
    for var in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "PIP_CERT",
                "NODE_EXTRA_CA_CERTS"):
        assert f"{var}={cex.EGRESS_CA_MOUNT}" in argv


def test_the_install_phase_is_never_decrypted(per_user, monkeypatch):
    bundle = per_user / "egress-ca.pem"
    bundle.write_text("x")
    monkeypatch.setenv(keys.CA_ENV, str(bundle))
    as_user(lambda: compute_env.add_key(USER, "api.census.gov", VALUE))
    as_user(lambda: compute_env.save(USER, get_only=True))
    ex = cex.DockerCodeExecutor(image="img")
    argv = as_user(lambda: ex.build_install_argv(per_user, ["x"], "agentexec_pip_cccccccccccc"))
    assert policy.read_profile(str(per_user / "profiles"), "agentexecpipcccccccccccc") == {
        "level": "geodata", "hosts": ["api.census.gov"]}
    assert cex.EGRESS_CA_MOUNT not in " ".join(argv)


def test_a_plugins_run_never_carries_the_users_keys(per_user):
    as_user(lambda: compute_env.add_key(USER, "api.census.gov", VALUE))
    with cex.plugin_run_network({"level": "geodata", "hosts": ["api.census.gov"]}):
        prof = as_user(cex.user_egress_profile)
    assert prof == {"level": "geodata", "hosts": ["api.census.gov"]}


def test_a_run_without_keys_gets_no_ca_and_its_argv_is_unchanged(per_user, monkeypatch):
    bundle = per_user / "egress-ca.pem"
    bundle.write_text("x")
    ex = cex.DockerCodeExecutor(image="img")
    before = as_user(lambda: ex.build_argv(per_user, "agentexec_dddddddddddd", turn="t1"))
    monkeypatch.setenv(keys.CA_ENV, str(bundle))
    after = as_user(lambda: ex.build_argv(per_user, "agentexec_dddddddddddd", turn="t1"))
    assert before == after and cex.EGRESS_CA_MOUNT not in " ".join(after)


# --- the model and the routes ---------------------------------------------------------------------

def test_the_model_is_told_the_hosts_never_the_key(per_user):
    assert as_user(compute_env.keys_note) == ""
    as_user(lambda: compute_env.add_key(USER, "api.census.gov", VALUE, param="key"))
    as_user(lambda: compute_env.save(USER, get_only=True))
    note = as_user(compute_env.keys_note)
    assert "api.census.gov (query parameter key)" in note and "GET, HEAD and OPTIONS" in note
    assert VALUE not in note
    from agent_runtime.plugins import builtin

    assert as_user(lambda: builtin._compute_env_note(None)) == note


def _app():
    from api.compute_env_routes import make_blueprint

    app = Flask(__name__)
    app.register_blueprint(make_blueprint(lambda: (USER, None)))
    return app


def test_the_routes_save_and_remove_a_key_without_echoing_or_logging_it(per_user, caplog):
    c = _app().test_client()
    with caplog.at_level(logging.DEBUG):
        r = c.post("/agent/compute-env/keys", json={"host": "api.census.gov", "value": VALUE,
                                                    "param": "key"})
    assert r.status_code == 200 and r.get_json()["keys"] == [{"host": "api.census.gov", "param": "key"}]
    assert VALUE not in r.get_data(as_text=True) and VALUE not in caplog.text
    assert c.put("/agent/compute-env", json={"getOnly": True}).get_json()["getOnly"] is True
    bad = c.post("/agent/compute-env/keys", json={"host": ".census.gov", "value": VALUE})
    assert bad.status_code == 400 and VALUE not in bad.get_data(as_text=True)
    assert c.delete("/agent/compute-env/keys/api.census.gov").get_json()["keys"] == []


def test_the_routes_need_a_signed_in_user(per_user):
    from api.compute_env_routes import make_blueprint

    app = Flask(__name__)
    app.register_blueprint(make_blueprint(lambda: (None, None)))
    c = app.test_client()
    assert c.post("/agent/compute-env/keys", json={"host": "api.census.gov", "value": VALUE}).status_code == 403
    assert c.delete("/agent/compute-env/keys/api.census.gov").status_code == 403


def test_a_get_only_refusal_says_the_method_and_the_switch(monkeypatch, tmp_path):
    """The server's line from stage 302, verbatim apart from the run id: the note named only "refused
    by the egress proxy", so the code saw a 403 with no reason it could act on."""
    from gateway.egress import log

    monkeypatch.setenv(policy.PROFILES_ENV, str(tmp_path))
    monkeypatch.setenv(policy.LEVEL_ENV, "geodata")
    policy.write_profile(str(tmp_path), "941b61c6477b",
                         {"level": "geodata", "hosts": ["httpbin.org"], "get_only": True})
    line = ("1796507501.351 r941b61c6477b.tdb277b5771d7473fb707b2c73c5989de 172.23.0.5 "
            "TCP_DENIED/403 3408 POST https://httpbin.org/post httpbin.org - get_only")
    row = log.parse(line)
    assert row["why"] == "get_only" and row["method"] == "POST" and not row["allowed"]
    note = log.note_for_run([row])
    assert "httpbin.org: refused, a POST" in note
    assert "allows only reads (GET, HEAD, OPTIONS)" in note
    assert "switch GET only off in the Tools tab" in note
    assert "refused by the egress proxy" not in note


def test_refusals_name_the_panel_the_page_shows():
    """The page's name for it (stage 125), not the tab's old name."""
    allowed = policy.explain("a.org", "packages", [], lambda a: True, lambda h: ["8.8.8.8"],
                             per_user=True, ceiling="geodata")
    off = policy.explain("a.org", "off", [], lambda a: True, lambda h: [], reason="user_off")
    for msg in (allowed, off):
        assert policy.ENV_PANEL in msg and "Plugins tab" not in msg
