import unittest
from dataclasses import replace
from datetime import datetime
from fractions import Fraction

from kairogan.claims import verify_claim
from kairogan.ledger import Trade, reconcile
from kairogan.synthetic import evaluate, synthetic_portfolio


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        self.opening, self.sessions = synthetic_portfolio()
        self.first, self.last = self.sessions
        self.ids = ("opening", "deposit", "withdrawal")

    def test_reconciliation_and_exact_performance(self):
        report = reconcile(self.opening, self.sessions)
        self.assertEqual(report.equity, (100_000, 125_000, 122_000))
        self.assertEqual(report.evidence, self.ids)
        self.assertEqual(report.gain, 7_000)
        self.assertEqual(report.twr, Fraction(17, 288))
        self.assertEqual(report.benchmark_return, Fraction(1, 25))

    def test_scaling_changes_money_but_not_return(self):
        report = reconcile(*synthetic_portfolio(7))
        self.assertEqual(report.gain, 49_000)
        self.assertEqual(report.twr, Fraction(17, 288))

    def test_no_external_flow(self):
        # Buy, pay a fee and mark, all with the opening cash.
        day = replace(self.first, net_flow=0, reported_equity=105_000)
        report = reconcile(self.opening, (day,))
        self.assertEqual(report.gain, 5_000)
        self.assertEqual(report.twr, Fraction(1, 20))

    def test_sale_to_flat(self):
        day = replace(
            self.last,
            trades=(Trade("DEMO", -10, 5_600, 100),),
            marks=(),
            reported_equity=120_800,
        )
        self.assertEqual(reconcile(self.opening, (self.first, day)).gain, 5_800)

    def test_no_return_on_zero_capital(self):
        day = replace(
            self.first, net_flow=-100_000, trades=(), marks=(), reported_equity=0
        )
        report = reconcile(self.opening, (day,))
        self.assertEqual(report.gain, 0)
        self.assertIsNone(report.twr)
        self.assertTrue(report.twr_issue)

    def test_ledger_failures(self):
        for day in (
            replace(self.first, net_flow=None),
            replace(self.first, net_flow=True),
            replace(self.first, reported_equity=None),
            replace(self.first, reported_equity=125_001),
            replace(self.first, marks=()),
            replace(self.first, marks=(("DEMO", 5_510), ("DEMO", 5_510))),
            replace(self.first, trades=(Trade("DEMO", -1, 5_000),)),
            replace(self.first, trades=(Trade("DEMO", 10, 5_000, -100),)),
            replace(self.first, trades=(Trade("DEMO", 1000, 5_000),)),
        ):
            with self.subTest(day=day):
                report = reconcile(self.opening, (day,))
                self.assertIsNone(report.gain)
                self.assertIsNone(report.twr)
                self.assertTrue(report.ledger_issue)

    def test_bad_scope(self):
        for records in (
            (),
            (self.first, self.last, self.last),
            (self.last, self.first),
            (self.first, replace(self.last, date=self.first.date)),
            (self.first, replace(self.last, record_id=self.first.record_id)),
            (replace(self.first, date=datetime(2000, 1, 2)),),
        ):
            with self.subTest(records=records):
                report = reconcile(self.opening, records)
                self.assertIsNone(report.gain)
                self.assertIsNone(report.benchmark_return)

    def test_negative_cash_at_any_boundary_blocks_account_claims(self):
        overdraft = replace(
            self.first,
            net_flow=-100_001,
            trades=(),
            marks=(),
            reported_equity=-1,
        )
        temporary_margin = replace(
            self.first,
            trades=(Trade("DEMO", 25, 5_000), Trade("DEMO", -25, 5_000)),
            marks=(),
            reported_equity=120_000,
        )
        for day in (overdraft, temporary_margin):
            with self.subTest(day=day):
                report = reconcile(self.opening, (day,))
                self.assertIsNone(report.gain)
                self.assertEqual(report.benchmark_return, Fraction(3, 100))

    def test_benchmark_gap_leaves_gain_and_return_intact(self):
        for level in (None, 0, True, 10_300.0):
            report = reconcile(
                self.opening, (replace(self.first, benchmark=level), self.last)
            )
            self.assertEqual(report.gain, 7_000)
            self.assertEqual(report.twr, Fraction(17, 288))
            self.assertIsNone(report.benchmark_return)
            self.assertTrue(report.benchmark_issue)

    def test_exact_claim_and_evidence_scope(self):
        report = reconcile(self.opening, self.sessions)
        result = verify_claim(report, metric="gain", claimed=7_001, citations=self.ids)
        self.assertEqual((result.status, result.calculated), ("contradicted", 7_000))
        self.assertEqual(result.evidence, self.ids)
        for citations in (
            self.ids[:-1],
            (*self.ids, "too_late"),
            ("opening", "deposit", "deposit"),
        ):
            result = verify_claim(
                report, metric="gain", claimed=7_000, citations=citations
            )
            self.assertEqual(result.status, "insufficient")
            self.assertIsNone(result.calculated)

    def test_claim_units_are_explicit(self):
        report = reconcile(self.opening, self.sessions)
        for metric, claimed in (
            ("gain", True),
            ("gain", Fraction(7000)),
            ("twr", 0.059),
        ):
            with self.subTest(metric=metric, claimed=claimed):
                result = verify_claim(
                    report, metric=metric, claimed=claimed, citations=self.ids
                )
                self.assertEqual(result.reason, "invalid_claim_units")

    def test_adversarial_suite(self):
        cases = evaluate()
        self.assertEqual(len(cases), 14)
        for case in cases:
            with self.subTest(case=case.name):
                self.assertEqual(case.result.status, case.expected)
                if case.expected == "insufficient":
                    self.assertTrue(case.result.reason)
                    self.assertIsNone(case.result.calculated)
