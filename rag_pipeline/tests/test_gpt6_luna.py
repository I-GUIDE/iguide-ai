"""gpt-6-luna can be the agent's model: effort, window and price are known (Stage 411)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agent_runtime import executor_factory as ef  # noqa: E402
from agent_runtime import model_pricing as mp  # noqa: E402


def test_tools_on_gpt6_luna_are_sent_effort_none():
    assert ef.resolve_effort("gpt-6-luna", None) == "none"
    assert ef.resolve_effort("gpt-6-luna", "high") == "none"
    assert ef.supports_temperature("gpt-6-luna")


def test_a_per_request_build_carries_the_required_effort(monkeypatch):
    monkeypatch.setenv("OPENAI_KEY", "test-key")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    llm = ef.build_llm(provider="openai", model="gpt-6-luna", reasoning_effort="medium")
    assert llm.reasoning_effort == "none" and llm.temperature == 0.0


def test_its_measured_window_not_the_floor():
    class M:
        model_name = "gpt-6-luna"
    assert ef._model_context_window(M()) == 922_000


def test_a_call_is_priced_so_the_daily_budget_counts_it():
    got = mp.call_cost("gpt-6-luna", 1000, 500, cached_input_tokens=200)
    # 800 x 0.10 + 200 x 0.01 + 500 x 0.50, per million
    assert got == pytest.approx((800 * 0.10 + 200 * 0.01 + 500 * 0.50) / 1e6)


def test_the_picker_offers_it():
    assert "gpt-6-luna" in ef._OPENAI_MODELS
