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
        self.assertEqual(analytics["verdict"]["kind"], "good")
        self.assertEqual(analytics["leaderboard"][0]["signal_label"], "Сильный кандидат")

    def test_analytics_marks_early_result_as_not_final(self) -> None:
        analytics = build_results_analytics(
            "mobile_ios_appstore",
            20,
            4,
            [
                {
                    "id": 1,
                    "imported_at": "2026-06-19T10:00:00+00:00",
                    "ad_id": "ad-early",
                    "ad_name": "early hook",
                    "spend": 6,
                    "impressions": 600,
                    "clicks": 12,
                    "conversions": 0,
                    "video_3s_views": 180,
                    "hours_since_start": 4,
                }
            ],
        )

        self.assertEqual(analytics["verdict"]["kind"], "neutral")
        self.assertEqual(analytics["verdict"]["title"], "Еще рано делать вывод")
        self.assertEqual(analytics["entities"][0]["maturity_label"], "Рано")

    def test_analytics_marks_negative_full_window_as_significant(self) -> None:
        analytics = build_results_analytics(
            "mobile_ios_appstore",
            15,
            4,
            [
                {
                    "id": 1,
                    "imported_at": "2026-06-19T10:00:00+00:00",
                    "ad_id": "ad-bad",
                    "ad_name": "spent no trial",
                    "spend": 48,
                    "impressions": 4000,
                    "clicks": 14,
                    "conversions": 0,
                    "video_3s_views": 200,
                    "hours_since_start": 100,
                }
            ],
        )

        self.assertEqual(analytics["verdict"]["kind"], "danger")
        self.assertEqual(analytics["entities"][0]["signal_label"], "Значимый минус")
        self.assertEqual(analytics["entities"][0]["signal_kind"], "danger")


if __name__ == "__main__":
    unittest.main()
