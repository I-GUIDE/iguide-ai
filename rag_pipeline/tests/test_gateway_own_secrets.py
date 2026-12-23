"""Each gateway service starts with its own secrets and no other's (gateway/own_secrets.py, stage 338).

Compose gives all of them the same files, so what keeps the egress proxy from holding the platform's
signing secret is how each is started. Checked here: the environment a started service really has,
that every service in compose is started that way, that each still reads what it needs, and that a
secret the gateway's code names is in the row of the service that runs it.
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from api import internal_routes  # noqa: E402
from gateway import own_secrets  # noqa: E402

SERVICES = sorted(own_secrets.READS)

#: What .env and gateway.env may hold between them, the gateway's and the agent's other backends',
#: and one nobody has declared yet.
SECRETS = sorted(set().union(*own_secrets.READS.values()) | set(internal_routes.SECRET_NAMES) | {
    "NEO4J_PASSWORD", "AGENT_KB_DSN", "AGENT_DB_PASSWORD", "ANTHROPIC_API_KEY",
    "CLAUDE_CODE_OAUTH_TOKEN", "MINIO_ACCESS_KEY", "MINIO_ACCESS_KEY_ID", "VISION_API_KEY",
    "GOOGLE_MAPS_API_KEY", "LANGSMITH_API_KEY", "AGENT_ADMIN_GITHUB_TOKEN", "A_NEW_SERVICE_TOKEN"})

SETTINGS = {
    "AGENT_MODE": "token", "PLATFORM_TIER": "dev", "OPENSEARCH_NODE": "http://cluster:9200",
    "OPENSEARCH_USERNAME": "reader", "AGENT_CODE_EXEC_EGRESS": "packages",
    "AGENT_PUBLIC_FETCH_HOSTS": "api.census.gov", "AGENT_CONTEXT_BUDGET_TOKENS": "0",
    "AGENT_GATEWAY_AGENT_URL": "http://agent-api:5002", "OPENAI_CHAT_MODEL": "gpt-4o",
    "JWT_ACCESS_TOKEN_NAME": "jwt-access-token", "AGENT_TOKEN_VERIFY": "local",
    "AGENT_CODE_EXEC_EGRESS_KEYS_PUBLIC": "public-half", "GPG_KEY": "A035"}

SHOW = ("import json, os, sys; own = '/proc/self/environ'; "
        "raw = open(own).read() if os.path.exists(own) else None; "
        "print(json.dumps([dict(os.environ), raw]))")


def everything() -> dict:
    return {**{n: f"value-of-{n}" for n in SECRETS}, **SETTINGS}


def started(service: str, extra: dict | None = None, launcher: list | None = None, cwd=ROOT):
    """The environment of a process started as ``service`` with every secret in its files."""
    env = {**everything(), "PATH": os.environ["PATH"], **(extra or {})}
    proc = subprocess.run([sys.executable, *(launcher or ["-m", "gateway.own_secrets"]), service,
                           sys.executable, "-c", SHOW],
                          capture_output=True, text=True, timeout=60, cwd=str(cwd), env=env)
    assert proc.returncode == 0, proc.stderr
    seen, raw = json.loads(proc.stdout)
    return seen, raw, proc.stderr


# --- what a started service holds --------------------------------------------------------------

@pytest.mark.parametrize("service", SERVICES)
def test_a_started_service_holds_its_own_secrets_only(service):
    seen, raw, said = started(service)
    assert {n for n in SECRETS if n in seen} == set(own_secrets.READS[service])
    assert {n: seen.get(n) for n in SETTINGS} == SETTINGS           # every setting as it was
    for name in SECRETS:
        others = name not in own_secrets.READS[service]
        assert (name in said) == others, name                       # the boot log names what it lacks
        if raw is not None and others:                              # not even as the process began
            assert f"value-of-{name}\0" not in raw, name
    assert "value-of-" not in said


def test_the_signing_secret_and_the_agents_token_reach_the_front_alone():
    """The two that would let a holder be anyone: with the signing secret a caller mints a token for
    any user, and with the gateway's token names any user to the agent. Admins' GitHub accounts too (stage 359)."""
    for name in ("JWT_ACCESS_TOKEN_SECRET", "AGENT_GATEWAY_TOKEN", "AGENT_GITHUB_APP_CLIENT_SECRET", "AGENT_GITHUB_LINK_KEY"):
        assert [s for s in SERVICES if name in started(s)[0]] == ["gateway"], name
    # And users' sealed keys open at the egress proxy alone (stage 294).
    assert [s for s in SERVICES
            if "AGENT_CODE_EXEC_EGRESS_KEYS_PRIVATE" in started(s)[0]] == ["egress-proxy"]


def test_an_agent_that_says_it_holds_no_secrets_may_not_open_users_keys_either(monkeypatch):
    for name in internal_routes.SECRET_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(internal_routes.NO_SECRETS_ENV, "1")
    monkeypatch.setenv(internal_routes.TOKEN_ENV, "token")
    internal_routes.assert_no_secrets()
    monkeypatch.setenv("AGENT_CODE_EXEC_EGRESS_KEYS_PRIVATE", "half")
    with pytest.raises(RuntimeError, match="AGENT_CODE_EXEC_EGRESS_KEYS_PRIVATE"):
        internal_routes.assert_no_secrets()


def test_the_front_keeps_what_it_is_told_to_hand_each_users_agent():
    pool = {"AGENT_POOL_ENV": "AGENT_GATEWAY_TOKEN, AGENT_MODEL_PROXY_TOKEN"}
    assert "AGENT_MODEL_PROXY_TOKEN" not in started("gateway")[0]
    assert "AGENT_MODEL_PROXY_TOKEN" in started("gateway", pool)[0]
    assert "AGENT_MODEL_PROXY_TOKEN" not in started("search-proxy", pool)[0]


def test_an_unset_name_is_not_reported_as_taken_out():
    _, _, said = started("search-proxy", {n: "" for n in SECRETS})
    assert said == ""


def test_an_unknown_service_does_not_start():
    proc = subprocess.run([sys.executable, "-m", "gateway.own_secrets", "searchproxy", "true"],
                          capture_output=True, text=True, timeout=60, cwd=str(ROOT))
    assert proc.returncode != 0 and "search-proxy" in proc.stderr


# --- every service is started this way -----------------------------------------------------------

class _Compose(yaml.SafeLoader):
    """Compose's own merge tag, read as the list it marks."""


