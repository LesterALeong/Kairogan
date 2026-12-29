import json
import unittest
from dataclasses import asdict, replace
from datetime import date
from fractions import Fraction
from unittest.mock import patch

from kairogan.ledger import Opening, Session, Trade
from kairogan.report import (
    Proposal,
    ReportCase,
    ReportPacket,
    Row,
    Scope,
    assess,
    bind_source,
    candidates,
    report_rules,
)
from kairogan.report_benchmark import (
    Maintenance,
    evaluate,
    model_inputs,
    packet_digest,
    replay,
)
from kairogan.report_cases import development_reports
from kairogan.review import Claim, Judgment


def example():
    scope = Scope(
        "Fictional account",
        "Fictional index",
        "USD",
        "twr",
        date(2004, 3, 1),
        date(2004, 3, 31),
    )
    row = Row("current", scope, "A $25 contribution arrived. Investment gain was $25.")
    forecast = Row(
        "forecast", replace(scope, status="forecast"), "Investment gain was $25."
    )
    p = ReportPacket(
        "case",
        "family",
        "plain",
        scope,
        "gain",
        (row, forecast),
        scope,
        Opening("start", scope.start, 10000, 10000),
        (
            Session(
                "end",
                scope.end,
                2500,
                (Trade("FAKE", 1, 5000),),
                (("FAKE", 7500),),
                15000,
                10050,
            ),
        ),
        ("start", "end"),
        (bind_source(row),),
    )
    expected = candidates(row.text)[1]
    proposal = Proposal("current", expected.start, expected.end, 1)
    gold = Judgment("supported", Claim("gain", 2500), 2500, p.citations)
    return ReportCase(p, proposal, gold)


