"""A local JupyterHub to try the agent's notebook tools against (architecture stage 193.3).

Not the platform's hub, whose configuration is not known yet. This one is the smallest real hub:
a dummy login, each user's server a local process (SimpleLocalProcessSpawner), JupyterLab, and one
service the agent's setup script uses to mint a user's token, as the platform would hand one over.
Every path is under $LOCAL_HUB_DIR (start.sh sets it). Loopback only.
"""
import os
import pathlib

c = get_config()  # noqa: F821
H = pathlib.Path(os.environ["LOCAL_HUB_DIR"])

c.JupyterHub.bind_url = "http://127.0.0.1:8010"
c.JupyterHub.hub_bind_url = "http://127.0.0.1:8091"
c.ConfigurableHTTPProxy.api_url = "http://127.0.0.1:8092"
c.ConfigurableHTTPProxy.command = [str(H / "node_modules/.bin/configurable-http-proxy")]
c.JupyterHub.db_url = f"sqlite:///{H / 'run/jupyterhub.sqlite'}"
c.JupyterHub.cookie_secret_file = str(H / "run/cookie_secret")
c.JupyterHub.pid_file = str(H / "run/jupyterhub.pid")

c.JupyterHub.authenticator_class = "dummy"          # any password; local only
c.Authenticator.allowed_users = {"alice", "bob"}
c.JupyterHub.spawner_class = "simple"               # a user's server is a local process
c.Spawner.home_dir_template = str(H / "home/{username}")
c.Spawner.cmd = [str(H / "hubenv/bin/jupyterhub-singleuser")]
c.Spawner.args = ["--ServerApp.allow_root=True"]    # a container's root; harmless elsewhere
c.Spawner.default_url = "/lab"
c.Spawner.environment = {"PATH": f"{H / 'hubenv/bin'}:/usr/bin:/bin"}

# The service that mints a user's token (start.sh), standing in for however the platform does it.
c.JupyterHub.services = [{"name": "iguide-agent-admin",
                          "api_token": (H / "run/admin_token").read_text().strip()}]
c.JupyterHub.load_roles = [{"name": "iguide-agent-admin", "services": ["iguide-agent-admin"],
                            "scopes": ["admin:users", "admin:servers", "tokens"]}]
