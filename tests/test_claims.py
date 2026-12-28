import unittest

from kairogan import GainCheck, verify_gain


class VerifyGainTests(unittest.TestCase):
    def test_deposit_supports_claim(self) -> None:
        result = verify_gain(
            opening=12_500, closing=16_000, net_flow=2_000, claimed=1_500
        )

        self.assertEqual(
            result, GainCheck(status="supported", calculated=1_500, claimed=1_500)
        )

    def test_loss_contradicts_claim(self) -> None:
        result = verify_gain(
            opening=8_400, closing=7_100, net_flow=0, claimed=-1_299
        )

        self.assertEqual(
            result, GainCheck(status="contradicted", calculated=-1_300, claimed=-1_299)
        )

    def test_withdrawal_uses_signed_flow(self) -> None:
        result = verify_gain(
            opening=20_000, closing=16_250, net_flow=-5_000, claimed=1_250
        )

        self.assertEqual(
            result, GainCheck(status="supported", calculated=1_250, claimed=1_250)
        )

    def test_missing_flow_is_insufficient(self) -> None:
        result = verify_gain(opening=4_000, closing=4_750, net_flow=None, claimed=750)

        self.assertEqual(
            result, GainCheck(status="insufficient", calculated=None, claimed=750)
        )

    def test_bad_types_are_rejected(self) -> None:
        invalid_calls = (
            {"opening": 1.0, "closing": 2, "net_flow": 0, "claimed": 1},
            {"opening": 1, "closing": True, "net_flow": 0, "claimed": 1},
            {"opening": 1, "closing": 2, "net_flow": False, "claimed": 1},
            {"opening": 1, "closing": 2, "net_flow": 0, "claimed": 1.0},
        )

        for arguments in invalid_calls:
            with self.subTest(arguments=arguments):
                with self.assertRaises(TypeError):
                    verify_gain(**arguments)


if __name__ == "__main__":
    unittest.main()
