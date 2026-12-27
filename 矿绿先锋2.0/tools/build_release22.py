"""Build the portable West Open Pit evaluation release from verified public evidence."""
from hashlib import file_digest, sha256
import csv
from io import StringIO
import json
from pathlib import Path
from runpy import run_path
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED

APP = Path(__file__).resolve().parents[1]
REPO = APP.parent
OUTPUT = REPO / "交付"
MANIFEST = "文件校验清单.sha256"
PREFIX = "矿绿先锋2.2/"
PACKAGE_NAME = "矿绿先锋2.2-Windows-x64.zip"
DELIVERY_CHECK = "2.2交付核验.json"
OFFLINE_CHECK = "验证记录/2.2离线验收.json"
VERSION = run_path(str(APP / "version.py"))["VERSION"]
DATA = ("data/engineering23", "data/inspection23", "data/remote23")
PUBLIC_DOCUMENTS = ("20261207-2.1植被卫星方法与选型.md", "20261207-露天矿绿化修复检测与评估案例对照.md",
                    "20261208-矿绿先锋2.1四项评估能力缺口诊断.md")
FIELD_TEMPLATES = ("plots.csv", "plots.geojson", "field_surveys.csv", "labels.csv",
                   "sampling_log.csv", "proposed_config.json")
FIELD_TEMPLATE_COLUMNS = {
    "plots.csv": ("plot_id", "parent_plot_id", "boundary_version", "geometry_ref", "crs", "source_ref"),
    "field_surveys.csv": ("survey_id", "plot_id", "boundary_version", "quadrat_id", "observed_at",
                          "recorded_at", "longitude", "latitude", "crs", "position_accuracy_m",
                          "quadrat_area_m2", "green_cover_fraction", "bare_soil_fraction", "litter_fraction",
                          "alive_count", "unknown_count", "photo_ref", "photo_sha256", "observer", "missing_reason"),
}
FIELD_TEMPLATE_GUIDE = """# 历史观测模板使用说明

这些表保留研究使用的空间边界、样方观测、证据标签和抽样记录格式，便于交换原始观测。应用内录入以“现场植被观测”和“斑块复核”页面提供的模板为准。

- plots.csv 的 geometry_ref 对应 plots.geojson 的 Feature ID，用于标明监测边界及来源。
- field_surveys.csv 每行是一条调查观察。旧研究模板盖度为 0–1 比例，应用内观测导入使用 0–100%。
- labels.csv 记录实测事实与判读标签，sampling_log.csv 保留抽样及非零抽中概率。
- 日期用 ISO 格式，经纬度记录为 WGS84 经度、纬度。原始图件及转换记录分别保留。
"""


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream,"sha256").hexdigest()


def git(*args):
    return subprocess.check_output(["git","-c",f"safe.directory={REPO.as_posix()}",*args], cwd=REPO)


def shipped_files():
    names = {Path(p).relative_to(APP.name).as_posix() for p in
             git("ls-files","-z","--",APP.name).decode("utf8").split("\0") if p}
    # Product code, tests and release documentation live in known directories. Local operator
    # records, cache files and imported case material outside the public products stay private.
    patterns = ("*.py","tools/*.py","tests/test_*.py","web/*.css","web/*.js","docs/2.2*",
                "复算与审核.md","data/coverage/*.json","data/coverage/*.csv","data/coverage/*.tif",
                "data/coverage/briefs/*.json","data/xilutian21/worldcover2020.tif",
                "验证矿绿先锋2.2.cmd","验证记录/2.2离线验收.json")
    for pattern in patterns:
        names.update(p.relative_to(APP).as_posix() for p in APP.glob(pattern) if p.is_file())
    for folder in DATA:
        names.update(p.relative_to(APP).as_posix() for p in (APP/folder).rglob("*")
                     if p.is_file() and not set(p.parts).intersection({"__pycache__", ".cache"}) and ".part" not in p.suffixes)
    names.discard(MANIFEST)
    names.discard("data/engineering23/README.md")
    return names


