"""Read an image the user attached and answer a question about it.

The agent's default model, Lumen deepseek-v4-flash, is text-only: Lumen lists its
``input_modalities`` as ``["text"]`` and answers an ``image_url`` block with HTTP 400, and the
agent never sends an image's pixels to any model. Lumen's gemma-4-31b-it reads images: sent a
16x16 red PNG, it answered "Red".

This plugin binds one tool, ``look_at_image``, that reads an uploaded image (png, jpeg, gif or
webp, up to 8 MB) and asks a vision model about it. The vision model is built with
``executor_factory.build_llm(provider="lumen", model=...)`` so the model proxy and Lumen's rules
apply, and the image is sent as a base64 data URL in one ``HumanMessage``. The model is the
``AGENT_VISION_MODEL`` environment variable, default ``gemma-4-31b-it``, and ``AGENT_VISION_PROVIDER``
names another provider than Lumen for it. Admin mode looks at its screenshots through ``ask`` (stage 408).

The tool is offered only while Lumen is offered (dev and local mode), unless another provider is named.
"""
from __future__ import annotations

import base64
import json
import os
from typing import Any, Dict, List, Sequence

from agent_runtime import model_proxy
from agent_runtime.executor_factory import build_llm, lumen_offered
from agent_runtime.file_store import get_file_record, resolve_file_id
from agent_runtime.plugins.manifest import BOTH, Plugin

#: The image types the tool reads, by their media type.
IMAGE_MEDIA_TYPES: Dict[str, str] = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}

#: The largest image the tool will read, in bytes (8 MB).
MAX_IMAGE_BYTES = 8 * 1024 * 1024

#: The default vision model, when AGENT_VISION_MODEL is not set.
DEFAULT_VISION_MODEL = "gemma-4-31b-it"


def vision_model() -> str:
    """The vision model to use, from AGENT_VISION_MODEL, default ``gemma-4-31b-it``."""
    return os.getenv("AGENT_VISION_MODEL") or DEFAULT_VISION_MODEL


def _provider() -> str:
    return (os.getenv("AGENT_VISION_PROVIDER") or "lumen").strip().lower()


def why_not() -> str:
    """Why no model here can look at a picture, or ``""``."""
    if _provider() != "lumen":
        return "" if os.getenv("AGENT_VISION_MODEL") else "AGENT_VISION_MODEL is not set"
    if not lumen_offered():
        return "AGENT_VISION_PROVIDER is not set, and Lumen is offered in dev and local mode only"
    return "" if os.getenv("LUMEN_API_KEY") or model_proxy.enabled() else "LUMEN_API_KEY is not set"


def media_type(data: bytes) -> str:
    """The media type of an image's bytes, or ``""`` when it is not one the tool reads.

    Detected from the file's signature, so the tool reads the image whatever its filename says.
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _answer_text(reply: Any) -> str:
    """The text of a model reply, whatever shape its content takes."""
    content = getattr(reply, "content", "")
    if isinstance(content, list):
        return " ".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return str(content or "")


def _refused(data: bytes) -> str:
    """Why ``data`` cannot be sent to a model, or ``""``."""
    if len(data) > MAX_IMAGE_BYTES:
        return "the file is over 8 MB; attach a smaller image"
    return "" if media_type(data) else "the file is not an image; this tool reads png, jpeg, gif and webp"


def ask(question: str, pictures: Sequence[bytes]) -> str:
    """What the vision model answers to ``question`` about ``pictures``, in their order. Raises ``ValueError``
    for one it cannot be sent, and what the provider raised."""
    from langchain_core.messages import HumanMessage

    blocks: List[Dict[str, Any]] = [{"type": "text", "text": question}]
    for data in pictures:
        if _refused(data):
            raise ValueError(_refused(data))
        blocks.append({"type": "image_url", "image_url": {"url": f"data:{media_type(data)};base64,{base64.b64encode(data).decode('ascii')}"}})
    model = build_llm(provider=_provider(), model=vision_model())
    return _answer_text(model.invoke([HumanMessage(content=blocks)]))


def _tools(ctx: Any) -> List[Any]:
    from langchain_core.tools import StructuredTool

    def look_at_image(file_id: str, question: str = "Describe this image.") -> str:
        """Read an image the user attached and answer a question about it.

        Reads png, jpeg, gif and webp images up to 8 MB. Use this when the user has attached an
        image and asks what is in it, or a question about its contents.

        Args:
            file_id: The id of the uploaded image file to look at.
            question: The question to answer about the image.
        """
        record = get_file_record(file_id)
        if record is None:
            return json.dumps({"ok": False, "error": "no file with that id"})
        try:
            path = resolve_file_id(file_id)
            data = path.read_bytes()
        except Exception as exc:  # noqa: BLE001 - a read failure is reported to the model
            return json.dumps({"ok": False, "error": f"could not read the file: {exc}"})
        if _refused(data):
            return json.dumps({"ok": False, "error": _refused(data)})
        try:
            return json.dumps({"ok": True, "file_id": file_id, "model": vision_model(), "answer": ask(question, [data])})
        except Exception as exc:  # noqa: BLE001 - a model failure is reported to the model
            return json.dumps({"ok": False,
                               "error": f"the vision model could not answer ({exc}); describe "
                                        "the image yourself or ask another way"})

    return [StructuredTool.from_function(
        func=look_at_image, name="look_at_image",
        description="Read an image the user attached and answer a question about it. Reads png, "
                    "jpeg, gif and webp images up to 8 MB.",
    )]


def _when(ctx: Any) -> bool:
    return _provider() != "lumen" or lumen_offered()


def _describe(tool, args, name):
    """Stage 322."""
    from agent_runtime import tool_phrases as phrases

    return phrases.join("Looking at", name(args.get("file_id"))) if tool == "look_at_image" else None


PLUGIN = Plugin(
    id="look_at_image", peers=BOTH, order=100, tools=_tools, when=_when, offer="install", describe=_describe,
    about="reads an image the user attached with a vision model and answers a question about it",
    enabled_by="Lumen is offered (dev and local mode), or AGENT_VISION_PROVIDER names another provider",
)