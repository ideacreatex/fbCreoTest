from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
from typing import Any


FORMAT_APPSTORE = "mobile_ios_appstore"
FORMAT_IOS_WEB = "mobile_ios_web_redirect"
FORMAT_WEB = "web_project"


@dataclass(frozen=True)
class FormatConfig:
    key: str
    label: str
    destination_label: str
    campaign_objective: str
    test_campaign_type: str
    battle_campaign_type: str
    conversion_location: str
    default_optimization_event: str
    default_test_days: int
    early_hook_hours: int
    final_window_label: str
    tracking_parameters: str
    notes: tuple[str, ...]


FORMAT_CONFIGS: dict[str, FormatConfig] = {
    FORMAT_APPSTORE: FormatConfig(
        key=FORMAT_APPSTORE,
        label="FB mobile iOS -> App Store",
        destination_label="App Store URL",
        campaign_objective="APP_PROMOTION",
        test_campaign_type="Standard App Promotion",
        battle_campaign_type="Advantage+ App Campaign",
        conversion_location="App",
        default_optimization_event="Trial/Purchase",
        default_test_days=4,
        early_hook_hours=8,
        final_window_label="3-4 days",
        tracking_parameters="",
        notes=(
            "Advantage+ Campaign Budget: Off; budgets are controlled at ad set level.",
            "Audience: broad; country, gender and 18+ only; no interests.",
            "Optimization must use Trial, Purchase or the deepest reliable funnel event, not App Installs.",
            "Device targeting: iPhone only; no Android, desktop, tablet or TV traffic.",
        ),
    ),
    FORMAT_IOS_WEB: FormatConfig(
        key=FORMAT_IOS_WEB,
        label="FB mobile iOS web redirect -> App Store",
        destination_label="Redirect URL",
        campaign_objective="SALES",
        test_campaign_type="Standard Sales Website",
        battle_campaign_type="Advantage+ Shopping Campaign",
        conversion_location="Website",
        default_optimization_event="AppsFlyer Trial/Purchase via S2S CAPI",
        default_test_days=4,
        early_hook_hours=8,
        final_window_label="4 days",
        tracking_parameters=(
            "af_c_id={{campaign.id}}&af_adset_id={{adset.id}}"
            "&af_ad_id={{ad.id}}"
        ),
        notes=(
            "Conversion location: Website; Website URL is the redirect server URL.",
            "Optimization event must arrive from AppsFlyer to Meta through Server-to-Server CAPI.",
            "Do not optimize redirect tests for clicks.",
            "Device targeting: iPhone only; no Android, desktop, tablet or TV traffic.",
        ),
    ),
    FORMAT_WEB: FormatConfig(
        key=FORMAT_WEB,
        label="FB web -> Website",
        destination_label="Website URL",
        campaign_objective="SALES",
        test_campaign_type="Standard Sales Website",
        battle_campaign_type="Advantage+ Shopping Campaign",
        conversion_location="Website",
        default_optimization_event="Purchase/Subscribe via Pixel or CAPI",
        default_test_days=4,
        early_hook_hours=8,
        final_window_label="4 days",
        tracking_parameters=(
            "utm_source=facebook&utm_medium=paid&utm_campaign={{campaign.id}}"
            "&utm_content={{ad.id}}&utm_adset={{adset.id}}"
        ),
        notes=(
            "Conversion location: Website; Website URL is the project site.",
            "Use Purchase, Subscribe or the deepest reliable web event.",
            "Do not optimize creative tests for link clicks.",
            "Device targeting: iPhone only; no Android, desktop, tablet or TV traffic.",
        ),
    ),
}


VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm"}


@dataclass(frozen=True)
class BudgetDefaults:
    adset_daily_budget: float
    weekly_battle_minimum: float
    daily_battle_minimum: float
    practical_battle_floor: str


def get_format_config(format_key: str) -> FormatConfig:
    try:
        return FORMAT_CONFIGS[format_key]
    except KeyError as exc:
        raise ValueError(f"Unknown format: {format_key}") from exc


