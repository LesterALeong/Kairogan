"""Offline evidence selection for synthetic report benchmarks.

Row scope and ledger scope come from the benchmark fixture. A proposal can
select a literal candidate. Its verdict is provisional until scored.
"""

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date
from fractions import Fraction

from .claims import verify_claim
from .ledger import Opening, Session, reconcile
from .review import Claim, Judgment


@dataclass(frozen=True)
class Scope:
    portfolio: str
    benchmark: str
    currency: str
    basis: str
    start: date
    end: date
    status: str = "actual"


@dataclass(frozen=True)
class Row:
    row_id: str
    scope: Scope
    text: str


@dataclass(frozen=True)
class SourceBinding:
    row_id: str
    fingerprint: str


def bind_source(row: Row) -> SourceBinding:
    """Record a fixture author's reviewed full-period row and scope."""
    content = json.dumps(
        asdict(row), sort_keys=True, separators=(",", ":"), default=str
    )
    return SourceBinding(
        row.row_id, hashlib.sha256(content.encode("utf-8")).hexdigest()
    )


@dataclass(frozen=True)
class ReportPacket:
    case_id: str
    family_id: str
    style: str
    request: Scope
    metric: str
    rows: tuple[Row, ...]
    ledger_scope: Scope
    opening: Opening
    sessions: tuple[Session, ...]
    citations: tuple[str, ...]
    admitted: tuple[SourceBinding, ...] = ()


@dataclass(frozen=True)
class Proposal:
    row_id: str | None = None
    start: int | None = None
    end: int | None = None
    direction: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class Candidate:
    start: int
    end: int
    unit: str
    value: Fraction
    explicit_sign: bool


@dataclass(frozen=True)
class ReportCase:
    packet: ReportPacket
    proposal: Proposal
    gold: Judgment


ABSTENTIONS = frozenset({"no_scoped_row", "ambiguous_evidence", "unrecognized_claim"})
_UNITS = {
    "gain": {"usd", "cents"},
    "twr": {"percent", "bps"},
    "benchmark_return": {"percent", "bps"},
    "excess_return": {"pp", "bps"},
}
_NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,15})(?:\.[0-9]{1,12})?"
_AMOUNT = re.compile(
    rf"(?<![\w.,+\-−$€£(])(?:"
    rf"(?P<accounting>\(\$(?P<accounting_value>{_NUMBER})\))|"
    rf"(?P<money>[+\-−]?(?:\$|USD\s+))(?P<cash>[+\-−]?{_NUMBER})|"
    rf"(?P<amount>[+\-−]?{_NUMBER})[ ]*(?P<suffix>"
    r"percentage points?|basis points?|bps?|percent|%|pp|cents?|dollars?))"
    r"(?![\w,)]|\.[0-9])",
    re.I,
)
_SUFFIX = {
    "pp": "pp",
    "percentage point": "pp",
    "percentage points": "pp",
    "bp": "bps",
    "bps": "bps",
    "basis point": "bps",
    "basis points": "bps",
    "percent": "percent",
    "%": "percent",
    "cent": "cents",
    "cents": "cents",
    "dollar": "usd",
    "dollars": "usd",
}
_FACTORS = {
    "usd": Fraction(100),
    "cents": Fraction(1),
    "pp": Fraction(1, 100),
    "percent": Fraction(1, 100),
    "bps": Fraction(1, 10000),
}
_CURRENCY_CODE = r"(?:USD|CAD|EUR|GBP|AUD|NZD|JPY|CHF|CNY|HKD|SGD|INR|MXN|BRL|ZAR)"
_ATTACHED_UNIT = re.compile(
    rf"^\s*(?:in\s+)?(?:{_CURRENCY_CODE}|(?-i:[A-Z]{{3}})|"
    r"(?:US|Canadian|Australian|New Zealand|Hong Kong|Singapore)\s+dollars?|dollars?|cents?|"
    r"percentage points?|percent|basis points?|bps?|pp|%)(?!\w)",
    re.I,
)


def _after_amount(text: str) -> str:
    for index, char in enumerate(text):
        if not char.isspace() and not unicodedata.category(char).startswith("P"):
            return text[index:]
    return ""


