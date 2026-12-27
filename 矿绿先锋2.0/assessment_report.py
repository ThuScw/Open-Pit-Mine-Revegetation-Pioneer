"""Report observed revegetation with its spatial, temporal and field evidence."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from importlib import import_module
from pathlib import Path
import json
import math

from version import VERSION
import narrative
import local_monitoring as sampling


class RouteNotFound(Exception):
    pass


@dataclass(frozen=True)
class ReportDocument:
    content: bytes
    content_type: str


MODULES = {"remote": "remote23", "inspection": "inspection23"}

DISPLAY = {"snap": "SNAP FCOVER", "ndvi": "固定端点法", "terrain_ndvi": "地形校正法",
           "tree": "乔木", "shrub": "灌木", "herb": "草本"}


def display_name(value):
    return DISPLAY.get(value, value)


def route_professional(app, method, path, params):
    domain, _, action = path.removeprefix("/api/pro/").partition("/")
    if domain == "report" and method == "POST" and action == "generate":
        report = build_dossier(app, params)
        return narrative.resolve(app,report,generate=True)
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
                        "local": dossier.get("local"),
                        "snap": optical.get("methods", {}).get("snap"), "narrative":dossier["narrative"],
                        "seasonal_check": dossier.get("seasonal",{}).get("snap"),
                        "change_pp": dossier["thresholds"]["change_pp"],
                        "spectral": {key: support.get(key) for key in
                                     ("observed_ha", "increase_candidate_ha", "decrease_candidate_ha")},
                        "map_patches": [{"category": f["properties"]["category"], "geometry": f["geometry"]}
                                        for f in dossier["patches"]],
                        "cover_pair_id": optical.get("id"),
                        "inspection_period_id": (dossier["inspection_period"] or {}).get("period_id"),
                        "html": document(dossier, embed_photos=False)}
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
    samples = sampling.catalogue(app.root) if not unit and not feature["properties"]["eligible"] else None
    sample = samples and samples["zones"].get(zone_id)
    local_periods = {p["id"]: p for p in sampling.usable_periods(sample)} if sample else {}
    for period_id, row in local_periods.items():
        lookup[period_id] = (sampling.days(row, "before"), sampling.days(row, "after"), None, None)
    covered_dates = {s["date"] for s in optical["scenes"]} if remote_zone.get("scope_ha") else set()
    def has_cover(first, last):
        return len(first) == len(last) == 1 and first[0] in covered_dates and last[0] in covered_dates
    if unit and unit.get("geometry_stage") != "as_built":
        lookup = {k:(first,last,r,None) for k,(first,last,r,p) in lookup.items() if r or has_cover(first,last)}
    preferred = "opt-" + optical.get("default_pair_id", "summer_2021_2025")
    default = preferred if preferred in lookup else next(iter(lookup), None)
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
                                     "experiment":study.get("experiment",{}).get("scopes",{}).get(zone_id) if year=="2025" else None,
                                     "comparison":annual["methods"]["multi"]["paired_three_class"]})
    report = {
        "version": VERSION, "issued": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        "mode": "demo" if app.state.name in {"state_demo", "state_presentation"} else "work",
        "settings": {"zone_id": zone_id, "unit_id": unit_id, "period": key},
        "zones": [{"id": f["properties"]["id"], "name": f["properties"]["name"]} for f in zones],
        "units": [{"id": u["id"], "name": u.get("name", u["id"])} for u in units if u.get("geometry")],
        "periods": [{"id": k, "before": v[0], "after": v[1], "label": v[2].get("label") if v[2] else local_periods.get(k, {}).get("label",""),
                     "cover": k in local_periods or v[2] is not None or has_cover(v[0],v[1]), "patches": v[3] is not None} for k, v in lookup.items()],
        "scope": {"name": unit.get("name", unit_id) if unit else zone["name"], "zone": zone["name"],
                  "design_ha": zone["area_ha"], "reference_ha": zone["geometry_area_ha"], "core_ha": zone["core_area_ha"],
                  "eligible": zone["eligible"],
                  "boundary_stage": unit.get("geometry_stage") if unit else "figure_reference",
                  "boundary_source": unit.get("source_id") if unit else "eia-2024",
                  "geometry": unit["geometry"] if unit else feature["geometry"],
                  "core_geometry": None if unit else zone.get("analysis_geometry")},
        "before": before, "after": after, "field_observations": observations,
        "mine_vegetation": field.get("mine_vegetation", {}),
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
    coverage=optical.get("coverage")
    if coverage:
        report["coverage"]={key:coverage[key] for key in ("start","end","sources","products","annual_counts","ledger_sha256","snap_commit")}
        if key in ("opt-summer_2021_2025","opt-summer_census","opt-summer_alternative","opt-summer_census_2026","opt-summer_2025_2026"):
            recent = key.endswith("_2026")
            census = "summer_census_2026" if recent else "summer_census"
            matched = next((c for c in remote_zone.get("comparisons",[]) if c["id"]==census),None)
            if matched:
                report["seasonal"] = {"snap":matched["methods"]["snap"],
                                      "years":{y:coverage["years"][y] for y in (("2025","2026") if recent else ("2021","2025"))}}
                if key=="opt-"+census:
                    report["scene_evidence"]=[dict(acquired_utc=r["utc"],item_id=r["id"],raster_sha256=r["raster_sha256"])
                        for y in report["seasonal"]["years"].values() for r in y["inputs"]]
    if key in local_periods:
        report["local"],report["scene_evidence"] = sampling.result(samples, zone_id, key)
    report["narrative"]=narrative.resolve(app,report)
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


def region_context(report, with_map):
    """Read the design hierarchy for display only, outside the evaluation dossier."""
    folder = Path(__file__).parent / "data"
    def load(path):
        return json.loads((folder / path).read_text(encoding="utf-8-sig"))
    sites = load("xilutian21/design_zones.geojson")["features"]
    parents = load("xilutian21/design_zones_metadata.json")["parent_areas"]
    selected = report["settings"]["zone_id"]
    active = next((p for p in parents if selected in p["child_ids"]), None)
    if not active:
        return "", ""
    names = {"west-end":"西端帮", "north":"北帮", "east":"东端帮", "south":"南帮", "service":"服务厂"}
    group = names.get(active["id"], active["name"])
    label = f"主区　{txt(group)}　 /　工程地块　{txt(report['scope']['zone'])}"
    if not with_map:
        return label, ""
    cells = load("map_geometry.json")["cells"]
    extent = [pt for f in sites for poly in polygon_rings(f["geometry"]) for ring in poly for pt in ring]
    west, south = map(min, zip(*extent))
    east, north = map(max, zip(*extent))
    ratio = math.cos(math.radians((north + south) / 2))
    scale = min(655 / ((east - west) * ratio), 235 / (north - south))
    def xy(point):
        return 350 + (point[0]-(west+east)/2)*ratio*scale, 137 - (point[1]-(north+south)/2)*scale
    def trace(geometry):
        return "".join("M" + "L".join("%.1f,%.1f" % xy(p) for p in ring) + "Z"
                       for poly in polygon_rings(geometry) for ring in poly)
    lookup = {f["properties"]["id"]: f for f in sites}
    parts = ["<figure class='zone-locator'><figcaption>工程位置 · "
             f"{len(parents)} 个主区 · {len(sites)} 个地块</figcaption>",
             "<label><input type='checkbox'> 历史观测网格</label>",
             "<svg viewBox='0 0 700 270' role='img' aria-label='工程地块位置图，深绿色为当前地块'>"]
    items = []
    markers = []
    for parent in parents:
        for zone_id in parent["child_ids"]:
            site = lookup[zone_id]
            prop = site["properties"]
            d = trace(site["geometry"])
            current = zone_id == selected
            area = prop["area_ha"]
            name = txt(prop["name"])
            num = len(items) + 1
            fill = "#11634d" if current else "#cadbd3" if prop["eligible"] else "#eed2a7"
            dash = "" if prop["eligible"] else " stroke-dasharray='4 2'"
            parts.append(f"<path d='{d}' fill='{fill}' stroke='#477563'{dash}><title>{num} · {name}</title></path>")
            # Use the drawn outlines for labels. Two centres in the design table coincide.
            ring = polygon_rings(site["geometry"])[0][0]
            x, y = map(lambda v: (min(v)+max(v))/2, zip(*(xy(p) for p in ring)))
            markers.append(f"<circle cx='{x:.1f}' cy='{y:.1f}' r='10' fill='{('#104d3b' if current else '#fff')}' stroke='#477563'/>"
                         f"<text x='{x:.1f}' y='{y+4.5:.1f}' text-anchor='middle' style='fill:{('#fff' if current else '#183e34')}'>{num}</text>")
            mark = " class='current'" if current else ""
            items.append(f"<li{mark}><b>{num}</b><span>{name}</span><span>{area:.4f} ha</span></li>")
    parts.append("<g class='locator-grids'>")
    for cell in cells:
        x, y = xy(cell["center"])
        parts.append(f"<path d='{trace(cell['geometry'])}' fill='none' stroke='#536c83' stroke-dasharray='5 4'/>"
                     f"<text x='{x:.1f}' y='{y:.1f}' text-anchor='middle' style='fill:#314f68'>{txt(cell['id'])}</text>")
    parts.append("</g>")
    parts.extend(markers)
    parts.append("<text x='655' y='25' style='fill:#34473a'>北 ↑</text></svg>")
    parts.append("<ol>" + "".join(items) + "</ol><small>设计面积 · 深绿色为所选地块，虚线轮廓为局部观测地块</small></figure>")
    return label, "".join(parts)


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
    parts = ["<svg role='img' aria-label='所选范围的变化斑块和缺测区' viewBox='0 0 700 332'><defs><pattern id='hatch' width='5' height='5' patternUnits='userSpaceOnUse'><path d='M0 5L5 0' stroke='#79848e' stroke-width='1.2'/></pattern></defs>"]
    for kind, label, geo in features:
        for poly in polygon_rings(geo):
            stroke = "#405648" if kind == "boundary" else "none"
            parts.append(f"<path d='{path(poly)}' fill='{fills.get(kind, '#94a3a9')}' stroke='{stroke}' fill-rule='evenodd'><title>{txt(label)}</title></path>")
    if report.get("local"):
        for lon, lat in report["local"]["points"]:
            x = 350 + (lon-(east+west)/2)*metres_lon*scale
            y = 164 - (lat-(south+north)/2)*111132*scale
            parts.append(f"<circle cx='{x:.2f}' cy='{y:.2f}' r='{min(3.3,scale*4):.2f}' fill='#087770'/>")
    bar = max(x for x in [0.1, 0.5, 1, 5, 10, 25, 50, 100, 250, 500, 1000] if x * scale <= 120) if scale <= 1200 else 0.01
    parts.append(f"<path d='M20 311h{bar*scale:.2f}' stroke='#23362b' stroke-width='3'/><text x='20' y='302'>约 {bar:g} m</text><text x='660' y='23'>↑ 北</text></svg>")
    return "".join(parts)


def south_classification(exp):
    from base64 import b64encode
    from south_diagnosis import screening_notes
    d=exp["diagnosis"]
    m=exp.get("balanced_model")
    key="balanced" if m else "radar"
    total=exp[key]["pairs"]
    names=[("balanced","本版三分类"),("radar","上一版雷达"),("coverage","查全优先")] if m else [("radar","雷达分类")]
    parts=["<h3>南帮 2025 年地表分类</h3>",
           f"<p>对照范围含 {total} 个 30 米像元。优先核查 {d['review']} 个位置的地表覆盖和植被高度。</p>",
           table(["分类方案","背景","低植被","树冠","未定"],
                 ([name,*exp[k]["all_predictions"][1:],exp[k]["all_predictions"][0]] for k,name in names),"")]
    if m:
        changes=d.get("transition")
        if changes:
            same=sum(row[i] for i,row in enumerate(changes))
            parts.append(f"<p>与上一版雷达分类相比，{same} 个像元分类相同，{total-same} 个像元改判为其他类别。</p>")
        control=m["control"]
        parts.append("<details><summary>南帮以外的分类表现</summary>")
        parts.append(f"<p>距南帮边界 400 米以外 · {m['control_rows']:,} 个检验像元 · 2021 年 WorldCover 地类</p>")
        parts.append(table(["方案","背景 F1","低植被 F1","树冠 F1","宏平均 F1","低植被查全率"],
            ([name,*[f"{value:.2%}" for value in (*control[k]["f1"],control[k]["macro_f1"],control[k]["recall"][1])]]
             for k,name in (("original","原特征方案"),("selected","本版三分类"),("coverage","查全优先"))),""))
        parts.append("</details>")
    parts.append("<details class='class-check'><summary>年度地类筛查</summary>")
    for label,note in d.get("notes") or screening_notes(d):
        parts.append(f"<p><strong>{txt(label)}</strong>　{txt(note)}</p>")
    parts.append("<p>同类像元数 / 参照像元数</p>")
    keys=[("radar","上一版雷达"),("sar_only","单用雷达"),("radar_mix","等权组合"),("radar_anchor","筛选树冠样本")]
    if m:
        keys=[("balanced","本版三分类"),("coverage","查全优先"),("unweighted","校准前"),*keys]
    parts.append(table(["方案","CLCD 背景","CLCD 林地","IO 草灌","IO 树木"],
        ([label,*[f"{ref[k]['matrix'][i][i]} / {ref[k]['classes'][i]['reference_n']}"
                 if ref[k]['classes'][i]['reference_n'] else '—'
                 for ref,i in ((exp,0),(exp,2),(exp["io_2025"],1),(exp["io_2025"],2))]]
         for k,label in keys),""))
    parts.append("<p>年度产品为 CLCD v1.0.5 和 Esri / Impact Observatory / Microsoft v003。"
                 "雷达采用 Sentinel-1 降轨 105，树高采用 WRI / Meta 历史冠层数据。</p></details>")
    atlas=Path(__file__).parent/"data/remote23/phenology/transfer_2025.svg"
    if atlas.is_file():
        image=b64encode(atlas.read_bytes()).decode("ascii")
        parts.append(f'<details><summary>查看各方法分类地图</summary><img class="transfer-atlas" alt="南帮同位置分类对照" src="data:image/svg+xml;base64,{image}"></details>')
    return parts


def paired_photos(report):
    """Include only the selected acquisitions, with the same extent and colour stretch."""
    from base64 import b64encode
    if len(report["before"]) != 1 or len(report["after"]) != 1:
        return ""
    root = Path(__file__).resolve().parent
    manifest = root/"data"/"truecolour.json"
    if not manifest.exists():
        return ""
    images = {r["date"]:r for r in json.loads(manifest.read_text(encoding="utf8"))["scenes"]}
    days = [report["before"][0], report["after"][0]]
    if any(d not in images for d in days) or images[days[0]]["white"] != images[days[1]]["white"]:
        return ""
    cards = []
    for day in days:
        path = root/"web"/"assets"/Path(images[day]["url"]).name
        if not path.is_file():
            return ""
        data = b64encode(path.read_bytes()).decode("ascii")
        cards.append(f"<figure style='margin:0;flex:1;min-width:0'><img style='width:100%' alt='西露天矿 {day} 真彩影像' src='data:image/png;base64,{data}'><figcaption>{day}</figcaption></figure>")
    return "<h3>西露天矿同期真彩影像 · Sentinel-2，10 米</h3><div style='display:flex;gap:8px;break-inside:avoid'>"+"".join(cards)+"</div>"


def sample_section(local):
    a = local["comparison"]
    check = a["same_day"]
    rule = local["protocol"]
    total = local["total"]
    paired = a["n"]
    delta = a["delta_pp"]
    exact = (f"只取两年同月同日的观测，{check['n']} 个像元的平均变化为 {check['delta_pp']:+.2f} 个百分点。"
             if check["usable"] else f"同月同日可配对 {check['n']} 个像元，未达到对照要求。")
    return "".join([
        f"<section><h2>{txt(local['label'])} · {txt(a['label'])}盖度对照</h2>",
        f"<p>共 {total} 个采样位置，{paired} 个通过同期筛选（{paired/total:.1%}）。"
        f"样本平均盖度从 {a['before_pct']:.2f}% 变为 {a['after_pct']:.2f}%，变化 {delta:+.2f} 个百分点。"
        f"{txt(local['sensitivity'])}</p>",
        "<h3>取样范围</h3>",
        f"<p>{txt(local['basis'])} 统计范围为配对像元。</p>",
        "<h3>位置与日期复核</h3>",
        f"<p>以 10 米为步长，在 30 米半径内检验含原位的 {a['tested']} 个位置，"
        f"{a['positions']} 个通过筛选，平均变化范围 {a['shift_min_pp']:+.2f} 至 {a['shift_max_pp']:+.2f} 个百分点。{exact}</p>",
        f"<p>同一批影像按 NDVI 固定端点法估算的盖度变化为 {a['ndvi_fvc_delta_pp']:+.2f} 个百分点。</p>",
        "<h3>同期观测日期与像元数</h3>",
        table(["基期","评估期","参与配对的像元数"], ([v["before"], v["after"], v["n"]] for v in a["pairs"]), ""),
        f"<p>Sentinel-2 L2A · SNAP FCOVER · 10 米。逐像元优先配对同月同日，最多相差 {rule['max_days']} 天，单个像元每个日期只用一次。"
        f"每个像元至少 {rule['min_pairs']} 对观测，两期分别取中位数再求样本均值。"
        f"配对像元至少 {rule['min_pixels']} 个，且占采样位置的 {rule['min_fraction']:.0%} 以上。各日期可包含同一像元。</p></section>"
    ])


def document(report, *, embed_photos=True):
    s = report["scope"]
    def date_range(days):
        if len(days) <= 2:
            return "、".join(days)
        return f"{min(days)} 至 {max(days)}（{len(days)} 个观测日）"
    dates = "　与　".join(date_range(report[k]) for k in ("before","after") if report[k]) or "分区概况"
    mode = "　｜　演示工作区" if report["mode"] == "demo" else ""
    region, locator = region_context(report, embed_photos)
    style = (Path(__file__).parent / "web/brief.css").read_text(encoding="utf8")
    parts = ["<!doctype html><html lang='zh-CN'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
             f"<title>抚顺西露天矿绿化修复评估 · {txt(s['name'])}</title><style>{style}</style><body><article class='brief-paper'>",
             "<header><p class='brief-authority'>抚顺西露天矿 · 绿化修复监测</p>",
             f"<h1>{txt(s['name'])}评估简报</h1><p class='region-path'>{region}</p><p>{txt(dates)}{mode}　｜　出具日期 {txt(report['issued'][:10])}</p></header>"]
    if report.get("local"):
        parts.append(sample_section(report["local"]))
    row = report["optical"]
    snap = (row.get("methods", {}).get("snap") or {}) if row else {}
    if snap.get("delta") and snap.get("common_ha"):
        delta = snap["delta"]
        before,after = snap.get("before",{}).get("mean"),snap.get("after",{}).get("mean")
        if before is not None and after is not None and number(before)!=number(after):
            verb = "升至" if delta["mean"] > 0 else "降至"
            change = f"平均植被盖度从 {number(before)}% {verb} {number(after)}%，变化幅度为 {number(abs(delta['mean']))} 个百分点"
        else:
            change = f"平均植被盖度变化 {number(delta['mean'])} 个百分点"
        limit = number(report['thresholds']['change_pp'],0)
        parts.append(f"<section><h2>本期复绿变化</h2><p>两期共同观测 {number(snap['common_ha'])} 公顷，{change}。"
                     f"其中，盖度增加至少 {limit} 个百分点的区域有 {number(snap.get('gain_ha'))} 公顷，"
                     f"减少至少 {limit} 个百分点的区域有 {number(snap.get('loss_ha'))} 公顷。</p></section>")
    prose=report.get("narrative") or {}
    if prose.get("status")=="ready":
        parts.append(f"<section class='brief-prose'><h2>评估解读</h2><p>{txt(prose['text'])}</p></section>")
    season=report.get("seasonal")
    if season:
        a=season["snap"]
        years=season["years"]
        start_year, end_year = sorted(years)
        parts.append("<section><h2>盛夏多景对照</h2>"
                     f"<p>7 月 1 日至 8 月 15 日，{start_year} 年和 {end_year} 年分别有 {len(years[start_year]['dates'])}、"
                     f"{len(years[end_year]['dates'])} 个有效观测日。每个位置按当年至少两次观测的盖度中位数比较。"
                     f"共同观测 {number(a['common_ha'])} 公顷，缺测 {number(a['missing_ha'])} 公顷。</p>")
        parts.append(table(["基期盖度 %","评估期盖度 %","均值变化（百分点）","增加 ha","减少 ha"],
                           [[number(v) for v in (a["before"]["mean"],a["after"]["mean"],a["delta"]["mean"],a["gain_ha"],a["loss_ha"])]],""))
        parts.append("<details><summary>盛夏影像日期</summary>")
        for y,v in years.items():
            parts.append(f"<p>{y} 年 · {txt('、'.join(v['dates']))}</p>")
        parts.append("</details></section>")
    vegetation = report.get("mine_vegetation") or {}
    if vegetation.get("names"):
        names = "、".join(vegetation["names"])
        parts.append(f"<aside class='brief-flora'><strong>矿区主要树种</strong><span>{txt(names)}</span></aside>")
    if report["field_observations"]:
        parts.append("<section>")
        parts.append("<h2>现场植被观测</h2>")
        parts.append(table(["样方 / 日期", "样方用途 / 位置", "层次 / 物种", "有效调查面积 m²", "调查株数", "活 / 死 / 未知", "已核实植株成活率 %",
                            "含未核实植株的成活率范围 %", "活株/公顷", "实测盖度 %", "来源"],
            ((f"{r['plot_id']} / {r['date']}", {"comparator":"外部参照", "outside_reference":"参考区外", "inside_reference":"矿区样方 · 图示内",
               "unassigned":"未定分区"}.get(r.get("zone_relation"), "参照样方" if r.get("role") == "reference" else "归档矿区样方"), f"{display_name(r.get('layer')) or '—'} / {r.get('species') or '—'}",
              number(r.get('effective_area_m2')), r.get('sampled_count'),
              ' / '.join(str(r[k]) if r.get(k) is not None else '—' for k in ('alive_count','dead_count','unknown_count')),
              number(r.get('survival_known_pct')), f"{number(r.get('survival_lower_pct'))}–{number(r.get('survival_upper_pct'))}",
              number(r.get('alive_density_per_ha')), number(r.get('cover_pct')), r.get('source_id'))
             for r in report["field_observations"]), "本期登记样方 0 个。"))
        parts.append("</section>")
    if any(c["comparison"]["pairs"] for c in report["annual_class_checks"]):
        parts.append("<section><h2>植被分类</h2>")
        for item in report["annual_class_checks"]:
            c = item["comparison"]
            if not c["pairs"]:
                continue
            exp = item.get("experiment") or {}
            if exp.get("radar_model"):
                parts.extend(south_classification(exp))
            else:
                parts.append(f"<details><summary>{txt(item['year'])} 年多季分类对照 · {c['pairs']} 个像元</summary>")
                parts.append(table(["年度类别","参照像元","分类像元","与参照一致","查全率 %"],
                    ((v["class"],v["reference_n"],v["prediction_n"],c['matrix'][i][i],
                      number(v['recall']*100) if v['recall'] is not None else "—")
                     for i,v in enumerate(c['classes'])),""))
                parts.append("</details>")
        parts.append("</section>")
    if not report.get("local"):
        parts.append("<section>")
    if row:
        parts.append("<h2>盖度变化与观测范围</h2>")
        threshold = report["thresholds"]["change_pp"]
        parts.append(f"<p>{txt(row.get('label','').replace('固定足迹','共同观测区').replace('盛夏全过境 · 逐像元中位数','盛夏多景合成 · 盖度中位数'))} · 两期共同观测 {number(row['common_ha'])} 公顷，"
                     f"缺测 {number(row['missing_ha'])} 公顷。像元分辨率 10 米，盖度增减阈值 ±{number(threshold,0)} 个百分点。</p>")
        footprint = row.get("footprint_dates") or []
        if footprint:
            parts.append(f"<p>影像日期　{txt('、'.join(footprint))}</p>")
        parts.append(table(["方法","有效 ha","前期均值 %","后期均值 %","变化均值 pp","P10","中位数","P90","增加 ha","减少 ha","稳定 ha"],
            ((display_name(k),number(m["common_ha"]),number(m["before"]["mean"]),number(m["after"]["mean"]),number(m["delta"]["mean"]),
              number(m["delta"]["p10"]),number(m["delta"]["p50"]),number(m["delta"]["p90"]),
              number(m.get("gain_ha")),number(m.get("loss_ha")),number(m.get("stable_ha")))
             for k,m in row["methods"].items() if m and m.get("delta")), "两期共同观测面积为 0 公顷。"))
    if report["persistence"]:
        gain = report["persistence"]["gain"]
        parts.append(f"<p>在盛夏盖度增加至少 {number(report['thresholds']['change_pp'],0)} 个百分点的 "
                     f"{number(gain['summer_candidate_ha'])} 公顷中，春、夏、秋三季都有观测的面积为 "
                     f"{number(gain['three_season_observed_ha'])} 公顷。其中，三季盖度均增加的面积为 "
                     f"{number(gain['all_three_retained_ha'])} 公顷。保持率 {number(gain['all_three_retention_pct'])}%，"
                     f"另有 {number(gain['three_season_unknown_ha'])} 公顷缺少三季共同观测。</p>")
    validation = report["validation"]
    if validation:
        parts.append(f"<p>最近一次独立核验覆盖 {txt('、'.join(validation['matched_dates']))}，匹配样本 {txt(validation['matched_samples'])} 条。</p>")
        parts.append(table(["方法","分层","匹配数","偏差 pp","MAE pp","RMSE pp"],
                    ((display_name(k),s['stratum'],s.get('n'),number(s.get('bias_pp')),number(s.get('mae_pp')),number(s.get('rmse_pp')))
                     for k,groups in validation['cover_errors'].items() for s in groups if s['stratum']=='全部'),
                    "匹配样本 0 条。"))
    if not report.get("local"):
        parts.append("</section>")
    parts.append("<section><h2>采样位置与核查记录</h2>" if report.get("local") else "<section><h2>分区变化图及核查记录</h2>")
    if embed_photos:
        parts.append(locator)
        parts.append(paired_photos(report))
    parts.append(map_svg(report))
    if report.get("local"):
        parts.append("<p class='brief-legend'>绿色圆点为两期配对像元中心，实线为工程图示边界。</p>")
    p = report["inspection_period"]
    if p:
        parts.append("<p class='brief-legend'><i class='key-gain'></i>增强候选　<i class='key-loss'></i>减弱候选　<i class='key-missing'></i>观测不足　<i class='key-core'></i>分析核心　<i class='key-edge'></i>边界</p>")
        support = report["unit_inspection"] if report["settings"]["unit_id"] else p
        if support:
            parts.append(f"<p>按 20 米影像计算，两期共同观测区 {number(support['observed_ha'])} 公顷，分析区内缺测 {number(support['unsupported_ha'])} 公顷，增强候选 {number(support['increase_candidate_ha'])} 公顷，减弱候选 {number(support['decrease_candidate_ha'])} 公顷。现场核查重点为冠层变化和裸地分布。</p>")
            if "out_of_support_ha" in support:
                parts.append(f"<p>小班另有 {number(support['out_of_support_ha'])} 公顷位于该分析核心以外。</p>")
    if report["checks"]:
        parts.append(table(["斑块编号","核查状态","最近记录"],
            ((r.get("patch_id") or "—", r.get("status_label") or display_name(r.get("status")),
              str(r.get("updated") or r.get("created") or r.get("created_at") or "—")[:10]) for r in report["checks"]), ""))
    parts.append("</section><section><h2>调查记录与数据来源</h2><details><summary>评估范围和卫星观测</summary>")
    parts.append(f"<p>环评分区面积 {number(s['design_ha'],4)} 公顷，配准后图上面积 {number(s['reference_ha'])} 公顷。")
    if s["eligible"]:
        parts.append(f"内缩后的分析区面积 {number(s['core_ha'])} 公顷。")
    if report["settings"]["unit_id"]:
        parts.append(f"本次按{txt(s['zone'])}内 {txt(s['name'])} 的边界统计。")
    parts.append("</p>")
    if report.get("coverage"):
        evidence=report["coverage"]
        parts.append(f"<p>矿区全时段台账 · {evidence['start']} 至 {evidence['end']}。有效景至少含一个矿区有效像元。S30 与 Sentinel-2 部分过境重合。</p>")
        parts.append(table(["产品","目录记录","过境","已取得","有效景数","缺失"],
            ([name,item["products"],item["passes"],item["downloaded"],item["usable"],item["missing"]]
             for name,item in evidence["sources"].items()),""))
        parts.append("<h4>历年卫星观测</h4><p>过境 / 已取得 / 有效（景）。同日多星分别计数，日序列取共同有效像元最多的一景。</p>")
        def annual_count(row,key):
            return " / ".join(str(row[key][k]) for k in ("passes","downloaded","usable"))
        parts.append(table(["年份","Sentinel-2","HLS L30","HLS S30"],
            ([year,*(annual_count(row,k) for k in ("s2","hls-l30","hls-s30"))]
             for year,row in sorted(evidence["annual_counts"].items())),""))
        parts.append("<p>盖度来自 Sentinel-2，HLS 提供绿度序列，年度地类覆盖至 2025 年。</p>")
        parts.append("<div class='table-wrap'><table><thead><tr><th>参考产品</th><th>年份或时段</th><th>版本</th></tr></thead><tbody>")
        for product in evidence["products"]:
            url = product.get("url") or ""
            title = txt(product["name"])
            if url.startswith(("https://","http://")):
                title = f"<a href='{txt(url)}'>{title}</a>"
            parts.append(f"<tr><td>{title}</td><td>{txt(product['period'])}</td><td>{txt(product['version'])}</td></tr>")
        parts.append("</tbody></table></div>")
    if report["scene_evidence"]:
        def scene_info(scene):
            platform = scene["item_id"].partition("_")[0]
            names = {"S2A":"Sentinel-2A","S2B":"Sentinel-2B","S2C":"Sentinel-2C"}
            return [scene["acquired_utc"][:19].replace("T"," "),names.get(platform,"Sentinel-2")]
        parts.append(table(["过境时间（UTC）","卫星"],map(scene_info,report["scene_evidence"]),""))
    parts.append("</details>")
    stats = report["inspection_statistics"]
    records=[f"样方记录 {len(report['field_observations'])} 条",
             f"同期独立盖度样本 {validation['matched_samples'] if validation else 0} 条",
             f"关联核查记录 {len(report['checks'])} 条"]
    if p and not report["settings"]["unit_id"]:
        records.append(f"随机抽查 {len(stats)} 批")
    parts.append(f"<p>{txt('　·　'.join(records))}</p>")
    for stat in stats:
        estimates = stat.get("estimates") or {}
        if stat.get("status") == "historical_protocol":
            parts.append(f"<p>抽查批次 {txt(stat['campaign_id'])}  · 历史调查</p>")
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
            parts.append("抽查进度 · 待录入")
        parts.append("</p>")
    if report["sources"]:
        parts.append("<details><summary>分区与调查资料</summary>")
        for source in report["sources"]:
            url = source.get("url") or ""
            label = txt(source.get("title") or source.get("name") or source["id"])
            if url.startswith(("https://","http://")):
                label = f"<a href='{txt(url)}'>{label}</a>"
            locator = source.get("locator")
            parts.append(f"<p>{label}" + (f"　{txt(locator)}" if locator else "") + "</p>")
        parts.append("</details>")
    parts.append("</section></article></body></html>")
    return "".join(parts)
