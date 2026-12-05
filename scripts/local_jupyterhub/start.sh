#!/usr/bin/env bash
# Start a local JupyterHub and print the settings that point the agent at it (stage 193.3).
#   LOCAL_HUB_DIR=/tmp/localhub scripts/local_jupyterhub/start.sh
# Installs JupyterHub + JupyterLab in their own venv and configurable-http-proxy with npm, under
# $LOCAL_HUB_DIR, the first time. Needs python3.11+, uv (or pip) and node 18+.
set -euo pipefail
H="${LOCAL_HUB_DIR:-/tmp/localhub}"
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$H/run" "$H/home"
if [ ! -x "$H/hubenv/bin/jupyterhub" ]; then
  if command -v uv >/dev/null; then uv venv -q "$H/hubenv" && VIRTUAL_ENV="$H/hubenv" uv pip install -q jupyterhub jupyterlab ipykernel
  else python3 -m venv "$H/hubenv" && "$H/hubenv/bin/pip" install -q jupyterhub jupyterlab ipykernel; fi
fi
[ -x "$H/node_modules/.bin/configurable-http-proxy" ] || npm install --silent --prefix "$H" configurable-http-proxy
[ -s "$H/run/admin_token" ] || { python3 -c "import secrets;print(secrets.token_hex(32))" > "$H/run/admin_token"; chmod 600 "$H/run/admin_token"; }
if ! curl -sf -m2 http://127.0.0.1:8010/hub/api/ >/dev/null; then
  # Detached with every descriptor redirected, so the hub does not hold this script's output open.
  (cd "$H" && LOCAL_HUB_DIR="$H" exec nohup "$H/hubenv/bin/jupyterhub" -f "$HERE/jupyterhub_config.py" \
     < /dev/null > "$H/run/hub.log" 2>&1) &
  disown
  for _ in $(seq 60); do curl -sf -m2 http://127.0.0.1:8010/hub/api/ >/dev/null && break; sleep 1; done
fi
USER_NAME="${LOCAL_HUB_USER:-alice}"
ADMIN="$(cat "$H/run/admin_token")"
curl -sf -o /dev/null -X POST -H "Authorization: token $ADMIN" "http://127.0.0.1:8010/hub/api/users/$USER_NAME" || true
curl -sf -X POST -H "Authorization: token $ADMIN" -d '{"note":"iguide agent (local)","expires_in":86400}' \
  "http://127.0.0.1:8010/hub/api/users/$USER_NAME/tokens" \
  | python3 -c "import json,sys; open('$H/run/user_token','w').write(json.load(sys.stdin)['token'])"
chmod 600 "$H/run/user_token"
cat <<OUT
JupyterHub is at http://127.0.0.1:8010 (log: $H/run/hub.log; sign in as $USER_NAME, any password).
A 24-hour token for $USER_NAME is in $H/run/user_token. Run the agent with:

  AGENT_MODE=local AGENT_NOTEBOOK_KERNEL=hub \\
  AGENT_PLATFORM_JUPYTER_URL=http://127.0.0.1:8010 AGENT_PLATFORM_JUPYTER_USER=$USER_NAME \\
  AGENT_PLATFORM_JUPYTER_TOKEN="\$(cat $H/run/user_token)" ...

Stop it with: kill \$(cat $H/run/jupyterhub.pid)
OUT
