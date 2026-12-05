"""A skill's card names each script's language (architecture stage 292; plugin-system-plan.md,
"Skills", "What the card shows: ... each script's language").

A skill's scripts run only in the sandbox, but the person installing it decides on what the card
shows. The language is read from the file name, or from the first line (`#!`) when the name has no
extension, and a script neither tells is said to be unrecognised rather than left out.
"""
from __future__ import annotations

import pytest

from agent_runtime import identity, user_skills

ALICE = "http://cilogon.org/serverE/users/137206"

SKILL_MD = b"""---
name: flood-depth
description: >
  Estimates flood depth over a county from a DEM. Use when the user asks
  for flood depth or inundation at a water level.
license: Apache-2.0
---
# Flood depth

1. Run scripts/depth.py.
"""


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))


@pytest.mark.parametrize("path,head,language", [
    ("scripts/depth.py", b"import sys\n", "Python"),
    ("scripts/fetch.sh", b"curl -s x\n", "shell"),
    ("scripts/plot.R", b"x <- 1\n", "R"),
    ("scripts/run.js", b"console.log(1)\n", "JavaScript"),
    ("scripts/tool", b"#!/usr/bin/env python3\nprint(1)\n", "Python"),
    ("scripts/go", b"#!/bin/bash\necho hi\n", "shell"),
    ("scripts/model", b"#!/usr/bin/env Rscript\n", "R"),
    ("scripts/blob", b"\x00\x01\x02", "not recognised"),
])
def test_the_language_of_a_script(path, head, language):
    assert user_skills.script_language(path, head) == language


def test_the_card_names_each_scripts_language_and_nothing_for_other_files():
    files = {"SKILL.md": SKILL_MD, "scripts/depth.py": b"print(1)\n",
             "scripts/tool": b"#!/bin/sh\necho 1\n", "references/notes.md": b"# Notes\n"}
    record = user_skills.create(identity.User(id=ALICE, role=4), files)
    card = {f["path"]: f.get("language") for f in user_skills.view(record, identity.User(id=ALICE, role=4))["files"]}
    assert card == {"SKILL.md": None, "references/notes.md": None,
                    "scripts/depth.py": "Python", "scripts/tool": "shell"}


def test_a_record_stored_before_languages_still_shows_them_from_the_name():
    files = {"SKILL.md": SKILL_MD, "scripts/depth.py": b"print(1)\n"}
    user = identity.User(id=ALICE, role=4)
    record = user_skills.create(user, files)
    for f in record["files"]:
        f.pop("language", None)                      # the shape stored before stage 292
    card = {f["path"]: f.get("language") for f in user_skills.view(record, user)["files"]}
    assert card["scripts/depth.py"] == "Python"
