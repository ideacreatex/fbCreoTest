from __future__ import annotations

import json
import mimetypes
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib import request
from urllib.error import HTTPError, URLError


@dataclass(frozen=True)
class MetaConfig:
    access_token: str
    ad_account_id: str
    api_version: str = "v23.0"

    @classmethod
    def from_env(cls) -> "MetaConfig | None":
        token = os.getenv("META_ACCESS_TOKEN", "").strip()
        account_id = os.getenv("META_AD_ACCOUNT_ID", "").strip()
        version = os.getenv("META_API_VERSION", "v23.0").strip() or "v23.0"
        if not token or not account_id:
            return None
        if not account_id.startswith("act_"):
            account_id = f"act_{account_id}"
        return cls(access_token=token, ad_account_id=account_id, api_version=version)


class MetaApiError(RuntimeError):
    pass


class MetaVideoLibrary:
    def __init__(self, config: MetaConfig | None = None):
        self.config = config if config is not None else MetaConfig.from_env()

    def is_configured(self) -> bool:
        return self.config is not None

    def upload_video(self, path: Path, title: str | None = None) -> dict[str, Any]:
        if self.config is None:
            return {
                "ok": False,
                "dry_run": True,
                "status": "missing_meta_credentials",
                "message": "Set META_ACCESS_TOKEN and META_AD_ACCOUNT_ID to upload videos.",
            }
        if not path.exists():
            raise MetaApiError(f"Video file not found: {path}")

        url = (
            f"https://graph.facebook.com/{self.config.api_version}/"
            f"{self.config.ad_account_id}/advideos"
        )
        fields = {
            "access_token": self.config.access_token,
            "title": title or path.stem,
        }
        body, content_type = self._multipart_body(fields, "source", path)
        req = request.Request(
            url,
            data=body,
            method="POST",
            headers={"Content-Type": content_type, "Content-Length": str(len(body))},
        )
        try:
            with request.urlopen(req, timeout=120) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise MetaApiError(f"Meta upload failed: HTTP {exc.code}: {detail}") from exc
        except URLError as exc:
            raise MetaApiError(f"Meta upload failed: {exc.reason}") from exc

        data = json.loads(raw)
        return {
            "ok": True,
            "dry_run": False,
            "status": "uploaded",
            "id": data.get("id"),
            "response": data,
        }

    def _multipart_body(
        self,
        fields: dict[str, str],
        file_field: str,
        path: Path,
    ) -> tuple[bytes, str]:
        boundary = f"----codex-creotest-{uuid.uuid4().hex}"
        chunks: list[bytes] = []
        for name, value in fields.items():
            chunks.extend(
                [
                    f"--{boundary}\r\n".encode(),
                    f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                    str(value).encode(),
                    b"\r\n",
                ]
            )
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                (
                    f'Content-Disposition: form-data; name="{file_field}"; '
                    f'filename="{path.name}"\r\n'
                ).encode(),
                f"Content-Type: {mime}\r\n\r\n".encode(),
                path.read_bytes(),
                b"\r\n",
                f"--{boundary}--\r\n".encode(),
            ]
        )
        return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def split_ids(value: str | list[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        parts = value
    else:
        parts = value.replace("\n", ",").replace(";", ",").split(",")
    cleaned = []
    for item in parts:
        text = str(item).strip()
        if text:
            cleaned.append(text)
    return cleaned


def normalize_ad_account_id(account_id: str) -> str:
    account_id = account_id.strip()
    if not account_id:
        return ""
    return account_id if account_id.startswith("act_") else f"act_{account_id}"


def action_value(actions: Any, action_types: set[str] | None = None) -> float:
    if not isinstance(actions, list):
        return 0.0
    total = 0.0
    for action in actions:
        if not isinstance(action, dict):
            continue
        action_type = str(action.get("action_type") or "")
        if action_types is not None and action_type not in action_types:
            continue
        try:
            total += float(action.get("value") or 0)
        except (TypeError, ValueError):
            continue
    return total


def first_action_cost(costs: Any, action_types: set[str]) -> float:
    if not isinstance(costs, list):
        return 0.0
    for item in costs:
        if not isinstance(item, dict):
            continue
        if str(item.get("action_type") or "") in action_types:
            try:
                return float(item.get("value") or 0)
            except (TypeError, ValueError):
                return 0.0
    return 0.0


class MetaInsightsClient:
    def __init__(self, access_token: str, api_version: str = "v23.0"):
        self.access_token = access_token.strip()
        self.api_version = api_version.strip() or "v23.0"
        if not self.access_token:
            raise MetaApiError("Meta access token is required")

    def fetch_ad_insights(
        self,
        *,
        ad_account_id: str,
        since: str,
        until: str,
        campaign_ids: list[str] | None = None,
        adset_ids: list[str] | None = None,
        ad_ids: list[str] | None = None,
        conversion_action_types: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        account_id = normalize_ad_account_id(ad_account_id)
        if not account_id:
            raise MetaApiError("Ad account ID is required")
        filters = []
        if campaign_ids:
            filters.append({"field": "campaign.id", "operator": "IN", "value": campaign_ids})
        if adset_ids:
            filters.append({"field": "adset.id", "operator": "IN", "value": adset_ids})
        if ad_ids:
            filters.append({"field": "ad.id", "operator": "IN", "value": ad_ids})
        if not filters:
            raise MetaApiError("Add at least one Campaign ID, Ad Set ID or Ad ID before Meta sync")

        fields = ",".join(
            (
                "campaign_id",
                "campaign_name",
                "adset_id",
                "adset_name",
                "ad_id",
                "ad_name",
                "spend",
                "impressions",
                "clicks",
                "outbound_clicks",
                "ctr",
                "actions",
                "cost_per_action_type",
                "video_play_actions",
                "video_p25_watched_actions",
                "video_thruplay_watched_actions",
            )
        )
        params = {
            "access_token": self.access_token,
            "level": "ad",
            "fields": fields,
            "time_range": json.dumps({"since": since, "until": until}),
            "limit": "5000",
            "filtering": json.dumps(filters),
        }
        url = f"https://graph.facebook.com/{self.api_version}/{account_id}/insights?{urlencode(params)}"
        rows = []
        while url:
            payload = self._get_json(url)
            rows.extend(payload.get("data") or [])
            url = ((payload.get("paging") or {}).get("next") or "").strip()
        action_types = set(conversion_action_types or [])
        return [parse_insight_row(row, account_id, action_types) for row in rows]

    def _get_json(self, url: str) -> dict[str, Any]:
        req = request.Request(url, method="GET")
        try:
            with request.urlopen(req, timeout=90) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise MetaApiError(f"Meta insights failed: HTTP {exc.code}: {detail}") from exc
        except URLError as exc:
            raise MetaApiError(f"Meta insights failed: {exc.reason}") from exc
        return json.loads(raw)


def parse_insight_row(
    row: dict[str, Any],
    ad_account_id: str,
    conversion_action_types: set[str],
) -> dict[str, Any]:
    conversions = action_value(row.get("actions"), conversion_action_types)
    video_3s_views = action_value(row.get("video_play_actions"))
    if video_3s_views <= 0:
        video_3s_views = action_value(row.get("video_p25_watched_actions"))

    outbound_clicks = action_value(row.get("outbound_clicks"))
    clicks = float(row.get("clicks") or 0)
    if outbound_clicks > 0:
        clicks = outbound_clicks

    spend = float(row.get("spend") or 0)
    cpa = first_action_cost(row.get("cost_per_action_type"), conversion_action_types)
    if cpa <= 0 and conversions > 0:
        cpa = spend / conversions

    return {
        "entity_level": "ad",
        "source": "meta_insights",
        "ad_account_id": ad_account_id,
        "campaign_id": str(row.get("campaign_id") or ""),
        "campaign_name": str(row.get("campaign_name") or ""),
        "adset_id": str(row.get("adset_id") or ""),
        "adset_name": str(row.get("adset_name") or ""),
        "ad_id": str(row.get("ad_id") or ""),
        "ad_name": str(row.get("ad_name") or ""),
        "spend": spend,
        "impressions": float(row.get("impressions") or 0),
        "clicks": clicks,
        "outbound_clicks": outbound_clicks,
        "conversions": conversions,
        "cpa": cpa,
        "ctr": float(row.get("ctr") or 0),
        "video_3s_views": video_3s_views,
        "hook_rate": 0,
        "raw_meta": row,
    }
