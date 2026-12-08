"""Seasonal greenness summaries and rolling-origin forecasts for one plot."""
import calendar
import datetime as dt
import math
from statistics import mean, median

from product_availability import available_date

MIN_SOS_REFERENCE_YEARS = 3
SOS_CALENDAR_YEAR = 2000


def shift_months(day, months):
    index = day.year * 12 + day.month - 1 + months
    year, month0 = divmod(index, 12)
    month = month0 + 1
    return dt.date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def eligible_observations(rows, cutoff, planting=None):
    by_day = {}
    for row in rows:
        value = row.get("ndvi")
        if value is None or not math.isfinite(value):
            continue
        day = dt.date.fromisoformat(row["date"])
        if day > cutoff or (planting and day < planting):
            continue
        by_day.setdefault(day, []).append(value)
    # Only the seasonal series gives each observed day one vote.
    return sorted((day, median(values)) for day, values in by_day.items())


def crossing_window(points, level, ascending, peak_day):
    for (first, before), (last, after) in zip(points, points[1:]):
        if (last - first).days > 45:
            continue
        rising = last <= peak_day and before < level <= after
        falling = first >= peak_day and before >= level > after
        if (rising if ascending else falling):
            return [first.isoformat(), last.isoformat()]
    return None


def season_summary(year, points):
    summer = [(d, v) for d, v in points if 6 <= d.month <= 8]
    supported = len({d.month for d, _ in summer}) >= 2
    peak_day, peak = max(summer, key=lambda p: p[1]) if summer else (None, None)
    result = {"year": year, "observed_days": len(points), "peak": peak,
              "peak_date": peak_day.isoformat() if peak_day else None,
              "target_supported": supported, "summer_days": len(summer),
              "sos": None, "sos_reason": None, "eos": None, "season_length_range_days": None}
    if not supported or len(points) < 6:
        result["sos_reason"] = "返青估计需至少 6 个有效观测日，并覆盖 6–8 月中的至少两个月。"
        return result
    # Restrict the SOS reference floor to spring observations before the summer peak.
    # Autumn senescence must not set a different SOS threshold for completed years.
    spring = [value for day, value in points if 3 <= day.month <= 5 and day < peak_day]
    if not spring:
        result["sos_reason"] = "旺季峰值前缺少 3–5 月的有效观测，无法估计返青起点。"
    elif peak - min(spring) < 0.1:
        result["sos_reason"] = "春季至旺季的 NDVI 振幅小于 0.10，无法区分返青信号。"
    else:
        spring_floor = min(spring)
        result["sos"] = crossing_window(points, spring_floor + 0.25 * (peak - spring_floor), True, peak_day)
        if not result["sos"]:
            result["sos_reason"] = "缺少间隔不超过 45 天、跨越返青阈值的一对有效观测。"
    floor = min(v for _, v in points)
    if peak - floor < 0.1:
        return result
    level = floor + 0.25 * (peak - floor)
    result["eos"] = crossing_window(points, level, False, peak_day)
    if result["sos"] and result["eos"]:
        a, b = map(dt.date.fromisoformat, result["sos"])
        c, d = map(dt.date.fromisoformat, result["eos"])
        result["season_length_range_days"] = [(c - b).days, (d - a).days]
    return result


