"""Rules written as data, which the host applies (plugin-system-plan.md, "Four ways a plugin can
take part in the loop", route 1; architecture stage 119).

A rule restricts; it never permits. Two kinds:

- **A tool rule** answers *ask* or *deny* for a call to named tools whose arguments match::

      {"id": "big-tract-fetch", "kind": "tool", "tool": "admin_boundary",
       "if": {"subdivide": {"eq": "tracts"}}, "then": "ask",
       "reason": "Fetching every tract of a county is a large download. Go ahead?"}

  *ask* is the approval of stage 108: the call does not run until the user approves exactly it,
  and the turn ends on the question. *deny* returns the reason to the model in place of a result.
  Every condition in ``if`` must hold. A condition on an argument the call does not pass is false,
  except ``{"missing": true}``.

- **An answer rule** checks the finished answer, once, when named tools ran in the turn::

      {"id": "name-the-dates", "kind": "answer", "when_tool": ["embed_region", "embed_zones"],
       "must_mention_any": ["20\\d\\d"], "message": "Say which dates the embedding covers."}

  If the answer mentions none of the patterns, the model gets ``message`` as an observation and
  one retry (the ``turn_end_check`` hook; it speaks where the loop writes the answer).

Rules come from two places: the deployment's file (``AGENT_RULES_FILE``, JSON, read once and
validated, so a bad file stops the boot) and each signed-in user's own list (``user_rules``,
``GET/PUT /agent/rules``). They are applied by the built-in ``rules`` plugin. Since every rule
only restricts, a user's rules cannot loosen the deployment's or anyone else's.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

FILE_ENV = "AGENT_RULES_FILE"
MAX_RULES = 50
MAX_TEXT = 400
KINDS = ("tool", "answer")
VERDICTS = ("ask", "deny")
OPS = ("eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "contains", "missing", "present",
       "host_in", "host_not_in", "matches")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_LOCK = threading.Lock()


class RuleError(ValueError):
    """A rule that cannot be applied, with what is wrong with it."""


# --- validation -----------------------------------------------------------------------------

def _names(value: Any, where: str) -> List[str]:
    names = [value] if isinstance(value, str) else value
    if not isinstance(names, list) or not names or not all(
            isinstance(n, str) and _NAME_RE.match(n) for n in names):
        raise RuleError(f"{where} must name one tool or a list of tool names")
    return list(names)


def _check_condition(arg: str, cond: Any, where: str) -> None:
    if not isinstance(arg, str) or not re.match(r"^[A-Za-z_][A-Za-z0-9_.]{0,63}$", arg):
        raise RuleError(f"{where}: {arg!r} is not an argument name")
    if not isinstance(cond, Mapping) or len(cond) != 1:
        raise RuleError(f"{where}.{arg}: a condition is one operator and its value, e.g. {{\"gt\": 500}}")
    (op, value), = cond.items()
    if op not in OPS:
        raise RuleError(f"{where}.{arg}: unknown operator {op!r}; operators: {', '.join(OPS)}")
    if op in ("gt", "gte", "lt", "lte") and not (isinstance(value, (int, float)) and not isinstance(value, bool)):
        raise RuleError(f"{where}.{arg}: {op} compares with a number")
    if op in ("in", "not_in", "host_in", "host_not_in") and not (isinstance(value, list) and value):
        raise RuleError(f"{where}.{arg}: {op} takes a non-empty list")
    if op in ("missing", "present") and value is not True:
        raise RuleError(f"{where}.{arg}: {op} takes true")
    if op == "matches":
        try:
            re.compile(str(value))
        except re.error as exc:
            raise RuleError(f"{where}.{arg}: matches is not a valid pattern: {exc}") from None


def validate_rule(rule: Any, where: str = "rule") -> Dict[str, Any]:
    """The rule, checked. Raises ``RuleError`` naming what is wrong."""
    if not isinstance(rule, Mapping):
        raise RuleError(f"{where} must be an object")
    rid = rule.get("id")
    if not isinstance(rid, str) or not _ID_RE.match(rid):
        raise RuleError(f"{where}: id must be lowercase letters, digits and hyphens")
    where = f"rule {rid}"
    kind = rule.get("kind")
    if kind not in KINDS:
        raise RuleError(f"{where}: kind must be one of {', '.join(KINDS)}")
    out: Dict[str, Any] = {"id": rid, "kind": kind}
    if kind == "tool":
        out["tool"] = _names(rule.get("tool"), f"{where}: tool")
        conds = rule.get("if") or {}
        if not isinstance(conds, Mapping) or len(conds) > 10:
            raise RuleError(f"{where}: if must be an object of at most 10 conditions")
        for arg, cond in conds.items():
            _check_condition(arg, cond, f"{where}: if")
        out["if"] = {str(k): dict(v) for k, v in conds.items()}
        if rule.get("then") not in VERDICTS:
            raise RuleError(f"{where}: then must be ask or deny (a rule never allows)")
        out["then"] = rule["then"]
        reason = rule.get("reason")
        if not isinstance(reason, str) or not 0 < len(reason.strip()) <= MAX_TEXT:
            raise RuleError(f"{where}: reason needs 1 to {MAX_TEXT} characters; the user or the "
                            "model reads it")
        out["reason"] = reason.strip()
    else:
        if rule.get("when_tool") is not None:
            out["when_tool"] = _names(rule.get("when_tool"), f"{where}: when_tool")
        patterns = rule.get("must_mention_any")
        if not isinstance(patterns, list) or not 0 < len(patterns) <= 10:
            raise RuleError(f"{where}: must_mention_any must list 1 to 10 patterns")
        for p in patterns:
            try:
                re.compile(str(p))
            except re.error as exc:
                raise RuleError(f"{where}: {p!r} is not a valid pattern: {exc}") from None
        out["must_mention_any"] = [str(p) for p in patterns]
        message = rule.get("message")
        if not isinstance(message, str) or not 0 < len(message.strip()) <= MAX_TEXT:
            raise RuleError(f"{where}: message needs 1 to {MAX_TEXT} characters")
        out["message"] = message.strip()
    return out


def validate_rules(rules: Any, where: str = "rules") -> List[Dict[str, Any]]:
    if not isinstance(rules, list):
        raise RuleError(f"{where} must be a list")
    if len(rules) > MAX_RULES:
        raise RuleError(f"{where}: at most {MAX_RULES} rules")
    out = [validate_rule(r, f"{where}[{i}]") for i, r in enumerate(rules)]
    ids = [r["id"] for r in out]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise RuleError(f"{where}: ids repeat: {', '.join(dupes)}")
    return out


# --- where rules come from ------------------------------------------------------------------

_DEPLOYMENT: Dict[str, Any] = {"path": None, "rules": []}


def deployment_rules() -> List[Dict[str, Any]]:
    """The deployment's rules (``AGENT_RULES_FILE``), read once per path. A file that is missing
    or invalid raises: rules a deployment meant to apply must not silently apply nothing."""
    path = (os.getenv(FILE_ENV) or "").strip()
    with _LOCK:
        if path == _DEPLOYMENT["path"]:
            return list(_DEPLOYMENT["rules"])
        rules: List[Dict[str, Any]] = []
        if path:
            try:
                data = json.loads(Path(path).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise RuleError(f"{FILE_ENV}={path}: {exc}") from None
            rules = validate_rules(data.get("rules") if isinstance(data, Mapping) else data,
                                   where=FILE_ENV)
        _DEPLOYMENT.update(path=path, rules=rules)
        return list(rules)


def _user_path(user_id: str) -> Path:
    from agent_runtime.file_store import storage_root

    directory = storage_root() / "rules"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{hashlib.sha256(user_id.encode('utf-8')).hexdigest()[:32]}.json"


def user_rules(user_id: Optional[str]) -> List[Dict[str, Any]]:
    """A signed-in user's own rules; none for nobody. An unreadable file is no rules, logged."""
    if not user_id:
        return []
    try:
        data = json.loads(_user_path(user_id).read_text(encoding="utf-8"))
        return validate_rules(data, where="your rules")
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        logger.warning("rules: could not read a user's rules: %s", exc)
        return []


