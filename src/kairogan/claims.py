"""Verify structured claims against a reconciled period."""

from dataclasses import dataclass
from fractions import Fraction

from . import GainStatus
from .ledger import Report


@dataclass(frozen=True)
class ClaimCheck:
    """A verdict, an exact value when available, and the records used."""

    status: GainStatus
    calculated: int | Fraction | None
    evidence: tuple[str, ...]
    reason: str | None = None


def verify_claim(
    report: Report,
    *,
    metric: str,
    claimed: int | Fraction,
    citations: tuple[str, ...],
) -> ClaimCheck:
    """Check gain, twr, benchmark_return or excess_return for the entire period.

    Cite every record in the period once. Returns are fractions, such as
    Fraction(1, 20) for 5%. Excess return is TWR minus benchmark return.
    """
    if metric == "gain":
        value, issue = report.gain, report.ledger_issue
        expected_type = int
    elif metric == "twr":
        value, issue = report.twr, report.twr_issue or report.ledger_issue
        expected_type = Fraction
    elif metric == "benchmark_return":
        value, issue = report.benchmark_return, report.benchmark_issue
        expected_type = Fraction
    elif metric == "excess_return":
        value = None
        if report.twr is not None and report.benchmark_return is not None:
            value = report.twr - report.benchmark_return
        issue = report.ledger_issue or report.twr_issue or report.benchmark_issue
        expected_type = Fraction
    else:
        return ClaimCheck("insufficient", None, (), "unsupported_metric")

    if type(claimed) is not expected_type:
        return ClaimCheck("insufficient", None, (), "invalid_claim_units")
    if value is None:
        return ClaimCheck("insufficient", None, (), issue or "missing_evidence")
    if (
        type(citations) is not tuple
        or any(type(citation) is not str for citation in citations)
        or len(citations) != len(report.evidence)
        or set(citations) != set(report.evidence)
    ):
        return ClaimCheck("insufficient", None, (), "incomplete_or_unknown_citations")
    status: GainStatus = "supported" if value == claimed else "contradicted"
    return ClaimCheck(status, value, report.evidence)
