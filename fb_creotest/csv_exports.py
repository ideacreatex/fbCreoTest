from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .algorithms import budget_defaults, get_format_config
from .storage import EXPORT_DIR, Database, ensure_data_dirs


def slugify(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9а-яё]+", "-", value, flags=re.IGNORECASE)
    value = value.strip("-")
    return value or "creotest"


def campaign_base_name(test: dict[str, Any], prefix: str) -> str:
    date = datetime.now().strftime("%Y%m%d")
    return f"{prefix}_{test['project_name']}_{date}_{test['format_key']}"


def export_test_csv(db: Database, test_id: int) -> Path:
    ensure_data_dirs()
    test = db.get_test(test_id)
    if not test:
        raise ValueError(f"Test {test_id} not found")
    creatives = db.get_test_creatives(test_id)
    config = get_format_config(test["format_key"])
    budgets = budget_defaults(test["format_key"], float(test["target_cpa"]))
    campaign_name = campaign_base_name(test, "TEST")

    fields = [
        "Action",
        "Format",
        "Campaign Name",
        "Campaign Objective",
        "Campaign Type",
        "Buying Type",
        "Campaign Budget Optimization",
        "Campaign Status",
        "Ad Set Name",
        "Ad Set Daily Budget",
        "Optimization Event",
        "Conversion Location",
        "Destination URL",
        "App Store URL",
        "Website URL",
        "Audience Type",
        "Countries",
        "Age Min",
        "Age Max",
        "Gender",
        "Device Platforms",
        "User Device",
        "Excluded Devices",
        "Publisher Platforms",
        "Ad Name",
        "Creative File",
        "Creative Library Video ID",
        "Creative Creation Mode",
        "Existing Post ID",
        "Tracking URL Parameters",
        "Early Hook Check",
        "Final Decision Window",
        "Notes",
    ]
    path = EXPORT_DIR / f"{slugify(campaign_name)}.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for creative in creatives:
            is_app = test["format_key"] == "mobile_ios_appstore"
            adset_name = f"{campaign_name} | G{creative['group_index']:02d} | {creative['group_name']}"
            notes = " ".join(config.notes)
            writer.writerow(
                {
                    "Action": "Create",
                    "Format": config.label,
                    "Campaign Name": campaign_name,
                    "Campaign Objective": config.campaign_objective,
                    "Campaign Type": config.test_campaign_type,
                    "Buying Type": "AUCTION",
                    "Campaign Budget Optimization": "Off",
                    "Campaign Status": "Paused",
                    "Ad Set Name": adset_name,
                    "Ad Set Daily Budget": f"{budgets.adset_daily_budget:.2f}",
                    "Optimization Event": test["optimization_event"],
                    "Conversion Location": config.conversion_location,
                    "Destination URL": test["destination_url"],
                    "App Store URL": test["destination_url"] if is_app else "",
                    "Website URL": "" if is_app else test["destination_url"],
                    "Audience Type": "Broad; no interests",
                    "Countries": test["country"],
                    "Age Min": test["age_min"],
                    "Age Max": test["age_max"],
                    "Gender": test["gender"],
                    "Device Platforms": "mobile",
                    "User Device": "iPhone",
                    "Excluded Devices": "Android; Desktop; Tablet; TV",
                    "Publisher Platforms": "Facebook; Instagram",
                    "Ad Name": creative["ad_name"],
                    "Creative File": creative["filename"],
                    "Creative Library Video ID": creative.get("resolved_meta_video_id") or "",
                    "Creative Creation Mode": "Use uploaded video from Meta library",
                    "Existing Post ID": "",
                    "Tracking URL Parameters": config.tracking_parameters,
                    "Early Hook Check": f"{config.early_hook_hours} hours",
                    "Final Decision Window": config.final_window_label,
                    "Notes": notes,
                }
            )
    db.record_export(test_id, "test_csv", path)
    return path


def export_winners_csv(
    db: Database,
    test_id: int,
    winners: list[dict[str, Any]],
) -> Path:
    ensure_data_dirs()
    test = db.get_test(test_id)
    if not test:
        raise ValueError(f"Test {test_id} not found")
    config = get_format_config(test["format_key"])
    budgets = budget_defaults(test["format_key"], float(test["target_cpa"]))
    campaign_name = campaign_base_name(test, "WIN")
    is_app = test["format_key"] == "mobile_ios_appstore"

    fields = [
        "Action",
        "Format",
        "Battle Campaign Name",
        "Battle Campaign Type",
        "Campaign Objective",
        "Campaign Status",
        "Ad Set Name",
        "Suggested Daily Budget",
        "Practical Budget Floor",
        "Optimization Event",
        "Conversion Location",
        "Destination URL",
        "App Store URL",
        "Website URL",
        "Device Platforms",
        "User Device",
        "Ad Name",
        "Source Test Ad Name",
        "Use Existing Post",
        "Existing Post ID",
        "Source Ad ID",
        "Creative Library Video ID",
        "Creative Creation Mode",
        "Tracking URL Parameters",
        "Winner CPA",
        "Winner CTR",
        "Winner Hook Rate",
        "Winner Conversions",
        "Notes",
    ]
    path = EXPORT_DIR / f"{slugify(campaign_name)}-winners.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for index, winner in enumerate(winners, start=1):
            post_id = winner.get("post_id") or ""
            ad_id = winner.get("ad_id") or ""
            meta_video_id = winner.get("meta_video_id") or winner.get("resolved_meta_video_id") or ""
            source_ad_name = winner.get("configured_ad_name") or winner.get("ad_name") or winner.get("name") or ""
            notes = [
                "Use Existing Post; do not create a new creative.",
                "Keep accumulated social proof from the test ad.",
                winner.get("reason", ""),
            ]
            if not post_id and not ad_id:
                notes.append("Fill Post ID or source Ad ID from Ads Manager before import.")
            writer.writerow(
                {
                    "Action": "Create",
                    "Format": config.label,
                    "Battle Campaign Name": campaign_name,
                    "Battle Campaign Type": config.battle_campaign_type,
                    "Campaign Objective": config.campaign_objective,
                    "Campaign Status": "Paused",
                    "Ad Set Name": f"{campaign_name} | Winners",
                    "Suggested Daily Budget": f"{budgets.daily_battle_minimum:.2f}",
                    "Practical Budget Floor": budgets.practical_battle_floor,
                    "Optimization Event": test["optimization_event"],
                    "Conversion Location": config.conversion_location,
                    "Destination URL": test["destination_url"],
                    "App Store URL": test["destination_url"] if is_app else "",
                    "Website URL": "" if is_app else test["destination_url"],
                    "Device Platforms": "mobile",
                    "User Device": "iPhone",
                    "Ad Name": f"{campaign_name} | Winner {index:02d}",
                    "Source Test Ad Name": source_ad_name,
                    "Use Existing Post": "Yes",
                    "Existing Post ID": post_id,
                    "Source Ad ID": ad_id,
                    "Creative Library Video ID": meta_video_id,
                    "Creative Creation Mode": "Existing post only; no new creative",
                    "Tracking URL Parameters": config.tracking_parameters,
                    "Winner CPA": winner.get("cpa", ""),
                    "Winner CTR": winner.get("ctr", ""),
                    "Winner Hook Rate": winner.get("hook_rate", ""),
                    "Winner Conversions": winner.get("conversions", ""),
                    "Notes": " ".join(part for part in notes if part),
                }
            )
    db.record_export(test_id, "winners_csv", path)
    return path