def field_template(path):
    columns = FIELD_TEMPLATE_COLUMNS.get(path.name)
    if not columns:
        return path.read_bytes()
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        output = StringIO(newline="")
        writer = csv.DictWriter(output, columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(reader)
    return output.getvalue().encode("utf-8")


def validate_inputs(root, names):
    for required in ("verify_v22.py", OFFLINE_CHECK, "web/brief.js", "field_observation.py",
                     "web/inspection23.js", "data/remote23/summary.json", "data/remote23/phenology/study.json"):
        if required not in names:
            raise ValueError(f"缺少已验证的交付成果 {required}")
    offline = json.loads((root / OFFLINE_CHECK).read_text(encoding="utf8"))
    if offline.get("version") != VERSION or offline.get("passed") is not True:
        raise ValueError(f"当前发布 {VERSION} 须有对应版本的离线验收结果")
    optical = json.loads((root / "data/remote23/summary.json").read_text(encoding="utf8"))
    if optical.get("version") != VERSION or len(optical.get("scenes", [])) != 90:
        raise ValueError("盖度归档的版本或时相清单与交付不一致")
    if len({scene["date"] for scene in optical["scenes"]}) != 90:
        raise ValueError("盖度归档的过境日期有重复")


def build():
    names = shipped_files()
    validate_inputs(APP, names)
    extras = {}
    for name in PUBLIC_DOCUMENTS:
        doc = (REPO / "研究资料" / name).read_text(encoding="utf8")
        doc = doc.replace("../矿绿先锋2.0/docs/","").replace("../矿绿先锋2.0/","../")
        doc = doc.replace("../参考资料/", "")
        extras["docs/"+name] = doc.encode("utf8")
    for name in FIELD_TEMPLATES:
        path = REPO / "研究资料/现场采集模板" / name
        extras["docs/现场采集模板/" + name] = field_template(path)
    extras["docs/现场采集模板/填写说明.md"] = FIELD_TEMPLATE_GUIDE.encode("utf8")
    pdf = REPO / "参考资料/抚顺矿坑生态修复工程-环境影响报告表.pdf"
    extras["docs/"+pdf.name] = pdf.read_bytes()
    for name in list(names):
        if name.split("/",1)[0] in {"state","state_demo","state_presentation"}:
            # Ship exactly the published seed state, regardless of local database activity.
            extras[name] = git("show","v2.1.0:"+APP.name+"/"+name)
            names.remove(name)
    sums = {name: digest(APP/name) for name in sorted(names)}
    sums.update((name, sha256(value).hexdigest()) for name,value in extras.items())
    manifest = "".join(f"{sums[name]}  {name}\n" for name in sorted(sums)).encode("utf8")
    extras[MANIFEST] = manifest
    OUTPUT.mkdir(exist_ok=True)
    package = OUTPUT / PACKAGE_NAME
    temp = package.with_suffix(".part")
    with ZipFile(temp, "w", ZIP_DEFLATED, compresslevel=4) as zipped:
        for name in sorted(names):
            zipped.write(APP/name, PREFIX+name)
        for name, content in sorted(extras.items()):
            zipped.writestr(PREFIX+name, content)
    with ZipFile(temp) as zipped:
        for name, expected in sums.items():
            with zipped.open(PREFIX + name) as entry:
                if file_digest(entry, "sha256").hexdigest() != expected:
                    raise ValueError(f"打包期间输入发生变化：{name}，请从已完成的工作区重新构建")
        if zipped.read(PREFIX + MANIFEST) != manifest:
            raise ValueError("压缩包文件清单不一致")
    temp.replace(package)
    checksum = digest(package)
    package.with_suffix(".sha256").write_bytes(f"{checksum}  {package.name}\n".encode("utf8"))
    # Source-checkout manifest covers only files actually present in the checkout.
    local_names = set(names) | {n for n in extras if n.startswith(("state/","state_demo/","state_presentation/"))}
    local = "".join(f"{digest(APP/name) if name not in names else sums[name]}  {name}\n" for name in sorted(local_names))
    (APP / MANIFEST).write_bytes(local.encode("utf8"))
    print(VERSION, package.name, package.stat().st_size, checksum, len(sums), flush=True)


if __name__ == "__main__":
    build()
