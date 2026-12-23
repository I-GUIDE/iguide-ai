"""The user guide names buttons and labels as the page shows them (stage 399)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUIDE = (ROOT / "docs" / "user-guide.md").read_text(encoding="utf-8")

# Bold words that stress something and are no label.
STRESS = {"give an example whose right answer you know", "Variables live in the kernel, and the kernel ends.",
          "Your changes are kept", "Code has no internet access.", "A cell stops"}


def labels():
    return sorted(set(re.findall(r"\*\*([^*\n]+)\*\*", GUIDE)))


def test_every_label_in_the_guide_is_on_the_page():
    page = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "map-ui-prototype" / "src").rglob("*.ts*")
                     if not p.name.endswith(".check.ts"))
    shown = [name for name in labels() if name not in STRESS]
    assert len(shown) > 25, "the guide marks a label with two stars on each side"
    # As its own text: between tags or quotes, or at the start of one, as a title with an explanation is.
    missing = [name for name in shown if not re.search(rf"""[>}}'"`{{(]\s*{re.escape(name)}(?![\w])""", page)]
    assert not missing, f"the page has no such label any more, so change the guide: {missing}"


def test_what_is_only_stressed_is_in_the_guide():
    assert STRESS <= set(labels())


def test_the_limits_the_guide_names_are_the_real_ones():
    from agent_runtime import live_kernels
    from agent_runtime.plugins.packages.notebook import protocol

    assert live_kernels.kernels_each() == 2 and "which is two in most deployments" in GUIDE
    assert live_kernels.idle_seconds() == 1800 and "after half an hour without use" in GUIDE
    assert protocol.MAX_OUTPUT == 20_000_000 and "more than 20 MB" in GUIDE
