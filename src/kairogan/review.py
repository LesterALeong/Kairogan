"""Extract atomic claims and verify them against the original packet."""

import re
from dataclasses import dataclass
from fractions import Fraction
from typing import ClassVar

from .claims import verify_claim
from .ledger import Opening, Session, reconcile


@dataclass(frozen=True)
class ParserInput:
    period_id: str
    sentence: str
    conventions: ClassVar[str] = (
        "One numerical claim about the full supplied period in USD. "
        "Gain means investment profit or loss after external cash flows. "
        "Portfolio return means time-weighted return. Benchmark comparisons "
        "are differences in return, in percentage points or basis points."
    )


@dataclass(frozen=True)
class Packet:
    case_id: str
    family_id: str
    prompt: ParserInput
    citations: tuple[str, ...]
    opening: Opening
    sessions: tuple[Session, ...]


Span = tuple[int, int]


@dataclass(frozen=True)
class Extraction:
    period_id: str
    metric: str | None = None
    amount_span: Span | None = None
    metric_span: Span | None = None
    direction: int | None = None
    unit: str | None = None
    scope: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class Claim:
    metric: str
    value: int | Fraction


@dataclass(frozen=True)
class Judgment:
    status: str
    claim: Claim | None = None
    calculated: int | Fraction | None = None
    evidence: tuple[str, ...] = ()
    reason: str | None = None


@dataclass(frozen=True)
class Case:
    packet: Packet
    metric: str
    gold: Judgment


# Spans point to a signed numeric token and a literal metric cue. The unit
# can be a prefix (USD or $) or a suffix. Combining two units is ambiguous.
_NUMBER = r"[+\-−]?[0-9]{1,15}(?:\.[0-9]{1,12})?"
_NUMBERS = re.compile(rf"(?<![\w.]){_NUMBER}(?!\w|\.[0-9])")
_PREFIX = r"(?:\$|USD[ ]+)"
_SUFFIX = r"(?:dollars?|cents?|percent(?:age)? points?|percent|%|bps|basis points?)"
_UNITS = {
    "$": "usd",
    "usd": "usd",
    "dollar": "usd",
    "dollars": "usd",
    "cent": "cents",
    "cents": "cents",
    "%": "percent",
    "percent": "percent",
    "percent point": "pp",
    "percent points": "pp",
    "percentage point": "pp",
    "percentage points": "pp",
    "bp": "bps",
    "bps": "bps",
    "basis point": "bps",
    "basis points": "bps",
}
_CUES = {
    "gain": {
        "gained": 1,
        "earned": 1,
        "made": 1,
        "lost": -1,
        "gain": 1,
        "investment gain": 1,
        "net investment gain": 1,
        "investment loss": -1,
    },
    "twr": {
        "returned": 1,
        "portfolio returned": 1,
        "time-weighted return": 1,
        "portfolio return": 1,
        "time weighted return": 1,
        "twr": 1,
    },
    "benchmark_return": {
        "benchmark returned": 1,
        "benchmark return": 1,
        "index returned": 1,
        "index return": 1,
    },
    "excess_return": {
        "outperformed": 1,
        "underperformed": -1,
        "excess return": 1,
        "ahead of the benchmark": 1,
        "behind the benchmark": -1,
        "lagged": -1,
        "beat": 1,
    },
}
_OTHER_PERIOD = re.compile(
    r"\b(?:last|previous|prior|first|second|next|this|opening|closing|current|initial|final)\s+"
    r"(?:day|week|month|quarter|year|session)\b|"
    r"\b(?:since|until|as of|inception|to date|today|yesterday|tomorrow|annualized|"
    r"daily|weekly|monthly|quarterly|yearly|intraday|YTD|MTD|QTD)\b",
    re.I,
)
_NON_ATOMIC = re.compile(
    r"\b(?:or|and|not|never|if|unless|roughly|approximately|about|around|at least|at most)\b|[;!?]",
    re.I,
)
_VALUE = rf"(?P<prefix>{_PREFIX})?(?P<amount>{_NUMBER})(?:[ ]*(?P<suffix>{_SUFFIX}))?"
_PATTERNS = tuple(
    (metric, re.compile(pattern + r"\.?", re.I))
    for metric, pattern in (
        (
            "gain",
            rf"(?:the )?(?:portfolio|account) (?P<cue>gained|earned|made|lost) {_VALUE}",
        ),
        (
            "gain",
            rf"(?:the )?(?P<cue>gain|investment gain|net investment gain|investment loss) was {_VALUE}",
        ),
        ("twr", rf"(?:the )?portfolio (?P<cue>returned) {_VALUE}"),
        (
            "twr",
            rf"(?:the )?(?P<cue>time-weighted return|portfolio return|twr) was {_VALUE}",
        ),
        (
            "benchmark_return",
            rf"(?:the )?(?P<cue>benchmark returned|index returned) {_VALUE}",
        ),
        (
            "benchmark_return",
            rf"(?:the )?(?P<cue>benchmark return|index return) was {_VALUE}",
        ),
        (
            "excess_return",
            rf"(?:the )?portfolio (?P<cue>outperformed|underperformed) the benchmark by {_VALUE}",
        ),
        ("excess_return", rf"(?:the )?(?P<cue>excess return) was {_VALUE}"),
    )
)


