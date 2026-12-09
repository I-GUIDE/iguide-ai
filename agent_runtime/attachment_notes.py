"""The notes the chat service appends to a user's message when files are attached.

``agent_chat_service`` adds a paragraph naming the attached files to every turn that has any, so
the model knows their ids. Code that reads what the USER said must take that paragraph off
first: an approval reply arrives as "Approve" followed by the note, and a reply read whole is not
a plain yes (stage 323, measured on the prototype: four approvals of one call in a row, none
granted, because the notebook was attached).
"""
from __future__ import annotations

from typing import Tuple

#: The first sentence of each note; the chat service builds its notes from these.
FILE_IDS_NOTE = "Uploaded files are available to the agent via local file tools."
FILE_PATHS_NOTE = "Attached files are available to the agent via local file tools."
NOTES = (FILE_IDS_NOTE, FILE_PATHS_NOTE)


def split(text: str) -> Tuple[str, str]:
    """``(the user's own words, the notes after them)``; the notes part is "" when there are
    none. A note only counts as one where the chat service puts it: after a blank line."""
    raw = str(text or "")
    cut = -1
    for note in NOTES:
        at = raw.find("\n\n" + note)
        if at >= 0 and (cut < 0 or at < cut):
            cut = at
    if cut < 0:
        return raw.strip(), ""
    return raw[:cut].strip(), raw[cut:].strip()


def user_words(text: str) -> str:
    """The message without the attachment notes the chat service appended."""
    return split(text)[0]


__all__ = ["FILE_IDS_NOTE", "FILE_PATHS_NOTE", "NOTES", "split", "user_words"]
