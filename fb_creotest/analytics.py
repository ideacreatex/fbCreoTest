from __future__ import annotations

from collections import defaultdict
from typing import Any

from .algorithms import evaluate_metrics, normalize_metric, to_float


def safe_div(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator else 0.0


def metric_entity_key(row: dict[str, Any]) -> str:
    for key in ("ad_id", "post_id", "meta_video_id", "configured_ad_name", "ad_name", "filename"):
        value = row.get(key)
        if value:
            return f"{key}:{value}"
    return f"metric:{row.get('id', id(row))}"


def latest_entity_metrics(metrics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sorted_rows = sorted(
        metrics,
        key=lambda row: (str(row.get("imported_at") or ""), int(row.get("id") or 0)),
        reverse=True,
    )
    seen: set[str] = set()
    latest: list[dict[str, Any]] = []
    for row in sorted_rows:
        key = metric_entity_key(row)
        if key in seen:
            continue
        seen.add(key)
        latest.append(row)
    return latest


def aggregate_metrics(rows: list[dict[str, Any]]) -> dict[str, float]:
    spend = sum(to_float(row.get("spend")) for row in rows)
    impressions = sum(to_float(row.get("impressions")) for row in rows)
    clicks = sum(to_float(row.get("clicks") or row.get("outbound_clicks")) for row in rows)
    conversions = sum(to_float(row.get("conversions")) for row in rows)
    revenue = sum(to_float(row.get("revenue")) for row in rows)
    video_3s_views = sum(to_float(row.get("video_3s_views")) for row in rows)

    return {
        "spend": round(spend, 2),
        "impressions": round(impressions, 0),
        "clicks": round(clicks, 0),
        "conversions": round(conversions, 0),
        "revenue": round(revenue, 2),
        "cpa": round(safe_div(spend, conversions), 2),
        "ctr": round(safe_div(clicks, impressions) * 100, 2),
        "hook_rate": round(safe_div(video_3s_views, impressions) * 100, 2),
        "click_to_conversion": round(safe_div(conversions, clicks) * 100, 2),
        "roas": round(safe_div(revenue, spend), 2),
    }


def status_for_metric(
    metric: dict[str, Any],
    winners: set[int],
    no_hook: set[int],
    turn_off: set[int],
) -> str:
    metric_id = int(metric.get("id") or 0)
    if metric_id in winners:
        return "winner"
    if metric_id in turn_off:
        return "turn_off"
    if metric_id in no_hook:
        return "no_hook"
    return "watch"


def reason_for_metric(
    metric: dict[str, Any],
    recommendations: dict[str, list[dict[str, Any]]],
) -> str:
    metric_id = int(metric.get("id") or 0)
    for bucket in ("winners", "turn_off", "no_hook", "watch"):
        for item in recommendations[bucket]:
            if int(item.get("id") or 0) == metric_id:
                return str(item.get("reason") or "")
    return ""


def build_results_analytics(
    format_key: str,
    target_cpa: float,
    test_days: int,
    metrics: list[dict[str, Any]],
) -> dict[str, Any]:
    latest = latest_entity_metrics(metrics)
    normalized = [normalize_metric(row, target_cpa) for row in latest]
    recommendations = evaluate_metrics(format_key, target_cpa, normalized, test_days)

    winner_ids = {int(item.get("id") or 0) for item in recommendations["winners"]}
    no_hook_ids = {int(item.get("id") or 0) for item in recommendations["no_hook"]}
    turn_off_ids = {int(item.get("id") or 0) for item in recommendations["turn_off"]}

    summary = aggregate_metrics(normalized)
    summary.update(
        {
            "target_cpa": round(target_cpa, 2),
            "entities": len(normalized),
            "raw_rows": len(metrics),
            "deduped_rows": len(latest),
            "winner_count": len(winner_ids),
            "no_hook_count": len(no_hook_ids),
            "turn_off_count": len(turn_off_ids),
            "watch_count": len(recommendations["watch"]),
            "cpa_vs_target_pct": round((safe_div(summary["cpa"], target_cpa) - 1) * 100, 2)
            if summary["cpa"]
            else 0.0,
        }
    )

    group_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for metric in normalized:
        group_name = str(metric.get("group_name") or metric.get("adset_name") or "Без группы")
        group_map[group_name].append(metric)

    group_rows = []
    max_group_spend = max((sum(to_float(row.get("spend")) for row in rows) for rows in group_map.values()), default=0)
    for group_name, rows in group_map.items():
        aggregate = aggregate_metrics(rows)
        row_ids = {int(row.get("id") or 0) for row in rows}
        if row_ids & winner_ids:
            status = "winner"
        elif row_ids & turn_off_ids:
            status = "turn_off"
        elif row_ids & no_hook_ids:
            status = "no_hook"
        else:
            status = "watch"
        group_rows.append(
            {
                "name": group_name,
                "status": status,
                "entities": len(rows),
                "spend_share": round(safe_div(aggregate["spend"], max_group_spend) * 100, 2),
                **aggregate,
            }
        )

    entity_rows = []
    for metric in normalized:
        status = status_for_metric(metric, winner_ids, no_hook_ids, turn_off_ids)
        entity_rows.append(
            {
                "id": metric.get("id"),
                "name": metric.get("configured_ad_name")
                or metric.get("ad_name")
                or metric.get("filename")
                or metric.get("ad_id")
                or "Unknown",
                "group_name": metric.get("group_name") or metric.get("adset_name") or "Без группы",
                "status": status,
                "reason": reason_for_metric(metric, recommendations),
                "post_id": metric.get("post_id") or "",
                "ad_id": metric.get("ad_id") or "",
                "spend": round(to_float(metric.get("spend")), 2),
                "impressions": round(to_float(metric.get("impressions")), 0),
                "clicks": round(to_float(metric.get("clicks") or metric.get("outbound_clicks")), 0),
                "conversions": round(to_float(metric.get("conversions")), 0),
                "cpa": round(to_float(metric.get("cpa")), 2),
                "ctr": round(to_float(metric.get("ctr")), 2),
                "hook_rate": round(to_float(metric.get("hook_rate")), 2),
            }
        )

    decision_mix = []
    for key, label in (
        ("winner", "Победители"),
        ("turn_off", "Точно выключить"),
        ("no_hook", "Нет зацепа"),
        ("watch", "Наблюдать"),
    ):
        rows = [row for row in entity_rows if row["status"] == key]
        decision_mix.append({"key": key, "label": label, "count": len(rows), **aggregate_metrics(rows)})

    return {
        "summary": summary,
        "decision_mix": decision_mix,
        "groups": sorted(group_rows, key=lambda row: (-row["spend"], row["cpa"] or 999999)),
        "entities": sorted(entity_rows, key=lambda row: (-row["spend"], row["cpa"] or 999999)),
        "top_winners": sorted(
            [row for row in entity_rows if row["status"] == "winner"],
            key=lambda row: (row["cpa"] or 999999, -row["conversions"]),
        )[:5],
        "top_spend": sorted(entity_rows, key=lambda row: -row["spend"])[:5],
    }