def candidates(text: str) -> tuple[Candidate, ...]:
    """Read full literal tokens and preserve original row-relative offsets."""
    found = []
    for match in _AMOUNT.finditer(text):
        start, end = match.span()
        prefix = text[:start].rstrip(" \t)]}:/")
        remaining = _after_amount(text[end:])
        previous = prefix.rstrip()[-1:]
        following = re.sub(r"^\s*(?:in\s+)?", "", remaining, count=1, flags=re.I)[:1]
        adjacent_currency = any(
            symbol and unicodedata.category(symbol) == "Sc"
            for symbol in (previous, following)
        )
        # A sign split from its token or an unmatched accounting parenthesis
        # cannot be silently dropped from the selected amount.
        if (
            adjacent_currency
            or re.search(
                rf"[+\-−(]$|\b(?:{_CURRENCY_CODE}|(?-i:[A-Z]{{3}}))$",
                prefix,
                re.I,
            )
            or _ATTACHED_UNIT.match(remaining)
        ):
            continue
        if match["accounting"]:
            number, unit = "-" + match["accounting_value"], "usd"
        elif match["money"]:
            sign = match["money"][0] if match["money"][0] in "+-−" else ""
            if sign and match["cash"][0] in "+-−":
                continue
            number, unit = sign + match["cash"], "usd"
        else:
            number, unit = match["amount"], _SUFFIX[match["suffix"].lower()]
        value = Fraction(number.replace(",", "").replace("−", "-"))
        found.append(Candidate(start, end, unit, value, number[0] in "+-−"))
    return tuple(found)


def binding_issue(packet: ReportPacket) -> str | None:
    """Validate the fixture's ledger and report row identities."""
    s = packet.request
    if (
        s != packet.ledger_scope
        or s.status != "actual"
        or s.currency != "USD"
        or s.basis != "twr"
        or packet.metric not in _UNITS
        or type(s.start) is not date
        or type(s.end) is not date
        or s.start >= s.end
        or any(
            type(name) is not str or not name.strip()
            for name in (s.portfolio, s.benchmark)
        )
        or s.portfolio == s.benchmark
        or not packet.sessions
        or packet.opening.date != s.start
        or packet.sessions[-1].date != s.end
    ):
        return "ledger_scope_mismatch"
    ids = [row.row_id for row in packet.rows]
    if any(type(key) is not str or not key.strip() for key in ids) or len(ids) != len(
        set(ids)
    ):
        return "invalid_row_binding"
    if type(packet.admitted) is not tuple or any(
        type(entry) is not SourceBinding
        or type(entry.row_id) is not str
        or type(entry.fingerprint) is not str
        or not re.fullmatch(r"[0-9a-f]{64}", entry.fingerprint)
        for entry in packet.admitted
    ):
        return "invalid_row_binding"
    admitted = [entry.row_id for entry in packet.admitted]
    if len(admitted) != len(set(admitted)) or not set(admitted).issubset(ids):
        return "invalid_row_binding"
    return None


def assess(packet: ReportPacket, proposal: Proposal) -> Judgment:
    """Compute a shadow verdict using original evidence and the proposed span."""
    if issue := binding_issue(packet):
        return Judgment("insufficient", reason=issue)
    fields = (proposal.row_id, proposal.start, proposal.end, proposal.direction)
    if proposal.reason is not None:
        if (
            type(proposal.reason) is str
            and proposal.reason in ABSTENTIONS
            and all(field is None for field in fields)
        ):
            return Judgment("insufficient", reason=proposal.reason)
        return Judgment("error", reason="invalid_proposal")
    if (
        type(proposal.row_id) is not str
        or type(proposal.start) is not int
        or type(proposal.end) is not int
        or type(proposal.direction) is not int
        or proposal.direction not in (-1, 1)
    ):
        return Judgment("error", reason="invalid_proposal")
    row = next((row for row in packet.rows if row.row_id == proposal.row_id), None)
    if row is None:
        return Judgment("error", reason="unknown_row")
    if row.scope != packet.request:
        return Judgment("insufficient", reason="report_scope_mismatch")
    if bind_source(row) not in packet.admitted:
        return Judgment("insufficient", reason="unattested_row")
    if (
        sum(
            other.scope == packet.request and bind_source(other) in packet.admitted
            for other in packet.rows
        )
        > 1
    ):
        return Judgment("insufficient", reason="ambiguous_evidence")
    if _ROW_SCOPE_RISK.search(row.text):
        return Judgment("insufficient", reason="report_scope_mismatch")
    candidate = next(
        (
            c
            for c in candidates(row.text)
            if (c.start, c.end) == (proposal.start, proposal.end)
        ),
        None,
    )
    if (
        candidate is None
        or candidate.unit not in _UNITS[packet.metric]
        or (candidate.explicit_sign and proposal.direction != 1)
    ):
        return Judgment("error", reason="invalid_candidate")
    clause = next(
        (
            part
            for part in _CLAUSE.finditer(row.text)
            if part.start() <= candidate.start and candidate.end <= part.end()
        ),
        None,
    )
    if clause is None or _CONTEXT_RISK.search(clause.group()):
        return Judgment("insufficient", reason="unrecognized_claim")
    if proposal.direction != _direction(
        row.text[clause.start() : candidate.start], candidate.explicit_sign
    ):
        return Judgment("error", reason="unsupported_direction")
    value = candidate.value * proposal.direction * _FACTORS[candidate.unit]
    if packet.metric == "gain":
        if value.denominator != 1:
            return Judgment("error", reason="invalid_minor_units")
        value = value.numerator
    claim = Claim(packet.metric, value)
    result = verify_claim(
        reconcile(packet.opening, packet.sessions),
        metric=claim.metric,
        claimed=claim.value,
        citations=packet.citations,
    )
    return Judgment(
        result.status, claim, result.calculated, result.evidence, result.reason
    )


