"""The turn's facts, and a deterministic scan of the numbers an answer states.

Before stage 44, whether a number in the answer was supported was decided three ways:
- an LLM audit that quoted "verbatim" spans nobody checked;
- reconciliation rule (2), a substring match restricted to numbers of three or more digits,
  so `21.5` was never seen and `997.93` was matched as `997`;
- stage 39's scan for travel figures, one claim class.

Each covered the class it was written for (docs/design-review-2026-10.md, flaw 2). This module
is the general version. Every number the answer states is resolved against what the turn
recorded:
- the typed facts tools reported (stage 43);
- every number in a tool result;
- the user's own question;
- the retrieved evidence;
- earlier turns' records.

A number resolves when a recorded number equals it within the precision the answer shows,
after converting units with the unit library. Its fact id is the link.

Precision is read from how the number is written: "343.9" is right for 343.89; "about 340" is
right for 343.7, because trailing zeros of a whole number are rounding; "2,585" is right for
2,584.62. A number that resolves nowhere is a finding. What happens to it is the verdict's
business (agent_runtime/verdict.py), not this module's.
"""
from __future__ import annotations

import bisect
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from agent_runtime.units import convert, parse_unit

# A number, with thousands separators, and the unit-ish token right after it.
_NUM_RE = re.compile(r"(?<![\w.\-/])(-|−)?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?![\d])")
# The unit is on the same line: "382254.14\nC2,C3 ..." is a number, then the next row.
_UNIT_AFTER_RE = re.compile(
    r"[ \t-]?((?:square |sq\.? ?|cubic )?[A-Za-z°µ%][A-Za-z0-9°²³µ%/^.\-]*(?:\s?(?:per|/)\s?[A-Za-z0-9,]+)?)")
