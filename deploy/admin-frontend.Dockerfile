# The image the admin gate grades frontend changes in (architecture stage 214).
#
# It holds node and the packages of map-ui-prototype's package-lock.json at /opt/frontend, and
# nothing of the repository's code: the gate mounts each change's frontend read-only at
# /opt/frontend/app, where node, esbuild and tsc find these packages by walking up. Every run has
# no network (--network none), so the packages are the ones installed here.
#
# The gate compares this image's lock with the base commit's and refuses to grade on a mismatch,
# so rebuild after a deploy that changes the lock:
#
#   docker build -f deploy/admin-frontend.Dockerfile -t iguide-admin-frontend .
#
# and set AGENT_ADMIN_FRONTEND_IMAGE=iguide-admin-frontend for agent-api.
FROM node:22-bookworm-slim
WORKDIR /opt/frontend
# The lock is git-ignored (.gitignore), so a clone has none: the glob copies it only where a
# checkout has one, and npm install resolves package.json otherwise (Stage G2.2). The gate skips
# its lock comparison when the base commit carries no lock.
COPY map-ui-prototype/package*.json ./
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi \
 && npm cache clean --force \
 && mkdir -p /opt/frontend/app \
 && /opt/frontend/node_modules/.bin/tsc --version \
 && /opt/frontend/node_modules/.bin/esbuild --version
USER 1000:1000
