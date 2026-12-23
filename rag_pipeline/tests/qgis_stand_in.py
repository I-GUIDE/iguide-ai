"""A stand-in for QGIS, for the tests of what is around it (architecture stage 370).

It takes the place of ``qgis_job.start``: it is given a call's folder, as the container is, and leaves files and
an answer there. The folder, the copies in it and what is kept of it are the real ones."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Tuple

from agent_runtime import code_execution
from rag_pipeline import qgis_job

PNG = b"\x89PNG\r\n\x1a\n"


#: ``qgis_process`` as far as the worker talks to it. What it "makes" is what it was given.
PROGRAM = '''#!{python}
import json, os, sys, time

flag, what, algorithm = sys.argv[1:4]
kinds = {{"OUTPUT": "sink", "RASTER": "rasterDestination", "REPORT": "fileDestination", "FOLDER": "folderDestination"}}
if what == "help":
    print(json.dumps({{"parameters": {{name: {{"type": {{"id": kind}}, "raw_definition": {{"file_filter": "HTML files (*.html *.htm)"}}}}
                                     for name, kind in kinds.items()}},
                      "provider_details": {{"default_vector_file_extension": "gpkg", "default_raster_file_extension": "tif"}}}}))
    sys.exit()
given = json.load(sys.stdin)
with open("../ran", "a") as ran:                            # beside its outputs, and none of them
    ran.write(algorithm + " ")
if algorithm == "test:slow":
    time.sleep(120)
if algorithm == "test:fails":
    sys.exit("it cannot be done")
for name in kinds:
    if name == "FOLDER" and name in given["inputs"]:
        os.makedirs(given["inputs"][name])
    elif name in given["inputs"]:
        with open(given["inputs"][name], "w") as made:
            json.dump(given, made)
print(json.dumps({{"log": {{}}, "results": {{**given["inputs"], "ENVIRONMENT": sorted(os.environ)}}}}))
'''


def program(folder: Path) -> Path:
    """``PROGRAM``, to be run as ``qgis_process``."""
    there = folder / "qgis_process"
    there.write_text(PROGRAM.format(python=sys.executable))
    there.chmod(0o755)
    return there


class Failed(Exception):
    """What an algorithm raises to end as qgis_process does when it fails: a message on stderr and code 1."""


def copied(algorithm: str, inputs: Mapping[str, Any], out: Path) -> Dict[str, Any]:
    """An algorithm whose output is its input."""
    given = Path(str(inputs.get("INPUT") or ""))
    (out / inputs["OUTPUT"]).write_bytes(given.read_bytes() if given.is_file() else b"made")
    return {"OUTPUT": inputs["OUTPUT"]}


class Qgis:
    """``algorithm`` does one step of qgis_process and returns its results. The operations of PyQGIS answer as
    ``worker`` says, by name, each ``(spec, out) -> answer``."""

    def __init__(self, monkeypatch, tmp_path: Path, algorithm: Callable[..., Dict[str, Any]] = copied,
                 **worker: Callable[..., Dict[str, Any]]) -> None:
        monkeypatch.setenv(code_execution.WORK_ROOT_ENV, str(tmp_path / "work"))
        monkeypatch.setattr(qgis_job, "start", self._start)
        self.algorithm = algorithm
        self.worker = {"layer_summary": lambda spec, out: {"ok": True, "layer_path": spec["layer_path"], "name": "layer"},
                       "map_frame": lambda spec, out: {"ok": True, "extent_3857": {"xmin": 0, "ymin": 0, "xmax": 1000, "ymax": 1000}},
                       "render_map": self._drawn, **worker}
        #: What was started, with its spec, and the files that lay in the folder at that moment.
        self.asked: List[Tuple[str, Dict[str, Any], Dict[str, bytes]]] = []
        self.jobs = tmp_path / "work" / "qgis_jobs"

    @property
    def steps(self) -> List[Tuple[str, Dict[str, Any]]]:
        """Each algorithm that was run, and its inputs."""
        return [(step["args"][-1], step["given"]["inputs"]) for what, spec, _ in self.asked if what == "process"
                for step in spec["steps"] if "given" in step]

    def left(self) -> List[str]:
        return [path.name for path in self.jobs.iterdir()] if self.jobs.is_dir() else []

    @staticmethod
    def _drawn(spec: Mapping[str, Any], out: Path) -> Dict[str, Any]:
        (out / spec["output_filename"]).write_bytes(PNG)
        return {"ok": True, "output_path": str(out / spec["output_filename"]), "layer_count": len(spec["layers"])}

    def _process(self, spec: Mapping[str, Any], out: Path) -> Dict[str, Any]:
        done: List[Dict[str, Any]] = []
        for step in spec["steps"]:
            try:
                results = self.algorithm(step["args"][-1], (step.get("given") or {}).get("inputs") or {}, out)
                done.append({"name": step["name"], "returncode": 0, "stdout": json.dumps({"log": {}, "results": results}), "stderr": ""})
            except Failed as exc:
                done.append({"name": step["name"], "returncode": 1, "stdout": "", "stderr": str(exc)})
                break
        return {"ok": done[-1]["returncode"] == 0, "steps": done}

    def _start(self, operation: str, folder: Path, timeout: float, python: str) -> Tuple[int, str, str]:
        spec = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
        there = {str(path.relative_to(folder)): path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file()}
        self.asked.append((operation, spec, there))
        answer = self._process(spec, folder / "out") if operation == "process" else self.worker[operation](spec, folder / "out")
        Path(spec["result_path"]).write_text(json.dumps(answer), encoding="utf-8")
        return (0 if answer.get("ok") else 1), "", ""