_CONTEXT_RISK = re.compile(
    r"\b(?:about|approximately|around|forecast|projected|expects?|might|not|"
    r"disput(?:e[sd]?|ing)|midmonth|prior (?:month|period)|last (?:month|quarter)|"
    r"first week|initial week|unaudited|superseded|earlier)\b",
    re.I,
)
_ROW_SCOPE_RISK = re.compile(
    r"\b(?:prior|previous|preceding|earlier|last|first|initial|final|next)[\s\-–—]+"
    r"(?:day|week|month|quarter|year|period|session|close|valuation|snapshot|reporting date)\b"
    r"|\b(?:day|week|month|quarter|year|period|session)\s+before\b"
    r"|\b(?:midmonth|yesterday|today|inception|since|year to date|month to date)\b",
    re.I,
)
_CUES = {
    "gain": r"\b(?:net investment|investment (?:gain|loss|profit|p&l)|realized (?:gain|loss)|p&l)\b",
    "twr": r"\b(?:portfolio|account|fund)\s+(?:time-weighted\s+)?(?:return(?:ed)?|twr)\b",
    "benchmark_return": r"\b(?:benchmark|index)\s+(?:total\s+)?return(?:ed)?\b",
    "excess_return": r"\b(?:excess return|portfolio minus (?:benchmark|index)|"
    r"portfolio (?:outperformed|underperformed))\b",
}
_EXTRA_CUES = {
    "gain": r"\binvesting alone changed equity\b",
    "twr": r"\btime-weighted result\b",
    "benchmark_return": r"\bcomparison series delivered\b",
}
_NEGATIVE = re.compile(
    r"\b(?:loss(?:es)?(?:\s+(?:of|was|were|came to))?|lost|down|negative|"
    r"(?:underperformed|lagged)(?:\s+(?:the\s+)?(?:benchmark|index))?(?:\s+by)?)\s*$",
    re.I,
)
_CLAUSE = re.compile(r"[^;\n]+?(?:\.(?=\s|$)|(?=[;\n]|$))")


def _direction(lead: str, explicit_sign: bool) -> int:
    return -1 if not explicit_sign and _NEGATIVE.search(lead) else 1


def report_rules(packet: ReportPacket, *, revised: bool = True) -> Proposal:
    """Select one unambiguous scoped clause using a frozen conservative grammar."""
    rows = [row for row in packet.rows if row.scope == packet.request]
    if not rows:
        return Proposal(reason="no_scoped_row")
    matches = []
    for row in rows:
        if revised and _ROW_SCOPE_RISK.search(row.text):
            continue
        for clause in _CLAUSE.finditer(row.text):
            text = clause.group()
            if _CONTEXT_RISK.search(text):
                continue
            cue = re.search(_CUES[packet.metric], text, re.I)
            extra = _EXTRA_CUES.get(packet.metric)
            if not cue and not (revised and extra and re.search(extra, text, re.I)):
                continue
            amounts = [c for c in candidates(text) if c.unit in _UNITS[packet.metric]]
            if len(amounts) != 1:
                if amounts:
                    return Proposal(reason="ambiguous_evidence")
                continue
            amount = amounts[0]
            direction = _direction(text[: amount.start], amount.explicit_sign)
            matches.append(
                Proposal(
                    row.row_id,
                    clause.start() + amount.start,
                    clause.start() + amount.end,
                    direction,
                )
            )
    if len(matches) == 1:
        return matches[0]
    return Proposal(reason="ambiguous_evidence" if matches else "unrecognized_claim")
