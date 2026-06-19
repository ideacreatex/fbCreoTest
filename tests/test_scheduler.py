import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fb_creotest.meta_sync import MetaSyncService, in_cyprus_sync_window, slot_key
from fb_creotest.storage import Database


class SchedulerTests(unittest.TestCase):
    def test_cyprus_sync_window(self) -> None:
        tz = ZoneInfo("Europe/Nicosia")
        self.assertFalse(in_cyprus_sync_window(datetime(2026, 6, 19, 7, 59, tzinfo=tz)))
        self.assertTrue(in_cyprus_sync_window(datetime(2026, 6, 19, 8, 0, tzinfo=tz)))
        self.assertTrue(in_cyprus_sync_window(datetime(2026, 6, 19, 21, 0, tzinfo=tz)))
        self.assertFalse(in_cyprus_sync_window(datetime(2026, 6, 19, 21, 1, tzinfo=tz)))

    def test_slot_key_rounds_to_half_hour(self) -> None:
        tz = ZoneInfo("Europe/Nicosia")
        self.assertTrue(slot_key(datetime(2026, 6, 19, 8, 14, tzinfo=tz)).endswith("08:00:00+03:00"))
        self.assertTrue(slot_key(datetime(2026, 6, 19, 8, 44, tzinfo=tz)).endswith("08:30:00+03:00"))

    def test_auto_sync_without_token_records_clear_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.db")
            service = MetaSyncService(db)
            result = service.sync_all_configured(trigger_type="auto")[0]
            logs = db.latest_meta_sync_runs(limit=1)
            self.assertFalse(result.ok)
            self.assertEqual(logs[0]["status"], "skipped")
            self.assertIn("Access Token", logs[0]["message"])


if __name__ == "__main__":
    unittest.main()
