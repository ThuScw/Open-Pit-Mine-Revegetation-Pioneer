"""Report observed revegetation with its spatial, temporal and field evidence."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from importlib import import_module
from pathlib import Path
import json
import math

from version import VERSION


class RouteNotFound(Exception):
    pass


@dataclass(frozen=True)
class ReportDocument:
    content: bytes
    content_type: str


MODULES = {"remote": "remote23", "inspection": "inspection23"}

DISPLAY = {"snap": "SNAP FCOVER", "ndvi": "固定端点法", "terrain_ndvi": "地形修正端点法（试验）",
           "tree": "乔木", "shrub": "灌木", "herb": "草本"}


def display_name(value):
    return DISPLAY.get(value, value)


def route_professional(app, method, path, params):
    domain, _, action = path.removeprefix("/api/pro/").partition("/")
    if domain == "inspection" and action.partition("/")[0] in {"tasks", "effort"}:
        raise RouteNotFound("评估接口不存在")
    if domain == "report" and method == "GET":
        if action in ("summary", "document", "preview"):
            dossier = build_dossier(app, params, allow_period_fallback=action == "preview" and params.get("fallback_period") == "1")
            if action == "document":
                return ReportDocument(document(dossier).encode("utf-8"), "text/html; charset=utf-8")
            if action == "preview":
                optical = dossier["optical"] or {}
                support = dossier["unit_inspection"] or dossier["inspection_period"] or {}
                return {**{k: dossier[k] for k in ("settings", "zones", "units", "periods", "before", "after", "scope")},
                        "snap": optical.get("methods", {}).get("snap"),
                        "change_pp": dossier["thresholds"]["change_pp"],
                        "spectral": {key: support.get(key) for key in
                                     ("observed_ha", "increase_candidate_ha", "decrease_candidate_ha")},
                        "map_patches": [{"category": f["properties"]["category"], "geometry": f["geometry"]}
                                        for f in dossier["patches"]],
                        "cover_pair_id": optical.get("id"),
                        "inspection_period_id": (dossier["inspection_period"] or {}).get("period_id"),
                        "html": document(dossier)}
            return dossier
    if domain == "field":
        from engineering23 import handle_field_get, handle_field_post
        handler = handle_field_get if method == "GET" else handle_field_post
        return handler(app, action or "summary", params)
    if domain not in MODULES:
        raise RouteNotFound("评估接口不存在")
    module = import_module(MODULES[domain])
    handler = module.handle_get if method == "GET" else module.handle_post
    return handler(app, action or "summary", params)


def source_zones(app):
    path = app.root / "data/xilutian21/design_zones.geojson"
    return json.loads(path.read_text(encoding="utf8"))["features"]


def choices(remote_rows, periods):
    """Join only identical single acquisitions. A seasonal composite has its own support."""
    choices_by_id = {}
    periods_by_dates = {(p["before_date"], p["after_date"]): p for p in periods}
    matched = set()
    for r in remote_rows:
        before, after = r["before_dates"], r["after_dates"]
        p = periods_by_dates.get((before[0], after[0])) if len(before) == len(after) == 1 else None
        key = "opt-" + r["id"]
        choices_by_id[key] = (before, after, r, p)
        if p:
            matched.add(p["period_id"])
    for p in periods:
        if p["period_id"] not in matched:
            choices_by_id["obs-" + p["period_id"]] = ([p["before_date"]], [p["after_date"]], None, p)
    return choices_by_id


def build_dossier(app, params, *, allow_period_fallback=False):
    zones = source_zones(app)
    zone_id = params.get("zone_id", "west-28-5")
    feature = next((f for f in zones if f["properties"]["id"] == zone_id), None)
    if feature is None:
        raise ValueError("该矿区没有这个参考分区")
    scope = {"zone_id": zone_id}
    field = route_professional(app, "GET", "/api/pro/field/summary", scope)
    units = [u for u in field["units"] if u["zone_id"] == zone_id and u.get("geometry")]
    unit_id = params.get("unit_id")
    unit = None
    if unit_id:
        unit = next((u for u in units if u["id"] == unit_id), None)
        if unit is None:
            raise ValueError("请选择该分区内有空间边界的监测单元")
        scope["unit_id"] = unit_id
        field = route_professional(app, "GET", "/api/pro/field/summary", scope)
    optical = route_professional(app, "GET", "/api/pro/remote/summary", scope)
    inspections = route_professional(app, "GET", "/api/pro/inspection/summary", scope)
    remote_zone = next((z for z in optical["zones"] if z["id"] == (unit_id or zone_id)), {})
    index = route_professional(app, "GET", "/api/pro/inspection/pairs", scope)
    by_id = {p["period_id"]: p for p in index["pairs"]}
    by_id.update((p["period_id"], p) for p in inspections["periods"] if p["zone_id"] == zone_id)
    lookup = choices(remote_zone.get("comparisons", []), list(by_id.values()))
    covered_dates = {s["date"] for s in optical["scenes"]} if remote_zone.get("scope_ha") else set()
    def has_cover(first, last):
        return len(first) == len(last) == 1 and first[0] in covered_dates and last[0] in covered_dates
    if unit and unit.get("geometry_stage") != "as_built":
        lookup = {k:(first,last,r,None) for k,(first,last,r,p) in lookup.items() if r or has_cover(first,last)}
    default = "opt-summer_2021_2025" if "opt-summer_2021_2025" in lookup else next(iter(lookup), None)
    key = params.get("period", default)
    if key is not None and key not in lookup:
        if not allow_period_fallback:
            raise ValueError("所选范围没有这个时段")
        key = default
    before, after, optical_row, period = lookup.get(key, ([], [], None, None))
    if optical_row is None and has_cover(before, after):
        optical_row = route_professional(app, "GET", "/api/pro/remote/comparison",
                                         {**scope, "pair_id": f"custom:{before[0]}:{after[0]}"})
    patch_features = []
    unit_summary = None
    if period:
        patch_params = {**scope, "period_id": period["period_id"]}
        patch_response = route_professional(app, "GET", "/api/pro/inspection/patches", patch_params)
        patch_features = patch_response["features"]
        period = patch_response["period"]
        unit_summary = patch_response.get("unit_summary")
    zone = feature["properties"]
    # Field evidence belongs to its actual sampling date and surveyed footprint.
    interval = sorted(before + after)
    observations = [r for r in field["observations"]
                    if r.get("zone_id") == zone_id and (not unit_id or r.get("unit_id") == unit_id)
                    and (not interval or interval[0] <= r["date"] <= interval[-1])]
    checks = [r for r in inspections["reviews"] if period and r.get("period_id") == period["period_id"]
              and r.get("zone_id") == zone_id and (not unit_id or
              (r.get("unit_id") == unit_id and unit_summary and
               (r.get("unit_binding") or {}).get("geometry_version") == unit_summary["geometry_version"]))]
    validation = remote_zone.get("validation")
    selected_dates = before + after
    if validation and validation.get("comparison_dates") != selected_dates:
        runs = route_professional(app, "GET", "/api/pro/remote/validation", scope)["runs"]
        validation = next((v for v in runs if v.get("comparison_dates") == selected_dates), None)
    support_dates = set(optical_row.get("footprint_dates",[]) if optical_row else []) | set(selected_dates)
    class_checks = []
    if not unit_id and set(d[:4] for d in selected_dates).intersection({"2021","2025"}):
        study = route_professional(app,"GET","/api/pro/remote/phenology",{})
        for year in sorted({d[:4] for d in selected_dates}):
            annual = study["transfer"].get(year,{}).get(zone_id)
            if annual:
                class_checks.append({"year":year, "model_year":study["model"]["training_year"],
                                     "comparison":annual["methods"]["multi"]["paired_three_class"]})
    report = {
        "version": VERSION, "issued": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        "mode": "demo" if app.state.name in {"state_demo", "state_presentation"} else "work",
        "settings": {"zone_id": zone_id, "unit_id": unit_id, "period": key},
        "zones": [{"id": f["properties"]["id"], "name": f["properties"]["name"]} for f in zones],
        "units": [{"id": u["id"], "name": u.get("name", u["id"])} for u in units if u.get("geometry")],
        "periods": [{"id": k, "before": v[0], "after": v[1], "label": v[2].get("label") if v[2] else "",
                     "cover": v[2] is not None or has_cover(v[0],v[1]), "patches": v[3] is not None} for k, v in lookup.items()],
        "scope": {"name": unit.get("name", unit_id) if unit else zone["name"], "zone": zone["name"],
                  "design_ha": zone["area_ha"], "reference_ha": zone["geometry_area_ha"], "core_ha": zone["core_area_ha"],
                  "eligible": zone["eligible"],
                  "boundary_stage": unit.get("geometry_stage") if unit else "figure_reference",
                  "boundary_source": unit.get("source_id") if unit else "eia-2024",
                  "geometry": unit["geometry"] if unit else feature["geometry"],
                  "core_geometry": None if unit else zone.get("analysis_geometry")},
        "before": before, "after": after, "field_observations": observations,
        "validation": validation, "annual_class_checks": class_checks,
        "optical": optical_row, "reference": optical.get("reference"), "thresholds": optical["thresholds"],
        "scene_evidence": [r for r in optical["scenes"] if r["date"] in support_dates],
        "persistence": remote_zone.get("persistence") if key == "opt-summer_2021_2025" else None,
        "inspection_period": period, "unit_inspection": unit_summary, "patches": patch_features, "checks": checks,
        "inspection_statistics": [s for s in inspections["statistics"]
                                  if period and s.get("period_id") == period["period_id"] and not unit_id],
    }
    ids = {"eia-2024", report["scope"]["boundary_source"]}
    for observation in observations:
        ids.update(observation.get(key) for key in ("source_id", "plot_source_id", "cohort_source_id"))
    report["sources"] = [s for s in field["sources"] if s["id"] in ids]
    return report


def txt(value):
    return escape(str(value), quote=True) if value is not None else "—"


def number(value, precision=2):
    return f"{value:,.{precision}f}" if isinstance(value, (int, float)) and math.isfinite(value) else "—"


def table(headers, rows, empty):
    headers_html = "".join(f"<th scope='col'>{txt(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{txt(cell)}</td>" for cell in row) + "</tr>" for row in rows)
    if not body:
        body = f"<tr><td colspan='{len(headers)}'>{txt(empty)}</td></tr>"
    return f"<div class='table-wrap'><table><thead><tr>{headers_html}</tr></thead><tbody>{body}</tbody></table></div>"


def polygon_rings(g):
    if not g:
        return []
    if g["type"] == "Polygon":
        return [g["coordinates"]]
    if g["type"] == "MultiPolygon":
        return g["coordinates"]
    return []


def map_svg(report):
    scope = report["scope"]
    features = [("boundary", scope["name"], scope["geometry"]), ("core", "遥感分析核心", scope["core_geometry"])]
    for f in report["patches"]:
        props = f["properties"]
        features.append((props["category"], props.get("patch_id") or props["category"], f["geometry"]))
    location = [xy for polygon in polygon_rings(scope["geometry"]) for ring in polygon for xy in ring]
    if not location:
        return "<p>该范围缺少可绘制的边界。</p>"
    west, east = min(p[0] for p in location), max(p[0] for p in location)
    south, north = min(p[1] for p in location), max(p[1] for p in location)
    metres_lon = 111320 * math.cos(math.radians((south + north) / 2))
    width, height = (east - west) * metres_lon, (north - south) * 111132
    scale = min(640 / max(width, 1), 290 / max(height, 1))
    def path(poly):
        parts = []
        for ring in poly:
            points = [f"{350+(p[0]-(east+west)/2)*metres_lon*scale:.1f},{164-(p[1]-(south+north)/2)*111132*scale:.1f}" for p in ring]
            if points:
                parts.append("M" + "L".join(points) + "Z")
        return "".join(parts)
    fills = {"boundary": "#f1eee6", "core": "#d7e5dc", "increase": "#16794e", "decrease": "#b45437", "unsupported": "url(#hatch)"}
    parts = ["<svg role='img' aria-label='所选范围内的候选斑块与观测支持' viewBox='0 0 700 332'><defs><pattern id='hatch' width='5' height='5' patternUnits='userSpaceOnUse'><path d='M0 5L5 0' stroke='#79848e' stroke-width='1.2'/></pattern></defs>"]
    for kind, label, geo in features:
        for poly in polygon_rings(geo):
            stroke = "#405648" if kind == "boundary" else "none"
            parts.append(f"<path d='{path(poly)}' fill='{fills.get(kind, '#94a3a9')}' stroke='{stroke}' fill-rule='evenodd'><title>{txt(label)}</title></path>")
    bar = max(x for x in [0.1, 0.5, 1, 5, 10, 25, 50, 100, 250, 500, 1000] if x * scale <= 120) if scale <= 1200 else 0.01
    parts.append(f"<path d='M20 311h{bar*scale:.2f}' stroke='#23362b' stroke-width='3'/><text x='20' y='302'>约 {bar:g} m</text><text x='660' y='23'>↑ 北</text></svg>")
    return "".join(parts)


def document(report):
    s = report["scope"]
    dates = "、".join(report["before"]) + " 至 " + "、".join(report["after"]) if report["before"] else "无可配对观测"
    mode = "演示工作区" if report["mode"] == "demo" else "正式工作区"
    style = (Path(__file__).parent / "web/brief.css").read_text(encoding="utf8")
    parts = ["<!doctype html><html lang='zh-CN'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
             f"<title>抚顺西露天矿绿化修复评估 · {txt(s['name'])}</title><style>{style}</style><body><article class='brief-paper'>",
             "<header><p class='brief-authority'>抚顺西露天矿 · 绿化修复监测</p>",
             f"<h1>{txt(s['name'])}评估简报</h1><p>{txt(dates)}　｜　{mode}　｜　生成于 {txt(report['issued'])}</p></header>",
             f"<p>本次评价对象属于{txt(s['zone'])}。环评载明的分区面积 {number(s['design_ha'],4)} 公顷，配准图上面积 {number(s['reference_ha'])} 公顷。"]
    if s["eligible"]:
        parts.append(f"分区内缩分析核心 {number(s['core_ha'])} 公顷。")
    else:
        parts.append("分区边界的位置误差影响可用范围，该区仅作定位。")
    if report["settings"]["unit_id"]:
        parts.append(f"本简报在上述分区内按监测单元 {txt(s['name'])} 的存档边界取数，来源编号 {txt(s['boundary_source'])}。")
    parts.append("统计面积以各分析实际覆盖的地面为准。</p>")
    row = report["optical"]
    snap = (row.get("methods", {}).get("snap") or {}) if row else {}
    if snap.get("delta") and snap.get("common_ha"):
        delta = snap["delta"]
        parts.append(f"<section><h2>本期复绿判断</h2><p>在两期均可观测的 {number(snap['common_ha'])} 公顷上，"
                     f"SNAP 估测绿色植被覆盖度的平均变化为 {number(delta['mean'])} 个百分点，"
                     f"像元变化中位数为 {number(delta['p50'])} 个百分点。"
                     f"以 ±{number(report['thresholds']['change_pp'],0)} 个百分点为阈值，"
                     f"覆盖增加 {number(snap.get('gain_ha'))} 公顷，减少 {number(snap.get('loss_ha'))} 公顷。</p></section>")
    sample_period = "列出基期至评估期内的样方。" if report["before"] else "本范围缺少卫星配对，以下按样方各自的调查日期列示。"
    parts.append(f"<section><h2>现场植被观测</h2><p>{sample_period}实测盖度和株数适用于记录的日期、层次与有效调查面积。"
                 "仅在有初始名册的跟踪调查中估算成活率，未知个体分别按全部死亡和全部存活计算比例下界、上界。</p>")
    parts.append(table(["样方 / 日期", "样方用途 / 位置", "层次 / 物种", "有效调查面积 m²", "调查株数", "活 / 死 / 未知", "明确跟踪个体的成活率 %",
                        "计入未知个体的区间 %", "活株/公顷", "实测盖度 %", "来源"],
        ((f"{r['plot_id']} / {r['date']}", {"comparator":"外部参照", "outside_reference":"参考图示外（见定位说明）", "inside_reference":"矿区样方 · 图示内",
           "unassigned":"未定分区"}.get(r.get("zone_relation"), "参照样方" if r.get("role") == "reference" else "归档矿区样方"), f"{display_name(r.get('layer')) or '—'} / {r.get('species') or '—'}",
          number(r.get('effective_area_m2')), r.get('sampled_count'),
          ' / '.join(str(r[k]) if r.get(k) is not None else '—' for k in ('alive_count','dead_count','unknown_count')),
          number(r.get('survival_known_pct')), f"{number(r.get('survival_lower_pct'))}–{number(r.get('survival_upper_pct'))}",
          number(r.get('alive_density_per_ha')), number(r.get('cover_pct')), r.get('source_id'))
         for r in report["field_observations"]), "本范围和时段无已登记的现场样方。苗木成活及群落建植缺少现场证据。"))
    parts.append("</section><section><h2>植被类别对照</h2>")
    if not report["annual_class_checks"]:
        parts.append("<p>所选范围和时段无对应的年度地类对照。</p>")
    for item in report["annual_class_checks"]:
        c = item["comparison"]
        if not c["pairs"]:
            continue
        parts.append(f"<p>{txt(item['year'])} 年宽类别核验（{txt(item['model_year'])} 年训练）。"
                     f"多季分类与 Landsat 年度地类在 {txt(c['pairs'])} 个三法共同可比较的 30 m 像元上对照，分项如下。</p>")
        parts.append(table(["年度类别","参考像元","模型判入","正确判入 / 参考","查全率 %"],
                     ((v["class"],v["reference_n"],v["prediction_n"],f"{c['matrix'][i][i]} / {v['reference_n']}",
                       number(v['recall']*100) if v['recall'] is not None else "—")
                      for i,v in enumerate(c['classes'])),""))
        if any(v["reference_n"] and v["recall"]==0 for v in c["classes"]):
            parts.append("<p>该区该年至少一个有参考样本的类别全部漏检。按此图判定目标群落或计量树木面积缺乏支持。</p>")
    parts.append("</section><section><h2>覆盖变化及观测范围</h2>")
    if row:
        threshold = report["thresholds"]["change_pp"]
        parts.append(f"<p>{txt(row.get('label',''))}。10 m SNAP 共同支持 {number(row['common_ha'])} 公顷，缺测 {number(row['missing_ha'])} 公顷。分位数取自逐像元差值，单位为百分点。增加与减少采用 ±{number(threshold,0)} 个百分点的描述阈值。面积按水平投影、像元中心落入范围计量。</p>")
        footprint = row.get("footprint_dates") or []
        if footprint:
            parts.append(f"<p>用于限制共同范围的过境日期　{txt('、'.join(footprint))}</p>")
        parts.append(table(["方法","有效 ha","前期均值 %","后期均值 %","变化均值","P10","中位数","P90","增加 ha","减少 ha","稳定 ha"],
            ((display_name(k),number(m["common_ha"]),number(m["before"]["mean"]),number(m["after"]["mean"]),number(m["delta"]["mean"]),
              number(m["delta"]["p10"]),number(m["delta"]["p50"]),number(m["delta"]["p90"]),
              number(m.get("gain_ha")),number(m.get("loss_ha")),number(m.get("stable_ha")))
             for k,m in row["methods"].items() if m and m.get("delta")), "两期共同有效像元不足。"))
    else:
        parts.append("<p>该范围和日期组合没有已发布的 10 m 共同像元覆盖度对照。</p>")
    if report["persistence"]:
        gain = report["persistence"]["gain"]
        parts.append(f"<p>以盛夏增加至少 {number(report['thresholds']['change_pp'],0)} 个百分点的 "
                     f"{number(gain['summer_candidate_ha'])} 公顷为起点，春、夏、秋三季均可观测 "
                     f"{number(gain['three_season_observed_ha'])} 公顷，三季均同向 "
                     f"{number(gain['all_three_retained_ha'])} 公顷。保持率 {number(gain['all_three_retention_pct'])}%，"
                     f"另有 {number(gain['three_season_unknown_ha'])} 公顷缺少三季共同观测。</p>")
    validation = report["validation"]
    if validation:
        parts.append(f"<p>所选空间范围最近一次独立参考核验：{txt('、'.join(validation['matched_dates']))}，匹配样本 {txt(validation['matched_samples'])} 条。</p>")
        parts.append(table(["方法","分层","匹配数","偏差 pp","MAE pp","RMSE pp"],
                    ((display_name(k),s['stratum'],s.get('n'),number(s.get('bias_pp')),number(s.get('mae_pp')),number(s.get('rmse_pp')))
                     for k,groups in validation['cover_errors'].items() for s in groups if s['stratum']=='全部'),
                    "无可报告的独立误差。"))
    else:
        parts.append("<p>本范围尚无已归档的同期独立盖度样本，无法估计当地 MAE、RMSE 或偏差。</p>")
    parts.append("</section><section><h2>分区变化图及核查记录</h2>")
    parts.append(map_svg(report))
    p = report["inspection_period"]
    if p:
        parts.append("<p class='brief-legend'><i class='key-gain'></i>增强候选　<i class='key-loss'></i>减弱候选　<i class='key-missing'></i>观测不足　<i class='key-core'></i>分析核心　<i class='key-edge'></i>边界</p>")
        support = report["unit_inspection"] if report["settings"]["unit_id"] else p
        if support:
            parts.append(f"<p>20 m 光谱变化规则。所选范围共同有效 {number(support['observed_ha'])} 公顷，核心内未获支持 {number(support['unsupported_ha'])} 公顷，增强候选 {number(support['increase_candidate_ha'])} 公顷，减弱候选 {number(support['decrease_candidate_ha'])} 公顷。图中候选表示光谱变化。可用现场观察区分冠层改变、地表裸露或观测条件差异。</p>")
            if "out_of_support_ha" in support:
                parts.append(f"<p>小班另有 {number(support['out_of_support_ha'])} 公顷位于该分析核心以外。</p>")
    else:
        parts.append("<p>本图显示边界。该组合没有同范围、同一对过境的 20 m 候选图。</p>")
    parts.append(table(["复核记录","斑块 / 版本","状态","最近记录"], ((r["id"],f"{r.get('patch_id') or '—'} / {r.get('version_id') or '—'}",
        r.get("status_label") or display_name(r.get("status")),r.get("updated") or r.get("created") or r.get("created_at")) for r in report["checks"]),
        "该范围及日期对没有关联核查记录。"))
    parts.append("</section><section><h2>证据与复核</h2>")
    if p:
        parts.append(f"<p>20 m 起止场景　{txt(p.get('before_scene_id'))}　／　{txt(p.get('after_scene_id'))}</p>")
    if report["scene_evidence"]:
        parts.append(table(["10 m 过境（UTC）","Sentinel-2 原产品标识","盖度栅格 SHA-256"],
                           ((r["acquired_utc"],r["item_id"],r["raster_sha256"]) for r in report["scene_evidence"]), ""))
    stats = report["inspection_statistics"]
    if p and not stats:
        parts.append("<p>所选范围与日期对没有完成的双向概率抽查，查准率、查全率和漏报面积均待核。</p>")
    for stat in stats:
        estimates = stat.get("estimates") or {}
        if stat.get("status") == "historical_protocol":
            parts.append(f"<p>抽查批次 {txt(stat['campaign_id'])} 使用历史调查口径，未纳入本期错漏估计。</p>")
            continue
        parts.append(f"<p>抽查批次 {txt(stat['campaign_id'])}，投入 {number(stat['person_hours'])} 人时。")
        for label,key in (("查准率","precision"),("查全率","recall")):
            estimate = (estimates.get(key) or {}).get("estimate")
            if estimate is not None:
                parts.append(f"加权{label} {number(estimate*100)}%。")
        missed = estimates.get("missed_change_ha") or {}
        if missed.get("estimate") is not None:
            parts.append(f"估计漏检减弱面积 {number(missed['estimate'])} 公顷。")
            if missed.get("ci95"):
                low, high = missed["ci95"]
                parts.append(f"95% 区间 {number(low)} 至 {number(high)} 公顷。")
        if not estimates:
            parts.append("本批次有效样本不足，未估计错漏。")
        parts.append("</p>")
    for source in report["sources"]:
        url = source.get("url") or ""
        label = txt(source.get("title") or source.get("name") or source["id"])
        if url.startswith(("https://","http://")):
            label = f"<a href='{txt(url)}'>{label}</a>"
        parts.append(f"<p>{txt(source['id'])}　{label}　{txt(source.get('locator'))}</p>")
        for attachment in source.get("attachments", []):
            if not attachment.get("sha256"):
                parts.append("<p>已登记公开来源和定位页。该版本的原文件指纹尚未核实。</p>")
                continue
            location = {"bundled":"随包公开原件","external":"外部原件指纹","external_file":"本地外存文件指纹","workspace":"工作区归档原件"}.get(attachment.get("delivery"),"原件指纹")
            parts.append(f"<p>{location}　{txt(attachment['filename'])}　附件版本 {txt(attachment['version'])}，"
                         f"文件版本 {txt(attachment.get('document_version'))}，{txt(attachment['byte_size'])} 字节　SHA-256 {txt(attachment['sha256'])}</p>")
    parts.append(f"<p>版本 {txt(report['version'])}。同一颗卫星的两种覆盖估计用于比较方法差异。独立盖度误差须有同期参考，巡查漏报率须有候选以外范围的抽查。</p>")
    parts.append("</section></article></body></html>")
    return "".join(parts)
