import tempfile
import unittest
from pathlib import Path

from fb_creotest.meta_api import parse_insight_row
from fb_creotest.storage import Database


class MetaSyncTests(unittest.TestCase):
    def test_parse_insight_row_extracts_conversion_action(self) -> None:
        row = parse_insight_row(
            {
                "campaign_id": "cmp1",
                "campaign_name": "Campaign",
                "adset_id": "set1",
                "adset_name": "Ad Set",
                "ad_id": "ad1",
                "ad_name": "Ad",
                "spend": "30",
                "impressions": "1000",
                "clicks": "20",
                "ctr": "2",
                "actions": [
                    {"action_type": "link_click", "value": "20"},
                    {"action_type": "purchase", "value": "2"},
                ],
                "cost_per_action_type": [{"action_type": "purchase", "value": "15"}],
                "video_play_actions": [{"action_type": "video_view", "value": "300"}],
            },
            "act_1",
            {"purchase"},
        )

        self.assertEqual(row["campaign_id"], "cmp1")
        self.assertEqual(row["adset_id"], "set1")
        self.assertEqual(row["ad_id"], "ad1")
        self.assertEqual(row["conversions"], 2)
        self.assertEqual(row["cpa"], 15)
        self.assertEqual(row["video_3s_views"], 300)

    def test_save_meta_metric_keeps_campaign_and_adset_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.db")
            with db.connect() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO test_runs (
                        format_key, project_name, destination_url, target_cpa, country, gender,
                        age_min, age_max, optimization_event, creatives_per_adset, test_days,
                        created_at, status, defaults_json, notes
                    )
                    VALUES (
                        'mobile_ios_appstore', 'demo', 'https://apps.apple.com/app/id1', 10,
                        'US', 'all', 18, 65, 'purchase', 5, 4,
                        '2026-06-19T00:00:00+00:00', 'draft', '{}', ''
                    )
                    """
                )
                test_id = int(cursor.lastrowid)
            db.save_metrics(
                test_id,
                [
                    {
                        "campaign_id": "cmp1",
                        "campaign_name": "Campaign",
                        "adset_id": "set1",
                        "adset_name": "Ad Set",
                        "ad_id": "ad1",
                        "ad_name": "Ad",
                        "spend": 30,
                        "impressions": 1000,
                        "clicks": 20,
                        "conversions": 2,
                    }
                ],
                "meta_api:test",
            )
            metric = db.latest_metrics(test_id)[0]
            self.assertEqual(metric["campaign_id"], "cmp1")
            self.assertEqual(metric["adset_id"], "set1")
            self.assertEqual(metric["ad_id"], "ad1")


if __name__ == "__main__":
    unittest.main()
