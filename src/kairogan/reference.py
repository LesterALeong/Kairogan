"""Independent mark-to-market reference for the synthetic development cases."""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction


@dataclass(frozen=True)
class ReferenceClose:
    record_id: str
    date: date
    flow: int | None
    trades: tuple[tuple[str, int, int, int], ...]
    marks: tuple[tuple[str, int], ...]
    equity: int
    benchmark: int | None


def reference_value(
    metric: str,
    *,
    opening_id: str,
    opening_date: date,
    cash: int,
    benchmark: int,
    closes: tuple[ReferenceClose, ...],
) -> tuple[int | Fraction | None, str | None]:
    """Derive gain and TWR from session P&L and calculate aligned index returns."""
    ids = (opening_id, *(c.record_id for c in closes))
    dates = (opening_date, *(c.date for c in closes))
    if len(set(ids)) != len(ids):
        return None, "duplicate_record_id"
    if not closes or any(first >= second for first, second in zip(dates, dates[1:])):
        return None, "dates_not_increasing" if closes else "invalid_scope"

    benchmark_value = None
    if metric in {"benchmark_return", "excess_return"}:
        levels = [benchmark, *(c.benchmark for c in closes)]
        if any(level is None for level in levels):
            return None, "benchmark_missing_level"
        if any(type(level) is not int or level <= 0 for level in levels):
            return None, "benchmark_invalid_level"
        benchmark_value = Fraction(levels[-1] - levels[0], levels[0])
        if metric == "benchmark_return":
            return benchmark_value, None

    inventory: dict[str, int] = {}
    prior_marks: dict[str, int] = {}
    equity = cash
    cumulative_pnl = 0
    factor = Fraction(1)
    for close in closes:
        if type(close.flow) is not int:
            return None, "missing_or_invalid_flow"

        marks = dict(close.marks)
        if len(marks) != len(close.marks):
            return None, "missing_or_invalid_marks"
        # Charge trading P&L relative to the new mark. A liquidated position
        # may use a zero mark here because its final inventory is zero.
        pnl = sum(
            units * (marks.get(symbol, 0) - prior_marks[symbol])
            for symbol, units in inventory.items()
        )
        for symbol, units, price, fee in close.trades:
            quantity = inventory.get(symbol, 0) + units
            if quantity < 0:
                return None, "short_position"
            if quantity:
                inventory[symbol] = quantity
            else:
                del inventory[symbol]
            pnl += units * (marks.get(symbol, 0) - price) - fee
        if marks.keys() != inventory.keys():
            return None, "missing_or_invalid_marks"

        capital = equity + close.flow
        equity = capital + pnl
        if equity != close.equity:
            return None, "reported_equity_mismatch"
        if metric != "gain":
            if capital <= 0:
                return None, "nonpositive_twr_denominator"
            factor *= 1 + Fraction(pnl, capital)
        cumulative_pnl += pnl
        prior_marks = marks

    if metric == "gain":
        return cumulative_pnl, None
    if metric == "twr":
        return factor - 1, None
    if metric == "excess_return":
        return factor - 1 - benchmark_value, None
    raise ValueError("Unsupported reference metric")
