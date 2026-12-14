"""Verify the portable Windows assessment release with Playwright Chromium."""
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path
from runpy import run_path
import socket
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

if __package__:
    from .build_release22 import DELIVERY_CHECK, MANIFEST, PACKAGE_NAME, PREFIX, VERSION
else:
    from build_release22 import DELIVERY_CHECK, MANIFEST, PACKAGE_NAME, PREFIX, VERSION

DELIVERY = Path(__file__).resolve().parents[2] / "交付"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream,"sha256").hexdigest()


def run(root, *args):
    binary = root / "runtime/python/python.exe"
    test = subprocess.run([str(binary), "-B", "-X", "utf8", *args], cwd=root,
                          capture_output=True, encoding="utf8", timeout=420)
    if test.returncode:
        raise RuntimeError(test.stdout + test.stderr)
    return test.stdout + test.stderr


def check_assessment_views(page):
    views = (("overview", ".cc-summary", "抚顺西露天矿"), ("assessment", ".plot-select", "恢复评价"),
             ("plots", 'button[data-action="new-plot"]', "监测地块"),
             ("greening", ".green-workbench", "绿化评估"))
    forbidden = ('[data-action="task"], [data-action="new-task"], [data-action="assign"], '
                 '[data-action="workflow"], a[href="#tasks"], [data-page="tasks"]')
    for view, selector, heading in views:
        page.locator(f'nav [data-page="{view}"]').click()
        content = page.locator("#view")
        content.get_by_role("heading", name=heading, exact=True).first.wait_for()
        content.locator(selector).first.wait_for()
        assert content.locator(forbidden).count() == 0, view
        if view == "greening":
            content.locator("#green-map-panel").wait_for()
            content.locator("#green-control-panel .plot-select").wait_for()
            content.locator("#green-metric-panel").wait_for()
        if view == "plots":
            content.locator(selector).first.click()
            form = page.locator("#form")
            form.locator('[name="geometry"]').wait_for()
            assert form.locator('[name="owner"], [name="stage"], [name="target_fvc"]').count() == 0
            page.keyboard.press("Escape")
            page.locator("#dialog").wait_for(state="hidden")
    return [view for view, _, _ in views]


def check_brief_navigation(page):
    from playwright.sync_api import expect

    brief = page.locator(".brief-controls")
    jump = page.locator('.brief-links [data-page="inspection"]')
    zone = page.locator('[data-select="zone"]')
    period = page.locator('[data-select="period"]')

    brief.locator('[name="zone_id"]').select_option("east-end")
    expect(page.locator(".brief-paper h1")).to_contain_text("东端帮")
    brief.locator('[name="period"]').select_option("opt-summer_2021_2025")
    expect(jump).to_be_enabled()
    jump.click()
    expect(zone).to_have_value("east-end")
    expect(period).to_have_value("")
    expect(page.get_by_text("当前没有对应的对照时段")).to_be_visible()

    page.go_back()
    expect(brief.locator('[name="zone_id"]')).to_have_value("east-end")
    brief.locator('[name="period"]').select_option("opt-autumn")
    expect(jump).to_be_enabled()
    jump.click()
    expect(zone).to_have_value("east-end")
    expect(period.locator("option:checked")).to_contain_text("2021-10-20—2025-10-24")
    expect(page.locator('[data-action="export"]')).to_be_visible()
    page.go_back()
    expect(brief.locator('[name="period"]')).to_have_value("opt-autumn")
    expect(brief.locator('[name="zone_id"]')).to_have_value("east-end")
    page.go_forward()
    expect(period.locator("option:checked")).to_contain_text("2021-10-20—2025-10-24")


