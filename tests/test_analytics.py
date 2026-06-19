import unittest

from fb_creotest.analytics import build_results_analytics


class AnalyticsTests(unittest.TestCase):
    def test_analytics_dedupes_latest_entity_snapshot(self) -> None:
        analytics = build_results_analytics(
            "mobile_ios_appstore",
            10,
            4,
            [
                {
                    "id": 1,
                    "imported_at": "2026-06-19T10:00:00+00:00",
                    "ad_id": "ad-1",
                    "ad_name": "creative old",
                    "group_name": "G1",
                    "spend": 30,
                    "impressions": 1000,
                    "clicks": 10,
                    "conversions": 0,
                    "hours_since_start": 24,
                },
                {
                    "id": 2,
                    "imported_at": "2026-06-19T12:00:00+00:00",
                    "ad_id": "ad-1",
                    "ad_name": "creative latest",
                    "group_name": "G1",
                    "spend": 20,
                    "impressions": 1000,
                    "clicks": 20,
                    "conversions": 2,
                    "hours_since_start": 24,
                },
            ],
        )

        self.assertEqual(analytics["summary"]["raw_rows"], 2)
        self.assertEqual(analytics["summary"]["deduped_rows"], 1)
        self.assertEqual(analytics["summary"]["spend"], 20)
        self.assertEqual(analytics["summary"]["conversions"], 2)
        self.assertEqual(analytics["summary"]["cpa"], 10)
        self.assertEqual(analytics["top_winners"][0]["name"], "creative latest")


if __name__ == "__main__":
    unittest.main()