def _literal_unit(sentence: str, amount: Span) -> str | None:
    prefix = re.search(rf"({_PREFIX})$", sentence[: amount[0]], re.I)
    suffix = re.match(rf"[ ]*({_SUFFIX})(?!\w)", sentence[amount[1] :], re.I)
    if bool(prefix) == bool(suffix):
        return None
    unit = prefix.group(1) if prefix else suffix.group(1)
    return _UNITS[unit.strip().lower()]


def interpretation_issue(prompt: ParserInput) -> str | None:
    """Check supported period, atomicity and literal unit independently of extraction."""
    text = prompt.sentence
    if _OTHER_PERIOD.search(text):
        return "wrong_scope"
    matches = list(_NUMBERS.finditer(text))
    if _NON_ATOMIC.search(text) or len(matches) != 1:
        return "unrecognized"
    start, stop = matches[0].span()
    surrounding = text[:start] + text[stop:]
    if "." in surrounding.rstrip().removesuffix("."):
        return "unrecognized"
    if re.search(r"[+\-−]\s*(?:\$|USD\s+)\s*$", text[:start], re.I):
        return "unrecognized"
    return "missing_unit" if _literal_unit(text, (start, stop)) is None else None


_LEADING = (
    "over the full period ",
    "across the whole period ",
    "measured after external flows ",
)
_TRAILING = (" over the full period", " according to the report")


def _match_carrier(text: str, *, wrapped: bool) -> tuple[str, re.Match] | None:
    start, stop = 0, len(text)
    if wrapped:
        lower = text.lower()
        start = next(
            (len(prefix) for prefix in _LEADING if lower.startswith(prefix)), 0
        )
        end = lower.removesuffix(".")
        for suffix in _TRAILING:
            if end.endswith(suffix):
                stop = len(end) - len(suffix)
                break
    for metric, pattern in _PATTERNS:
        match = pattern.fullmatch(text, start, stop)
        if match is not None:
            return metric, match
    return None


def rules(prompt: ParserInput, *, wrapped: bool = False) -> Extraction:
    """Interpret full matches from the raw grammar or its known full-period carriers."""
    if issue := interpretation_issue(prompt):
        return Extraction(prompt.period_id, reason=issue)
    matched = _match_carrier(prompt.sentence, wrapped=wrapped)
    if matched is not None:
        metric, match = matched
        amount = match.span("amount")
        unit = _literal_unit(prompt.sentence, amount)
        if unit is None:
            return Extraction(prompt.period_id, reason="missing_unit")
        return Extraction(
            prompt.period_id,
            metric,
            amount,
            match.span("cue"),
            _CUES[metric][match["cue"].lower()],
            unit,
            "full",
        )
    return Extraction(prompt.period_id, reason="unrecognized")


