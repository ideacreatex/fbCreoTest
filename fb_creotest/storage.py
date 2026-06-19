from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .algorithms import (
    VIDEO_EXTENSIONS,
    budget_defaults,
    get_format_config,
    group_creatives,
    infer_concept,
    now_iso,
    to_float,
)


ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
VIDEO_DIR = DATA_DIR / "videos"
EXPORT_DIR = DATA_DIR / "exports"
DB_PATH = DATA_DIR / "creotest.db"
DEFAULT_CONVERSION_ACTION_TYPES = (
    "purchase,trial,start_trial,subscribe,subscriptions,omni_purchase,"
    "mobile_app_purchase,app_custom_event.fb_mobile_purchase,"
    "offsite_conversion.fb_pixel_purchase,offsite_conversion.fb_pixel_subscribe"
)


def ensure_data_dirs() -> None:
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)


class Database:
    def __init__(self, path: Path = DB_PATH):
        ensure_data_dirs()
        self.path = path
        self.init_db()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def init_db(self) -> None:
        with self.connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS videos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filename TEXT NOT NULL UNIQUE,
                    path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    concept TEXT NOT NULL DEFAULT 'General',
                    uploaded_at TEXT NOT NULL,
                    meta_video_id TEXT,
                    meta_status TEXT NOT NULL DEFAULT 'local',
                    meta_response TEXT
                );

                CREATE TABLE IF NOT EXISTS test_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    format_key TEXT NOT NULL,
                    project_name TEXT NOT NULL,
                    destination_url TEXT NOT NULL,
                    target_cpa REAL NOT NULL,
                    country TEXT NOT NULL,
                    gender TEXT NOT NULL,
                    age_min INTEGER NOT NULL,
                    age_max INTEGER NOT NULL,
                    optimization_event TEXT NOT NULL,
                    creatives_per_adset INTEGER NOT NULL,
                    test_days INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'draft',
                    defaults_json TEXT NOT NULL,
                    notes TEXT
                );

                CREATE TABLE IF NOT EXISTS test_creatives (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    test_id INTEGER NOT NULL,
                    video_id INTEGER NOT NULL,
                    group_index INTEGER NOT NULL,
                    group_name TEXT NOT NULL,
                    ad_name TEXT NOT NULL,
                    meta_video_id TEXT,
                    post_id TEXT,
                    ad_id TEXT,
                    creative_library_id TEXT,
                    FOREIGN KEY(test_id) REFERENCES test_runs(id),
                    FOREIGN KEY(video_id) REFERENCES videos(id)
                );

                CREATE TABLE IF NOT EXISTS metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    test_id INTEGER NOT NULL,
                    imported_at TEXT NOT NULL,
                    source_file TEXT,
                    entity_level TEXT NOT NULL DEFAULT 'ad',
                    campaign_id TEXT,
                    campaign_name TEXT,
                    adset_id TEXT,
                    adset_name TEXT,
                    ad_name TEXT,
                    filename TEXT,
                    video_id INTEGER,
                    meta_video_id TEXT,
                    post_id TEXT,
                    ad_id TEXT,
                    spend REAL NOT NULL DEFAULT 0,
                    impressions REAL NOT NULL DEFAULT 0,
                    clicks REAL NOT NULL DEFAULT 0,
                    outbound_clicks REAL NOT NULL DEFAULT 0,
                    conversions REAL NOT NULL DEFAULT 0,
                    revenue REAL NOT NULL DEFAULT 0,
                    cpa REAL NOT NULL DEFAULT 0,
                    ctr REAL NOT NULL DEFAULT 0,
                    hook_rate REAL NOT NULL DEFAULT 0,
                    video_3s_views REAL NOT NULL DEFAULT 0,
                    thumbstop_rate REAL NOT NULL DEFAULT 0,
                    hours_since_start REAL NOT NULL DEFAULT 0,
                    raw_json TEXT NOT NULL,
                    FOREIGN KEY(test_id) REFERENCES test_runs(id),
                    FOREIGN KEY(video_id) REFERENCES videos(id)
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS test_meta_bindings (
                    test_id INTEGER PRIMARY KEY,
                    ad_account_ids TEXT NOT NULL DEFAULT '',
                    campaign_ids TEXT NOT NULL DEFAULT '',
                    adset_ids TEXT NOT NULL DEFAULT '',
                    ad_ids TEXT NOT NULL DEFAULT '',
                    since TEXT NOT NULL DEFAULT '',
                    until TEXT NOT NULL DEFAULT '',
                    conversion_action_types TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(test_id) REFERENCES test_runs(id)
                );

                CREATE TABLE IF NOT EXISTS meta_sync_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    test_id INTEGER,
                    trigger_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    message TEXT NOT NULL,
                    rows_synced INTEGER NOT NULL DEFAULT 0,
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    FOREIGN KEY(test_id) REFERENCES test_runs(id)
                );

                CREATE TABLE IF NOT EXISTS exports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    test_id INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    path TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(test_id) REFERENCES test_runs(id)
                );
                """
            )
            self._ensure_column(db, "metrics", "campaign_id", "TEXT")
            self._ensure_column(db, "metrics", "adset_id", "TEXT")

    def _ensure_column(
        self,
        db: sqlite3.Connection,
        table: str,
        column: str,
        definition: str,
    ) -> None:
        rows = db.execute(f"PRAGMA table_info({table})").fetchall()
        if column not in {str(row["name"]) for row in rows}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def scan_video_folder(self) -> list[dict[str, Any]]:
        ensure_data_dirs()
        now = now_iso()
        with self.connect() as db:
            for path in sorted(VIDEO_DIR.iterdir()):
                if not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                    continue
                stat = path.stat()
                concept = infer_concept(path.name)
                db.execute(
                    """
                    INSERT INTO videos (filename, path, size_bytes, concept, uploaded_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(filename) DO UPDATE SET
                        path = excluded.path,
                        size_bytes = excluded.size_bytes,
                        concept = CASE
                            WHEN videos.concept IS NULL OR videos.concept = '' OR videos.concept = 'General'
                            THEN excluded.concept
                            ELSE videos.concept
                        END
                    """,
                    (path.name, str(path), stat.st_size, concept, now),
                )
        return self.list_videos()

    def list_videos(self) -> list[dict[str, Any]]:
        self.scan_video_folder_without_recursion()
        with self.connect() as db:
            rows = db.execute("SELECT * FROM videos ORDER BY uploaded_at DESC, filename").fetchall()
        return [dict(row) for row in rows]

    def scan_video_folder_without_recursion(self) -> None:
        ensure_data_dirs()
        now = now_iso()
        with self.connect() as db:
            for path in sorted(VIDEO_DIR.iterdir()):
                if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS:
                    stat = path.stat()
                    db.execute(
                        """
                        INSERT INTO videos (filename, path, size_bytes, concept, uploaded_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(filename) DO UPDATE SET
                            path = excluded.path,
                            size_bytes = excluded.size_bytes
                        """,
                        (path.name, str(path), stat.st_size, infer_concept(path.name), now),
                    )

    def get_videos(self, ids: list[int]) -> list[dict[str, Any]]:
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as db:
            rows = db.execute(
                f"SELECT * FROM videos WHERE id IN ({placeholders}) ORDER BY filename",
                ids,
            ).fetchall()
        return [dict(row) for row in rows]

    def get_video(self, video_id: int) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        return dict(row) if row else None

    def update_video_meta(
        self,
        video_id: int,
        *,
        meta_status: str,
        meta_video_id: str | None = None,
        meta_response: str | dict[str, Any] | None = None,
    ) -> None:
        response = json.dumps(meta_response, ensure_ascii=False) if isinstance(meta_response, dict) else meta_response
        with self.connect() as db:
            db.execute(
                """
                UPDATE videos
                SET meta_status = ?, meta_video_id = COALESCE(?, meta_video_id), meta_response = ?
                WHERE id = ?
                """,
                (meta_status, meta_video_id, response, video_id),
            )
            db.execute(
                """
                UPDATE test_creatives
                SET meta_video_id = COALESCE(?, meta_video_id), creative_library_id = COALESCE(?, creative_library_id)
                WHERE video_id = ?
                """,
                (meta_video_id, meta_video_id, video_id),
            )

    def update_video_concept(self, video_id: int, concept: str) -> None:
        concept = concept.strip() or "General"
        with self.connect() as db:
            db.execute("UPDATE videos SET concept = ? WHERE id = ?", (concept, video_id))

    def create_test_run(self, payload: dict[str, Any]) -> int:
        format_key = str(payload.get("format_key") or "")
        config = get_format_config(format_key)
        target_cpa = to_float(payload.get("target_cpa"))
        if target_cpa <= 0:
            raise ValueError("target_cpa is required")
        project_name = str(payload.get("project_name") or "").strip()
        destination_url = str(payload.get("destination_url") or "").strip()
        if not project_name:
            raise ValueError("project_name is required")
        if not destination_url:
            raise ValueError("destination_url is required")

        video_ids = [int(item) for item in payload.get("video_ids", [])]
        videos = self.get_videos(video_ids)
        if not videos:
            raise ValueError("Select at least one video creative")

        creatives_per_adset = int(payload.get("creatives_per_adset") or 5)
        creatives_per_adset = min(max(creatives_per_adset, 5), 7)
        test_days = int(payload.get("test_days") or config.default_test_days)
        age_min = max(18, int(payload.get("age_min") or 18))
        age_max = int(payload.get("age_max") or 65)
        gender = str(payload.get("gender") or "all")
        country = str(payload.get("country") or "US").upper()
        optimization_event = str(payload.get("optimization_event") or config.default_optimization_event)
        budgets = budget_defaults(format_key, target_cpa)

        defaults = {
            "format": config.__dict__,
            "budget": budgets.__dict__,
            "audience": "Broad; country, gender and age only; no interests.",
            "device_platforms": "Mobile iPhone only",
            "excluded_platforms": "Android, desktop, tablet, TV",
        }
        groups = group_creatives(videos, creatives_per_adset)
        created_at = now_iso()

        with self.connect() as db:
            cursor = db.execute(
                """
                INSERT INTO test_runs (
                    format_key, project_name, destination_url, target_cpa, country, gender,
                    age_min, age_max, optimization_event, creatives_per_adset, test_days,
                    created_at, status, defaults_json, notes
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)
                """,
                (
                    format_key,
                    project_name,
                    destination_url,
                    target_cpa,
                    country,
                    gender,
                    age_min,
                    age_max,
                    optimization_event,
                    creatives_per_adset,
                    test_days,
                    created_at,
                    json.dumps(defaults, ensure_ascii=False),
                    str(payload.get("notes") or ""),
                ),
            )
            test_id = int(cursor.lastrowid)
            for group in groups:
                for video in group["creatives"]:
                    ad_name = f"{project_name} | G{group['index']:02d} | {Path(video['filename']).stem}"
                    db.execute(
                        """
                        INSERT INTO test_creatives (
                            test_id, video_id, group_index, group_name, ad_name,
                            meta_video_id, creative_library_id
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            test_id,
                            int(video["id"]),
                            int(group["index"]),
                            str(group["name"]),
                            ad_name,
                            video.get("meta_video_id"),
                            video.get("meta_video_id"),
                        ),
                    )
        return test_id

    def list_tests(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                """
                SELECT tr.*,
                       COUNT(tc.id) AS creative_count,
                       COUNT(DISTINCT tc.group_index) AS group_count
                FROM test_runs tr
                LEFT JOIN test_creatives tc ON tc.test_id = tr.id
                GROUP BY tr.id
                ORDER BY tr.created_at DESC
                """
            ).fetchall()
        return [self._hydrate_test(dict(row)) for row in rows]

    def get_test(self, test_id: int) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                """
                SELECT tr.*,
                       COUNT(tc.id) AS creative_count,
                       COUNT(DISTINCT tc.group_index) AS group_count
                FROM test_runs tr
                LEFT JOIN test_creatives tc ON tc.test_id = tr.id
                WHERE tr.id = ?
                GROUP BY tr.id
                """,
                (test_id,),
            ).fetchone()
        return self._hydrate_test(dict(row)) if row else None

    def _hydrate_test(self, row: dict[str, Any]) -> dict[str, Any]:
        row["defaults"] = json.loads(row.pop("defaults_json", "{}"))
        return row

    def get_test_creatives(self, test_id: int) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                """
                SELECT tc.*, v.filename, v.path, v.size_bytes, v.concept,
                       COALESCE(tc.meta_video_id, v.meta_video_id) AS resolved_meta_video_id
                FROM test_creatives tc
                JOIN videos v ON v.id = tc.video_id
                WHERE tc.test_id = ?
                ORDER BY tc.group_index, tc.ad_name
                """,
                (test_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_metrics(self, test_id: int, rows: list[dict[str, Any]], source_file: str | None = None) -> int:
        imported_at = now_iso()
        count = 0
        with self.connect() as db:
            for raw in rows:
                metric = normalize_metric_import(raw)
                linked_video_id = self._resolve_video_id_for_metric(db, test_id, metric)
                db.execute(
                    """
                    INSERT INTO metrics (
                        test_id, imported_at, source_file, entity_level, campaign_name,
                        campaign_id, adset_name, adset_id, ad_name, filename, video_id,
                        meta_video_id, post_id, ad_id, spend, impressions, clicks,
                        outbound_clicks, conversions, revenue, cpa, ctr, hook_rate,
                        video_3s_views, thumbstop_rate,
                        hours_since_start, raw_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        test_id,
                        imported_at,
                        source_file,
                        metric["entity_level"],
                        metric["campaign_name"],
                        metric["campaign_id"],
                        metric["adset_name"],
                        metric["adset_id"],
                        metric["ad_name"],
                        metric["filename"],
                        linked_video_id,
                        metric["meta_video_id"],
                        metric["post_id"],
                        metric["ad_id"],
                        metric["spend"],
                        metric["impressions"],
                        metric["clicks"],
                        metric["outbound_clicks"],
                        metric["conversions"],
                        metric["revenue"],
                        metric["cpa"],
                        metric["ctr"],
                        metric["hook_rate"],
                        metric["video_3s_views"],
                        metric["thumbstop_rate"],
                        metric["hours_since_start"],
                        json.dumps(raw, ensure_ascii=False),
                    ),
                )
                self._update_test_creative_ids(db, test_id, linked_video_id, metric)
                count += 1
        return count

    def get_meta_settings(self) -> dict[str, Any]:
        defaults = {
            "access_token": "",
            "api_version": "v23.0",
            "ad_account_ids": "",
        }
        with self.connect() as db:
            row = db.execute("SELECT value_json FROM settings WHERE key = 'meta'").fetchone()
        if not row:
            return defaults
        try:
            value = json.loads(str(row["value_json"]))
        except json.JSONDecodeError:
            return defaults
        return {**defaults, **value}

    def save_meta_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        current = self.get_meta_settings()
        settings = {
            "access_token": str(payload.get("access_token", current.get("access_token", ""))).strip(),
            "api_version": str(payload.get("api_version", current.get("api_version", "v23.0"))).strip() or "v23.0",
            "ad_account_ids": str(payload.get("ad_account_ids", current.get("ad_account_ids", ""))).strip(),
        }
        with self.connect() as db:
            db.execute(
                """
                INSERT INTO settings (key, value_json, updated_at)
                VALUES ('meta', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (json.dumps(settings, ensure_ascii=False), now_iso()),
            )
        return settings

    def get_test_meta_binding(self, test_id: int) -> dict[str, Any]:
        defaults = {
            "test_id": test_id,
            "ad_account_ids": "",
            "campaign_ids": "",
            "adset_ids": "",
            "ad_ids": "",
            "since": "",
            "until": "",
            "conversion_action_types": DEFAULT_CONVERSION_ACTION_TYPES,
            "updated_at": "",
        }
        with self.connect() as db:
            row = db.execute("SELECT * FROM test_meta_bindings WHERE test_id = ?", (test_id,)).fetchone()
        if not row:
            return defaults
        return {**defaults, **dict(row)}

    def save_test_meta_binding(self, test_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.get_test(test_id):
            raise ValueError(f"Test {test_id} not found")
        current = self.get_test_meta_binding(test_id)
        binding = {
            "test_id": test_id,
            "ad_account_ids": str(payload.get("ad_account_ids", current.get("ad_account_ids", ""))).strip(),
            "campaign_ids": str(payload.get("campaign_ids", current.get("campaign_ids", ""))).strip(),
            "adset_ids": str(payload.get("adset_ids", current.get("adset_ids", ""))).strip(),
            "ad_ids": str(payload.get("ad_ids", current.get("ad_ids", ""))).strip(),
            "since": str(payload.get("since", current.get("since", ""))).strip(),
            "until": str(payload.get("until", current.get("until", ""))).strip(),
            "conversion_action_types": str(
                payload.get("conversion_action_types", current.get("conversion_action_types", ""))
            ).strip()
            or DEFAULT_CONVERSION_ACTION_TYPES,
            "updated_at": now_iso(),
        }
        with self.connect() as db:
            db.execute(
                """
                INSERT INTO test_meta_bindings (
                    test_id, ad_account_ids, campaign_ids, adset_ids, ad_ids,
                    since, until, conversion_action_types, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(test_id) DO UPDATE SET
                    ad_account_ids = excluded.ad_account_ids,
                    campaign_ids = excluded.campaign_ids,
                    adset_ids = excluded.adset_ids,
                    ad_ids = excluded.ad_ids,
                    since = excluded.since,
                    until = excluded.until,
                    conversion_action_types = excluded.conversion_action_types,
                    updated_at = excluded.updated_at
                """,
                (
                    test_id,
                    binding["ad_account_ids"],
                    binding["campaign_ids"],
                    binding["adset_ids"],
                    binding["ad_ids"],
                    binding["since"],
                    binding["until"],
                    binding["conversion_action_types"],
                    binding["updated_at"],
                ),
            )
        return binding

    def list_syncable_tests(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                """
                SELECT tr.id, tr.project_name, tr.format_key, tr.created_at,
                       tmb.ad_account_ids, tmb.campaign_ids, tmb.adset_ids, tmb.ad_ids,
                       tmb.since, tmb.until, tmb.conversion_action_types, tmb.updated_at
                FROM test_runs tr
                JOIN test_meta_bindings tmb ON tmb.test_id = tr.id
                WHERE
                    TRIM(COALESCE(tmb.campaign_ids, '')) <> ''
                    OR TRIM(COALESCE(tmb.adset_ids, '')) <> ''
                    OR TRIM(COALESCE(tmb.ad_ids, '')) <> ''
                ORDER BY tr.created_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def record_meta_sync_run(
        self,
        *,
        test_id: int | None,
        trigger_type: str,
        status: str,
        message: str,
        rows_synced: int,
        started_at: str,
        finished_at: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self.connect() as db:
            db.execute(
                """
                INSERT INTO meta_sync_runs (
                    test_id, trigger_type, status, message, rows_synced,
                    started_at, finished_at, details_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    test_id,
                    trigger_type,
                    status,
                    message,
                    rows_synced,
                    started_at,
                    finished_at,
                    json.dumps(details or {}, ensure_ascii=False),
                ),
            )
            db.execute(
                """
                DELETE FROM meta_sync_runs
                WHERE id NOT IN (
                    SELECT id FROM meta_sync_runs ORDER BY started_at DESC, id DESC LIMIT 500
                )
                """
            )

    def latest_meta_sync_runs(self, test_id: int | None = None, limit: int = 10) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 50))
        if test_id is None:
            query = "SELECT * FROM meta_sync_runs ORDER BY started_at DESC, id DESC LIMIT ?"
            params: tuple[Any, ...] = (limit,)
        else:
            query = "SELECT * FROM meta_sync_runs WHERE test_id = ? ORDER BY started_at DESC, id DESC LIMIT ?"
            params = (test_id, limit)
        with self.connect() as db:
            rows = db.execute(query, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["details"] = json.loads(str(item.pop("details_json", "{}")))
            except json.JSONDecodeError:
                item["details"] = {}
            result.append(item)
        return result

    def _resolve_video_id_for_metric(
        self,
        db: sqlite3.Connection,
        test_id: int,
        metric: dict[str, Any],
    ) -> int | None:
        filename = metric.get("filename")
        if filename:
            row = db.execute(
                """
                SELECT tc.video_id
                FROM test_creatives tc
                JOIN videos v ON v.id = tc.video_id
                WHERE tc.test_id = ? AND v.filename = ?
                LIMIT 1
                """,
                (test_id, filename),
            ).fetchone()
            if row:
                return int(row["video_id"])

        ad_name = metric.get("ad_name")
        if ad_name:
            row = db.execute(
                "SELECT video_id FROM test_creatives WHERE test_id = ? AND ad_name = ? LIMIT 1",
                (test_id, ad_name),
            ).fetchone()
            if row:
                return int(row["video_id"])

        meta_video_id = metric.get("meta_video_id")
        if meta_video_id:
            row = db.execute(
                """
                SELECT tc.video_id
                FROM test_creatives tc
                LEFT JOIN videos v ON v.id = tc.video_id
                WHERE tc.test_id = ? AND (tc.meta_video_id = ? OR v.meta_video_id = ?)
                LIMIT 1
                """,
                (test_id, meta_video_id, meta_video_id),
            ).fetchone()
            if row:
                return int(row["video_id"])
        return None

    def _update_test_creative_ids(
        self,
        db: sqlite3.Connection,
        test_id: int,
        video_id: int | None,
        metric: dict[str, Any],
    ) -> None:
        if not video_id:
            return
        updates = {
            "post_id": metric.get("post_id"),
            "ad_id": metric.get("ad_id"),
            "meta_video_id": metric.get("meta_video_id"),
            "creative_library_id": metric.get("meta_video_id"),
        }
        assignments = []
        values: list[Any] = []
        for column, value in updates.items():
            if value:
                assignments.append(f"{column} = COALESCE({column}, ?)")
                values.append(value)
        if not assignments:
            return
        values.extend([test_id, video_id])
        db.execute(
            f"UPDATE test_creatives SET {', '.join(assignments)} WHERE test_id = ? AND video_id = ?",
            values,
        )

    def latest_metrics(self, test_id: int) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                """
                SELECT m.*, v.filename AS linked_filename, tc.group_name, tc.ad_name AS configured_ad_name
                FROM metrics m
                LEFT JOIN videos v ON v.id = m.video_id
                LEFT JOIN test_creatives tc ON tc.test_id = m.test_id AND tc.video_id = m.video_id
                WHERE m.test_id = ?
                ORDER BY m.imported_at DESC, m.id DESC
                """,
                (test_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def record_export(self, test_id: int, kind: str, path: Path) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO exports (test_id, kind, path, created_at) VALUES (?, ?, ?, ?)",
                (test_id, kind, str(path), now_iso()),
            )


def normalized_key(key: str) -> str:
    return "".join(ch for ch in key.lower() if ch.isalnum())


def value_by_alias(row: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    normalized = {normalized_key(key): value for key, value in row.items()}
    for alias in aliases:
        value = normalized.get(normalized_key(alias))
        if value not in (None, ""):
            return value
    return ""


def normalize_metric_import(row: dict[str, Any]) -> dict[str, Any]:
    conversions = value_by_alias(
        row,
        (
            "conversions",
            "results",
            "purchases",
            "purchase",
            "trials",
            "trial",
            "subscriptions",
            "subscribes",
            "mobile app purchases",
            "website purchases",
            "omni purchase",
        ),
    )
    cpa = value_by_alias(
        row,
        (
            "cpa",
            "cost per result",
            "cost per purchase",
            "cost per trial",
            "cost per subscription",
            "cost per conversion",
        ),
    )
    return {
        "entity_level": str(value_by_alias(row, ("entity_level", "level")) or "ad").lower(),
        "campaign_id": str(value_by_alias(row, ("campaign_id", "campaign id")) or ""),
        "campaign_name": str(value_by_alias(row, ("campaign_name", "campaign name", "campaign")) or ""),
        "adset_id": str(value_by_alias(row, ("adset_id", "ad set id", "adset id")) or ""),
        "adset_name": str(value_by_alias(row, ("adset_name", "ad set name", "adset")) or ""),
        "ad_name": str(value_by_alias(row, ("ad_name", "ad name", "ad")) or ""),
        "filename": str(value_by_alias(row, ("filename", "creative file", "video file")) or ""),
        "meta_video_id": str(value_by_alias(row, ("meta_video_id", "video id", "creative video id")) or ""),
        "post_id": str(value_by_alias(row, ("post_id", "post id", "page post id", "existing post id", "effective object story id")) or ""),
        "ad_id": str(value_by_alias(row, ("ad_id", "ad id")) or ""),
        "spend": to_float(value_by_alias(row, ("spend", "amount spent", "amount spent usd", "spent"))),
        "impressions": to_float(value_by_alias(row, ("impressions",))),
        "clicks": to_float(value_by_alias(row, ("clicks", "link clicks", "clicks all"))),
        "outbound_clicks": to_float(value_by_alias(row, ("outbound_clicks", "outbound clicks"))),
        "conversions": to_float(conversions),
        "revenue": to_float(value_by_alias(row, ("revenue", "purchase conversion value", "conversion value"))),
        "cpa": to_float(cpa),
        "ctr": to_float(value_by_alias(row, ("ctr", "ctr all", "outbound ctr", "link ctr"))),
        "hook_rate": to_float(value_by_alias(row, ("hook_rate", "hook rate", "thumbstop rate", "3s view rate"))),
        "video_3s_views": to_float(value_by_alias(row, ("video_3s_views", "3-second video views", "3 second video views"))),
        "thumbstop_rate": to_float(value_by_alias(row, ("thumbstop_rate", "thumbstop rate"))),
        "hours_since_start": to_float(value_by_alias(row, ("hours_since_start", "hours since start", "age hours", "running hours"))),
    }
