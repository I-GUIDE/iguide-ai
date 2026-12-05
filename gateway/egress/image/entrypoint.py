"""Start Squid as the egress proxy: write its configuration from the environment, then exec it.

Standard library only (step 4's keys add ``cryptography``, in the image). Reads the same variables as the code execution side
(``AGENT_CODE_EXEC_EGRESS``, ``..._HOSTS``, ``..._ALLOW_ALL``, ``..._SECRET``, caps), so the
proxy and whoever explains its refusals agree on the level.
"""
import os
import pwd
import subprocess
import sys

sys.path.insert(0, "/opt/egress")
import policy  # noqa: E402
import public_data_tools  # noqa: E402

CONF_DIR = "/etc/squid/iguide"
LOG_DIR = "/var/log/iguide-egress"


def warn(msg: str) -> None:
    print(f"egress: {msg}", file=sys.stderr, flush=True)


SSL_DB = "/var/lib/squid/ssl_db"
SYSTEM_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"


def make_key_ca(proxy) -> "tuple[str, str]":
    """The CA that signs the certificates of hosts the proxy decrypts (step 4, stage 294), made
    fresh at each start; its key never leaves this container. The bundle runs trust is written to
    ``AGENT_CODE_EXEC_EGRESS_CA`` (a shared path the code execution side mounts): the public roots
    plus this CA, so a spliced host still verifies. Written in place, not replaced, so a bind mount
    of the file in a running kernel sees the new CA. Exits when the path is unset: without the
    bundle a GET-only run would not be decrypted, and its limit would not hold over HTTPS."""
    shared = (os.getenv("AGENT_CODE_EXEC_EGRESS_CA") or "").strip()
    if not shared:
        sys.exit("egress: AGENT_CODE_EXEC_EGRESS_KEYS_PRIVATE is set, so AGENT_CODE_EXEC_EGRESS_CA "
                 "must name where to write the CA bundle runs trust")
    cert = os.path.join(CONF_DIR, "key-ca.pem")
    key = os.path.join(CONF_DIR, "key-ca.key")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "825",
                    "-subj", "/CN=iguide egress proxy (adds users' keys)",
                    "-addext", "basicConstraints=critical,CA:TRUE",
                    "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                    "-keyout", key, "-out", cert], check=True, capture_output=True)
    for path, mode in ((cert, 0o644), (key, 0o600)):
        os.chown(path, proxy.pw_uid, proxy.pw_gid)
        os.chmod(path, mode)
    with open(SYSTEM_BUNDLE, encoding="utf-8") as fh:
        roots = fh.read()
    with open(cert, encoding="utf-8") as fh:
        mine = fh.read()
    os.makedirs(os.path.dirname(shared) or ".", exist_ok=True)
    with open(shared, "w", encoding="utf-8") as fh:
        fh.write(roots.rstrip("\n") + "\n" + mine)
    os.chmod(shared, 0o644)
    if os.path.exists(SSL_DB):
        subprocess.run(["rm", "-rf", SSL_DB], check=True)
    os.makedirs(os.path.dirname(SSL_DB), exist_ok=True)   # absent in the slim image (measured)
    subprocess.run(["/usr/lib/squid/security_file_certgen", "-c", "-s", SSL_DB, "-M", "4MB"],
                   check=True, capture_output=True)
    subprocess.run(["chown", "-R", f"{proxy.pw_uid}:{proxy.pw_gid}", SSL_DB], check=True)
    return cert, key


def main() -> None:
    lvl = policy.level(warn)
    if lvl == "off":
        warn(f"{policy.LEVEL_ENV} is off; the proxy refuses everything")
    secret = (os.getenv(policy.SECRET_ENV) or "").strip()
    if not secret:
        sys.exit(f"egress: {policy.SECRET_ENV} is required (it signs each run's login)")
    os.makedirs(CONF_DIR, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)
    proxy = pwd.getpwnam("proxy")
    os.chown(LOG_DIR, proxy.pw_uid, proxy.pw_gid)
    hosts = policy.hosts_for(lvl, public_data_tools.bridge_hosts(), policy.extra_hosts())
    if lvl == "off":
        hosts = ["egress.invalid"]          # an allowlist nothing matches
    files = {
        "allowed_hosts.txt": "\n".join(hosts) + "\n",
        "nonpublic.txt": "\n".join(policy.NONPUBLIC_NETWORKS) + "\n",
        "secret": secret + "\n",
    }
    for name, text in files.items():
        path = os.path.join(CONF_DIR, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chown(path, proxy.pw_uid, proxy.pw_gid)
        os.chmod(path, 0o600 if name == "secret" else 0o644)
    cert = os.path.join(CONF_DIR, "splice-only.pem")
    # Squid requires a certificate on an ssl-bump port even when it only peeks and splices, as
    # here. An allowed host is spliced and never sees it. A REFUSED HTTPS host is where it shows:
    # Squid delivers its refusal over TLS with this certificate, so the client reports an
    # untrusted certificate named for what happened, and nothing reached the host. The run's
    # result carries the explanation (egress/log.py, note_for_run). It never signs a host.
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
                    "-subj", "/CN=refused-by-the-iguide-egress-proxy.invalid",
                    "-keyout", cert, "-out", cert],
                   check=True, capture_output=True)
    os.chown(cert, proxy.pw_uid, proxy.pw_gid)
    for d in ("/usr/share/squid/errors/templates", "/usr/share/squid/errors/en"):
        if os.path.isdir(d):
            with open(os.path.join(d, "ERR_IGUIDE_EGRESS"), "w", encoding="utf-8") as fh:
                fh.write(policy.error_page())
    # Per-user mode (step 2) when the profiles directory is mounted and named.
    per_user = bool(os.getenv(policy.PROFILES_ENV)) and lvl != "off"
    if per_user:
        profiles = os.getenv(policy.PROFILES_ENV)
        if not os.path.isdir(profiles):
            sys.exit(f"egress: {policy.PROFILES_ENV}={profiles} is not a directory")
    with_keys = per_user and policy.keys_enabled()
    ca_key = ""
    if with_keys:
        cert, ca_key = make_key_ca(proxy)
    conf = os.path.join(CONF_DIR, "squid.conf")
    with open(conf, "w", encoding="utf-8") as fh:
        fh.write(policy.squid_conf(lvl=lvl if lvl != "off" else "packages",
                                   hosts_file=os.path.join(CONF_DIR, "allowed_hosts.txt"),
                                   nonpublic_file=os.path.join(CONF_DIR, "nonpublic.txt"),
                                   cert=cert, log=os.path.join(LOG_DIR, "access.log"),
                                   helpers="/opt/egress", max_body_mb=policy.max_mb(),
                                   per_user=per_user, keys=with_keys, ca_key=ca_key,
                                   ssl_db=SSL_DB))
    warn(f"level {lvl}: {len(hosts)} hosts allowed" if lvl != "all" else
         "level all: every public host")
    if per_user:
        warn(f"per-user: each run's own profile applies, at most level {lvl}")
    if with_keys:
        warn("keys: a run's HTTPS to a host it has a key for (or every host, for a GET-only run) "
             "is decrypted and the key added; every other connection is spliced")
    elif (os.getenv("AGENT_CODE_EXEC_EGRESS_KEYS_PRIVATE") or "").strip():
        warn("keys: the private key is set but per-user profiles are off; no key is added")
    os.execvp("squid", ["squid", "-N", "-f", conf])


if __name__ == "__main__":
    main()
