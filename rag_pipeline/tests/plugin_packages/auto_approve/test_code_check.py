"""Stage 332: bypass runs the conversation's code on the hub when its check passes the program.

``code_check.hold`` is to ``hub_run_code`` what ``classify.bypass_hold`` is to ``hub_shell``: the
short list a person would still want to see first. These tests hold it to that list, in Python's
own words, and to the analyses it must let through: the live run that asked five times in ten
minutes on 2026-12-13 was a download, a listing and a geopandas join.
"""
from __future__ import annotations

import pytest

from agent_runtime import plugin_prefs, turn_log
from agent_runtime.plugins import TurnContext, host
from agent_runtime.plugins.host import ALLOW, ASK
from agent_runtime.plugins.packages import auto_approve as aa
from agent_runtime.plugins.packages import platform_jupyter as pj
from agent_runtime.plugins.packages.auto_approve import code_check
from agent_runtime.plugins.packages.platform_jupyter import hub_run


@pytest.fixture(autouse=True)
def _installed_and_on(monkeypatch):
    monkeypatch.setattr(host, "_not_installed", lambda: frozenset())
    monkeypatch.setattr(plugin_prefs, "switched_off_for_turn", lambda: frozenset())
    monkeypatch.delenv("AGENT_AUTO_APPROVE_AUDIT_MODEL", raising=False)
    monkeypatch.setattr(pj, "settings", lambda *a, **k: None)      # the hub lets them in
    undo = hub_run.bind_request({"codeOnHub": True})               # and has all of this conversation's code
    yield
    undo()


def _level(value):
    undo = aa.bind_request(aa.read_request({"autoApprove": value}))
    return undo


@pytest.fixture
def bypass():
    undo = _level("bypass")
    yield
    undo()


def _run(code, cid="r1"):
    return {"name": hub_run.TOOL, "args": {"code": code}, "id": cid}


# --- what runs: the shapes of an analysis -------------------------------------------------------

DOWNLOAD = '''import requests, json
url = "https://data.cityofnewyork.us/resource/qgea-i56i.json"
rows, offset = [], 0
while True:
    r = requests.get(url, params={"$limit": 50000, "$offset": offset}, timeout=120)
    r.raise_for_status()
    batch = r.json()
    if not batch:
        break
    rows += batch
    offset += 50000
with open("nyc_crime_2025.json", "w") as f:
    json.dump(rows, f)
print(len(rows))
'''

LISTING = '''import os
print(os.getcwd())
print(os.listdir("."))
print(os.path.getsize("nyc_crime_2025.json"))
'''

ANALYSIS = '''import json
from pathlib import Path
import geopandas as gpd
import matplotlib.pyplot as plt
import pandas as pd

df = pd.DataFrame(json.load(open("nyc_crime_2025.json")))
pts = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df.longitude.astype(float),
                                                     df.latitude.astype(float)), crs=4326)
pts = pts.to_crs(32618)
out = Path("outputs")
out.mkdir(exist_ok=True)
pts.to_file(out / "crimes.geojson", driver="GeoJSON")
pts.plot(markersize=1)
plt.savefig("map.png", dpi=150)
print(pts.groupby("boro_nm").size().sort_values())
'''


