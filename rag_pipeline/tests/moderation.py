"""A moderator's part, for tests that need an item everyone sees (architecture stage 367)."""
from __future__ import annotations

from agent_runtime import catalogue, identity

MODERATOR = identity.User(id="http://cilogon.org/serverE/users/3", role=3)


def approve(item_id):
    """The version that waits, approved."""
    record = catalogue._store(item_id)._read_def(item_id)
    return catalogue.decide(MODERATOR, item_id, "approve", version=catalogue.waiting(record))


def listed(owner, item_id):
    """*owner*'s item, listed as it is now: they ask for it, and a moderator approves."""
    record = catalogue.ask(owner, item_id)
    return approve(item_id) if catalogue.waiting(record) else record


def taken_down(item_id, reason=""):
    return catalogue.decide(MODERATOR, item_id, "take_down", reason=reason)
