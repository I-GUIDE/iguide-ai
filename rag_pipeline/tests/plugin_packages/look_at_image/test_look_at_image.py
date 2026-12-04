"""The look_at_image plugin: reads an image the user attached and asks a vision model about it.

The tests never call Lumen or the network. build_llm, get_file_record, resolve_file_id and
lumen_offered are replaced on the package's module with fakes; a fake model records the message it
was given and returns a fixed answer. The test image's bytes are written to tmp_path.
"""
from __future__ import annotations

import base64
import json

from agent_runtime.plugins.packages import look_at_image as lai

# A 1x1 red PNG.
RED_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class _FakeModel:
    """Records the message it was given and returns a fixed answer."""

    def __init__(self, answer="Red"):
        self.answer = answer
        self.messages = None

    def invoke(self, messages):
        self.messages = messages
        return type("Reply", (), {"content": self.answer})()


def _tool():
    return lai._tools(None)[0]


def _patch(monkeypatch, *, record=None, path=None, offered=True, model=None):
    """Patch the four names the module uses, returning the fake model."""
    fake = _FakeModel()
    monkeypatch.setattr(lai, "build_llm", lambda provider, model: fake)
    monkeypatch.setattr(lai, "get_file_record", lambda file_id: record)
    monkeypatch.setattr(lai, "resolve_file_id", lambda file_id: path)
    monkeypatch.setattr(lai, "lumen_offered", lambda: offered)
    if model is not None:
        monkeypatch.setattr(lai, "vision_model", lambda: model)
    return fake


def test_the_message_carries_the_question_and_the_image_as_a_data_url(monkeypatch, tmp_path):
    img = tmp_path / "red.png"
    img.write_bytes(RED_PNG)
    fake = _patch(monkeypatch, record={"id": "f1"}, path=img, model="gemma-4-31b-it")

    result = json.loads(_tool().invoke({"file_id": "f1", "question": "What colour is it?"}))

    assert result["ok"] is True
    assert result["file_id"] == "f1"
    assert result["model"] == "gemma-4-31b-it"
    assert result["answer"] == "Red"

    message = fake.messages[0]
    blocks = message.content
    assert blocks[0] == {"type": "text", "text": "What colour is it?"}
    url = blocks[1]["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    assert url == "data:image/png;base64," + base64.b64encode(RED_PNG).decode("ascii")


def test_a_non_image_file_is_refused_and_names_the_image_types(monkeypatch, tmp_path):
    txt = tmp_path / "notes.txt"
    txt.write_bytes(b"just some text")
    _patch(monkeypatch, record={"id": "f2"}, path=txt)

    result = json.loads(_tool().invoke({"file_id": "f2"}))

    assert result["ok"] is False
    assert "png" in result["error"] and "jpeg" in result["error"]
    assert "gif" in result["error"] and "webp" in result["error"]


def test_a_missing_file_is_refused(monkeypatch, tmp_path):
    _patch(monkeypatch, record=None, path=tmp_path / "nope.png")

    result = json.loads(_tool().invoke({"file_id": "missing"}))

    assert result["ok"] is False
    assert "no file with that id" in result["error"]


def test_when_follows_lumen_offered(monkeypatch):
    _patch(monkeypatch, offered=True)
    assert lai._when(None) is True

    _patch(monkeypatch, offered=False)
    assert lai._when(None) is False