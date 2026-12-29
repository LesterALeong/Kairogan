"""Independently labeled, invented report development fixtures."""

from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction
from random import Random

from .ledger import Opening, Session, Trade
from .report import Proposal, ReportCase, ReportPacket, Row, Scope, bind_source
from .review import Claim, Judgment

_METRICS = ("gain", "twr", "benchmark_return", "excess_return")

_STYLES = {
    "ledger_note": (
        "A $280 deposit moved cash. Investment gain was {}. Check the valuation close.",
        "Fees were $26. Portfolio return was {}. Benchmark return was 7%.",
        "Portfolio return was 6%. The benchmark return was {}. Ratios are full-period.",
        "Portfolio return was 3%. Excess return was {}. Cash transfers were $120.",
    ),
    "committee_letter": (
        "Members noticed the account funded by $53. Investing alone changed equity by {}.",
        "The index logged 5%. For money in the portfolio, the time-weighted result was {}.",
        "For the portfolio we track a 4% rate. The comparison series delivered {}.",
        "The reference return was 4%. The distance from the index, portfolio minus index, was {}.",
    ),
    "correction_notice": (
        "The earlier number was $90. The revised investment gain was {}. A $60 funding entry remains.",
        "The benchmark was unchanged at 2%. Replace the portfolio return with {}.",
        "Do not reuse the earlier 3% figure. The corrected benchmark return was {}.",
        "The portfolio return was 4%. Use {} as the corrected excess return.",
    ),
}


def _literal(metric: str, value: int | Fraction) -> str:
    if metric == "gain":
        dollars, cents = divmod(abs(int(value)), 100)
        sign = "-" if value < 0 else ""
        return f"{sign}${dollars}.{cents:02d}"
    basis_points = Fraction(value) * 10000
    assert basis_points.denominator == 1
    bps = basis_points.numerator
    if metric == "excess_return":
        return f"{bps} basis points"
    whole, decimal = divmod(abs(bps), 100)
    sign = "-" if bps < 0 else ""
    return f"{sign}{whole}.{decimal:02d}%"


def development_reports() -> tuple[ReportCase, ...]:
    rng = Random(84304)

    def identifier() -> str:
        return f"{rng.getrandbits(80):020x}"

    cases = []
    for style_number, (style, patterns) in enumerate(_STYLES.items()):
        for metric_number, (metric, pattern) in enumerate(zip(_METRICS, patterns)):
            family = identifier()
            serial = 4 * style_number + metric_number
            start = date(2006, 1, 1) + timedelta(days=40 * serial)
            end = start + timedelta(days=29)
            scope = Scope("Example Account", "Example Index", "USD", "twr", start, end)
            forecast = replace(scope, status="forecast")
            prior = replace(
                scope, start=start - timedelta(days=40), end=end - timedelta(days=40)
            )

            initial_cash = 80000 + 500 * serial
            capital = 100000
            portfolio_bps = (55 + 7 * serial) * (
                -1 if (style_number + metric_number) % 2 else 1
            )
            index_bps = (31 + 6 * serial) * (-1 if style_number % 2 else 1)
            pnl = capital * portfolio_bps // 10000
            # The opening account holds cash. There is one flow before investing.
            # A marked position earns its mark change net of the explicit trade fee.
            opening = Opening(identifier(), start, initial_cash, 10000)
            session = Session(
                identifier(),
                end,
                capital - initial_cash,
                (Trade("INVENTED", 1, 25000, 20),),
                (("INVENTED", 25020 + pnl),),
                capital + pnl,
                10000 + index_bps,
            )
            independent_value = {
                "gain": pnl,
                "twr": Fraction(pnl, capital),
                "benchmark_return": Fraction(index_bps, 10000),
                "excess_return": Fraction(pnl, capital) - Fraction(index_bps, 10000),
            }[metric]
            evidence = (opening.record_id, session.record_id)

            for variant in ("supported", "contradicted", "missing", "unanswerable"):
                row_id = identifier()
                claimed = independent_value
                if variant == "contradicted":
                    claimed += 100 if metric == "gain" else Fraction(7, 10000)
                token = _literal(metric, claimed)
                lead, tail = pattern.split("{}")
                current = Row(row_id, scope, lead + token + tail)
                # Rival rows reuse the exact amount. Their bindings distinguish them.
                outlook = Row(
                    identifier(),
                    forecast,
                    f"The outlook uses {token}. The draft included $440 in cash.",
                )
                past = Row(
                    identifier(),
                    prior,
                    f"The archived result was {token}. Transfer receipts were $30.",
                )
                rows = (outlook, current, past)
                citations = evidence
                proposal = Proposal(row_id, len(lead), len(lead) + len(token), 1)
                gold = Judgment(
                    variant, Claim(metric, claimed), independent_value, evidence
                )
                if variant == "missing":
                    citations = evidence[:1]
                    gold = Judgment(
                        "insufficient",
                        Claim(metric, claimed),
                        reason="incomplete_or_unknown_citations",
                    )
                elif variant == "unanswerable":
                    if style_number == 0:
                        rows = (outlook, past)
                        reason = "no_scoped_row"
                    elif style_number == 1:
                        conflict = (
                            lead
                            + _literal(
                                metric,
                                claimed
                                + (200 if metric == "gain" else Fraction(5, 10000)),
                            )
                            + tail
                        )
                        rows = (*rows, Row(identifier(), scope, conflict))
                        reason = "ambiguous_evidence"
                    else:
                        rows = (
                            outlook,
                            replace(
                                current,
                                text="For the prior month only, " + current.text,
                            ),
                            past,
                        )
                        reason = "unrecognized_claim"
                    proposal = Proposal(reason=reason)
                    gold = Judgment("insufficient", reason=reason)
                case_id = identifier()
                # Vary source order deterministically.
                rows = rows[serial % len(rows) :] + rows[: serial % len(rows)]
                packet = ReportPacket(
                    case_id,
                    family,
                    style,
                    scope,
                    metric,
                    rows,
                    scope,
                    opening,
                    (session,),
                    citations,
                    tuple(
                        bind_source(row)
                        for row in rows
                        if row.scope == scope
                        and (variant != "unanswerable" or style_number != 2)
                    ),
                )
                cases.append(ReportCase(packet, proposal, gold))
    rng.shuffle(cases)
    return tuple(cases)
