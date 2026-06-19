from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .algorithms import now_iso
from .meta_api import MetaApiError, MetaInsightsClient, split_ids
from .storage import Database


CYPRUS_TZ = ZoneInfo("Europe/Nicosia")
SYNC_INTERVAL_MINUTES = 30
SYNC_START_HOUR = 8
SYNC_END_HOUR = 21


@dataclass(frozen=True)
class SyncResult:
    ok: bool
    status: str
    message: str
    rows: int = 0
    details: dict[str, Any] | None = None


def friendly_meta_error(exc: Exception) -> str:
    text = str(exc)
    lowered = text.lower()
    if "access token" in lowered or "oauthexception" in lowered or "session" in lowered:
        return "Meta не приняла токен. Проверь Access Token, права ads_read/ads_management и доступ к рекламному кабинету."
    if "permission" in lowered or "permissions" in lowered or "not authorized" in lowered:
        return "Недостаточно прав для выгрузки. Проверь доступ пользователя к кабинету и права Marketing API."
    if "ad account" in lowered or "account id" in lowered:
        return "Не найден или неверно указан рекламный кабинет. Используй формат act_123456789."
    if "campaign id" in lowered or "ad set id" in lowered or "ad id" in lowered:
        return "Для выгрузки нужно указать Campaign ID, Ad Set ID или Ad ID после запуска рекламы через CSV."
    if "rate" in lowered or "too many" in lowered:
        return "Meta временно ограничила частоту запросов. Следующая автоматическая попытка будет через 30 минут."
    if "timed out" in lowered or "timeout" in lowered:
        return "Meta API не ответил вовремя. Данные не потеряны, можно повторить обновление позже."
    return f"Meta sync не выполнен: {text}"


def in_cyprus_sync_window(moment: datetime | None = None) -> bool:
    local = moment.astimezone(CYPRUS_TZ) if moment else datetime.now(CYPRUS_TZ)
    start = local.replace(hour=SYNC_START_HOUR, minute=0, second=0, microsecond=0)
    end = local.replace(hour=SYNC_END_HOUR, minute=0, second=0, microsecond=0)
    return start <= local <= end


def slot_key(moment: datetime | None = None) -> str:
    local = moment.astimezone(CYPRUS_TZ) if moment else datetime.now(CYPRUS_TZ)
    minute = 0 if local.minute < 30 else 30
    slot = local.replace(minute=minute, second=0, microsecond=0)
    return slot.isoformat()


def next_sync_label(moment: datetime | None = None) -> str:
    local = moment.astimezone(CYPRUS_TZ) if moment else datetime.now(CYPRUS_TZ)
    if in_cyprus_sync_window(local):
        minute = 30 if local.minute < 30 else 60
        next_slot = local.replace(second=0, microsecond=0)
        if minute == 60:
            next_slot = next_slot.replace(minute=0) + timedelta(hours=1)
        else:
            next_slot = next_slot.replace(minute=30)
        if next_slot.hour <= SYNC_END_HOUR:
            return next_slot.strftime("%Y-%m-%d %H:%M %Z")
    tomorrow = local + timedelta(days=1)
    next_morning = local.replace(hour=SYNC_START_HOUR, minute=0, second=0, microsecond=0)
    if local > next_morning:
        next_morning = tomorrow.replace(hour=SYNC_START_HOUR, minute=0, second=0, microsecond=0)
    return next_morning.strftime("%Y-%m-%d %H:%M %Z")


