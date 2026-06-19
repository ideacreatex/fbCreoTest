import unittest

from fb_creotest.algorithms import FORMAT_APPSTORE, FORMAT_IOS_WEB, budget_defaults, evaluate_metrics


class AlgorithmTests(unittest.TestCase):
    def test_budget_defaults_use_three_times_cpa_for_adset(self) -> None:
        defaults = budget_defaults(FORMAT_APPSTORE, 15)
        self.assertEqual(defaults.adset_daily_budget, 45)
        self.assertEqual(defaults.weekly_battle_minimum, 750)

    def test_evaluate_metrics_marks_winner(self) -> None:
        result = evaluate_metrics(
            FORMAT_APPSTORE,
            15,
            [
                {
                    "ad_name": "winner",
                    "spend": 28,
                    "conversions": 2,
                    "impressions": 2000,
                    "clicks": 40,
                    "hours_since_start": 30,
                    "post_id": "123_456",
                }
            ],
        )
        self.assertEqual([item["name"] for item in result["winners"]], ["winner"])

    def test_evaluate_metrics_marks_no_hook_and_turn_off(self) -> None:
        result = evaluate_metrics(
            FORMAT_IOS_WEB,
            20,
            [
                {
                    "ad_name": "weak",
                    "spend": 35,
                    "conversions": 0,
                    "impressions": 5000,
                    "clicks": 12,
                    "video_3s_views": 200,
                    "hours_since_start": 12,
                }
            ],
        )
        self.assertEqual(result["no_hook"][0]["name"], "weak")
        self.assertEqual(result["turn_off"][0]["name"], "weak")


if __name__ == "__main__":
    unittest.main()