def compare_greenup(seasons, current_year):
    current = next((season for season in seasons if season["year"] == current_year), None)
    historical = [season for season in seasons if season["year"] < current_year and season["sos"]]
    reference_years = [season["year"] for season in historical]
    result = {"status": "insufficient_current", "year": current_year, "scale": "地块级 NDVI",
              "current_sos": current["sos"] if current else None,
              "reference_years": reference_years, "minimum_reference_years": MIN_SOS_REFERENCE_YEARS,
              "reference_sos_md": None, "delay_days": None, "review_window": None,
              "reason": current["sos_reason"] if current else "评价年度暂无质量合格的地块 NDVI 观测。"}

    def calendar_day(day):
        return dt.date.fromisoformat(day).replace(year=SOS_CALENDAR_YEAR)

    if historical:
        ref_first = min(calendar_day(season["sos"][0]) for season in historical)
        ref_last = max(calendar_day(season["sos"][1]) for season in historical)
        result["reference_sos_md"] = [ref_first.strftime("%m-%d"), ref_last.strftime("%m-%d")]
    if result["current_sos"] is None:
        return result
    if len(historical) < MIN_SOS_REFERENCE_YEARS:
        result.update(status="insufficient_history", reason=(
            f"同一地块有 {len(historical)} 个历史年度具备可用返青区间，比较至少需要 {MIN_SOS_REFERENCE_YEARS} 个年度。"))
        return result

    first, last = map(calendar_day, result["current_sos"])
    low, high = (first - ref_last).days, (last - ref_first).days
    result["delay_days"] = [low, high]
    if low > 0:
        advance = (current_year + 1 - SOS_CALENDAR_YEAR) * 12
        review = [shift_months(day, advance).isoformat() for day in (ref_first, last)]
        result.update(status="delayed", reason="当期返青区间整体晚于同一地块历年可比区间。",
                      review_window=review)
    elif high < 0:
        result.update(status="earlier", reason="当期返青区间整体早于同一地块历年可比区间。")
    else:
        result.update(status="overlap", reason="当期区间与历史区间相交，返青偏晚尚无法确认。")
    return result


def forecast_at(peaks, target_year, months, previous_season_signals=None):
    target = dt.date(target_year, 8, 31)
    origin = shift_months(target, -months)
    history = [(year, peak) for year, peak in sorted(peaks.items())
               if dt.date(year, 8, 31) <= origin and year < target_year]
    row = {"months": months, "origin": origin.isoformat(), "target_date": target.isoformat(),
           "target_year": target_year, "training_years": [year for year, _ in history],
           "estimate": None, "lower": None, "upper": None, "historical_median": None,
           "last_year": None, "status": "insufficient", "interval_kind": "历史年度峰值范围",
           "model": "近两年加权的历史旺季峰值", "signal_pairs": 0}
    if len(history) < 2:
        return row
    values = [value for _, value in history]
    baseline = median(values)
    # Recent seasons weigh twice as much as older seasons; no learned local weights.
    weights = [2 if year >= target_year - 2 else 1 for year, _ in history]
    row.update(estimate=sum(v * w for v, w in zip(values, weights)) / sum(weights),
               historical_median=baseline, last_year=peaks.get(target_year - 1)
               if history[-1][0] == target_year - 1 else None,
               lower=min(values), upper=max(values), status="exploratory")
    # A half-year release can also see the preceding autumn, while a one-year
    # release can only see the preceding summer. Fit strictly on completed years.
    signals = previous_season_signals or {}
    pairs = [(signals[year-1], value) for year, value in history if year-1 in signals]
    row["signal_pairs"] = len(pairs)
    if len(pairs) >= 4 and target_year-1 in signals:
        xbar = mean(x for x, _ in pairs)
        ybar = mean(y for _, y in pairs)
        variance = sum((x-xbar)**2 for x, _ in pairs)
        if variance > .0001:
            slope = sum((x-xbar)*(y-ybar) for x,y in pairs) / (variance + .01)
            estimate = ybar + slope * (signals[target_year-1] - xbar)
            row.update(estimate=max(-1., min(1., estimate)), model="单变量岭回归（上一季绿度）")
    return row


def _seasons(rows, cutoff, planting):
    years = {}
    for day, value in eligible_observations(rows, cutoff, planting):
        years.setdefault(day.year, []).append((day, value))
    seasons = [season_summary(year, points) for year, points in years.items()]
    peaks = {s["year"]: s["peak"] for s in seasons if s["target_supported"]
             and dt.date(s["year"], 8, 31) <= cutoff}
    return years, seasons, peaks


def _predict_at_origin(rows, cutoff, target_year, months, planting, require_availability):
    origin = min(shift_months(dt.date(target_year, 8, 31), -months), cutoff)
    at_origin = []
    for row in rows:
        if 'available_at' not in row and not require_availability:
            at_origin.append(row)
            continue
        available = available_date(row)
        if available is not None and available <= origin:
            at_origin.append(row)
    years, _, peaks = _seasons(at_origin, origin, planting)
    signals = peaks if months == 12 else {
        year: median(value for day, value in points if day.month in (9, 10))
        for year, points in years.items() if any(day.month in (9, 10) for day, _ in points)
    }
    return forecast_at(peaks, target_year, months, signals)


