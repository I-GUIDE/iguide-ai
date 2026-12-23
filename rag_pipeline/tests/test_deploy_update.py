"""Stage 380: ``deploy/update.py`` waits for the turns under way before it starts the new agent.

A stand-in takes the place of ``docker``. In the last test it runs what the command sends into the agent's container, against
the agent's own server.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

pytest.importorskip("flask")
pytest.importorskip("requests")

import api.server as server  # noqa: E402
import test_gateway_turn_jobs as jobs  # noqa: E402
from gateway import pause  # noqa: E402
from test_gateway_turn_jobs import KEY, _serve, events_in, post  # noqa: E402

agent, store = jobs.agent, jobs.store       # its fixtures
ON, OFF, LOOK, SAVED = "pause on", "pause off", "look agent-api", "look gateway"


@pytest.fixture
def update(monkeypatch):
    spec = importlib.util.spec_from_file_location("deploy_update", ROOT / "deploy" / "update.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "LOOK_S", 0)
    monkeypatch.setattr(module, "STARTS_MIN", 0.1)
    return module


class Docker:
    """``docker compose`` on a machine where the servers in ``turns`` run. Each says one thing after the other, and then
    the last for ever. ``known`` are the services of the compose files, ``runs`` those that run already, ``fails`` the
    calls that go wrong."""

    def __init__(self, turns, known=None, runs=None, fails=()):
        self.turns, self.fails, self.calls = turns, fails, []
        self.known, self.runs = known or [*turns, "mcp-server"], [*turns, "mcp-server"] if runs is None else runs

    def inside(self, service, program):
        said = self.turns[service]
        now = said.pop(0) if len(said) > 1 else said[0]
        if isinstance(now, BaseException):
            raise now
        return now and json.dumps({"status": "healthy", **now})

    def __call__(self, argv, **kwargs):
        assert argv[:2] == ["docker", "compose"] and Path(kwargs["cwd"]) == ROOT
        args, said = argv[2:], ""
        call = " ".join(args)
        if args[0] == "exec":
            assert args[1] == "-T" and args[3] == "python"          # -T: it may run where there is no terminal
            pauses = args[4:6] == ["-m", "gateway.pause"]
            call = f"pause {args[6]}" if pauses else f"look {args[2]}"
            if call not in self.fails:
                assert not pauses or args[2] == "agent-api"
                said = "done" if pauses and type(self) is Docker else self.inside(args[2], args[4:])
        elif args[0] == "ps":
            said = "\n".join(self.runs)
        elif args[0] == "config":
            said = "\n".join(self.known)
        self.calls.append(call)
        return subprocess.CompletedProcess(argv, int(call in self.fails or said is None), said or "", "")


def working(n, waiting=0):
    return {"turns": {"working": n, "waiting": waiting}}


def run(monkeypatch, update, docker, *args):
    with monkeypatch.context() as inside:
        inside.setattr(subprocess, "run", docker)
        return update.main(list(args)), [c for c in docker.calls if not c.startswith(("ps", "config"))]


def test_it_builds_first_then_waits_for_every_turn_and_then_starts(monkeypatch, update, capsys):
    docker = Docker({"agent-api": [working(2), working(1, waiting=1), working(1), working(0)]})
    code, calls = run(monkeypatch, update, docker)
    assert code == 0 and calls == ["build", ON, *[ON, LOOK] * 4, "up -d", LOOK, OFF]
    said = capsys.readouterr().out
    assert said.count("Waiting for 2 turns to end.") == said.count("Waiting for 1 turn to end.") == 1
    assert "The agent answers." in said


def test_behind_the_gateway_a_turn_ends_when_it_is_saved(monkeypatch, update, capsys):
    docker = Docker({"gateway": [working(1), working(1), working(0)], "agent-api": [working(1), working(0)]})
    code, calls = run(monkeypatch, update, docker, "--no-build")
    # The agent is asked first: the other way round, a turn could be missed as it goes from the one to the other.
    assert code == 0 and calls == [ON, *[ON, LOOK, SAVED] * 3, "up -d", LOOK, SAVED, OFF]
    said = capsys.readouterr().out                                  # both servers count the same turn
    assert said.count("Waiting for") == said.count("Waiting for 1 turn to end.") == 1


def test_one_service_is_updated_alone(monkeypatch, update):
    code, calls = run(monkeypatch, update, Docker({"agent-api": [working(0)]}), "agent-api")
    assert code == 0 and calls == ["build agent-api", ON, ON, LOOK, "up -d --no-deps agent-api", LOOK, OFF]


def test_turns_that_do_not_end_in_time_are_left_alone(monkeypatch, update, capsys):
    code, calls = run(monkeypatch, update, Docker({"agent-api": [working(1)]}), "--wait", "0")
    assert code == 1 and calls == ["build", ON, ON, LOOK, OFF]
    assert "did not end within 0 minutes. Nothing was changed" in capsys.readouterr().out


def test_an_agent_that_does_not_say_is_not_replaced(monkeypatch, update, capsys):
    """Two looks that went unanswered are not enough to give up."""
    docker = Docker({"agent-api": [working(1), None, None, working(1), None]})
    code, calls = run(monkeypatch, update, docker)
    assert code == 1 and calls == ["build", ON, *[ON, LOOK] * (4 + update.SILENT), OFF]
    assert "watchdog" in capsys.readouterr().out
    for turns in ({"agent-api": [{"service": "rag-pipeline"}]},     # it answers, and counts nothing
                  {"agent-api": [working(0)], "gateway": [None]}):
        docker = Docker(turns)
        assert run(monkeypatch, update, docker)[0] == 1 and "up -d" not in docker.calls


def test_an_agent_that_cannot_be_paused_is_replaced_only_when_asked(monkeypatch, update, capsys):
    code, calls = run(monkeypatch, update, Docker({"agent-api": [working(1)]}, fails=[ON]))
    assert code == 1 and calls == ["build", ON] and "--now" in capsys.readouterr().out
    code, calls = run(monkeypatch, update, Docker({"agent-api": [working(1)]}, fails=[ON]), "--now")
    assert code == 0 and calls == ["build", "up -d", LOOK]


@pytest.mark.parametrize("failing", ["build", "ps --services --status running", "config --services"])
def test_nothing_is_changed_when_docker_compose_fails(monkeypatch, update, capsys, failing):
    code, calls = run(monkeypatch, update, Docker({"agent-api": [working(0)]}, fails=[failing]))
    assert code == 1 and not {*calls} - {"build"} and "Nothing was changed" in capsys.readouterr().out


def test_a_gateway_that_this_checkout_does_not_name_stops_it(monkeypatch, update, capsys):
    """Compose would start the agent from docker-compose.yml alone, with all that the gateway keeps away from it."""
    docker = Docker({"gateway": [working(0)], "agent-api": [working(0)]}, known=["agent-api", "mcp-server"])
    assert run(monkeypatch, update, docker) == (1, []) and "profile in .env" in capsys.readouterr().out


def test_an_agent_that_was_left_as_it_is_takes_questions_again(monkeypatch, update):
    code, calls = run(monkeypatch, update, Docker({"agent-api": [working(0)]}, fails=["up -d"]))
    assert code == 1 and calls[-2:] == ["up -d", OFF]
    code, calls = run(monkeypatch, update, Docker({"agent-api": [working(1), KeyboardInterrupt()]}))
    assert code == 130 and calls[-1] == OFF and "up -d" not in calls


def test_where_no_agent_runs_there_is_nothing_to_wait_for_before_it_starts(monkeypatch, update):
    docker = Docker({"agent-api": [None, working(0)]}, runs=[])
    monkeypatch.setattr(update.time, "sleep", lambda s: None)
    assert run(monkeypatch, update, docker) == (0, ["build", "up -d", LOOK, LOOK])
    assert run(monkeypatch, update, Docker({}, known=["mcp-server"]), "--no-build") == (0, ["up -d"])


def test_it_waits_until_the_new_one_answers_whatever_its_version(monkeypatch, update, capsys):
    monkeypatch.setattr(update.time, "sleep", lambda s: None)
    older = {"service": "rag-pipeline"}
    docker = Docker({"agent-api": [working(0), None, None, older]})
    code, calls = run(monkeypatch, update, docker)
    assert code == 0 and calls[-5:] == ["up -d", LOOK, LOOK, LOOK, OFF]
    monkeypatch.setattr(update, "STARTS_MIN", 0)
    code, calls = run(monkeypatch, update, Docker({"agent-api": [working(0), None]}))
    assert code == 1 and calls[-1] == OFF and "does not answer after" in capsys.readouterr().out


def test_the_agent_itself_understands_the_command(monkeypatch, update, agent, store):
    """What the command sends is run as it is, against the agent's server: a turn under way, and a question meanwhile."""
    client, turn = agent
    monkeypatch.setattr(update, "SERVERS", {"agent-api": int(_serve(server.app).rsplit(":", 1)[1])})
    turn.says("status")
    post(client, turnKey=KEY).close()
    meanwhile, really = [], subprocess.run

    class Compose(Docker):
        def inside(self, service, program):
            done = really([sys.executable, *program], cwd=ROOT, capture_output=True, text=True, timeout=60)
            assert done.returncode == 0, done.stderr
            if program[0] == "-c" and not meanwhile:
                assert json.loads(done.stdout)["turns"] == working(1)["turns"]
                meanwhile.append(post(client).status_code)
                threading.Timer(0.3, turn.says, ["response", None]).start()
            return done.stdout

        def __call__(self, argv, **kwargs):
            if argv[2] == "up":
                meanwhile.append(events_in(post(client, turnKey=KEY).get_data())[-1][1])
            return super().__call__(argv, **kwargs)

    code, calls = run(monkeypatch, update, Compose({"agent-api": []}), "--no-build")
    assert code == 0 and calls[-3:] == ["up -d", LOOK, OFF]
    assert meanwhile == [503, "result"]                             # refused; and what was under way had its answer
    assert turn.begun == 1 and not (store.parent / pause.FILE).exists()