def check_browser(root):
    from playwright.sync_api import expect, sync_playwright

    url = (root / "state/当前访问地址.txt").read_text(encoding="utf8")
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--disable-gpu"])
        page = browser.new_page(viewport={"width":1360,"height":820})
        try:
            page.set_default_timeout(60000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url)
            page.locator(".brief-paper h1").wait_for()
            title = "矿区生态修复监测评估平台"
            assert title in page.title()
            expect(page.locator(".platform-title")).to_contain_text(title)
            expect(page.locator(".platform-title small")).to_have_text("MINEGREEN INTELLIGENT OPERATIONS")
            for name, label, full_name in (("brief", "复绿简报", "矿坑复绿评估简报"),
                                           ("field", "现场观测", "现场植被观测"),
                                           ("remote", "覆盖与精度", "覆盖与精度"),
                                           ("inspection", "斑块复核", "斑块复核")):
                button = page.locator(f'nav [data-page="{name}"]')
                expect(button).to_have_text(label)
                expect(button).to_have_attribute("title", full_name)
            assert page.locator('nav [data-page="engineering"], nav [data-page="tasks"]').count() == 0
            assert page.locator('select[name="phase_id"]').count() == 0
            page.locator('select[name="zone_id"]').select_option("south-w500-e3000")
            page.wait_for_function("document.querySelector('.brief-paper h1')?.textContent.includes('南帮')")
            expect(page.locator(".brief-metrics")).to_contain_text("+7.35")
            expect(page.locator(".brief-spectral")).to_contain_text("15.39")
            expect(page.locator("[data-map-scale]")).to_contain_text("m")
            for layer in ("satellite", "analysis"):
                button = page.locator(f'.brief-layers [data-layer="{layer}"]')
                button.click()
                expect(button).to_have_attribute("aria-pressed", "true")
            page.locator("a[data-save]").wait_for()
            with page.expect_download() as download:
                page.locator("a[data-save]").click()
            file = root.parent / "export.html"
            download.value.save_as(file)
            html = file.read_text(encoding="utf8")
            assert all(s in html for s in ("15.39", "7.35", "南帮", "<svg", "现场", "证据"))
            assert all(s not in html for s in ("签认完成率", "批准工程量", "施工进度", "责任派工"))
            for name, control in (("field", "[data-field-observations]"), ("remote", '[data-r="pair"]'),
                                  ("inspection", '[data-select="date-mode"]')):
                page.locator(f'nav [data-page="{name}"]').click()
                page.locator("#view "+control).first.wait_for()
                assert "读取失败" not in page.locator("#view").inner_text()
                if name == "field":
                    page.locator('[data-field-tab="register"]').click()
                    assert page.locator('[data-field-observations]').is_visible()
                if name == "remote":
                    page.locator('[data-r="zone"]').select_option("south-w500-e3000")
                    assert "监测边界" in page.locator('[data-r="zone"]').locator("xpath=..").inner_text()
                    page.locator('[data-r="phenology"] > summary').click()
                    page.locator('[data-p="scope"]').select_option("south-w500-e3000")
                    page.locator('[data-p="transfer"]').get_by_text("604",exact=False).first.wait_for()
                if name == "inspection":
                    page.locator('[data-select="zone"]').select_option("south-w500-e3000")
                    periods = page.locator('[data-select="period"]')
                    summer = periods.locator("option").filter(has_text="2021-07-17—2025-07-11")
                    periods.select_option(summer.get_attribute("value"))
                    page.locator('[data-action="export"]').wait_for()
                    candidate = page.locator('.inspect-candidates [data-action="patch"]').last
                    key = candidate.get_attribute("data-id")
                    with page.expect_response(lambda r: "/api/pro/inspection/patch?" in r.url) as detail:
                        candidate.click()
                    assert detail.value.ok
                    history = detail.value.json()["history"]
                    expect(page.locator('[data-action="historical"]')).to_have_count(len(history))
                    active = page.locator('.inspect-active [data-action="patch"]')
                    expect(active).to_have_attribute("data-id", key)
                    expect(active).to_be_focused()
                    expect(active).to_be_in_viewport()
            assessment_views = check_assessment_views(page)
            page.locator('nav [data-page="brief"]').click()
            page.locator(".brief-paper h1").wait_for()
            check_brief_navigation(page)
            page.goto(url)
            page.locator(".brief-paper h1").wait_for()
            widths = {}
            for width in (1360,390):
                page.set_viewport_size({"width":width,"height":820})
                expect(page.locator(".brand")).to_be_visible()
                expect(page.locator(".platform-title")).to_be_visible()
                box = page.locator(".platform-title").bounding_box()
                assert abs(box["x"] + box["width"] / 2 - width / 2) < 1, box
                widths[str(width)] = page.evaluate("document.documentElement.scrollWidth")
                assert widths[str(width)] == width, widths
            assert not errors, errors
            return {"document_widths":widths, "javascript_errors":errors,
                    "pages":["矿坑复绿评估简报","现场植被观测","覆盖与精度","斑块复核"],
                    "retained_assessment_views": assessment_views,
                    "downloaded_html":"南帮 2021-07-17 至 2025-07-11 覆盖与斑块证据"}
        finally:
            browser.close()


def verify():
    package = DELIVERY / PACKAGE_NAME
    checksum = digest(package)
    assert checksum == package.with_suffix(".sha256").read_text(encoding="utf8").split()[0]
    check = {"version":VERSION,"artifact":package.name,"zip_bytes":package.stat().st_size,"sha256":checksum}
    with TemporaryDirectory(prefix="Minegreen22-release-") as temporary:
        with ZipFile(package) as archive:
            names = archive.namelist()
            assert len(names) == len(set(names)) and all(name.startswith(PREFIX) and
                    ".." not in Path(name).parts and "\\" not in name for name in names)
            archive.extractall(temporary)
        root = Path(temporary) / PREFIX.rstrip("/")
        manifest = MANIFEST
        records = [line.split("  ",1) for line in (root/manifest).read_text(encoding="utf8").splitlines()]
        assert {name for _,name in records} == {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and p.name != manifest}
        for expected,name in records:
            assert digest(root/name) == expected, name
        check["verified_extracted_files"] = len(records)
        assert run_path(str(root / "version.py"))["VERSION"] == VERSION
        offline_record = json.loads((root / "验证记录/2.2离线验收.json").read_text(encoding="utf8"))
        assert offline_record["version"] == VERSION and offline_record["passed"]
        print("文件校验通过", len(records), flush=True)
        run(root, "check_environment.py")
        run(root, "verify_v2.py")
        run(root, "verify_v21.py")
        check["legacy_checks"] = ["2.0","2.1"]
        check["offline_checks"] = json.loads(run(root,"verify_v22.py"))["checks"]
        output = run(root,"-m","unittest","discover","-s","tests")
        assert "OK" in output
        check["unittest"] = next(line.strip() for line in output.splitlines() if "Ran " in line)
        print(check["unittest"],flush=True)
        with closing(sqlite3.connect((root/"state/ecology.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
            check["factory_work_records"] = {t:db.execute("SELECT count(*) FROM "+t).fetchone()[0] for t in ("tasks","records")}
        with socket.socket() as probe:
            probe.bind(("127.0.0.1",0))
            port = probe.getsockname()[1]
        run(root,"launcher.py","--no-browser","--port",str(port))
        try:
            check["browser"] = check_browser(root)
        finally:
            run(root,"launcher.py","--stop")
        assert not (root/"state/service.json").exists()
        check["portable_launcher_start_and_stop"] = True
    check["passed"] = True
    target = DELIVERY / DELIVERY_CHECK
    temp = target.with_suffix(".part.json")
    temp.write_text(json.dumps(check,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    temp.replace(target)
    return check


if __name__ == "__main__":
    print(json.dumps(verify(),ensure_ascii=False,indent=2))
