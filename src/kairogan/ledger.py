"""Deterministic reconciliation for a small, long-only portfolio ledger."""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Iterable, TypeGuard


@dataclass(frozen=True)
class Opening:
    """The account state before the first session."""

    record_id: str
    date: date
    cash: int
    benchmark: int | None = None


@dataclass(frozen=True)
class Trade:
    """One signed, whole-unit trade at an integer price."""

    asset: str
    quantity: int
    price: int
    fee: int = 0


@dataclass(frozen=True)
class Session:
    """One end-of-day account record."""

    record_id: str
    date: date
    net_flow: int | None
    trades: tuple[Trade, ...]
    marks: tuple[tuple[str, int], ...]
    reported_equity: int | None
    benchmark: int | None = None


@dataclass(frozen=True)
class Report:
    """Results and stable reasons for any metric that could not be computed."""

    gain: int | None
    twr: Fraction | None
    benchmark_return: Fraction | None
    evidence: tuple[str, ...]
    ledger_issue: str | None
    twr_issue: str | None
    benchmark_issue: str | None
    equity: tuple[int, ...] = ()


def _exact_int(value: object) -> TypeGuard[int]:
    return type(value) is int


def _valid_text(value: object) -> TypeGuard[str]:
    return type(value) is str and bool(value.strip())


def _scope_issue(opening: Opening, sessions: tuple[Session, ...]) -> str | None:
    if (
        not isinstance(opening, Opening)
        or type(opening.date) is not date
        or not _valid_text(opening.record_id)
        or not sessions
    ):
        return "invalid_scope"

    ids = {opening.record_id}
    previous_date = opening.date
    for session in sessions:
        if (
            not isinstance(session, Session)
            or not _valid_text(session.record_id)
            or type(session.date) is not date
        ):
            return "invalid_scope"
        if session.record_id in ids:
            return "duplicate_record_id"
        if session.date <= previous_date:
            return "dates_not_increasing"
        ids.add(session.record_id)
        previous_date = session.date
    return None


def _benchmark_result(
    opening: Opening, sessions: tuple[Session, ...]
) -> tuple[Fraction | None, str | None]:
    levels = []
    for record in (opening, *sessions):
        level = record.benchmark
        if level is None:
            return None, "benchmark_missing_level"
        if not _exact_int(level) or level <= 0:
            return None, "benchmark_invalid_level"
        levels.append(level)
    return Fraction(levels[-1], levels[0]) - 1, None


def _valid_trade(trade: object) -> TypeGuard[Trade]:
    return (
        isinstance(trade, Trade)
        and _valid_text(trade.asset)
        and _exact_int(trade.quantity)
        and trade.quantity != 0
        and _exact_int(trade.price)
        and trade.price >= 0
        and _exact_int(trade.fee)
        and trade.fee >= 0
    )


def _closing_marks(entries: tuple[tuple[str, int], ...]) -> dict[str, int] | None:
    if type(entries) is not tuple:
        return None
    marks: dict[str, int] = {}
    for entry in entries:
        if type(entry) is not tuple or len(entry) != 2:
            return None
        asset, price = entry
        if (
            not _valid_text(asset)
            or not _exact_int(price)
            or price < 0
            or asset in marks
        ):
            return None
        marks[asset] = price
    return marks


def _account_equity(
    opening: Opening, sessions: tuple[Session, ...]
) -> tuple[tuple[int, ...], str | None]:
    if not _exact_int(opening.cash) or opening.cash < 0:
        return (), "invalid_opening_cash"
    positions: dict[str, int] = {}
    cash = opening.cash
    equity = [cash]
    for session in sessions:
        if not _exact_int(session.net_flow):
            return (), "missing_or_invalid_flow"
        cash += session.net_flow
        if cash < 0:
            return (), "negative_cash_after_flow"

        if type(session.trades) is not tuple:
            return (), "invalid_trade_list"
        for trade in session.trades:
            if not _valid_trade(trade):
                return (), "invalid_trade"
            quantity = positions.get(trade.asset, 0) + trade.quantity
            if quantity < 0:
                return (), "short_position"
            cash -= trade.quantity * trade.price + trade.fee
            if cash < 0:
                return (), "negative_cash_after_trade"
            if quantity:
                positions[trade.asset] = quantity
            else:
                del positions[trade.asset]

        marks = _closing_marks(session.marks)
        if marks is None or marks.keys() != positions.keys():
            return (), "missing_or_invalid_marks"
        calculated = cash + sum(
            quantity * marks[asset] for asset, quantity in positions.items()
        )
        if not _exact_int(session.reported_equity):
            return (), "missing_or_invalid_equity"
        if calculated != session.reported_equity:
            return (), "reported_equity_mismatch"
        equity.append(calculated)
    return tuple(equity), None


def reconcile(opening: Opening, sessions: Iterable[Session]) -> Report:
    """Reconcile one ordered period and compute exact returns.

    External flows occur before trading, at the prior closing valuation.
    An invalid account record blocks account metrics. An invalid period scope
    blocks all metrics, since it cannot establish the comparison dates.
    """
    try:
        session_values = tuple(sessions)
    except TypeError:
        return Report(
            None, None, None, (), "invalid_scope", "invalid_scope", "invalid_scope"
        )

    issue = _scope_issue(opening, session_values)
    if issue:
        return Report(None, None, None, (), issue, issue, issue)

    evidence = (opening.record_id, *(session.record_id for session in session_values))
    benchmark_return, benchmark_issue = _benchmark_result(opening, session_values)
    equity, ledger_issue = _account_equity(opening, session_values)
    if ledger_issue:
        return Report(
            None,
            None,
            benchmark_return,
            evidence,
            ledger_issue,
            ledger_issue,
            benchmark_issue,
        )

    # All flows passed exact integer validation during reconciliation.
    net_flow_total = 0
    factor: Fraction | None = Fraction(1)
    for session, prior_equity, end_equity in zip(session_values, equity, equity[1:]):
        assert session.net_flow is not None
        net_flow_total += session.net_flow
        denominator = prior_equity + session.net_flow
        if denominator <= 0:
            factor = None
        elif factor is not None:
            factor *= Fraction(end_equity, denominator)

    return Report(
        gain=equity[-1] - equity[0] - net_flow_total,
        twr=None if factor is None else factor - 1,
        benchmark_return=benchmark_return,
        evidence=evidence,
        ledger_issue=None,
        twr_issue="nonpositive_twr_denominator" if factor is None else None,
        benchmark_issue=benchmark_issue,
        equity=equity,
    )


__all__ = ["Opening", "Trade", "Session", "Report", "reconcile"]
