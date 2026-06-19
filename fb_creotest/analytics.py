from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from .algorithms import budget_defaults, evaluate_metrics, get_format_config, normalize_metric, to_float


def safe_div(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator else 0.0


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text[:10])
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def inferred_hours_since_start(row: dict[str, Any], test_created_at: str | None) -> float:
    explicit = to_float(row.get("hours_since_start"))
    if explicit > 0:
        return explicit
    start = parse_datetime(test_created_at)
    imported = parse_datetime(row.get("imported_at"))
    if not start or not imported:
        return 0.0
    return round(max((imported - start).total_seconds() / 3600, 0.0), 2)


def normalize_for_analytics(
    row: dict[str, Any],
    target_cpa: float,
    test_created_at: str | None,
) -> dict[str, Any]:
    metric = normalize_metric(row, target_cpa)
    inferred_hours = inferred_hours_since_start(row, test_created_at)
    if inferred_hours > metric.get("hours_since_start", 0):
        metric["hours_since_start"] = inferred_hours
    return metric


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


def metric_kind(metric_name: str, value: float, target_cpa: float) -> str:
    if metric_name == "cpa":
        if value <= 0:
            return "neutral"
        if value <= target_cpa:
            return "good"
        if value <= 1.2 * target_cpa:
            return "warn"
        return "danger"
    if metric_name == "ctr":
        if value >= 1.0:
            return "good"
        if value >= 0.65:
            return "warn"
        return "danger"
    if metric_name == "hook_rate":
        if value <= 0:
            return "neutral"
        if value >= 25.0:
            return "good"
        if value >= 15.0:
            return "warn"
        return "danger"
    return "neutral"


def maturity_profile(
    hours: float,
    spend: float,
    impressions: float,
    target_cpa: float,
    early_hook_hours: int,
    final_hours: int,
) -> dict[str, Any]:
    if hours >= final_hours:
        return {
            "key": "final",
            "kind": "good",
            "label": "Финальное окно",
            "note": "Срок теста по алгоритму уже пройден, можно принимать финальные решения.",
        }
    if hours >= early_hook_hours and (spend >= 0.5 * target_cpa or impressions >= 300):
        return {
            "key": "early_signal",
            "kind": "warn",
            "label": "Ранний сигнал",
            "note": "После 8 часов уже можно чистить явные слабые креативы.",
        }
    if hours >= early_hook_hours:
        return {
            "key": "low_delivery",
            "kind": "warn",
            "label": "Мало открутки",
            "note": "8 часов прошло, но spend/impressions еще слабые для жесткого вывода.",
        }
    return {
        "key": "too_early",
        "kind": "neutral",
        "label": "Рано",
        "note": "До 8 часов алгоритм автора не рекомендует делать вывод по зацепу.",
    }


def creative_score(metric: dict[str, Any], status: str, target_cpa: float) -> int:
    spend = to_float(metric.get("spend"))
    impressions = to_float(metric.get("impressions"))
    conversions = to_float(metric.get("conversions"))
    cpa = to_float(metric.get("cpa"))
    ctr = to_float(metric.get("ctr"))
    hook_rate = to_float(metric.get("hook_rate"))

    score = 0.0
    score += clamp(safe_div(ctr, 1.0), 0, 2) * 12
    if hook_rate > 0:
        score += clamp(safe_div(hook_rate, 25.0), 0, 2) * 12
    score += clamp(safe_div(impressions, 1000), 0, 1) * 8
    score += clamp(safe_div(spend, target_cpa), 0, 2) * 6

    if conversions > 0 and cpa > 0:
        score += min(conversions, 5) * 10
        score += clamp(safe_div(target_cpa, cpa), 0, 2) * 20
    elif spend >= target_cpa:
        score -= clamp(safe_div(spend, target_cpa), 0, 3) * 12

    if status == "winner":
        score += 20
    elif status in {"turn_off", "no_hook"}:
        score -= 20

    return int(round(clamp(score, 0, 100)))