def _span(text: str, value: Span | None) -> str | None:
    if (
        type(value) is not tuple
        or len(value) != 2
        or any(type(offset) is not int for offset in value)
        or not 0 <= value[0] < value[1] <= len(text)
    ):
        return None
    return text[value[0] : value[1]]


def normalize(
    prompt: ParserInput, result: Extraction
) -> tuple[Claim | None, str | None]:
    """Check literal spans and exact units before consulting any account records."""
    if not isinstance(result, Extraction) or result.period_id != prompt.period_id:
        return None, "invalid_extraction"
    if result.reason is not None:
        if (
            not isinstance(result.reason, str)
            or result.reason
            not in {
                "missing_unit",
                "wrong_scope",
                "unrecognized",
            }
            or any(
                value is not None
                for value in (
                    result.metric,
                    result.amount_span,
                    result.metric_span,
                    result.direction,
                    result.unit,
                    result.scope,
                )
            )
        ):
            return None, "invalid_extraction"
        return None, result.reason

    if not isinstance(result.metric, str) or result.metric not in _CUES:
        return None, "invalid_extraction"
    text = prompt.sentence
    amount = _span(text, result.amount_span)
    cue = _span(text, result.metric_span)
    if amount is None or cue is None or not re.fullmatch(_NUMBER, amount):
        return None, "invalid_extraction"
    direction = _CUES[result.metric].get(cue.lower())
    # A generic "returned" cue inside "benchmark returned" may not be reused
    # as a portfolio cue. Check span edges and the subject for that generic cue.
    start, stop = result.metric_span
    if (start and text[start - 1].isalnum()) or (
        stop < len(text) and text[stop].isalnum()
    ):
        return None, "invalid_extraction"
    if cue.lower() == "returned" and not re.search(
        r"\bportfolio\s+$", text[:start], re.I
    ):
        return None, "invalid_extraction"
    if type(result.direction) is not int or result.direction != direction:
        return None, "invalid_extraction"
    if result.scope != "full":
        return None, "invalid_extraction"
    if issue := interpretation_issue(prompt):
        return None, issue
    if _NUMBERS.search(text).span() != result.amount_span:
        return None, "invalid_extraction"
    parsed = _match_carrier(text, wrapped=True)
    if parsed is None:
        return None, "unrecognized"
    metric, match = parsed
    if metric != result.metric or match.span("cue") != result.metric_span:
        return None, "invalid_extraction"
    unit = _literal_unit(text, result.amount_span)
    if unit is None or unit != result.unit:
        return None, "invalid_extraction"

    signed = Fraction(amount.replace("−", "-"))
    if direction == -1 and signed < 0:
        return None, "unrecognized"
    value = signed * direction
    if result.metric == "gain":
        if unit not in {"usd", "cents"}:
            return None, "invalid_extraction"
        minor = value * (100 if unit == "usd" else 1)
        if minor.denominator != 1:
            return None, "invalid_extraction"
        return Claim(result.metric, minor.numerator), None

    allowed = {"pp", "bps"} if result.metric == "excess_return" else {"percent", "bps"}
    if unit not in allowed:
        return None, "invalid_extraction"
    return Claim(result.metric, value / (10000 if unit == "bps" else 100)), None


def judge(packet: Packet, result: Extraction) -> Judgment:
    claim, issue = normalize(packet.prompt, result)
    if claim is None:
        status = "error" if issue == "invalid_extraction" else "insufficient"
        return Judgment(status, reason=issue)
    return verify_assertion(packet, claim)


def verify_assertion(packet: Packet, claim: Claim) -> Judgment:
    """Use authoritative input citations, independently of parser output."""
    report = reconcile(packet.opening, packet.sessions)
    check = verify_claim(
        report, metric=claim.metric, claimed=claim.value, citations=packet.citations
    )
    return Judgment(check.status, claim, check.calculated, check.evidence, check.reason)