def budget_defaults(format_key: str, target_cpa: float) -> BudgetDefaults:
    if target_cpa <= 0:
        raise ValueError("target_cpa must be positive")

    get_format_config(format_key)
    weekly_minimum = 50 * target_cpa
    floor = "$200-$500/day" if format_key == FORMAT_APPSTORE else "$300-$500/day"
    return BudgetDefaults(
        adset_daily_budget=round(3 * target_cpa, 2),
        weekly_battle_minimum=round(weekly_minimum, 2),
        daily_battle_minimum=round(weekly_minimum / 7, 2),
        practical_battle_floor=floor,
    )


def infer_concept(filename: str) -> str:
    stem = Path(filename).stem.strip()
    for marker in ("__", "--"):
        if marker in stem:
            part = stem.split(marker, 1)[0].strip()
            if part:
                return part
    for marker in ("_", "-"):
        if marker in stem:
            part = stem.split(marker, 1)[0].strip()
            if len(part) >= 3:
                return part
    return "General"


def group_creatives(
    creatives: list[dict[str, Any]],
    creatives_per_adset: int = 5,
) -> list[dict[str, Any]]:
    if creatives_per_adset < 1:
        creatives_per_adset = 5
    creatives_per_adset = min(max(creatives_per_adset, 5), 7)

    by_concept: dict[str, list[dict[str, Any]]] = {}
    for creative in creatives:
        concept = str(creative.get("concept") or infer_concept(str(creative.get("filename", ""))))
        by_concept.setdefault(concept, []).append(creative)

    groups: list[dict[str, Any]] = []
    for concept, concept_items in by_concept.items():
        for start in range(0, len(concept_items), creatives_per_adset):
            chunk = concept_items[start : start + creatives_per_adset]
            groups.append(
                {
                    "index": len(groups) + 1,
                    "name": f"{concept} {ceil((start + 1) / creatives_per_adset)}",
                    "concept": concept,
                    "creatives": chunk,
                }
            )
    return groups


def to_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("%", "").replace("$", "").replace(",", ".")
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        return default


def normalize_metric(raw: dict[str, Any], target_cpa: float) -> dict[str, Any]:
    metric = dict(raw)
    spend = to_float(metric.get("spend"))
    impressions = to_float(metric.get("impressions"))
    clicks = to_float(metric.get("clicks") or metric.get("outbound_clicks"))
    conversions = to_float(metric.get("conversions"))
    video_3s_views = to_float(metric.get("video_3s_views"))

    cpa = to_float(metric.get("cpa"), default=-1)
    if cpa <= 0 and spend > 0 and conversions > 0:
        cpa = spend / conversions if conversions > 0 else 0

    ctr = to_float(metric.get("ctr"), default=-1)
    if ctr <= 0 and clicks > 0 and impressions > 0:
        ctr = clicks / impressions * 100 if impressions > 0 else 0

    hook_rate = to_float(metric.get("hook_rate"), default=-1)
    if hook_rate <= 0 and video_3s_views > 0 and impressions > 0:
        hook_rate = video_3s_views / impressions * 100 if impressions > 0 else 0

    hours_since_start = to_float(metric.get("hours_since_start"))
    entity_level = str(metric.get("entity_level") or "ad").lower()
    if entity_level not in {"campaign", "adset", "ad"}:
        entity_level = "ad"

    metric.update(
        {
            "target_cpa": target_cpa,
            "spend": spend,
            "impressions": impressions,
            "clicks": clicks,
            "conversions": conversions,
            "cpa": round(cpa, 4),
            "ctr": round(ctr, 4),
            "hook_rate": round(hook_rate, 4),
            "video_3s_views": video_3s_views,
            "hours_since_start": hours_since_start,
            "entity_level": entity_level,
        }
    )
    return metric


def entity_name(metric: dict[str, Any]) -> str:
    for key in ("ad_name", "adset_name", "campaign_name", "filename", "video_id"):
        value = metric.get(key)
        if value:
            return str(value)
    return "Unknown"