def signal_profile(
    metric: dict[str, Any],
    status: str,
    target_cpa: float,
    early_hook_hours: int,
    final_hours: int,
) -> dict[str, Any]:
    spend = to_float(metric.get("spend"))
    conversions = to_float(metric.get("conversions"))
    cpa = to_float(metric.get("cpa"))
    hours = to_float(metric.get("hours_since_start"))
    ctr = to_float(metric.get("ctr"))
    hook_rate = to_float(metric.get("hook_rate"))
    spend_multiple = safe_div(spend, target_cpa)

    if status == "winner":
        if conversions >= 3 and spend >= target_cpa:
            return {
                "kind": "good",
                "label": "Значимый победитель",
                "confidence": 92,
                "action": "Переносить через Use Existing Post / Post ID.",
            }
        if conversions >= 2:
            return {
                "kind": "good",
                "label": "Сильный кандидат",
                "confidence": 82,
                "action": "Готовить к переносу, держать в активном списке победителей.",
            }
        return {
            "kind": "warn",
            "label": "Ранний победитель",
            "confidence": 68,
            "action": "Не терять, но дождаться добора spend/конверсий перед крупным переносом.",
        }

    if status == "turn_off":
        if conversions == 0 and spend_multiple >= 3 and hours >= 24:
            return {
                "kind": "danger",
                "label": "Значимый минус",
                "confidence": 91,
                "action": "Выключить: потрачено 3x target CPA без конверсий.",
            }
        if hours >= final_hours:
            return {
                "kind": "danger",
                "label": "Финально не прошел",
                "confidence": 84,
                "action": "Выключить после полного окна теста.",
            }
        return {
            "kind": "danger",
            "label": "Выключить по правилу",
            "confidence": 76,
            "action": "Выключить или исключить из переноса.",
        }

    if status == "no_hook":
        return {
            "kind": "danger",
            "label": "Нет зацепа",
            "confidence": 74 if hours >= early_hook_hours else 55,
            "action": "Не ждать полного окна, если группа показывает тот же паттерн.",
        }

    if conversions == 0 and hours < early_hook_hours:
        return {
            "kind": "neutral",
            "label": "Рано решать",
            "confidence": 35,
            "action": "Дождаться раннего окна 8 часов.",
        }
    if conversions == 0 and (ctr >= 1.0 or hook_rate >= 25.0):
        return {
            "kind": "warn",
            "label": "Есть зацеп, нет CPA",
            "confidence": 58,
            "action": "Дать добрать данные до spend/конверсий по правилу теста.",
        }
    if cpa > 0 and cpa <= 1.2 * target_cpa:
        return {
            "kind": "warn",
            "label": "Около цели",
            "confidence": 62,
            "action": "Наблюдать до финального окна или второй конверсии.",
        }
    return {
        "kind": "warn",
        "label": "Наблюдать",
        "confidence": 50,
        "action": "Держать до раннего/финального правила, если нет явного минуса.",
    }


