"""Invented records and fixed expectations for an offline evaluation."""

from dataclasses import dataclass, replace
from datetime import date
from fractions import Fraction

from . import GainStatus
from .claims import ClaimCheck, verify_claim
from .ledger import Opening, Session, Trade, reconcile


def synthetic_portfolio(scale: int = 1) -> tuple[Opening, tuple[Session, ...]]:
    """Generate the same two invented sessions at any positive integer size."""
    if type(scale) is not int or scale <= 0:
        raise ValueError("scale must be a positive int")
    opening = Opening("opening", date(2000, 1, 1), 100_000 * scale, 10_000)
    sessions = (
        Session(
            "deposit",
            date(2000, 1, 2),
            20_000 * scale,
            (Trade("DEMO", 10 * scale, 5_000, 100 * scale),),
            (("DEMO", 5_510),),
            125_000 * scale,
            10_300,
        ),
        Session(
            "withdrawal",
            date(2000, 1, 3),
            -5_000 * scale,
            (Trade("DEMO", -5 * scale, 5_600, 100 * scale),),
            (("DEMO", 5_840),),
            122_000 * scale,
            10_400,
        ),
    )
    return opening, sessions


@dataclass(frozen=True)
class EvaluationResult:
    name: str
    expected: GainStatus
    result: ClaimCheck


def evaluate() -> tuple[EvaluationResult, ...]:
    """Compare verdicts with hand-computed expectations fixed in source."""
    opening, (first, last) = synthetic_portfolio()
    good = reconcile(opening, (first, last))
    ids = ("opening", "deposit", "withdrawal")
    cases = (
        ("gain", good, "gain", 7_000, ids, "supported"),
        ("balance_change_as_gain", good, "gain", 22_000, ids, "contradicted"),
        ("linked_return", good, "twr", Fraction(17, 288), ids, "supported"),
        ("wrong_flow_boundary", good, "twr", Fraction(167, 2500), ids, "contradicted"),
        (
            "benchmark_return",
            good,
            "benchmark_return",
            Fraction(1, 25),
            ids,
            "supported",
        ),
        ("excess_return", good, "excess_return", Fraction(137, 7200), ids, "supported"),
        ("missing_citation", good, "gain", 7_000, ids[:-1], "insufficient"),
        (
            "invented_citation",
            good,
            "gain",
            7_000,
            (*ids[:-1], "invented"),
            "insufficient",
        ),
        ("unsupported_narrative", good, "skill", 1, ids, "insufficient"),
        (
            "missing_flow",
            reconcile(opening, (replace(first, net_flow=None), last)),
            "gain",
            7_000,
            ids,
            "insufficient",
        ),
        (
            "missing_mark",
            reconcile(opening, (first, replace(last, marks=()))),
            "twr",
            Fraction(17, 288),
            ids,
            "insufficient",
        ),
        (
            "invented_balance",
            reconcile(opening, (first, replace(last, reported_equity=122_001))),
            "gain",
            7_001,
            ids,
            "insufficient",
        ),
        (
            "benchmark_gap",
            reconcile(opening, (replace(first, benchmark=None), last)),
            "excess_return",
            Fraction(137, 7200),
            ids,
            "insufficient",
        ),
        (
            "duplicate_row",
            reconcile(opening, (first, first, last)),
            "gain",
            7_000,
            ids,
            "insufficient",
        ),
    )
    return tuple(
        EvaluationResult(
            name,
            expected,
            verify_claim(report, metric=metric, claimed=value, citations=cites),
        )
        for name, report, metric, value, cites, expected in cases
    )
