"""A calculation starts no more threads than it has processors (architecture stage 387).

numpy, scikit-learn and torch start a thread for each processor of the machine, in a container that gets two of
them as well. When the processors are busy, such threads mostly wait for one another. Under test: a run and a
live kernel get one thread for each processor of theirs, and it sleeps while it waits; the images of the agent and
of the text model calculate with one; and the one variable that says so reaches each library that has threads.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_runtime import code_execution as ce
from rag_pipeline.tests.test_image_skill_roots import _instructions

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("cpus, threads", [("2.0", "2"), ("8", "8"), ("1.5", "1"), ("0.5", "1")])
def test_code_gets_a_thread_for_each_of_its_processors(tmp_path, cpus, threads):
    docker = ce.DockerCodeExecutor(image="img", cpus=cpus)
    for argv in (docker.build_argv(tmp_path, "n"), docker.build_kernel_argv(tmp_path, "n", "")):
        assert argv[argv.index("--cpus") + 1] == cpus
        env = dict(value.split("=", 1) for flag, value in zip(argv, argv[1:]) if flag == "--env")
        assert env["OMP_NUM_THREADS"] == threads
        assert (env["OMP_WAIT_POLICY"], env["OPENBLAS_THREAD_TIMEOUT"]) == ("passive", "4"), "it sleeps while it waits"
        assert argv.index("img") > max(n for n, part in enumerate(argv) if part == "--env"), "before the image"


@pytest.mark.parametrize("folder", ["rag_pipeline", "embedding-server"])
def test_the_agent_and_the_text_model_calculate_with_one(folder):
    """Several turns and services share the processors. A grade, a try, QGIS and a user's own agent run from the
    agent's image too."""
    env = {}
    for instruction, args in _instructions((ROOT / folder / "Dockerfile").read_text(encoding="utf-8")):
        if instruction == "ENV":
            env.update(pair.split("=", 1) for pair in args)
    assert env["OMP_NUM_THREADS"] == "1"


def test_one_variable_reaches_every_library_that_has_threads():
    code = """if True:
        import json, numpy, scipy.linalg, sklearn.cluster, threadpoolctl
        try:
            import torch
        except ImportError:
            pass
        print(json.dumps([(found["filepath"], found["num_threads"]) for found in threadpoolctl.threadpool_info()]))"""
    env = {name: value for name, value in os.environ.items() if not name.endswith("_NUM_THREADS")}
    done = subprocess.run([sys.executable, "-c", code], env={**env, "OMP_NUM_THREADS": "1"}, capture_output=True,
                          text=True, timeout=120)
    found = json.loads(done.stdout.splitlines()[-1])
    assert found and all(threads == 1 for _, threads in found), found