class MetaSyncService:
    def __init__(self, db: Database | None = None):
        self.db = db or Database()

    def sync_test(self, test_id: int, trigger_type: str = "manual") -> SyncResult:
        started_at = now_iso()
        rows_synced = 0
        details: dict[str, Any] = {}
        try:
            result = self._sync_test_or_raise(test_id)
            rows_synced = int(result.get("rows") or 0)
            details = result
            status = "success"
            message = f"Meta выгрузка завершена: {rows_synced} строк."
            sync_result = SyncResult(True, status, message, rows_synced, details)
        except (ValueError, MetaApiError) as exc:
            status = "error"
            message = friendly_meta_error(exc)
            details = {"error": str(exc)}
            sync_result = SyncResult(False, status, message, 0, details)
        except Exception as exc:
            status = "error"
            message = "Непредвиденная ошибка синхронизации. Метрики не изменены, можно повторить позже."
            details = {"error": str(exc)}
            sync_result = SyncResult(False, status, message, 0, details)

        self.db.record_meta_sync_run(
            test_id=test_id,
            trigger_type=trigger_type,
            status=status,
            message=message,
            rows_synced=rows_synced,
            started_at=started_at,
            finished_at=now_iso(),
            details=details,
        )
        return sync_result

    def sync_all_configured(self, trigger_type: str = "auto") -> list[SyncResult]:
        results = []
        settings = self.db.get_meta_settings()
        if not str(settings.get("access_token") or "").strip():
            self.db.record_meta_sync_run(
                test_id=None,
                trigger_type=trigger_type,
                status="skipped",
                message="Автовыгрузка пропущена: Meta Access Token не задан.",
                rows_synced=0,
                started_at=now_iso(),
                finished_at=now_iso(),
                details={},
            )
            return [SyncResult(False, "skipped", "Meta Access Token не задан.")]

        syncable_tests = self.db.list_syncable_tests()
        if not syncable_tests:
            self.db.record_meta_sync_run(
                test_id=None,
                trigger_type=trigger_type,
                status="skipped",
                message="Автовыгрузка пропущена: нет запусков с Campaign/Ad Set/Ad ID.",
                rows_synced=0,
                started_at=now_iso(),
                finished_at=now_iso(),
                details={},
            )
            return [SyncResult(False, "skipped", "Нет настроенных запусков.")]

        for item in syncable_tests:
            result = self.sync_test(int(item["id"]), trigger_type=trigger_type)
            results.append(result)
            if not result.ok and "токен" in result.message.lower():
                break
        return results

    def _sync_test_or_raise(self, test_id: int) -> dict[str, Any]:
        test = self.db.get_test(test_id)
        if not test:
            raise ValueError(f"Test {test_id} not found")
        settings = self.db.get_meta_settings()
        binding = self.db.get_test_meta_binding(test_id)
        token = str(settings.get("access_token") or "").strip()
        if not token:
            raise ValueError("Meta access token is required")
        account_ids = split_ids(binding.get("ad_account_ids")) or split_ids(settings.get("ad_account_ids"))
        if not account_ids:
            raise ValueError("At least one Meta ad account ID is required")

        since = str(binding.get("since") or "").strip() or str(test["created_at"])[:10]
        until = str(binding.get("until") or "").strip() or datetime.now(CYPRUS_TZ).date().isoformat()
        campaign_ids = split_ids(binding.get("campaign_ids"))
        adset_ids = split_ids(binding.get("adset_ids"))
        ad_ids = split_ids(binding.get("ad_ids"))
        conversion_types = split_ids(binding.get("conversion_action_types"))

        client = MetaInsightsClient(token, str(settings.get("api_version") or "v23.0"))
        all_rows: list[dict[str, Any]] = []
        per_account: list[dict[str, Any]] = []
        for account_id in account_ids:
            rows = client.fetch_ad_insights(
                ad_account_id=account_id,
                since=since,
                until=until,
                campaign_ids=campaign_ids,
                adset_ids=adset_ids,
                ad_ids=ad_ids,
                conversion_action_types=conversion_types,
            )
            all_rows.extend(rows)
            per_account.append({"ad_account_id": account_id, "rows": len(rows)})
        saved = self.db.save_metrics(test_id, all_rows, f"meta_api:{since}:{until}")
        return {"ok": True, "rows": saved, "since": since, "until": until, "accounts": per_account}


class MetaSyncScheduler:
    def __init__(self, service: MetaSyncService | None = None):
        self.service = service or MetaSyncService()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._last_slot_key = ""

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="meta-sync-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2)

    def status(self) -> dict[str, Any]:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "timezone": "Europe/Nicosia",
            "window": "08:00-21:00",
            "interval_minutes": SYNC_INTERVAL_MINUTES,
            "next_sync": next_sync_label(),
            "last_slot": self._last_slot_key,
        }

    def _run(self) -> None:
        while not self._stop.is_set():
            now = datetime.now(CYPRUS_TZ)
            current_slot = slot_key(now)
            should_run = in_cyprus_sync_window(now) and now.minute in {0, 30}
            if should_run and current_slot != self._last_slot_key:
                self._last_slot_key = current_slot
                if self._lock.acquire(blocking=False):
                    try:
                        self.service.sync_all_configured(trigger_type="auto")
                    finally:
                        self._lock.release()
            self._stop.wait(30)