def evaluate_metrics(
    format_key: str,
    target_cpa: float,
    metrics: list[dict[str, Any]],
    test_days: int | None = None,
) -> dict[str, list[dict[str, Any]]]:
    config = get_format_config(format_key)
    final_hours = 24 * (test_days or config.default_test_days)

    winners: list[dict[str, Any]] = []
    no_hook: list[dict[str, Any]] = []
    turn_off: list[dict[str, Any]] = []
    watch: list[dict[str, Any]] = []

    for raw in metrics:
        metric = normalize_metric(raw, target_cpa)
        spend = metric["spend"]
        conversions = metric["conversions"]
        cpa = metric["cpa"]
        ctr = metric["ctr"]
        hook_rate = metric["hook_rate"]
        impressions = metric["impressions"]
        hours = metric["hours_since_start"]

        has_ctr_signal = impressions >= 300
        has_hook_signal = impressions >= 300 and hook_rate > 0
        strong_ctr = ctr >= 1.0
        strong_hook = hook_rate >= 25.0 if has_hook_signal else False
        low_ctr = has_ctr_signal and ctr < 0.65
        low_hook = has_hook_signal and hook_rate < 15.0

        name = entity_name(metric)

        if conversions >= 1 and cpa > 0 and cpa <= target_cpa and (strong_ctr or strong_hook or conversions >= 2):
            winners.append(
                {
                    **metric,
                    "name": name,
                    "reason": (
                        f"CPA {cpa:.2f} is at or below target {target_cpa:.2f}; "
                        f"CTR {ctr:.2f}% / hook {hook_rate:.2f}% has signal."
                    ),
                    "next_step": "Export to battle campaign through Use Existing Post / Post ID.",
                }
            )
            continue

        if hours >= config.early_hook_hours and spend >= 0.5 * target_cpa and conversions == 0:
            if low_ctr or low_hook:
                no_hook.append(
                    {
                        **metric,
                        "name": name,
                        "reason": (
                            f"No hook after {config.early_hook_hours}h: spend {spend:.2f}, "
                            f"CTR {ctr:.2f}%, hook {hook_rate:.2f}%, conversions 0."
                        ),
                        "next_step": "Do not wait for the full window if the group has the same pattern.",
                    }
                )

        kill_reason = ""
        if conversions == 0 and spend >= 3 * target_cpa and hours >= 24:
            kill_reason = f"Spent at least 3x target CPA ({spend:.2f}) with zero conversions."
        elif conversions == 0 and spend >= 1.5 * target_cpa and hours >= config.early_hook_hours and (low_ctr or low_hook):
            kill_reason = f"No conversion and weak early signal after meaningful spend ({spend:.2f})."
        elif conversions > 0 and cpa >= 1.5 * target_cpa and spend >= 2 * target_cpa:
            kill_reason = f"CPA {cpa:.2f} is 1.5x+ above target after spend {spend:.2f}."
        elif hours >= final_hours and not (conversions >= 1 and cpa > 0 and cpa <= 1.2 * target_cpa):
            kill_reason = f"Full test window reached ({config.final_window_label}) without acceptable CPA."

        if kill_reason:
            turn_off.append(
                {
                    **metric,
                    "name": name,
                    "reason": kill_reason,
                    "next_step": "Turn off campaign/ad set/ad; keep the record for learning history.",
                }
            )
        else:
            watch.append(
                {
                    **metric,
                    "name": name,
                    "reason": "Not enough signal yet, or mixed metrics.",
                    "next_step": "Keep until early-hook or final-window rule is reached.",
                }
            )

    return {
        "winners": sorted(winners, key=lambda item: (item["cpa"], -item["conversions"])),
        "no_hook": sorted(no_hook, key=lambda item: (-item["spend"], item["ctr"])),
        "turn_off": sorted(turn_off, key=lambda item: (-item["spend"], -item["cpa"])),
        "watch": sorted(watch, key=lambda item: (-item["spend"], item["cpa"])),
    }


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