def entity_diagnostics(
    metric: dict[str, Any],
    status: str,
    target_cpa: float,
    early_hook_hours: int,
    final_hours: int,
) -> dict[str, Any]:
    spend = round(to_float(metric.get("spend")), 2)
    impressions = round(to_float(metric.get("impressions")), 0)
    cpa = round(to_float(metric.get("cpa")), 2)
    ctr = round(to_float(metric.get("ctr")), 2)
    hook_rate = round(to_float(metric.get("hook_rate")), 2)
    hours = round(to_float(metric.get("hours_since_start")), 1)
    signal = signal_profile(metric, status, target_cpa, early_hook_hours, final_hours)
    maturity = maturity_profile(hours, spend, impressions, target_cpa, early_hook_hours, final_hours)
    score = creative_score(metric, status, target_cpa)
    return {
        "score": score,
        "signal_kind": signal["kind"],
        "signal_label": signal["label"],
        "confidence": signal["confidence"],
        "buyer_action": signal["action"],
        "maturity_key": maturity["key"],
        "maturity_kind": maturity["kind"],
        "maturity_label": maturity["label"],
        "maturity_note": maturity["note"],
        "hours_since_start": hours,
        "spend_multiple": round(safe_div(spend, target_cpa), 2),
        "cpa_vs_target_pct": round((safe_div(cpa, target_cpa) - 1) * 100, 2) if cpa else 0.0,
        "cpa_kind": metric_kind("cpa", cpa, target_cpa),
        "ctr_kind": metric_kind("ctr", ctr, target_cpa),
        "hook_kind": metric_kind("hook_rate", hook_rate, target_cpa),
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


def build_verdict(
    summary: dict[str, Any],
    entities: list[dict[str, Any]],
    early_hook_hours: int,
    final_hours: int,
) -> dict[str, Any]:
    winners = [row for row in entities if row["status"] == "winner"]
    bad_rows = [row for row in entities if row["status"] in {"turn_off", "no_hook"}]
    max_hours = to_float(summary.get("max_hours"))

    if winners:
        best = max(winners, key=lambda row: (row["confidence"], row["score"], row["conversions"]))
        if best["confidence"] >= 80:
            return {
                "kind": "good",
                "title": "Есть победитель для переноса",
                "summary": f"{best['name']} показывает CPA в цели и достаточный сигнал.",
                "next_step": "Выгрузить CSV победителей и переносить через существующий Post ID.",
            }
        return {
            "kind": "warn",
            "title": "Есть ранний победитель",
            "summary": f"{best['name']} уже выглядит лучше остальных, но сигнал еще не финальный.",
            "next_step": "Дождаться добора данных или второй конверсии перед крупным переносом.",
        }

    if max_hours >= final_hours:
        return {
            "kind": "danger" if bad_rows else "warn",
            "title": "Финальное окно пройдено, победителей нет",
            "summary": "По правилу 3-4 дней нет креатива с CPA в цели и сильным зацепом.",
            "next_step": "Выключить слабые сущности и запускать новый пакет креативов.",
        }

    if max_hours >= early_hook_hours:
        if bad_rows:
            return {
                "kind": "danger",
                "title": "Ранний минус уже виден",
                "summary": "После 8 часов часть креативов не показывает зацеп или тратит бюджет без конверсий.",
                "next_step": "Чистить красные строки, остальные оставить до финального окна.",
            }
        return {
            "kind": "warn",
            "title": "Ранний этап без явного победителя",
            "summary": "8 часов уже прошло, но сильного CPA-сигнала пока нет.",
            "next_step": "Не переносить победителей, дождаться spend/конверсий по правилу теста.",
        }

    return {
        "kind": "neutral",
        "title": "Еще рано делать вывод",
        "summary": "До раннего окна 8 часов результат не считается зрелым.",
        "next_step": "Дождаться раннего hook-check, затем обновить аналитику.",
    }


def build_quality_checks(
    summary: dict[str, Any],
    entities: list[dict[str, Any]],
    early_hook_hours: int,
    final_hours: int,
) -> list[dict[str, Any]]:
    total_spend = to_float(summary.get("spend"))
    max_hours = to_float(summary.get("max_hours"))
    checks: list[dict[str, Any]] = []

    if max_hours >= final_hours:
        checks.append(
            {
                "kind": "good",
                "label": "Время теста",
                "value": "Финальное окно",
                "note": "3-4 дня по алгоритму пройдены.",
            }
        )
    elif max_hours >= early_hook_hours:
        checks.append(
            {
                "kind": "warn",
                "label": "Время теста",
                "value": "Ранний check",
                "note": "Можно оценивать зацеп, но не все решения финальные.",
            }
        )
    else:
        checks.append(
            {
                "kind": "neutral",
                "label": "Время теста",
                "value": "Рано",
                "note": "До 8 часов выводы слабые.",
            }
        )

    if total_spend <= 0:
        checks.append(
            {
                "kind": "neutral",
                "label": "Расход",
                "value": "Нет spend",
                "note": "Meta еще не отдала расход или тест не откручивается.",
            }
        )
    else:
        top_spend = max((to_float(row.get("spend")) for row in entities), default=0)
        share = safe_div(top_spend, total_spend) * 100
        checks.append(
            {
                "kind": "danger" if share >= 70 else "warn" if share >= 55 else "good",
                "label": "Распределение",
                "value": f"{share:.0f}% у лидера spend",
                "note": "Сильный перекос означает, что часть креативов могла не получить шанс.",
            }
        )

    enough_rows = sum(1 for row in entities if to_float(row.get("impressions")) >= 300)
    coverage = safe_div(enough_rows, len(entities)) * 100 if entities else 0
    checks.append(
        {
            "kind": "good" if coverage >= 70 else "warn" if coverage >= 35 else "danger",
            "label": "Покрытие",
            "value": f"{coverage:.0f}% с 300+ impressions",
            "note": "300+ impressions достаточно для первичной оценки CTR/hook.",
        }
    )

    conversions = to_float(summary.get("conversions"))
    checks.append(
        {
            "kind": "good" if conversions >= 3 else "warn" if conversions >= 1 else "danger",
            "label": "Конверсии",
            "value": f"{conversions:.0f}",
            "note": "Чем меньше конверсий, тем осторожнее перенос в боевую кампанию.",
        }
    )
    return checks


def build_results_analytics(
    format_key: str,
    target_cpa: float,
    test_days: int,
    metrics: list[dict[str, Any]],
    test_created_at: str | None = None,
) -> dict[str, Any]:
    config = get_format_config(format_key)
    budgets = budget_defaults(format_key, target_cpa)
    final_hours = 24 * (test_days or config.default_test_days)
    latest = latest_entity_metrics(metrics)
    normalized = [normalize_for_analytics(row, target_cpa, test_created_at) for row in latest]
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
            "max_hours": round(max((to_float(row.get("hours_since_start")) for row in normalized), default=0), 1),
            "early_hook_hours": config.early_hook_hours,
            "final_hours": final_hours,
            "test_progress_pct": round(
                clamp(safe_div(max((to_float(row.get("hours_since_start")) for row in normalized), default=0), final_hours) * 100, 0, 100),
                1,
            )
            if final_hours
            else 0.0,
            "adset_daily_budget": budgets.adset_daily_budget,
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
        diagnostics = entity_diagnostics(
            metric,
            status,
            target_cpa,
            config.early_hook_hours,
            final_hours,
        )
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
                **diagnostics,
            }
        )

    entity_rows = sorted(entity_rows, key=lambda row: (-row["score"], row["cpa"] or 999999, -row["conversions"]))
    for index, row in enumerate(entity_rows, start=1):
        row["rank"] = index

    decision_mix = []
    for key, label in (
        ("winner", "Победители"),
        ("turn_off", "Точно выключить"),
        ("no_hook", "Нет зацепа"),
        ("watch", "Наблюдать"),
    ):
        rows = [row for row in entity_rows if row["status"] == key]
        decision_mix.append({"key": key, "label": label, "count": len(rows), **aggregate_metrics(rows)})

    verdict = build_verdict(summary, entity_rows, config.early_hook_hours, final_hours)
    quality_checks = build_quality_checks(summary, entity_rows, config.early_hook_hours, final_hours)
    best_creative = entity_rows[0] if entity_rows else None
    summary.update(
        {
            "best_creative": best_creative["name"] if best_creative else "",
            "best_creative_score": best_creative["score"] if best_creative else 0,
            "best_creative_status": best_creative["status"] if best_creative else "",
            "significance_kind": verdict["kind"],
            "significance_label": verdict["title"],
        }
    )

    return {
        "summary": summary,
        "rule_context": {
            "early_hook_hours": config.early_hook_hours,
            "final_hours": final_hours,
            "final_window_label": config.final_window_label,
            "target_cpa": round(target_cpa, 2),
            "test_days": test_days or config.default_test_days,
            "adset_daily_budget": budgets.adset_daily_budget,
            "battle_weekly_minimum": budgets.weekly_battle_minimum,
            "battle_daily_minimum": budgets.daily_battle_minimum,
            "battle_practical_floor": budgets.practical_battle_floor,
        },
        "verdict": verdict,
        "quality_checks": quality_checks,
        "decision_mix": decision_mix,
        "groups": sorted(group_rows, key=lambda row: (-row["spend"], row["cpa"] or 999999)),
        "entities": entity_rows,
        "leaderboard": entity_rows[:10],
        "top_winners": [row for row in entity_rows if row["status"] == "winner"][:5],
        "top_spend": sorted(entity_rows, key=lambda row: -row["spend"])[:5],
    }