_Compose.add_constructor("!override", lambda loader, node: loader.construct_sequence(node, deep=True))


def _services(name: str) -> dict:
    return yaml.load((ROOT / name).read_text(encoding="utf-8"), Loader=_Compose)["services"]


def test_every_gateway_service_in_compose_is_started_with_its_own_secrets():
    gateway = {n: s for n, s in _services("docker-compose.yml").items()
               if {"gateway", "egress"} & set(s.get("profiles") or [])}
    # Given no file and no variable, so it holds no secret to start without (stage 342).
    assert not {"env_file", "environment"} & set(gateway.pop("shared-files"))
    assert set(gateway) == set(own_secrets.READS)
    for name, service in gateway.items():
        if service["build"]["dockerfile"] == "rag_pipeline/Dockerfile":
            assert service["command"][:4] == ["python", "-m", "gateway.own_secrets", name], name
            assert "entrypoint" not in service, name
        else:                               # its image says how it starts, and compose leaves it
            assert "command" not in service and "entrypoint" not in service, name
            assert _entrypoint(service["build"]["dockerfile"])[1:3] == [
                "/opt/egress/own_secrets.py", name]
    for override in ("docker-compose.gateway.yml", "docker-compose.gateway-secrets.yml"):
        for name, service in _services(override).items():
            assert name not in gateway or not {"command", "entrypoint"} & set(service), (override, name)


def test_what_root_wrote_is_given_to_the_services_that_are_not_root_before_they_start():
    """Stage 342. agent-api runs as root until the gateway is used, and the services that share its
    folders never do. A folder one of them comes to write has to be covered here too."""
    base, overlay = _services("docker-compose.yml"), _services("docker-compose.gateway.yml")
    first = base["shared-files"]
    assert first["user"] == "root" and first["network_mode"] == "none"
    folders = {v.split(":")[1] for v in first["volumes"]}
    for folder in folders:                  # the folder itself, then what is in it
        assert first["command"][-1].count(folder) == 2, folder
    writers = {n: s for n, s in base.items() if "gateway" in (s.get("profiles") or [])
               and s.get("user") != "root" and folders & {v.split(":")[1] for v in s.get("volumes", [])}}
    writers["agent-api"] = overlay["agent-api"]
    assert set(writers) == {"agent-api", "gateway", "model-proxy", "fetch-proxy"}
    for name, service in writers.items():
        assert service["depends_on"]["shared-files"] == {
            "condition": "service_completed_successfully"}, name
    assert overlay["agent-api"]["user"] == "appuser"
    assert {v.split(":")[1] for v in overlay["agent-api"]["volumes"]} == folders


