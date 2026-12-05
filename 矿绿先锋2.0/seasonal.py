"""Seasonal greenness summaries and rolling-origin forecasts for one plot."""
import calendar
import datetime as dt
import math
from statistics import mean, median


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
              "sos": None, "eos": None, "season_length_range_days": None}
    if not supported or len(points) < 6:
        return result
    # Exploratory transition rule. Return observed brackets, never an invented day.
    floor = min(v for _, v in points)
    if peak - floor < 0.1:
        return result
    level = floor + 0.25 * (peak - floor)
    result["sos"] = crossing_window(points, level, True, peak_day)
    result["eos"] = crossing_window(points, level, False, peak_day)
    if result["sos"] and result["eos"]:
        a, b = map(dt.date.fromisoformat, result["sos"])
        c, d = map(dt.date.fromisoformat, result["eos"])
        result["season_length_range_days"] = [(c - b).days, (d - a).days]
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


def make_outlook(rows, as_of, plot=None):
    cutoff = dt.date.fromisoformat(as_of)
    plot = plot or {}
    planting = dt.date.fromisoformat(plot["start_date"]) if plot.get("start_date") else None
    series = eligible_observations(rows, cutoff, planting)
    years = {}
    for day, value in series:
        years.setdefault(day.year, []).append((day, value))
    seasons = [season_summary(year, points) for year, points in years.items()]
    peaks = {s["year"]: s["peak"] for s in seasons if s["target_supported"]
             and dt.date(s["year"], 8, 31) <= cutoff}
    forecasts, tests = [], []
    for months in (6, 12):
        signals = dict(peaks)
        if months == 6:
            signals = {year: median(v for d,v in points if d.month in (9,10))
                       for year,points in years.items() if any(d.month in (9,10) for d,_ in points)}
        target_year = cutoff.year + (cutoff >= dt.date(cutoff.year, 8, 31))
        row = forecast_at(peaks, target_year, months, signals)
        if dt.date.fromisoformat(row["origin"]) > cutoff:
            row.update(status="pending_origin", estimate=None, lower=None, upper=None,
                       historical_median=None, last_year=None)
        forecasts.append(row)
        runs = []
        for year, actual in sorted(peaks.items()):
            prediction = forecast_at(peaks, year, months, signals)
            if prediction["estimate"] is None:
                continue
            runs.append(dict(prediction, actual=actual, error=abs(prediction["estimate"] - actual)))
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
    return {"as_of": as_of, "plot_id": plot.get("id"), "forecast": forecasts, "backtests": tests,
            "phenology": seasons, "target": "6—8 月内有效观测的最高 NDVI；至少覆盖两个夏季月份",
            "method": "半年期可用上一年秋季绿度，年期可用上一年夏季峰值；至少四组年度配对时拟合一元岭回归，否则采用近两年加权基线。上下限是历史峰值范围，尚未经概率校准。",
            "phenology_rule": "按年观测振幅的 25% 估计返青和衰退区间；跨越观测间隔超过 45 天则留空。试验阈值待本地校准。",
            "vegetation": plot.get("vegetation"), "recommendations": [
                "在下一旺季复测年度峰值，结合覆盖度和现场目标核对绿化表现。"
                if any(r["estimate"] is not None for r in forecasts) else
                "可比年度不足或尚未到起报日，继续保留旺季实测，当前不判定未来是否达标。"]}
