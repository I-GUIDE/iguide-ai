"""A conda environment in the user's hub home as a kernel (stage 193.10): what is checked before
anything runs, the script it runs, and the question it asks."""
from __future__ import annotations

import pytest

from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.platform_jupyter import hub_conda, hub_files
from agent_runtime.plugins.packages.platform_jupyter.hub_files import HubFilesError


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_CODE_EXEC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("AGENT_MODE", "local")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_URL", "http://127.0.0.1:8010")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_USER", "alice")
    monkeypatch.setenv("AGENT_PLATFORM_JUPYTER_TOKEN", "tok")


def test_the_kernels_own_packages_are_added_and_a_pinned_one_is_kept():
    p = hub_conda.plan("geo", ["gdal", "geopandas>=1.0"], "python", "3.11")
    assert p["install"] == ["python=3.11", "ipykernel", "gdal", "geopandas>=1.0"] and p["display"] == "Python (geo)"
    assert hub_conda.plan("geo", ["python=3.10", "gdal"])["install"] == ["ipykernel", "python=3.10", "gdal"]
    r = hub_conda.plan("spatial-r", "r-sf, r-terra", "r")
    assert r["install"] == ["r-base", "r-irkernel", "r-sf", "r-terra"] and r["display"] == "R (spatial-r)"


@pytest.mark.parametrize("name, packages, why", [
    ("Geo Env", ["gdal"], "lowercase"),
    ("../x", ["gdal"], "lowercase"),
    ("geo", ["gdal; rm -rf ~"], "not a conda package spec"),
    ("geo", ["$(curl evil)"], "not a conda package spec"),
    ("geo", ["gdal`id`"], "not a conda package spec"),
])
def test_a_name_or_spec_that_could_carry_a_command_is_refused(name, packages, why):
    with pytest.raises(HubFilesError, match=why):
        hub_conda.plan(name, packages)


def test_the_script_quotes_every_spec_and_registers_the_kernel_in_the_users_home():
    py = hub_conda.script(hub_conda.plan("geo", ["numpy>=2", "gdal"]))
    assert "'numpy>=2'" in py, "a spec with > is quoted, so the shell does not redirect"
    assert 'P="$HOME/envs/geo"' in py and "-c conda-forge" in py and "set -e" in py
    assert "ipykernel install --user --name geo --display-name 'Python (geo)'" in py
    assert "micro.mamba.pm" in py, "a hub with no conda gets micromamba"
    assert 'pre = [c, "run", "-p", p]' in py, "the kernel starts in the activated environment"
    r = hub_conda.script(hub_conda.plan("rs", ["r-sf"], "r"))
    assert """'IRkernel::installspec(name="rs", displayname="R (rs)", user=TRUE)'""" in r


def test_it_asks_with_the_packages_and_is_bound_with_the_hub_tools():
    q = pj._before_tool({"name": hub_conda.TOOL, "args": {"name": "geo", "packages": ["gdal"]}}, None)
    assert q.verdict == "ask" and "~/envs/geo" in q.reason and "python=3.12 ipykernel gdal" in q.reason
    assert hub_conda.question({"name": hub_conda.TOOL, "args": {"name": "Bad Name", "packages": []}}) is None, \
        "a request refused before it runs asks nothing"
    assert hub_conda.TOOL in {t.name for t in hub_files.tools("conv-conda")}


def test_the_new_kernel_is_checked_by_loading_the_r_packages_by_their_library_names():
    r = hub_conda.check_code(hub_conda.plan("rs", ["r-sf", "r-terra>=1.7"], "r"))
    assert "library(sf)" in r and "library(terra)" in r and "R.version.string" in r
    assert 'packageVersion("terra")' in r, "the versions are in the result, so nothing else is asked to find them"
    assert hub_conda.check_code(hub_conda.plan("geo", ["gdal"])) == "import sys; print(sys.version.split()[0])", \
        "a conda name is not an import name, so Python is only asked to answer"
