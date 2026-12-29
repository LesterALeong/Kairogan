"""Generate only openly inspectable synthetic development cases."""

import random
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction

from .ledger import Opening, Session, Trade
from .reference import ReferenceClose, reference_value
from .review import Case, Claim, Judgment, Packet, ParserInput

_METRICS = ("gain", "twr", "benchmark_return", "excess_return")


def _number(number: Fraction) -> str:
    with localcontext() as ctx:
        ctx.prec = 28
        decimal = Decimal(number.numerator) / Decimal(number.denominator)
    if Fraction(decimal) != number:
        raise ValueError(
            "The development amount must have an exact decimal representation"
        )
    return format(decimal, "f")


def _sentence(metric: str, amount: int | Fraction, variant: int) -> str:
    if metric == "gain":
        number = _number(Fraction(abs(amount), 100))
        direction = "gained" if amount >= 0 else "lost"
        form = (
            "The portfolio {direction} ${number}.",
            "The account {direction} ${number}.",
            "Over the full period the portfolio {direction} ${number}.",
            "Measured after external flows the portfolio {direction} ${number}.",
        )[variant]
        return form.format(direction=direction, number=number)
    if metric == "excess_return":
        number = _number(abs(amount) * 10000)
        verb = "outperformed" if amount >= 0 else "underperformed"
        form = (
            "The portfolio {verb} the benchmark by {number} basis points.",
            "The excess return was {signed} percentage points.",
            "The portfolio {verb} the benchmark by {number} basis points over the full period.",
            "Across the whole period the portfolio {verb} the benchmark by {number} basis points.",
        )[variant]
        return form.format(verb=verb, number=number, signed=_number(amount * 100))
    number = _number(amount * 100)
    subject = "portfolio" if metric == "twr" else "benchmark"
    form = (
        "The {subject} returned {number}%.",
        "The {subject} return was {number} percent.",
        "Over the full period the {subject} returned {number} percent.",
        "Across the whole period the {subject} returned {number}% according to the report.",
    )[variant]
    return form.format(subject=subject, number=number)


def development_cases() -> tuple[Case, ...]:
    """Build 120 cases with human-readable patterns and independent gold."""
    rng = random.Random(37411)

    def token() -> str:
        return f"{rng.getrandbits(96):024x}"

    cases = []
    for m, metric in enumerate(_METRICS):
        for i in range(10):
            family, period = token(), token()
            start = date(2001, 1, 1) + timedelta(days=4 * (m * 10 + i))
            cash = (20 + 2 * i + m) * 10000
            bench_start = 10000 + 10000 * (m + i)
            flow1 = (2 + (i % 4)) * 10000
            flow2 = (-1 if i % 2 else 0) * 10000
            rate_bp = (i - 3) * (m + 1)
            delta = (cash + flow1 + flow2) // 10000 * rate_bp
            benchmark_bp = (i - 3) * (m + 3) + (7 if i % 3 == 1 else 1)
            bench_end = bench_start + bench_start // 10000 * benchmark_bp
            fee = 20 + i
            trade_price = 5000 + i * 50
            asset = f"EXAMPLE-{m}-{i}"
            trade = (asset, 1, trade_price, fee)
            mark = (asset, trade_price + fee + delta)
            base_trade = (asset, 1, trade_price, 0)
            base_mark = (asset, trade_price)

            opening = Opening(token(), start, cash, bench_start)
            close1 = ReferenceClose(
                token(),
                start + timedelta(days=1),
                flow1,
                (base_trade,) if i % 2 else (),
                (base_mark,) if i % 2 else (),
                cash + flow1,
                bench_start,
            )
            close2 = ReferenceClose(
                token(),
                start + timedelta(days=2),
                flow2,
                ((asset, -1, trade_price, fee), trade) if i % 2 else (trade,),
                ((asset, mark[1] + fee),) if i % 2 else (mark,),
                cash + flow1 + flow2 + delta,
                bench_end,
            )
            closes = (close1, close2)
            ids = (opening.record_id, close1.record_id, close2.record_id)

            def reference(rows):
                return reference_value(
                    metric,
                    opening_id=opening.record_id,
                    opening_date=opening.date,
                    cash=opening.cash,
                    benchmark=opening.benchmark,
                    closes=rows,
                )

            def new_packet(sentence, citations=ids, rows=closes):
                sessions = tuple(
                    Session(
                        c.record_id,
                        c.date,
                        c.flow,
                        tuple(Trade(*t) for t in c.trades),
                        c.marks,
                        c.equity,
                        c.benchmark,
                    )
                    for c in rows
                )
                return Packet(
                    token(),
                    family,
                    ParserInput(period, sentence),
                    citations,
                    opening,
                    sessions,
                )

            value, issue = reference(closes)
            assert value is not None and issue is None
            wrong = value + (
                (1 if i % 2 else -1) * (1 if metric == "gain" else Fraction(1, 10000))
            )
            if metric == "gain" and i in (1, 4, 7):
                wrong = close2.equity - cash
            variant = (0, 1, 0, 2, 0, 1, 3, 0, 1, 2)[i]
            if metric == "excess_return" and (value == 0 or wrong == 0):
                variant = 1
            correct_sentence = _sentence(metric, value, variant)
            cases.extend(
                (
                    Case(
                        new_packet(correct_sentence),
                        metric,
                        Judgment("supported", Claim(metric, value), value, ids),
                    ),
                    Case(
                        new_packet(_sentence(metric, wrong, variant)),
                        metric,
                        Judgment("contradicted", Claim(metric, wrong), value, ids),
                    ),
                )
            )

            claim = Claim(metric, value)
            category = (i + m) % 3
            if category == 0:
                citations = (ids[:-1], (*ids[:-1], ids[1]), (*ids[:-1], token()))[
                    (i // 3) % 3
                ]
                bad = new_packet(correct_sentence, citations)
                reason = "incomplete_or_unknown_citations"
            elif category == 1:
                damaged = (
                    replace(close2, flow=None)
                    if metric in {"gain", "twr"}
                    else replace(close2, benchmark=None)
                )
                bad = new_packet(correct_sentence, rows=(close1, damaged))
                missing, reason = reference((close1, damaged))
                assert missing is None and reason is not None
            else:
                if i % 2:
                    bad = new_packet(correct_sentence.rstrip(".") + " last month.")
                    reason = "wrong_scope"
                else:
                    name = {
                        "twr": "portfolio return",
                        "benchmark_return": "benchmark return",
                        "excess_return": "excess return",
                    }
                    bad = new_packet(
                        f"The portfolio {'lost' if value < 0 else 'gained'} {_number(Fraction(abs(value), 100))}."
                        if metric == "gain"
                        else f"The {name[metric]} was {_number(value * 100)}."
                    )
                    reason = "missing_unit"
                claim = None
            cases.append(
                Case(bad, metric, Judgment("insufficient", claim, reason=reason))
            )
    rng.shuffle(cases)
    return tuple(cases)
