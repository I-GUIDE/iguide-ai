"""Start Squid as the egress proxy: write its configuration from the environment, then exec it.

Standard library only. Reads the same variables as the code execution side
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
    conf = os.path.join(CONF_DIR, "squid.conf")
    with open(conf, "w", encoding="utf-8") as fh:
        fh.write(policy.squid_conf(lvl=lvl if lvl != "off" else "packages",
                                   hosts_file=os.path.join(CONF_DIR, "allowed_hosts.txt"),
                                   nonpublic_file=os.path.join(CONF_DIR, "nonpublic.txt"),
                                   cert=cert, log=os.path.join(LOG_DIR, "access.log"),
                                   helpers="/opt/egress", max_body_mb=policy.max_mb(),
                                   per_user=per_user))
    warn(f"level {lvl}: {len(hosts)} hosts allowed" if lvl != "all" else
         "level all: every public host")
    if per_user:
        warn(f"per-user: each run's own profile applies, at most level {lvl}")
    os.execvp("squid", ["squid", "-N", "-f", conf])


if __name__ == "__main__":
    main()