def make_outlook(rows, as_of, plot=None, *, require_availability=False):
    cutoff = dt.date.fromisoformat(as_of)
    plot = plot or {}
    onset = plot.get("established_on") if "established_on" in plot else plot.get("start_date")
    planting = dt.date.fromisoformat(onset) if onset else None
    rows = list(rows)
    _, seasons, retrospective_peaks = _seasons(rows, cutoff, planting)
    target_year = cutoff.year + (cutoff >= dt.date(cutoff.year, 8, 31))
    forecasts, tests = [], []
    for months in (6, 12):
        row = _predict_at_origin(rows, cutoff, target_year, months, planting, require_availability)
        if dt.date.fromisoformat(row["origin"]) > cutoff:
            row.update(status="pending_origin", estimate=None, lower=None, upper=None,
                       historical_median=None, last_year=None)
        forecasts.append(row)
        runs = []
        for year, actual in sorted(retrospective_peaks.items()):
            prediction = _predict_at_origin(rows, cutoff, year, months, planting, require_availability)
            if prediction["estimate"] is None:
                continue
            runs.append(dict(prediction, actual=actual, actual_basis="retrospective_observation",
                             error=abs(prediction["estimate"] - actual)))
        n = len(runs)
        persistence = [abs(r["last_year"] - r["actual"]) for r in runs if r["last_year"] is not None]
        tests.append({"months": months, "n": n,
                      "mae": mean(r["error"] for r in runs) if n else None,
                      "baseline_mae": mean(abs(r["historical_median"] - r["actual"]) for r in runs) if n else None,
                      "last_year_mae": mean(persistence) if persistence else None,
                      "last_year_n": len(persistence),
                      "coverage": mean(r["lower"] <= r["actual"] <= r["upper"] for r in runs) if n else None,
                      "width": mean(r["upper"] - r["lower"] for r in runs) if n else None,
                      "years": [r["target_year"] for r in runs], "runs": runs})
    greenup = compare_greenup(seasons, cutoff.year)
    recommendations = ["在下一旺季复测年度峰值，结合覆盖度和现场目标核对绿化表现。"
                       if any(r["estimate"] is not None for r in forecasts) else
                       "可比年度不足或尚未到起报日，继续保留旺季实测，当前不判定未来是否达标。"]
    if greenup["review_window"]:
        start, end = greenup["review_window"]
        recommendations.append(f"在 {start} 至 {end} 沿用同一地块边界和卫星序列补采，结合现场萌芽和养护记录复评返青偏晚信号。")
    return {"as_of": as_of, "plot_id": plot.get("id"), "forecast": forecasts, "backtests": tests,
            "phenology": seasons, "greenup_comparison": greenup,
            "availability_rule": ("每次起报按北京时间当日截止，训练只用届时已采集且有可得时刻的产品版本。"
                                  "仅保存 SAFE 生产实例时，以该时刻作为可得性下界，历史目录发布时间仍待核对。"
                                  "目标验证值和物候摘要可使用事后取得的回溯观测。" if require_availability else
                                  "提供可得时刻时按起报日筛选；未提供可得性字段的历史接口输入按采集日处理。"),
            "target": "6—8 月内有效观测的最高 NDVI；至少覆盖两个夏季月份",
            "method": "半年期可用上一年秋季绿度，年期可用上一年夏季峰值；至少四组年度配对时拟合一元岭回归，否则采用近两年加权基线。上下限是历史峰值范围，尚未经概率校准。",
            "phenology_rule": "返青阈值为春季最低 NDVI 加上至旺季峰值振幅的 25%。衰退沿用全年振幅阈值。"
                              "跨越观测间隔至多 45 天，试验阈值待本地校准。",
            "vegetation": plot.get("vegetation"), "recommendations": recommendations}