_SENTENCE_END_RE = re.compile(r"[.!?](?=\s)|\n")
_FENCE_RE = re.compile(r"```.*?```", re.S)
_LINK_TARGET_RE = re.compile(r"\]\([^)]*\)|https?://\S+|\bfile_[0-9a-f]{6,}\b|`[^`]*`")
_LIST_MARKER_RE = re.compile(r"^\s*(?:\d+[.)]|[-*+])\s", re.M)
_HEADING_RE = re.compile(r"^\s*#+.*$", re.M)
# A number that NAMES something rather than measures it: right after an all-caps label
# ("EPSG:26916", "GEOID 17019", "UTM 16N", "FIPS 17"). Grammar, not a list of labels.
_IDENTIFIER_BEFORE_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,}[:\s#-]\s?$")


@dataclass
class Fact:
    id: str
    value: float
    unit: Optional[str] = None
    label: str = ""
    source: str = ""               # the tool, "query", "evidence", "earlier turn"
    call_id: Optional[str] = None
    measured_in_crs: Optional[str] = None
    typed: bool = False


@dataclass
class Quantity:
    text: str
    value: float
    unit: Optional[str]
    decimals: int                  # digits after the point; negative = trailing zeros of a whole
    sentence: str
    start: int
    identifier: bool = False       # names something (EPSG:26916, GEOID 17019), not a measure
    clause: str = ""               # the smallest piece of the sentence that holds it


@dataclass
class Resolution:
    quantity: Quantity
    fact: Optional[Fact] = None
    parts: List[Fact] = field(default_factory=list)   # a derived figure's operands

    @property
    def resolved(self) -> bool:
        return self.fact is not None


@dataclass
class FactSet:
    facts: List[Fact] = field(default_factory=list)

    def add(self, value: float, **kw: Any) -> Fact:
        f = Fact(id=f"F{len(self.facts) + 1}", value=float(value), **kw)
        self.facts.append(f)
        return f

    def typed(self) -> List[Fact]:
        return [f for f in self.facts if f.typed]

    def render(self, limit: int = 40) -> str:
        """The facts a synthesizer is shown, typed first."""
        rows = []
        for f in (self.typed() or [])[:limit]:
            where = f" (measured in {f.measured_in_crs})" if f.measured_in_crs else ""
            rows.append(f"[{f.id}] {f.label} = {_fmt(f.value)} {f.unit or ''}{where} "
                        f"— {f.source}".rstrip())
        return "\n".join(rows)


def _fmt(v: float) -> str:
    return f"{v:,.6g}" if abs(v) < 1e15 else str(v)


# --------------------------------------------------------------------------- building

# A coordinate's hemisphere, right after the number: "41.88 N", "117.5993°W", "0.1281° W". Read
# as a sign, not as a unit: pint would read "N" as newtons and "W" as watts, and "0.1281 W" in a
# question then failed to ground "0.1281°" in the answer (stage 44's first harness run).
_HEMISPHERE_RE = re.compile(r"\s?(°)?\s?([NSEW])(?![A-Za-z])")
# A designation glued to an integer: "16N" (a UTM zone), "4G", "3D". It names, it does not measure.
_GLUED_DESIGNATION_RE = re.compile(r"[A-Z](?![A-Za-z])")
_CONTEXT_CHARS = 48


def _hemisphere(text: str, end: int, value: float) -> Optional[Tuple[float, int]]:
    """(signed value, end of the hemisphere mark) when a compass letter follows the number."""
    m = _HEMISPHERE_RE.match(text, end)
    if not m:
        return None
    sign = -1 if m.group(2) in "SW" else 1
    return sign * abs(value), m.end()


# A number passed to a call whose argument is a duration in seconds, by the language's own
# convention: `time.sleep(45)`, `asyncio.sleep(0.5)`, `requests.get(url, timeout=30)`. Live
# 2026-12-09 (prototype): a notebook cell ran `time.sleep(45)`, the answer said "the 45-second
# sleep", and the bare 45 in the cell's source could not ground a two-digit figure with a unit,
# so with two of its three figures unresolved the whole correct answer was replaced by "I could
# not compute this reliably". The number is recorded as seconds instead, which grounds "45 s"
# and "45 seconds" and still refuses "45 minutes" (stage 326.1).
_SECONDS_ARG_RE = re.compile(r"(?:\bsleep\(\s*|\btimeout\s*=\s*)$")


def _numbers_in(text: str) -> Iterable[Tuple[float, Optional[str], str]]:
    """(value, unit written after it, the words just before it). The words before are what a
    recorded number is called: "area hectares: 24.0", `"watershed_area_km2": 16.2`."""
    text = text or ""
    for m in _NUM_RE.finditer(text):
        raw = (m.group(2) or "").replace(",", "") + (m.group(3) or "")
        try:
            value = float(raw) * (-1 if m.group(1) else 1)
        except ValueError:
            continue
        context = text[max(0, m.start() - _CONTEXT_CHARS):m.start()]
        hemi = _hemisphere(text, m.end(), value)
        if hemi is not None:
            yield hemi[0], None, context
            continue
        unit = None
        um = _UNIT_AFTER_RE.match(text, m.end())
        if um:
            candidate = um.group(1).rstrip(".,;:")
            if parse_unit(candidate).kind == "unit":
                unit = candidate
        if unit is None and _SECONDS_ARG_RE.search(context):
            unit = "s"
        yield value, unit, context


def _walk_strings(node: Any, out: List[str], depth: int = 0, key: str = "") -> None:
    if depth > 12:
        return
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(f"{k}: {v}")
            else:
                _walk_strings(v, out, depth + 1, str(k))
    elif isinstance(node, (list, tuple)):
        # A number inside a list is a recorded number too: `"region_bbox": [-87.65221, 41.855,
        # -87.59659, 41.9091]`. These were dropped, so an answer restating its own bounding box
        # resolved to nothing (deployed-23cfd02-gate U01, stage 46). It carries the list's key.
        for v in node:
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(f"{key}: {v}")
            else:
                _walk_strings(v, out, depth + 1, key)
    elif isinstance(node, str):
        s = node.strip()
        if s.startswith("{") or s.startswith("["):
            try:
                _walk_strings(json.loads(s), out, depth + 1)
                return
            except ValueError:
                pass
        if s.startswith("content='") or s.startswith('content="'):
            # A ToolMessage's repr: the content is a Python string literal. Read it as one
            # (unicode_escape would garble "km²").
            import ast

            quote = s[8]
            end = s.find(f"{quote} name=", 9)
            literal = s[8:end + 1] if end > 0 else s[8:]
            try:
                inner = ast.literal_eval(literal)
                try:
                    _walk_strings(json.loads(inner), out, depth + 1)
                except ValueError:
                    out.append(inner)
                return
            except Exception:  # noqa: BLE001
                pass
        out.append(s)


def build(*, log: Any = None, results: Sequence[Dict[str, Any]] = (), query: str = "",
          evidence: Sequence[Any] = (), prior_rows: Sequence[Any] = (),
          history: str = "") -> FactSet:
    """Every number the turn recorded. Typed facts carry a unit and a source; the rest carry
    the unit written beside them, if any.

    `history` is the conversation so far. A follow-up ("which zone has the most incidents?")
    restates figures an earlier turn computed and answered; that answer passed these same checks
    when it was made, so its figures are sources too. Without them the Stage 77 guard replaced
    a correct follow-up on production (zone rates, step 2, 2026-10-18): 35 of its 39 figures
    were in the previous answer and in no result of this turn."""
    fs = FactSet()
    for f in (log.facts() if log is not None else []):
        try:
            fs.add(float(f["value"]), unit=f.get("unit"), label=str(f.get("name") or ""),
                   source=str(f.get("tool") or f.get("source") or ""), call_id=f.get("call_id"),
                   measured_in_crs=f.get("measured_in_crs"), typed=True)
        except (TypeError, ValueError):
            continue
    for res in results:
        if not isinstance(res, dict):
            continue
        strings: List[str] = []
        _walk_strings(res.get("content"), strings)
        for s in strings:
            for value, unit, context in _numbers_in(s):
                fs.add(value, unit=unit, source=str(res.get("name") or "tool"),
                       call_id=res.get("tool_call_id"), label=context)
    for value, unit, context in _numbers_in(query):
        fs.add(value, unit=unit, source="query", label=context)
    for doc in evidence or []:
        text = json.dumps(doc, default=str) if not isinstance(doc, str) else doc
        for value, unit, context in _numbers_in(text[:20000]):
            fs.add(value, unit=unit, source="evidence", label=context)
    for row in prior_rows or []:
        for value, unit, context in _numbers_in(json.dumps(row, default=str)):
            fs.add(value, unit=unit, source="earlier turn", label=context)
    for value, unit, context in _numbers_in(history or ""):
        fs.add(value, unit=unit, source="earlier answer", label=context)
    return fs


# --------------------------------------------------------------------------- scanning

def quantities(answer: str) -> List[Quantity]:
    """The numbers an answer STATES. Not those inside code, links, file ids, list markers or
    headings: those are not claims."""
    text = answer or ""
    mask = list(text)
    for rx in (_FENCE_RE, _LINK_TARGET_RE, _LIST_MARKER_RE, _HEADING_RE):
        for m in rx.finditer(text):
            for i in range(m.start(), m.end()):
                mask[i] = " "
    masked = "".join(mask)
    # Sentence ends: a terminator FOLLOWED BY WHITESPACE, or a line break. Any "." used to end a
    # sentence, so a decimal point did too: "1,609.344 m … 41.8827° N" split into "344 meters)
    # … 8827° N", whose figures resolve to nothing, and the scan cut the fragment. In p5-gate T02
    # that removed the headline "**20 schools** are within 1 mile" (stage 46).
    ends = [b.start() for b in _SENTENCE_END_RE.finditer(masked)]
    out: List[Quantity] = []
    for m in _NUM_RE.finditer(masked):
        whole, frac = m.group(2) or "", m.group(3) or ""
        raw = whole.replace(",", "") + frac
        try:
            value = float(raw) * (-1 if m.group(1) else 1)
        except ValueError:
            continue
        if frac:
            decimals = len(frac) - 1
        else:
            digits = whole.replace(",", "")
            decimals = -(len(digits) - len(digits.rstrip("0"))) if digits != "0" else 0
        unit = None
        hemi = _hemisphere(masked, m.end(), value)
        glued = (not frac and _GLUED_DESIGNATION_RE.match(masked, m.end()) is not None)
        um = None if (hemi or glued) else _UNIT_AFTER_RE.match(masked, m.end())
        if hemi is not None:
            value = hemi[0]
        if um:
            candidate = um.group(1).rstrip(".,;:")
            if parse_unit(candidate).kind == "unit":
                unit = candidate
        i = bisect.bisect_left(ends, m.start())
        s0 = ends[i - 1] + 1 if i > 0 else 0
        identifier = glued or bool(
            _IDENTIFIER_BEFORE_RE.search(masked[max(0, m.start() - 12):m.start()]))
        j = bisect.bisect_left(ends, m.end())
        e1 = ends[j] if j < len(ends) else len(masked)
        # The clause: inside parentheses, the ';'-separated segment; otherwise the sentence.
        c0 = max(masked.rfind("(", s0, m.start()), masked.rfind(";", s0, m.start()))
        c1_candidates = [i for i in (masked.find(";", m.end(), e1), masked.find(")", m.end(), e1))
                         if i >= 0]
        if c0 >= 0 and c1_candidates:
            clause = text[c0 + 1:min(c1_candidates)].strip()
        else:
            clause = text[s0:e1].strip()
        out.append(Quantity(text=text[m.start():(um.end() if um and unit else m.end())],
                            value=value, unit=unit, decimals=decimals,
                            sentence=text[s0:e1].strip(), start=m.start(),
                            identifier=identifier, clause=clause))
    return out


def _digits_shown(text: str) -> int:
    digits = re.sub(r"\D", "", re.match(r"[-−]?[\d,.]*", text).group(0))
    return len(digits.lstrip("0"))


def _names_dimension(context: str, unit: str) -> bool:
    """Whether the words before a recorded number name the dimension of *unit*: a unit word
    ("hectares", "km2") or a snake_case suffix (`distance_m`, `area_m2`)."""
    dim = parse_unit(unit).dimension
    if not dim:
        return False
    words = re.findall(r"(?<=_)[A-Za-z]\d?(?![A-Za-z])|[A-Za-z²]{2,}\d?", context or "")
    return any(parse_unit(w).kind == "unit" and parse_unit(w).dimension == dim for w in words)


def _tolerance(q: Quantity, target: float) -> float:
    shown = 0.5 * 10 ** (-q.decimals)
    return max(shown, 1e-9 * abs(target))


def _matches(q: Quantity, f: Fact) -> bool:
    candidates = [f.value]
    if q.unit and not f.unit and f.source != "query":
        # A figure with a unit against a bare recorded number: numbers written with few digits
        # coincide ("a 5-hour drive" against `"n": 5`), so a bare number grounds a unit-bearing
        # figure only when the figure shows three or more digits or the words before the
        # recorded number name that dimension ("area hectares: 24.0", "watershed_area_km2").
        # The user's own question is exempt: restating it is not a claim the record must back.
        if _digits_shown(q.text) < 3 and not _names_dimension(f.label, q.unit):
            return False
    if q.unit and f.unit:
        converted = convert(f.value, f.unit, q.unit)
        if converted is None:
            pq, pf = parse_unit(q.unit), parse_unit(f.unit)
            if pq.dimension and pf.dimension and pq.dimension != pf.dimension:
                return False
        else:
            candidates = [converted]
    return any(abs(q.value - c) <= _tolerance(q, c) for c in candidates)


# Sums and differences only. Ratios and products were tried and, replayed over 136 recorded
# answers, mostly matched by coincidence: "9 at p < 0.01" as 1.96 ÷ 0.2252, "0.3°" as 118 ÷ 470.
_OPS = (("+", lambda a, b: a + b), ("−", lambda a, b: a - b))
_DERIVED_MIN_SIGNIFICANT = 3


def _significant(q: Quantity) -> int:
    digits = re.sub(r"\D", "", re.match(r"[-−]?[\d,.]*", q.text).group(0)).lstrip("0")
    if q.decimals < 0:
        digits = digits[:q.decimals] if len(digits) > -q.decimals else digits[:1]
    return len(digits)


# A figure shown to two significant digits may still be a sum or difference, but only of two
# figures stated in ITS OWN sentence: "nugget 0.05, partial sill 0.59 (total sill = 0.64)",
# "189 m to 246 m (relief ~57 m)". Measured over the p5-fixed-gate run, the three-digit floor
# alone cut T10's correct "total sill 0.64" (stage 46).
_DERIVED_LOCAL_MIN_SIGNIFICANT = 2


def _derived(q: Quantity, grounded: List[Fact],
             local: Sequence[Fact] = ()) -> Optional[Tuple[str, Fact, Fact]]:
    """One sum or difference of two figures the answer itself grounded: "C1+C3 beats C2+C3 by
    36,626" is 418,880 − 382,254. Only the answer's own grounded figures are operands. A figure
    shown to three or more significant digits may combine any two of them, so a coincidence is
    unlikely; one shown to two may combine only figures stated in its own sentence (*local*)."""
    sig = _significant(q)
    if sig >= _DERIVED_MIN_SIGNIFICANT:
        pool = grounded
    elif sig >= _DERIVED_LOCAL_MIN_SIGNIFICANT:
        pool = list(local)
    else:
        return None
    for i, a in enumerate(pool):
        for b in pool[i + 1:]:
            for (sym, op) in _OPS:
                for x, y in ((a, b), (b, a)):
                    v = op(x.value, y.value)
                    if math.isfinite(v) and abs(q.value - v) <= _tolerance(q, v):
                        return sym, x, y
    return None


def resolve(answer: str, facts: FactSet) -> List[Resolution]:
    """Each stated number and the fact that supports it, typed facts first. A figure no fact
    holds may still be one arithmetic step on two figures the answer grounded; it then resolves
    to that derivation, with its operands as `parts`."""
    ordered = sorted(facts.facts, key=lambda f: (not f.typed,))
    out = []
    for q in quantities(answer):
        hit = next((f for f in ordered if _matches(q, f)), None)
        out.append(Resolution(quantity=q, fact=hit))
    grounded: List[Fact] = []
    for r in out:
        if r.resolved and is_claim(r.quantity) and r.fact not in grounded:
            grounded.append(r.fact)
    grounded = grounded[:24]
    by_sentence: Dict[str, List[Fact]] = {}
    for r in out:
        if r.resolved and is_claim(r.quantity) and r.quantity.sentence:
            bucket = by_sentence.setdefault(r.quantity.sentence, [])
            if r.fact not in bucket:
                bucket.append(r.fact)
    for r in out:
        if r.resolved or not is_claim(r.quantity) or len(grounded) < 2:
            continue
        d = _derived(r.quantity, grounded, by_sentence.get(r.quantity.sentence, ()))
        if d is not None:
            sym, x, y = d
            r.fact = Fact(id=f"{x.id}{sym}{y.id}", value=r.quantity.value, source="derived",
                          label=f"{x.id} {sym} {y.id}")
            r.parts = [x, y]
    _resolve_conversions(out)
    return out


def _resolve_conversions(out: List[Resolution]) -> None:
    """A figure that restates another stated, grounded figure in a different unit resolves to
    it: "≈ 3.43 minutes (0.0571 hours, ~206 seconds)". The operand is the figure AS SHOWN, so its
    own rounding widens the tolerance: 3.43 min is 0.05717 h ± 0.00015 h, and an answer that
    writes 0.0571 is within it. Measured on p4-gate U04, both conversions were cut (stage 46).
    A recalled figure stays unresolved: "997.5 sq mi" against a grounded 2,584.62 km² is
    997.93 sq mi, 0.43 away."""
    anchors = [r for r in out if r.resolved and r.quantity.unit and is_claim(r.quantity)]
    if not anchors:
        return
    for r in out:
        q = r.quantity
        if r.resolved or not q.unit or not is_claim(q):
            continue
        for a in anchors:
            if a is r or a.quantity.unit == q.unit:
                continue
            converted = convert(a.quantity.value, a.quantity.unit, q.unit)
            if converted is None or not math.isfinite(converted):
                continue
            src = a.quantity
            rel = (0.5 * 10 ** (-src.decimals)) / max(abs(src.value), 1e-12)
            if abs(q.value - converted) <= _tolerance(q, converted) + abs(converted) * rel:
                r.fact = Fact(id=f"{a.fact.id}→{q.unit}", value=q.value, source="converted",
                              label=f"{a.fact.id} ({src.text}) in {q.unit}")
                r.parts = [a.fact]
                break


def is_claim(q: Quantity) -> bool:
    """Whether a stated number is a quantitative claim worth holding to the record: it has a unit,
    or it is not a small whole number. "2 schools", "step 3" and "1 of the 4" are not what this
    pass is for; a figure like 460 km or 12.5% is."""
    if q.unit:
        return True
    if q.identifier:
        return False
    whole = float(q.value).is_integer()
    if whole and 1800 <= q.value <= 2100 and "," not in q.text:
        return False                 # a year
    return not (whole and abs(q.value) < 10)
