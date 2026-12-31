"""Lumen deepseek-v4.1-flash replaces deepseek-v4-flash, which Lumen no longer serves (Stage 412)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agent_runtime import executor_factory as ef  # noqa: E402


def test_the_lumen_default_is_a_model_lumen_still_serves():
    assert ef._LUMEN_DEFAULT_MODEL == "deepseek-v4.1-flash"
    assert ef._LUMEN_FALLBACK_MODELS[0] == "deepseek-v4.1-flash"
    assert "deepseek-v4-flash" not in ef._LUMEN_FALLBACK_MODELS


def test_its_published_window_not_the_floor_nor_its_predecessors():
    class M:
        model_name = "deepseek-v4.1-flash"
    assert ef._model_context_window(M()) == 1_048_570

    class Old:
        model_name = "deepseek-v4-flash"
    assert ef._model_context_window(Old()) == 511_994