def save_user_rules(user_id: str, rules: Any) -> List[Dict[str, Any]]:
    checked = validate_rules(rules, where="your rules")
    path = _user_path(user_id)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(checked, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return checked


def rules_for_turn() -> List[Dict[str, Any]]:
    """The deployment's rules, then the signed-in caller's."""
    from agent_runtime import identity

    out = deployment_rules()
    out.extend({**r, "id": f"user:{r['id']}"} for r in user_rules(getattr(identity.personal_user(), "id", None)))
    return out


# --- applying them --------------------------------------------------------------------------

def _arg(args: Mapping[str, Any], path: str) -> Any:
    value: Any = args
    for part in path.split("."):
        if not isinstance(value, Mapping) or part not in value:
            return _MISSING
        value = value[part]
    return value


class _Missing:
    pass


_MISSING = _Missing()


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _host(value: Any) -> str:
    text = str(value or "")
    host = urlparse(text if "//" in text else f"//{text}").hostname or ""
    return host.lower()


def _holds(value: Any, op: str, expected: Any) -> bool:
    if op == "missing":
        return value is _MISSING or value is None
    if op == "present":
        return not (value is _MISSING or value is None)
    if value is _MISSING:
        return False
    if op == "eq":
        return value == expected or str(value) == str(expected)
    if op == "ne":
        return not (value == expected or str(value) == str(expected))
    if op in ("gt", "gte", "lt", "lte"):
        n = _number(value)
        if n is None:
            return False
        return {"gt": n > expected, "gte": n >= expected, "lt": n < expected, "lte": n <= expected}[op]
    if op == "in":
        return value in expected or str(value) in [str(e) for e in expected]
    if op == "not_in":
        return not (value in expected or str(value) in [str(e) for e in expected])
    if op == "contains":
        if isinstance(value, (list, tuple)):
            return expected in value
        return str(expected).lower() in str(value).lower()
    if op in ("host_in", "host_not_in"):
        host = _host(value)
        listed = any(host == h.lower() or host.endswith("." + h.lower()) for h in expected)
        return listed if op == "host_in" else not listed
    if op == "matches":
        return re.search(str(expected), str(value)) is not None
    return False


def tool_verdict(name: str, args: Any, rules: Sequence[Mapping[str, Any]]) -> Optional[Dict[str, str]]:
    """The most restrictive tool rule that matches the call: ``{verdict, reason, rule}``, or None."""
    args = args if isinstance(args, Mapping) else {}
    found: Optional[Dict[str, str]] = None
    for rule in rules:
        if rule.get("kind") != "tool" or str(name) not in rule.get("tool", []):
            continue
        if all(_holds(_arg(args, arg), *next(iter(cond.items()))) for arg, cond in rule.get("if", {}).items()):
            if found is None or (rule["then"] == "deny" and found["verdict"] == "ask"):
                found = {"verdict": rule["then"], "reason": rule["reason"], "rule": rule["id"]}
            if found["verdict"] == "deny":
                break
    return found


def _tools_called(turn: Mapping[str, Any]) -> set:
    names = set()
    for call in turn.get("tool_calls") or []:
        name = call.get("name") if isinstance(call, Mapping) else None
        if name:
            names.add(str(name))
    return names


def answer_observation(turn: Mapping[str, Any], rules: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """The message of the first answer rule the finished answer breaks, or None."""
    answer = str(turn.get("answer") or "")
    called = _tools_called(turn)
    for rule in rules:
        if rule.get("kind") != "answer":
            continue
        when = rule.get("when_tool")
        if when and not called.intersection(when):
            continue
        if not any(re.search(p, answer, re.I) for p in rule["must_mention_any"]):
            return f"{rule['message']} (rule {rule['id']})"
    return None


__all__ = ["FILE_ENV", "RuleError", "answer_observation", "deployment_rules", "rules_for_turn",
           "save_user_rules", "tool_verdict", "user_rules", "validate_rule", "validate_rules"]