def test_the_egress_proxy_and_the_runs_share_the_ca_path():
    """Stage 342.1. Users' keys (step 4) make the egress proxy decrypt hosts; it writes the CA
    bundle runs trust to AGENT_CODE_EXEC_EGRESS_CA, and code-exec hands that same string to
    `docker run -v` against the host daemon. So both services must name the same path, and it must
    be a bind at the identical host:container path (a named volume's host path would not match),
    or the proxy exits at startup once keys are on and decrypted runs fail TLS."""
    base = _services("docker-compose.yml")
    proxy, cex = base["egress-proxy"], base["code-exec"]

    def env(service, key):
        for item in service["environment"]:
            if item.startswith(key + "="):
                return item.split("=", 1)[1]
        raise AssertionError(f"{key} absent")

    ca = env(proxy, "AGENT_CODE_EXEC_EGRESS_CA")
    assert ca and not ca.startswith("${")           # a literal, in step with the literal mount
    assert env(cex, "AGENT_CODE_EXEC_EGRESS_CA") == ca

    def binds(service):
        out = {}
        for v in service.get("volumes", []):
            parts = v.split(":")
            if parts[0].startswith("/"):            # a host bind, not a named volume
                out[parts[0]] = parts[1]
        return out

    for service in (proxy, cex):
        hostpaths = binds(service)
        shared = [h for h in hostpaths if ca.startswith(h.rstrip("/") + "/")]
        assert shared, service["container_name"]     # the CA file is under a bind mount
        host = shared[0]
        assert hostpaths[host] == host               # identical host and container path
    # The runs must not be able to overwrite the bundle under another run; it is not the work root.
    assert not ca.startswith(env(cex, "AGENT_CODE_EXEC_WORK_ROOT").rstrip("/") + "/")


def _entrypoint(dockerfile: str) -> list:
    lines = [ln for ln in (ROOT / dockerfile).read_text(encoding="utf-8").splitlines()
             if ln.startswith("ENTRYPOINT")]
    assert len(lines) == 1
    return json.loads(lines[0][len("ENTRYPOINT"):])


@pytest.fixture
def image(tmp_path):
    """What the egress image carries of the launcher, where its Dockerfile puts it."""
    text = (ROOT / "gateway/egress/image/Dockerfile").read_text(encoding="utf-8")
    for source, there in (("gateway/own_secrets.py", "own_secrets.py"),
                          ("agent_runtime/plugins/profile.py", "agent_runtime/plugins/profile.py"),
                          ("deploy/profiles/", "deploy/profiles/")):
        assert f"COPY {source} /opt/egress/{there}\n" in text
        copy = shutil.copytree if source.endswith("/") else shutil.copy
        (tmp_path / there).parent.mkdir(parents=True, exist_ok=True)
        copy(ROOT / source, tmp_path / there)
    # -S: with the standard library only, which is all that image has.
    return dict(launcher=["-S", "-E", str(tmp_path / "own_secrets.py")], cwd=tmp_path)


def test_the_egress_image_carries_the_launcher_and_it_needs_nothing_else(image):
    seen, _, _ = started("egress-proxy", **image)
    assert {n for n in SECRETS if n in seen} == {"AGENT_CODE_EXEC_EGRESS_SECRET",
                                                 "AGENT_CODE_EXEC_EGRESS_KEYS_PRIVATE"}


# --- the limits of the deployment's profile (stage 365) ------------------------------------------

LIMITS = '{"name": "ours", "extends": "full", "settings": {"AGENT_CODE_EXEC_EGRESS": "geodata"}}'


@pytest.mark.parametrize("service", ["model-proxy", "egress-proxy"])
def test_a_service_starts_with_the_profiles_limits(image, service):
    seen, _, said = started(service, {"AGENT_PROFILE": LIMITS, "AGENT_CODE_EXEC_EGRESS": ""},
                            **(image if service == "egress-proxy" else {}))
    assert seen["AGENT_CODE_EXEC_EGRESS"] == "geodata"
    assert f"{service}: the ours profile sets AGENT_CODE_EXEC_EGRESS=geodata" in said