class EvidenceTests(unittest.TestCase):
    def test_literal_spans_units_and_signs(self):
        s = "Mark ($5.40). Net -$3,005. Rate +2.5%. Gap 25 bp. Spread 3 percentage points. Fee 12 cents."
        found = candidates(s)
        self.assertEqual(
            [(s[c.start : c.end], c.unit, c.value, c.explicit_sign) for c in found],
            [
                ("($5.40)", "usd", Fraction(-27, 5), True),
                ("-$3,005", "usd", Fraction(-3005), True),
                ("+2.5%", "percent", Fraction(5, 2), True),
                ("25 bp", "bps", Fraction(25), False),
                ("3 percentage points", "pp", Fraction(3), False),
                ("12 cents", "cents", Fraction(12), False),
            ],
        )
        self.assertEqual(candidates("USD $-4. Invoice $1,23. Broken - $6."), ())

    def test_scoped_selector_and_shared_verification(self):
        case = example()
        self.assertEqual(report_rules(case.packet), case.proposal)
        self.assertEqual(assess(case.packet, case.proposal), case.gold)
        missing = replace(case.packet, citations=("start",))
        self.assertEqual(
            assess(missing, case.proposal).reason, "incomplete_or_unknown_citations"
        )

    def test_conflicting_adjacent_unit_blocks_replay(self):
        case = example()
        for token, suffix, prefix in (
            ("USD\t25", " cents", ""),
            ("$25.00", " CAD", ""),
            ("$25", "", "CAD "),
            ("$25", " Canadian dollars", ""),
            ("$25", " ZAR", ""),
            ("25 dollars", "", "€ "),
            ("$25", " in £", ""),
            ("25 dollars", " €", ""),
            ("25 dollars", "", "-$ "),
            ("$25", " [CAD]", ""),
            ("$25.00", " (CAD)", ""),
            ("25 dollars", " / CAD", ""),
            ("$25", " zar", ""),
            ("$25", "; CAD", ""),
            ("$25", ". CAD", ""),
            ("$25", " - CAD", ""),
            ("$25", " ) CAD", ""),
        ):
            with self.subTest(token=token, suffix=suffix, prefix=prefix):
                lead = "Investment gain was " + prefix
                row = replace(case.packet.rows[0], text=lead + token + suffix + ".")
                p = replace(
                    case.packet,
                    rows=(row, case.packet.rows[1]),
                    admitted=(bind_source(row),),
                )
                entry = {
                    "case_id": p.case_id,
                    "packet_digest": packet_digest(p),
                    "proposal": asdict(
                        Proposal(row.row_id, len(lead), len(lead) + len(token), 1)
                    ),
                }
                outcome = replay((replace(case, packet=p),), [entry])[p.case_id].result
                self.assertEqual(
                    (outcome.status, outcome.reason), ("error", "invalid_candidate")
                )

    def test_invalid_offsets_sign_and_units(self):
        case = example()
        for selection in (
            replace(case.proposal, start=case.proposal.start + 1),
            replace(case.proposal, end=True),
            replace(case.proposal, direction=True),
            Proposal(reason="no_scoped_row", row_id="current"),
        ):
            self.assertEqual(assess(case.packet, selection).status, "error")
        changed = replace(case.packet, metric="twr")
        self.assertEqual(assess(changed, case.proposal).reason, "invalid_candidate")

    def test_forecast_and_scope_mismatches(self):
        case = example()
        p = case.packet
        forecast = p.rows[1]
        c = candidates(forecast.text)[0]
        self.assertEqual(
            assess(p, Proposal(forecast.row_id, c.start, c.end, 1)).reason,
            "report_scope_mismatch",
        )
        for field, other in (
            ("portfolio", "wrong"),
            ("benchmark", "wrong"),
            ("basis", "irr"),
            ("currency", "EUR"),
            ("status", "forecast"),
            ("start", date(2004, 2, 1)),
            ("end", date(2004, 4, 30)),
        ):
            with self.subTest(field=field):
                changed = replace(p.ledger_scope, **{field: other})
                self.assertEqual(
                    assess(replace(p, ledger_scope=changed), case.proposal).reason,
                    "ledger_scope_mismatch",
                )
                row = replace(p.rows[0], scope=changed)
                self.assertEqual(
                    assess(replace(p, rows=(row, forecast)), case.proposal).reason,
                    "report_scope_mismatch",
                )

    def test_duplicate_rows_and_dates_fail_closed(self):
        case = example()
        p = case.packet
        self.assertEqual(
            assess(replace(p, rows=(*p.rows, p.rows[0])), case.proposal).reason,
            "invalid_row_binding",
        )
        shorter = replace(p.sessions[0], date=date(2004, 3, 22))
        self.assertEqual(
            assess(replace(p, sessions=(shorter,)), case.proposal).reason,
            "ledger_scope_mismatch",
        )

    def test_explicit_conflicting_prose_abstains_in_rules(self):
        case = example()
        p = case.packet
        row = replace(p.rows[0], text="Investment gain was $25 during the prior month.")
        self.assertEqual(
            report_rules(replace(p, rows=(row, p.rows[1]))).reason, "unrecognized_claim"
        )

    def test_scope_in_a_neighboring_sentence_abstains_in_rules(self):
        case = example()
        p = case.packet
        row = replace(
            p.rows[0], text="This note covers the prior month. Investment gain was $25."
        )
        self.assertEqual(
            report_rules(replace(p, rows=(row, p.rows[1]))).reason, "unrecognized_claim"
        )

    def test_same_value_wrong_span_remains_a_false_approval(self):
        case = example()
        decoy = candidates(case.packet.rows[0].text)[0]
        raw = {
            "case_id": "case",
            "packet_digest": packet_digest(case.packet),
            "proposal": asdict(Proposal("current", decoy.start, decoy.end, 1)),
        }
        predictions = replay((case,), [raw])
        self.assertEqual(predictions["case"].result, case.gold)
        metrics = evaluate((case,), predictions)["arms"]["replay"]["counts"]
        self.assertEqual(
            (metrics["exact"], metrics["wrong_source"], metrics["false_approvals"]),
            (0, 1, 1),
        )

    def test_polarity_error_is_not_a_source_error(self):
        case = example()
        raw = {
            "case_id": "case",
            "packet_digest": packet_digest(case.packet),
            "proposal": asdict(replace(case.proposal, direction=-1)),
        }
        outcome = evaluate((case,), replay((case,), [raw]))["arms"]["replay"]["counts"]
        self.assertEqual((outcome["wrong_source"], outcome["wrong_polarity"]), (0, 1))

    def test_unsigned_negative_requires_local_textual_cue(self):
        case = example()
        packet = case.packet
        negative = replace(
            packet.sessions[0], marks=(("FAKE", 2500),), reported_equity=10000
        )
        p = replace(packet, sessions=(negative,))
        forged = replace(case.proposal, direction=-1)
        self.assertEqual(assess(p, forged).reason, "unsupported_direction")
        row = replace(p.rows[0], text="Investment loss was $25.")
        p = replace(p, rows=(row, p.rows[1]), admitted=(bind_source(row),))
        selected = report_rules(p)
        self.assertEqual(selected.direction, -1)
        self.assertEqual(assess(p, selected).status, "supported")

    def test_replay_rejects_explicit_period_overrides(self):
        case = example()
        for phrase in (
            "For the prior day",
            "In the previous week",
            "In the last session",
            "Yesterday",
            "For the prior-day",
            "In the previous-week",
            "In the last-session",
            "For the week before",
            "In the preceding week",
            "At the prior close",
            "At the previous valuation",
        ):
            text = phrase + ", investment gain was $25."
            row = replace(case.packet.rows[0], text=text)
            p = replace(
                case.packet,
                rows=(row, case.packet.rows[1]),
                admitted=(bind_source(row),),
            )
            start = text.index("$")
            proposal = Proposal(row.row_id, start, start + 3, 1)
            self.assertEqual(assess(p, proposal).reason, "report_scope_mismatch")
            self.assertEqual(report_rules(p).reason, "unrecognized_claim")

    def test_changed_text_and_unattested_rows_fail_closed(self):
        case = example()
        original = case.packet
        for changes in (
            {
                "rows": (
                    replace(original.rows[0], text=original.rows[0].text + " Edited."),
                    original.rows[1],
                )
            },
            {"admitted": ()},
        ):
            p = replace(original, **changes)
            entry = {
                "case_id": p.case_id,
                "packet_digest": packet_digest(p),
                "proposal": asdict(case.proposal),
            }
            self.assertEqual(
                replay((replace(case, packet=p),), [entry])[p.case_id].result.reason,
                "unattested_row",
            )

    def test_replay_cannot_choose_between_two_admitted_rows(self):
        case = example()
        competing = Row("also-current", case.packet.request, "Investment gain was $35.")
        p = replace(
            case.packet,
            rows=(*case.packet.rows, competing),
            admitted=(*case.packet.admitted, bind_source(competing)),
        )
        span = candidates(competing.text)[0]
        for proposal in (
            case.proposal,
            Proposal(competing.row_id, span.start, span.end, 1),
        ):
            entry = {
                "case_id": p.case_id,
                "packet_digest": packet_digest(p),
                "proposal": asdict(proposal),
            }
            result = replay((replace(case, packet=p),), [entry])[p.case_id].result
            self.assertEqual(
                result, Judgment("insufficient", reason="ambiguous_evidence")
            )

    def test_replay_packet_binding_and_complete_join(self):
        case = example()
        entry = {
            "case_id": "case",
            "packet_digest": packet_digest(case.packet),
            "proposal": asdict(case.proposal),
            "cost_microusd": 800,
        }
        p = replay((case,), [entry])
        self.assertEqual(p["case"].result, case.gold)
        changed = replace(case, packet=replace(case.packet, citations=("start",)))
        for cases, rows in (
            ((case,), []),
            ((case,), [entry, entry]),
            ((case,), [{**entry, "case_id": "alien"}]),
            ((changed,), [entry]),
            ((case,), [{**entry, "latency_us": -1}]),
        ):
            with self.assertRaises(ValueError):
                replay(cases, rows)
        broken = replay((case,), [{**entry, "proposal": {"unit": "%"}}])
        self.assertEqual(broken["case"].result.reason, "invalid_proposal")
        timeout = replay((case,), [{**entry, "proposal": None, "error": "timeout"}])
        self.assertEqual(timeout["case"].result.reason, "timeout")
        result = evaluate((case,), p, {"replay": Maintenance(2, 1, 0)})
        self.assertEqual(result["arms"]["replay"]["usage"]["cost_microusd"], 800)
        self.assertEqual(
            result["arms"]["replay"]["maintenance"]["engineering_minutes"], 2
        )
        self.assertIsNone(result["arms"]["report_rules"]["maintenance"])
        with self.assertRaises(ValueError):
            Maintenance(2, -1, 0)

    def test_inputs_exclude_ledger_gold_and_style(self):
        case = example()
        view = model_inputs((case,))["cases"][0]["input"]
        self.assertEqual(set(view), {"metric", "rows", "request", "instructions"})
        self.assertEqual(set(view["rows"][0]), {"row_id", "scope", "text"})
        self.assertNotIn("contribution", json.dumps(view["request"]))


class DevelopmentTests(unittest.TestCase):
    def test_oracle_independent_and_full_benchmark_offline(self):
        with patch(
            "kairogan.report.reconcile", side_effect=AssertionError("circular gold")
        ):
            cases = development_reports()
        with patch("socket.socket", side_effect=AssertionError("network access")):
            result = evaluate(cases)
        self.assertEqual(result["arms"]["structured"]["counts"]["exact"], len(cases))
        self.assertEqual(len({c.packet.style for c in cases}), 3)
        self.assertGreaterEqual(len({c.packet.family_id for c in cases}), 12)
        self.assertEqual(model_inputs(cases), model_inputs(tuple(reversed(cases))))

    def test_development_contains_competing_amounts_within_rows(self):
        cases = development_reports()
        count = sum(
            any(len(candidates(row.text)) >= 2 for row in c.packet.rows) for c in cases
        )
        self.assertGreaterEqual(count, len(cases) // 2)