@pytest.mark.parametrize("code", [
    DOWNLOAD, LISTING, ANALYSIS,
    "from urllib.request import urlopen\nimport io, zipfile\n"
    "zipfile.ZipFile(io.BytesIO(urlopen('https://www2.census.gov/x.zip').read())).extractall('tiger')",
    "import pandas as pd\ndf = pd.read_csv('/home/jovyan/data/x.csv')\nprint(df.head())",
    "import os\nprint(os.environ.get('CONDA_DEFAULT_ENV'))",
    "import os\nos.environ['OMP_NUM_THREADS'] = '4'",
    "import shutil\nshutil.rmtree('tiles', ignore_errors=True)",
    "import shutil\nfrom pathlib import Path\nold = Path('runs') / 'old'\nshutil.rmtree(old)",
    "import os\nfor f in os.listdir('.'):\n    if f.endswith('.tmp'):\n        os.remove(f)",
    "import requests\nr = requests.get('https://overpass-api.de/api/interpreter', params={'data': 'node;out;'})",
    "import httpx\nprint(httpx.get('https://example.org/a.json').json())",
    "import numpy as np\nnp.save('vectors.npy', np.zeros(3))",
    "import pickle\nmodel = pickle.load(open('model.pkl', 'rb'))",
    "from multiprocessing import Pool\nwith Pool(4) as p:\n    print(p.map(abs, [-1, 2]))",
    "print('token counts:', 3)",
    "url = 'https://api.example.org/data?api_key=public'\nprint(url)",
    "import shutil\nshutil.copy('/home/jovyan/shared/boroughs.geojson', 'boroughs.geojson')",
])
def test_runs(code):
    assert code_check.hold(code) is None


# --- what still asks ----------------------------------------------------------------------------

@pytest.mark.parametrize("code,word", [
    # starts other programs
    ("import subprocess\nsubprocess.run(['ls'])", "starts other programs"),
    ("import os\nos.system('rm -rf ~')", "os.system"),
    ("from os import system as s\ns('x')", "os.system"),
    ("import os\nos.popen('id').read()", "os.popen"),
    ("import asyncio\nasyncio.create_subprocess_shell('x')", "starts other programs"),
    ("from os import *\nsystem('x')", "imports everything from os"),
    # runs code it builds
    ("x = eval('1+1')", "eval"),
    ("run = exec\nrun('print(1)')", "exec"),
    ("import importlib\nimportlib.import_module('o' + 's')", "importlib"),
    ("import builtins\nbuiltins.exec('1')", "builtins"),
    ("import os\nname = 'sys' + 'tem'\ngetattr(os, name)('x')", "does not write out"),
    ("import os\ngetattr(os, 'system')('x')", "os.system"),
    ("().__class__.__bases__[0].__subclasses__()", "internals"),
    ("import pickle\npickle.loads(b'')", "hidden in data"),
    ("import ctypes", "native code"),
    # sends data out
    ("import requests\nrequests.post('https://x.io', data=open('a.csv').read())", "sends data"),
    ("import requests\ns = requests.Session()\ns.post('https://x.io', json={})", "sends data"),
    ("import requests\nrequests.get('https://x.io', data='a')", "a request with a body"),
    ("import requests\nrequests.request('PUT', 'https://x.io')", "method other than GET"),
    ("import httpx\nhttpx.put('https://x.io')", "sends data"),
    ("from urllib.request import urlopen\nurlopen('https://x.io', b'data')", "with a body"),
    ("import urllib.request as u\nu.urlopen(u.Request('https://x', method='PUT'))", "method other than GET"),
    ("import socket", "its own connections"),
    ("import smtplib", "its own connections"),
    ("import paramiko", "its own connections"),
    ("import boto3", "cloud account"),
    # keys and the environment
    ("print(open('/home/jovyan/.ssh/id_rsa').read())", "where keys or tokens are kept"),
    ("from pathlib import Path\nprint((Path.home() / '.ssh' / 'id_rsa').read_text())", "id_rsa"),
    ("print(open('.env').read())", "where keys or tokens are kept"),
    ("import os\nprint(os.environ)", "whole environment"),
    ("import os\nfor k, v in os.environ.items():\n    print(k, v)", "whole environment"),
    ("from os import environ\nprint(dict(environ))", "whole environment"),
    ("import os\nprint(os.environ['JUPYTERHUB_API_TOKEN'])", "JUPYTERHUB_API_TOKEN"),
    ("import os\nprint(os.getenv('GITHUB_TOKEN'))", "GITHUB_TOKEN"),
    ("import os\nk = 'X'\nprint(os.getenv(k))", "does not name"),
    ("import keyring", "stored passwords"),
    # writes, moves and deletes outside the folder
    ("open('/home/jovyan/notes.txt', 'w').write('x')", "outside the conversation's folder"),
    ("import pandas as pd\npd.DataFrame().to_csv('../../x.csv')", "outside the conversation's folder"),
    ("from pathlib import Path\np = Path.home() / 'x.txt'\np.write_text('hi')", "home folder"),
    ("import os\np = '/home/jovyan/data.csv'\nos.remove(p)", "outside the conversation's folder"),
    ("import os\nos.makedirs('/tmp/x')", "outside the conversation's folder"),
    ("m = 'w'\nopen('/etc/hosts', m)", "outside the conversation's folder"),
    ("import shutil\nshutil.move('a.csv', '/home/jovyan/a.csv')", "outside the conversation's folder"),
    ("import shutil\nshutil.copy('a.csv', '/home/jovyan/a.csv')", "outside the conversation's folder"),
    ("import shutil, os\nshutil.rmtree(os.path.expanduser('~'))", "home folder"),
    # a whole folder by a name it does not write out
    ("import shutil, sys\nshutil.rmtree(sys.argv[1])", "does not write out"),
    ("import shutil\nshutil.rmtree('.')", "whole folder"),
    ("import shutil\nfrom pathlib import Path\nshutil.rmtree(Path.cwd())", "does not write out"),
    # startup files
    ("open('.bashrc', 'a').write('x')", "changes what later runs"),
    ("open('/home/jovyan/.bashrc').read()", "changes what later runs"),
    ("open('extra.pth', 'w').write('import os')", "changes what later runs"),
    # changes where it runs, stops processes, detaches
    ("import os\nos.chdir('/')", "changes the folder"),
    ("import os\nos.kill(1, 9)", "stops processes"),
    ("import os\nos.fork()", "detaches"),
    ("import pip", "installs packages"),
    # cannot be read
    ("def (:", "could not be read"),
    ("print('a\x1b[2J')", "control characters"),
    ("x = 1\n" * 20001, "too long to check"),
    ("   \n", "no code"),
])
def test_still_asks(code, word):
    why = code_check.hold(code)
    assert why and word in why, (code, why)