@pytest.mark.parametrize("env, says", [
    ({"AGENT_PROFILE": LIMITS, "AGENT_CODE_EXEC_EGRESS": "all"}, "disagree: AGENT_CODE_EXEC_EGRESS"),
    ({"AGENT_PROFILE": "no-such-profile"}, "no-such-profile"),
])
def test_a_service_does_not_start_with_other_limits(env, says):
    proc = subprocess.run([sys.executable, "-m", "gateway.own_secrets", "fetch-proxy", "echo", "started"],
                          capture_output=True, text=True, timeout=60, cwd=str(ROOT), env={**os.environ, **env})
    assert proc.returncode != 0 and not proc.stdout
    assert says in proc.stderr and "Traceback" not in proc.stderr


# --- the rows are what the code reads ------------------------------------------------------------

@pytest.fixture
def as_service(monkeypatch):
    """This process with the environment ``service`` starts with."""
    def become(service: str, **extra):
        env, _ = own_secrets.own(service, {**everything(), **extra})
        for name in list(os.environ):
            if name in SECRETS or name in SETTINGS:
                monkeypatch.delenv(name)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
    return become


def test_the_model_proxy_still_has_every_providers_key(as_service):
    from gateway.model_proxy import upstreams
    from gateway.model_proxy.server import TOKEN_ENV

    as_service("model-proxy", VLLM_PROXY="http://vllm:8000/v1")
    assert set(upstreams.configured().values()) == {True}
    assert os.getenv(TOKEN_ENV)


@pytest.mark.parametrize("tier, name", [("", "OPENSEARCH_PASSWORD"),
                                        ("dev", "OPENSEARCH_PASSWORD_DEV"),
                                        ("prod", "OPENSEARCH_PASSWORD_PROD")])
def test_the_search_proxy_still_has_the_clusters_password(as_service, tier, name):
    from gateway.search_proxy.server import upstream

    as_service("search-proxy", PLATFORM_TIER="", SEARCH_TIER=tier,
               **({f"OPENSEARCH_NODE_{tier.upper()}": "http://tiered:9200"} if tier else {}))
    assert upstream()[2] == f"value-of-{name}"


def test_the_front_can_still_sign_in_check_a_key_and_open_the_conversation_store(as_service):
    from agent_runtime import client_profile, identity, platform_endpoints
    from gateway import signin

    as_service("gateway")
    assert identity._secret() == "value-of-JWT_ACCESS_TOKEN_SECRET"
    assert signin._get_agent_chat_api_key() == "value-of-AGENT_CHAT_API_KEY"
    assert client_profile._listed("AGENT_CHAT_ONLY_KEYS")
    assert internal_routes.enabled()
    assert platform_endpoints.opensearch_credentials()[1].startswith("value-of-OPENSEARCH_PASSWORD")


def test_the_other_three_still_have_the_tokens_they_check(as_service):
    from agent_runtime import public_data_tools as pdt
    from gateway.code_exec import server as code_exec
    from gateway.egress import keys, policy

    as_service("fetch-proxy")
    assert os.getenv(pdt.SERVICE_TOKEN_ENV)
    as_service("code-exec")
    assert os.getenv(code_exec.TOKEN_ENV) and os.getenv(policy.SECRET_ENV)
    as_service("egress-proxy", AGENT_CODE_EXEC_EGRESS_PROFILES="/profiles")
    assert os.getenv(policy.SECRET_ENV) and os.getenv(keys.PRIVATE_ENV) and policy.keys_enabled()


#: The gateway's code, by the service that runs it. Files beside the packages run in the front.
PACKAGES = {"model_proxy": "model-proxy", "search_proxy": "search-proxy",
            "fetch_proxy": "fetch-proxy", "code_exec": "code-exec", "egress": "egress-proxy"}


def test_a_secret_the_gateways_code_names_is_in_that_services_row():
    """A new one that is not added to its row would be taken out of the service that needs it."""
    found = []
    for path in sorted((ROOT / "gateway").rglob("*.py")):
        rel = path.relative_to(ROOT / "gateway")
        if rel.name == "own_secrets.py":
            continue
        service = PACKAGES.get(rel.parts[0], "gateway")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            name = node.value if isinstance(node, ast.Constant) else None
            if (isinstance(name, str) and name.isupper() and name.isidentifier()
                    and "_" in name and own_secrets._SECRET.search(name)):
                found.append((service, name))
    assert ("model-proxy", "LUMEN_API_KEY") in found and ("gateway", "AGENT_GATEWAY_TOKEN") in found
    missing = sorted({(s, n) for s, n in found
                      if n not in own_secrets.READS[s] and n not in own_secrets.SETTINGS})
    assert missing == []
