import unittest
from dataclasses import asdict, replace
from datetime import date
from fractions import Fraction
from unittest.mock import patch

from kairogan.development import development_cases
from kairogan.evaluation import (
    Prediction,
    assert_disjoint,
    correct,
    development_manifest,
    evaluate,
    packet_digest,
    replay,
)
from kairogan.ledger import Opening, Session, Trade
from kairogan.reference import ReferenceClose, reference_value
from kairogan.review import (
    Case,
    Claim,
    Judgment,
    Packet,
    ParserInput,
    judge,
    normalize,
    rules,
)


def packet(sentence="The portfolio lost $5.", citations=("a", "b")):
    return Packet(
        "test",
        "family",
        ParserInput("period", sentence),
        citations,
        Opening("a", date(2001, 2, 1), 40000, 10000),
        (
            Session(
                "b",
                date(2001, 2, 2),
                10000,
                (Trade("EXAMPLE", 1, 2000),),
                (("EXAMPLE", 1500),),
                49500,
                9999,
            ),
        ),
    )


class ReviewTests(unittest.TestCase):
    def test_parsing_and_verification_have_different_roles(self):
        original = packet()
        checked = judge(original, rules(original.prompt))
        self.assertEqual(
            checked, Judgment("supported", Claim("gain", -500), -500, ("a", "b"))
        )

        false_claim = packet("The portfolio earned $95.")
        checked = judge(false_claim, rules(false_claim.prompt))
        self.assertEqual(
            checked, Judgment("contradicted", Claim("gain", 9500), -500, ("a", "b"))
        )

    def test_normalizes_money_and_rates_exactly(self):
        for text, claim in (
            ("The portfolio earned $0.01.", Claim("gain", 1)),
            ("The investment loss was 25 cents.", Claim("gain", -25)),
            ("The portfolio returned −1.25%.", Claim("twr", Fraction(-1, 80))),
            (
                "The benchmark returned 1 basis point.",
                Claim("benchmark_return", Fraction(1, 10000)),
            ),
            (
                "The portfolio underperformed the benchmark by 0.5 percentage points.",
                Claim("excess_return", Fraction(-1, 200)),
            ),
        ):
            with self.subTest(text=text):
                prompt = ParserInput("bound", text)
                self.assertEqual(normalize(prompt, rules(prompt)), (claim, None))

    def test_rejects_ambiguous_unsupported_and_unrepresentable_quantities(self):
        for text, reason in (
            ("The portfolio earned $1.005.", "invalid_extraction"),
            ("The portfolio earned 5%.", "invalid_extraction"),
            ("The portfolio earned 5.", "missing_unit"),
            ("The portfolio earned $5 last month.", "wrong_scope"),
            ("The portfolio didn't earn $5.", "unrecognized"),
            ("The portfolio earned $5 and paid $1.", "unrecognized"),
            ("The portfolio lost $-5.", "unrecognized"),
        ):
            with self.subTest(text=text):
                prompt = ParserInput("bound", text)
                self.assertEqual(normalize(prompt, rules(prompt)), (None, reason))

    def test_literal_extraction_rejects_wrong_period_spans_sign_metric_and_units(self):
        p = packet()
        valid = rules(p.prompt)
        for forged in (
            replace(valid, period_id="other"),
            replace(valid, amount_span=(0, 1)),
            replace(valid, metric_span=(-1, 10)),
            replace(valid, direction=True),
            replace(valid, direction=1),
            replace(valid, metric="twr"),
            replace(valid, unit="cents"),
            replace(valid, scope=None),
            replace(valid, scope="other"),
            replace(valid, reason="missing_unit"),
        ):
            self.assertEqual(
                judge(p, forged), Judgment("error", reason="invalid_extraction")
            )

    def test_scope_and_multiple_claims_checked_for_replayed_extraction(self):
        original = packet()
        extraction = rules(original.prompt)
        for suffix, reason in (
            (" last month.", "wrong_scope"),
            (" since inception.", "wrong_scope"),
            (" as of today.", "wrong_scope"),
            (" during the initial month.", "wrong_scope"),
            (" from the prior calendar cycle.", "unrecognized"),
            (" and earned $1.", "unrecognized"),
            (". It was also volatile.", "unrecognized"),
        ):
            p = packet(original.prompt.sentence.rstrip(".") + suffix)
            self.assertEqual(
                judge(p, extraction), Judgment("insufficient", reason=reason)
            )

    def test_replayed_literal_cannot_skip_a_sign_before_currency(self):
        for text in ("The portfolio lost -$5.", "The portfolio lost ($5)."):
            p = packet(text)
            offset = text.index("5")
            extraction = replace(
                rules(packet().prompt), amount_span=(offset, offset + 1)
            )
            self.assertEqual(
                judge(p, extraction), Judgment("insufficient", reason="unrecognized")
            )

    def test_wrapped_grammar_enables_only_known_full_period_forms(self):
        p = packet("Over the full period the portfolio lost $5.")
        self.assertEqual(judge(p, rules(p.prompt)).reason, "unrecognized")
        self.assertEqual(judge(p, rules(p.prompt, wrapped=True)).status, "supported")

    def test_reviewer_cannot_supply_new_citations(self):
        original = packet()
        extraction = rules(original.prompt)
        for citations in (("a",), ("a", "a"), ("a", "imagined")):
            p = replace(original, citations=citations)
            self.assertEqual(
                judge(p, extraction),
                Judgment(
                    "insufficient",
                    Claim("gain", -500),
                    reason="incomplete_or_unknown_citations",
                ),
            )

    def test_twr_reference_has_start_of_session_denominator(self):
        p = packet("The portfolio returned -1%.")
        verdict = judge(p, rules(p.prompt))
        self.assertEqual(
            (verdict.status, verdict.calculated), ("supported", Fraction(-1, 100))
        )


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        original = packet()
        expected = Judgment("supported", Claim("gain", -500), -500, ("a", "b"))
        self.case = Case(original, "gain", expected)
        self.row = {
            "case_id": original.case_id,
            "packet_digest": packet_digest(original),
            "extraction": asdict(rules(original.prompt)),
        }

    def test_development_manifest_is_repeatable_and_excludes_gold_and_ledger(self):
        first = development_cases()
        second = development_cases()
        self.assertEqual(first, second)
        self.assertEqual(
            (len(first), len({c.packet.family_id for c in first})), (120, 40)
        )
        manifest = development_manifest(first)
        for row in manifest["cases"]:
            self.assertEqual(set(row), {"case_id", "packet_digest", "input"})
            self.assertEqual(
                set(row["input"]), {"period_id", "sentence", "conventions"}
            )
        self.assertEqual(manifest, development_manifest(tuple(reversed(first))))

    def test_replay_binds_identity_and_packet_content(self):
        self.assertEqual(
            replay((self.case,), [self.row])["test"].result, self.case.gold
        )
        swapped = replace(self.case, packet=replace(self.case.packet, citations=("a",)))
        for cases, rows in (
            ((swapped,), [self.row]),
            ((self.case,), []),
            ((self.case,), [self.row, self.row]),
            ((self.case,), [{**self.row, "case_id": "unknown"}]),
            ((self.case,), [{**self.row, "cost_microusd": -1}]),
        ):
            with self.assertRaises(ValueError):
                replay(cases, rows)

    def test_explicit_execution_failure_and_malformed_output(self):
        for changes, reason in (
            ({"extraction": None, "error": "timeout"}, "timeout"),
            (
                {"extraction": {"period_id": "period", "extra": "unsupported"}},
                "invalid_extraction",
            ),
        ):
            outcome = replay((self.case,), [{**self.row, **changes}])["test"].result
            self.assertEqual(outcome, Judgment("error", reason=reason))

    def test_disjoint_check_rejects_siblings_and_rename_only_reuse(self):
        original = self.case.packet
        sibling = replace(
            self.case, packet=replace(original, case_id="sibling", citations=("a",))
        )
        renamed = replace(
            self.case,
            packet=replace(
                original,
                case_id="renamed",
                family_id="new",
                prompt=ParserInput("new-period", "The portfolio lost $4."),
                opening=replace(original.opening, record_id="different"),
            ),
        )
        for other in (sibling, renamed):
            with self.assertRaises(ValueError):
                assert_disjoint((self.case,), (other,))
        self.assertIsNone(assert_disjoint((self.case,), ()))

    def test_correctness_requires_more_than_the_right_verdict(self):
        expected = self.case.gold
        for wrong in (
            replace(expected, evidence=("a",)),
            replace(expected, calculated=Fraction(-500)),
            replace(expected, claim=Claim("gain", -499)),
        ):
            self.assertFalse(correct(expected, wrong))
        self.assertTrue(correct(expected, replace(expected, evidence=("b", "a"))))

    def test_oracle_control_and_always_abstain(self):
        cases = development_cases()
        excess = [
            case.gold.calculated
            for case in cases
            if case.metric == "excess_return" and case.gold.status == "supported"
        ]
        self.assertTrue(min(excess) < 0 < max(excess))
        report = evaluate(cases)
        self.assertEqual(
            report["arms"]["structured"]["correct"],
            {
                "contradicted": 40,
                "insufficient": 40,
                "supported": 40,
            },
        )
        self.assertEqual(
            report["arms"]["broken"]["correct"],
            {
                "contradicted": 0,
                "insufficient": 0,
                "supported": 0,
            },
        )
        self.assertEqual(report["arms"]["rules"]["false_approvals"], 0)
        self.assertEqual(
            report["arms"]["normalized_rules"]["correct"],
            {
                "contradicted": 40,
                "insufficient": 40,
                "supported": 40,
            },
        )
        self.assertGreater(report["rules_missed_contradictions"], 0)

    def test_false_approval_counts_even_when_claim_is_malformed(self):
        cases = development_cases()
        challenger = {case.packet.case_id: Prediction(case.gold) for case in cases}
        candidate = next(case for case in cases if case.gold.status == "contradicted")
        challenger[candidate.packet.case_id] = Prediction(Judgment("supported"))
        report = evaluate(cases, challenger)
        self.assertEqual(report["arms"]["replay"]["false_approvals"], 1)
        self.assertEqual(report["arms"]["replay"]["families_with_false_approval"], 1)
        self.assertEqual(report["paired_vs_rules"]["denominator"], 40)

    def test_reference_does_not_call_the_package_verifier(self):
        with patch(
            "kairogan.ledger.reconcile", side_effect=AssertionError("circular oracle")
        ):
            self.assertEqual(len(development_cases()), 120)

    def test_independent_reference_with_two_nonflat_sessions(self):
        first = ReferenceClose(
            "b",
            date(2001, 2, 2),
            5000,
            (("V", 1, 8000, 100),),
            (("V", 9600),),
            16500,
            10200,
        )
        last = ReferenceClose(
            "c",
            date(2001, 2, 3),
            -1500,
            (("V", -1, 8200, 100),),
            (),
            13500,
            10300,
        )
        # +10% then -10% leaves a -1% TWR. Net P&L is zero.
        for metric, expected in (
            ("gain", 0),
            ("twr", Fraction(-1, 100)),
            ("benchmark_return", Fraction(3, 100)),
            ("excess_return", Fraction(-1, 25)),
        ):
            self.assertEqual(
                reference_value(
                    metric,
                    opening_id="a",
                    opening_date=date(2001, 2, 1),
                    cash=10000,
                    benchmark=10000,
                    closes=(first, last),
                ),
                (expected, None),
            )
