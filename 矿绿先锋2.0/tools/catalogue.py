"""Census of satellite products for West Open Pit, without a cloud or season prefilter."""
import concurrent.futures as cf
from datetime import datetime, timezone
import json
from pathlib import Path
import ssl
import sys
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import certifi

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import satellite_sources as sat

BASE = ROOT / "data/coverage"
CACHE = BASE / "cache"
START, END = "2018-01-01", "2026-12-26"
BOX = (123.838, 41.822, 123.932, 41.865)
SOURCES = ("s2", "hls-l30", "hls-s30")
# 2026-12 verification: four reprocessed granule XML objects are truncated or malformed.
# Select the complete older product of the SAME pass (bands and angles together).
BAD_XML = {"S2B_51TWG_20190703_1_L2A","S2B_51TWG_20190901_1_L2A",
           "S2B_51TWG_20191110_1_L2A","S2A_51TWG_20200203_1_L2A"}
TLS = ssl.create_default_context()
TLS.load_verify_locations(certifi.where())


def read(p):
    return p and json.loads(p.read_text(encoding="utf-8-sig"))


def save(p, data):
    p.parent.mkdir(exist_ok=True, parents=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(p)


def fetch(url):
    for attempt in range(4):
        try:
            with urlopen(Request(url, headers={"User-Agent": "Minegreen-Study/2.3"}), timeout=70, context=TLS) as r:
                return json.load(r)
        except (OSError, ValueError) as e:
            if attempt == 3:
                raise
            time.sleep(2**attempt)


def census(key):
    source, year = key
    path = CACHE / f"{source}-{year}.json"
    bbox = ",".join(map(str, BOX))
    period = [max(START, str(year)+"-01-01")+"T00:00:00Z", min(END, str(year)+"-12-31")+"T23:59:59Z"]
    if path.is_file() and "--refresh" not in sys.argv:
        from urllib.parse import unquote
        cached = read(path)
        url = unquote(cached["url"])
        if all(d in url for d in period) and bbox in url and len(cached["items"]) == cached["matched"]:
            return cached
    if source == "s2":
        url = sat.EARTH_SEARCH + "/search?" + urlencode(dict(collections=sat.S2_COLLECTION,
                bbox=bbox, datetime="/".join(period), limit=250))
        response = fetch(url)
        raw = response["features"]
        total = response["numberMatched"]
        rows = []
        for item in raw:
            product = item["properties"]["s2:product_uri"].removesuffix(".SAFE")
            row = sat._s2_scene({**item, "id": product}, item)
            row["xml"] = item["assets"]["granule_metadata"]["href"]
            rows.append(row)
    else:
        url = sat.CMR + "?" + urlencode(dict(provider="LPCLOUD", short_name="HLS"+source[4:].upper(),
                 version="2.0", bounding_box=bbox, temporal=",".join(period), page_size=500))
        response = fetch(url)
        total = response["hits"]
        rows = [sat._hls_scene(source, entry) for entry in response["items"]]
    # At this latitude one annual bin fits one page. Never accept silent truncation.
    if total != len(rows):
        raise RuntimeError(f"{source} {year}: incomplete page ({len(rows)}/{total})")
    result = dict(source=source, year=year, url=url, matched=total, items=rows,
                  retrieved=datetime.now(timezone.utc).isoformat())
    save(path, result)
    print(source, year, total, flush=True)
    return result


def pc_scene(item):
    """Supplement the 2018 gaps with original Sentinel-2 L2A SAFE COGs, baseline 02.12."""
    props, assets = item['properties'], item['assets']
    product = props['s2:product_uri'].removesuffix('.SAFE')
    raw_id = item['id']
    if (not sat.S2_ID.fullmatch(product) or product.replace('_N0212_', '_') != raw_id
            or props['s2:processing_baseline'] != '02.12' or not product[11:19].startswith('2018')
            or '_T51TWG_' not in product):
        raise ValueError('Check gain/offset and product identity: '+product)
    row = sat._s2_scene({**item, 'id':product})
    url = sat.PLANETARY+'/stac/v1/collections/sentinel-2-l2a/items/'+raw_id
    def address(name, ending):
        href = assets[name]['href']
        path = sat._checked_url(href,{sat.PC_S2_HOST}).path
        if '/'+product+'.SAFE/GRANULE/' not in path or not path.endswith(ending):
            raise ValueError('Unexpected SAFE asset '+name)
        return href
    for band in sat.S2_BANDS:
        native = 10 if band in ('B02','B03','B04','B08') else 20
        href = address(band, f'_{band}_{native}m.tif')
        row['assets'][band] = dict(href=href,scale=1 if band=='SCL' else .0001,
                    offset=0,catalog_offset=0,nodata=0,native_pixel_m=native)
    row.update(asset_item_id=raw_id,available=True,asset_catalog=url,catalog=url,
        mirror='planetary-computer',xml=address('granule-metadata','/MTD_TL.xml'),
        boa_offset_applied=False,reflectance_source='Sentinel-2 L2A N0212 SAFE COG, Microsoft Planetary Computer')
    # PC's STAC timestamp is the datatake start. Use the granule's sensing time,
    # as in Earth Search, retaining the STAC value in catalog_datetime.
    from tools.download_study import component, STORE
    from xml.etree import ElementTree
    xml=component(row,'angles')
    tile=ElementTree.parse(STORE/raw_id/xml['file'])
    stamp=tile.findtext('.//SENSING_TIME','')
    tile_id=tile.findtext('.//TILE_ID','')
    if (not stamp or stamp[:10]!=row['acquired_utc'][:10] or not tile_id.startswith(product[:3]+'_')
            or not tile_id.endswith('_T51TWG_N02.12') or xml['url']!=row['xml']):
        raise ValueError('Mismatched tile metadata: '+product)
    row['datetime']=row['acquired_utc']=sat._utc_catalog(stamp)
    return row


def supplement(page):
    """Count only additional passes. Record the independent catalogue total separately."""
    year = page['year']
    start = max(START,f'{year}-01-01')
    end = min(END,f'{year}-12-31')
    url = sat.PLANETARY+'/stac/v1/search?'+urlencode(dict(collections='sentinel-2-l2a',
        bbox=','.join(map(str,BOX)),datetime=start+'T00:00:00Z/'+end+'T23:59:59Z',limit=300,
        fields='id,properties.datetime'))
    path = CACHE/f'planetary-s2-{year}.json'
    cache = read(path) if path.exists() else {}
    if cache.get('url') != url or '--refresh' in sys.argv:
        raw = fetch(url)
        if any(a['rel']=='next' for a in raw['links']):
            raise RuntimeError('Incomplete complementary Sentinel-2 query')
        cache = dict(url=url,ids=[v['id'] for v in raw['features']],items={})
    seen = {(r['platform'],r['orbit'],r['acquired_utc'][:10]) for r in page['items']}
    extra=[]
    for name in sorted(cache['ids'], reverse=True):
        if '_T51TWG_' not in name:
            continue
        parts = name.split('_')
        identity = ('sentinel-2'+name[2].lower(),int(parts[3][1:]),datetime.strptime(parts[2][:8],'%Y%m%d').date().isoformat())
        if identity in seen:
            continue
        if name not in cache['items']:
            cache['items'][name]=fetch(sat.PLANETARY+'/stac/v1/collections/sentinel-2-l2a/items/'+name)
        row=pc_scene(cache['items'][name])
        if identity != (row['platform'],row['orbit'],row['acquired_utc'][:10]) or name!=row['asset_item_id']:
            raise ValueError('Mismatched complementary product')
        extra.append(row)
        seen.add(identity)
    save(path,cache)
    return dict(source='s2',year=year,url=url,matched=len(extra),items=extra,
                provider='Microsoft Planetary Computer',raw_matched=len(cache['ids']),
                selection='Only additional platform / relative orbit / UTC date keys',ids=cache['ids'])


def build():
    with cf.ThreadPoolExecutor(7) as pool:
        pages = list(pool.map(census, [(source, year) for year in range(2018,2027) for source in SOURCES]))
        pages += list(pool.map(supplement,[p for p in pages if p["source"]=="s2"]))
    old = {x["item_id"] for x in read(ROOT/"data/xilutian21/fcover/comparison.json")["observations"]}
    old.update(read(p)["item_id"] for p in (ROOT/"data/remote23/extra").glob("*.json"))
    records = []
    for source in SOURCES:
        rows = [r for page in pages if page["source"] == source for r in page["items"]]
        passes = {}
        for r in rows:
            # Reprocessed SAFE names can disagree by an hour even for identical tile sensing times.
            k = (r["platform"], r["orbit"], r["acquired_utc"][:10]) if source=="s2" else r["overpass_key"]
            passes.setdefault(k, []).append(r)
        for key, choices in sorted(passes.items()):
            # Preserve the input edition of archived experiments. Prefer a full set of bands, then newest processing.
            row = max(choices, key=lambda x: (x["id"] in old, x.get("asset_item_id") not in BAD_XML,
                      x.get("tile") == "51TWG", len(x["assets"]), x["id"].split("_N")[-1]))
            records.append({**row, "alternate_products": [x["id"] for x in choices if x is not row]})
        print(source, len(rows), len(passes), flush=True)
    save(BASE/"catalogue.json",dict(start=START, end=END, bbox=BOX,
            queries=[{k:v for k,v in p.items() if k!="items"} for p in pages], passes=records))


if __name__ == "__main__":
    build()
