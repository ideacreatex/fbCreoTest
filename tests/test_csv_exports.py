import csv
import tempfile
import unittest
from pathlib import Path

from fb_creotest.csv_exports import export_winners_csv
from fb_creotest.algorithms import now_iso
from fb_creotest.storage import Database


class CsvExportTests(unittest.TestCase):
    def test_winner_csv_uses_existing_post(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.db")
            with db.connect() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO videos (filename, path, size_bytes, concept, uploaded_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    ("creative.mp4", str(Path(tmp) / "creative.mp4"), 123, "demo", now_iso()),
                )
                video_id = int(cursor.lastrowid)

            test_id = db.create_test_run(
                {
                    "format_key": "mobile_ios_appstore",
                    "project_name": "demo",
                    "destination_url": "https://apps.apple.com/app/id1",
                    "target_cpa": 10,
                    "country": "US",
                    "video_ids": [video_id],
                }
            )

            path = export_winners_csv(
                db,
                test_id,
                [
                    {
                        "name": "ad 1",
                        "ad_name": "ad 1",
                        "post_id": "111_222",
                        "ad_id": "333",
                        "cpa": 8,
                        "ctr": 1.2,
                        "hook_rate": 27,
                        "conversions": 2,
                    }
                ],
            )
            with path.open(encoding="utf-8-sig") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["Use Existing Post"], "Yes")
            self.assertEqual(rows[0]["Existing Post ID"], "111_222")
            self.assertEqual(rows[0]["Creative Creation Mode"], "Existing post only; no new creative")


if __name__ == "__main__":
    unittest.main()
