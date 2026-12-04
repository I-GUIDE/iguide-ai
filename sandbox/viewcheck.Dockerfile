# The browser the host opens a view in before the user does (architecture stage 208).
#
#   docker build -f sandbox/viewcheck.Dockerfile -t iguide-viewcheck sandbox
#   AGENT_VIEW_CHECK_IMAGE=iguide-viewcheck
#
# Python, Playwright and Chromium, nothing of ours: agent_runtime/view_check.py writes the page,
# the harness and the runner into a read-only mount and runs them with --network none, a read-only
# root and every capability dropped. Chromium runs with --no-sandbox because the container is the
# sandbox (no user namespaces inside it).
FROM mcr.microsoft.com/playwright/python:v1.63.0-noble
# The runner writes nothing but its stdout; HOME points at the container's tmpfs.
ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1
# The image ships the browsers (/ms-playwright) but, at this tag, not the Python package: pin it to
# the browsers' version, or Playwright looks for a Chromium build that is not there.
RUN pip install --no-cache-dir --break-system-packages playwright==1.63.0
