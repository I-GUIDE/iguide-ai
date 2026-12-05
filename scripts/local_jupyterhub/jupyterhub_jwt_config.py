"""A local JupyterHub that signs users in as the platform's hub does: with the platform's JWT
(architecture stage 193.7). Needs ``jupyterhub-jwtauthenticator-v2`` in the hub's venv.

Run it beside the dummy-login hub (it uses other ports and $LOCAL_HUB_DIR/jwt):

    H=/tmp/localhub; mkdir -p $H/jwt/run $H/jwt/home
    $H/hubenv/bin/pip install jupyterhub-jwtauthenticator-v2
    python3 -c "import secrets;print(secrets.token_hex(32))" > $H/jwt/run/jwt_secret
    (cd $H && LOCAL_HUB_DIR=$H nohup $H/hubenv/bin/jupyterhub \\
       -f scripts/local_jupyterhub/jupyterhub_jwt_config.py < /dev/null > $H/jwt/run/hub.log 2>&1 &)

Point the agent at it with AGENT_PLATFORM_JUPYTER_URL=http://127.0.0.1:8020,
AGENT_PLATFORM_JUPYTER_AUTH=jwt and AGENT_PLATFORM_JUPYTER_JWT_COOKIE=jwt-access-token; a caller
whose platform JWT is signed with jwt_secret and carries a ``username`` claim reaches it as that
user. The platform's own values (cookie name, username claim, secret) are the platform's to confirm.
"""
import os
import pathlib

c = get_config()  # noqa: F821
H = pathlib.Path(os.environ["LOCAL_HUB_DIR"])
J = H / "jwt"

c.JupyterHub.bind_url = "http://127.0.0.1:8020"
c.JupyterHub.hub_bind_url = "http://127.0.0.1:8101"
c.ConfigurableHTTPProxy.api_url = "http://127.0.0.1:8102"
c.ConfigurableHTTPProxy.command = [str(H / "node_modules/.bin/configurable-http-proxy")]
c.JupyterHub.db_url = f"sqlite:///{J / 'run/jupyterhub.sqlite'}"
c.JupyterHub.cookie_secret_file = str(J / "run/cookie_secret")
c.JupyterHub.pid_file = str(J / "run/jupyterhub.pid")

c.JupyterHub.authenticator_class = "jwtauthenticator.jwtauthenticator.JSONWebTokenAuthenticator"
c.JSONWebTokenAuthenticator.secret = (J / "run/jwt_secret").read_text().strip()
c.JSONWebTokenAuthenticator.username_claim_field = "username"
# The JWT the platform sets as a cookie, and a redirect to its sign-in page when the cookie is
# missing or refused (what jupyter.i-guide.io/hub/login answers).
c.JSONWebTokenAuthenticator.cookie_name = "jwt-access-token"
c.JSONWebTokenAuthenticator.auth_url = "https://platform.example/docs/jupyterhub-login"
c.Authenticator.allow_all = True

c.JupyterHub.spawner_class = "simple"
c.Spawner.home_dir_template = str(J / "home/{username}")
c.Spawner.cmd = [str(H / "hubenv/bin/jupyterhub-singleuser")]
c.Spawner.args = ["--ServerApp.allow_root=True"]
c.Spawner.default_url = "/lab"
c.Spawner.environment = {"PATH": f"{H / 'hubenv/bin'}:/usr/bin:/bin"}
