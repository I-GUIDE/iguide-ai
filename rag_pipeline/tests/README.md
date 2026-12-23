# Tests

```bash
python3 -m pytest rag_pipeline/tests/ -q
python3 -m pytest rag_pipeline/tests/test_raster_routing.py -q
```

They run offline and need no `.env`: `conftest.py` keeps one from being read, takes the settings of a deployment out of the environment, and
answers in place of the services that the code would call. `AGENTS.md` ("Tests") says why, and what to do when a new test's code calls another
service. To see whether one does, put `scripts/offline.sh` before the command (Linux). CI does the same.

**What a file's name says**

| Name | What it holds |
|---|---|
| `test_sandbox_*.py` | containers for code that nobody has reviewed |
| `test_gateway_*.py` | the gateway's services |
| `test_admin_*.py` | admin mode, and the checks that a change goes through |
| `test_access.py` | who may do what |
| `plugin_packages/<id>/` | the tests of one plugin package |

`qgis_stand_in.py` answers in place of QGIS, and `data/` holds recorded files.

**What runs only when you ask for it**

| To run | Give |
|---|---|
| what is marked `integration`, against real services | `-m integration`, and the service that the test names |
| a page in a real browser (`test_admin_browser.py`, `test_view_check.py`) | `RUN_BROWSER_TESTS_IMAGE`, an image built from `sandbox/viewcheck.Dockerfile` |
| the JupyterHub tests against a real hub | `-m integration`, `AGENT_TEST_JUPYTERHUB_JWT_URL` and `AGENT_TEST_JUPYTERHUB_JWT_SECRET` |

A skipped test says what it is missing (`-rs` lists them). Programs that try a part by hand are in [`scripts/`](../../scripts/).