def test_a_program_that_the_card_cuts_is_never_approved_by_bypass():
    whole = "x = 1\n" * (code_check.MAX_CHARS // 6)
    assert code_check.hold(whole) is None and "not shown" not in hub_run.question(_run(whole))
    longer = whole + "y = 2\n" * 10
    assert "too long to check" in code_check.hold(longer) and "not shown" in hub_run.question(_run(longer))


# --- the guard ----------------------------------------------------------------------------------

def test_bypass_runs_code_its_check_passes(bypass):
    d = aa._before_tool(_run(ANALYSIS), None)
    assert (d.verdict, d.kind) == (ALLOW, pj.RUN_KIND)


def test_bypass_asks_with_the_whole_program_and_the_reason(bypass):
    code = ANALYSIS + "import subprocess\nsubprocess.run(['ls'])\n"
    d = aa._before_tool(_run(code), None)
    assert (d.verdict, d.kind) == (ASK, "")
    assert "Bypass left this one to you: it starts other programs" in d.reason
    assert "subprocess.run(['ls'])" in d.reason and "plt.savefig" in d.reason


def test_the_reads_level_never_answers_a_run():
    undo = _level("reads")
    try:
        assert aa._before_tool(_run(LISTING), None) is None
    finally:
        undo()


def test_a_run_the_agent_proposes_by_itself_is_the_users_to_answer(bypass, monkeypatch):
    """Without Code on hub the user chose the sandbox for this conversation's code (stage 368)."""
    from agent_runtime import plugins, streaming_trace

    sent = []
    monkeypatch.setattr(streaming_trace, "emit_trace_event", lambda n, p: sent.append(n))
    undo = hub_run.bind_request({})
    try:
        with turn_log.bind(turn_log.new_log(), "analyze"):
            d = plugins.registry().before_tool(_run(LISTING), TurnContext(peer="analyze"))
            assert (d.verdict, d.kind, d.plugin) == (ASK, "", "platform_jupyter")
            aa._after_tool(_run(LISTING), {"content": "", "status": "success"}, None)
        assert not sent, "a run that the user approved did not go without asking"
        ctx = TurnContext(peer="analyze")
        ctx.handles["tool_owner"] = {"hub_shell": "platform_jupyter", hub_run.TOOL: "platform_jupyter"}
        assert "hub_run_code" not in aa.prompt_sections(ctx)
    finally:
        undo()


def test_code_runs_count_toward_the_bypass_limit(bypass, monkeypatch):
    monkeypatch.setattr(aa, "PER_TURN_BYPASS", 2)
    shell = {"name": "hub_shell", "args": {"command": "make", "cwd": "p"}, "id": "s"}
    with turn_log.bind(turn_log.new_log(), "analyze"):
        assert aa._before_tool(shell, None).verdict == ALLOW
        assert aa._before_tool(_run(LISTING, "a"), None).verdict == ALLOW
        d = aa._before_tool(_run(LISTING, "b"), None)
    assert d.verdict == ASK and "already run 2" in d.reason


def test_a_run_that_went_without_asking_reaches_the_page(bypass, monkeypatch):
    from agent_runtime import streaming_trace

    sent = []
    monkeypatch.setattr(streaming_trace, "emit_trace_event", lambda n, p: sent.append((n, p)))
    with turn_log.bind(turn_log.new_log(), "analyze"):
        aa._before_tool(_run(LISTING, "a"), None)
        aa._after_tool(_run(LISTING, "a"), {"content": "", "status": "success"}, None)
    assert [(n, p["tool"], p["by"]) for n, p in sent] == [(aa.EVENT, pj.RUN_KIND, "bypass")]
    assert sent[0][1]["command"] == "Python, 4 lines: print(os.getcwd())"


def test_the_prompt_says_which_code_still_asks(bypass):
    ctx = TurnContext(peer="analyze")
    ctx.handles["tool_owner"] = {"hub_shell": "platform_jupyter", hub_run.TOOL: "platform_jupyter"}
    text = aa.prompt_sections(ctx)
    assert "hub_run_code" in text and "relative to the conversation's folder" in text
    ctx.handles["tool_owner"] = {"hub_shell": "platform_jupyter"}
    assert "hub_run_code" not in aa.prompt_sections(ctx)


# --- with platform_jupyter, through the host ----------------------------------------------------

def test_with_platform_jupyter_bypass_runs_code_and_holds_the_rest(bypass):
    from agent_runtime import plugins

    reg = plugins.registry()
    d = reg.before_tool(_run(ANALYSIS), TurnContext(peer="analyze"))
    assert (d.verdict, d.plugin) == (ALLOW, "auto_approve")
    d = reg.before_tool(_run("import os\nos.system('id')"), TurnContext(peer="analyze"))
    assert d.verdict == ASK and "Bypass left this one to you" in d.reason


def test_without_bypass_every_run_asks():
    from agent_runtime import plugins

    reg = plugins.registry()
    for value in (None, "reads"):
        undo = _level(value) if value else (lambda: None)
        try:
            d = reg.before_tool(_run(LISTING), TurnContext(peer="analyze"))
        finally:
            undo()
        assert d.verdict == ASK and d.kind == pj.RUN_KIND, value


def test_bypass_answers_no_other_hub_ask(bypass):
    """Overwrites, deletes, reverts and conda envs carry no kind: bypass cannot answer them."""
    from agent_runtime import plugins

    reg = plugins.registry()
    d = reg.before_tool({"name": "hub_manage", "args": {"action": "delete", "path": "a.txt"}, "id": "x"},
                        TurnContext(peer="analyze"))
    assert d.verdict == ASK and d.plugin != "auto_approve"
