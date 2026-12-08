from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tools.build_release22 import (DELIVERY_CHECK, FIELD_TEMPLATES, OFFLINE_CHECK, PACKAGE_NAME,
                                   PREFIX, VERSION, field_template, validate_inputs)
from field_observation import handle_post
from server import App

APP = Path(__file__).resolve().parents[1]


class ReleasePreflight(unittest.TestCase):
    def setUp(self):
        container = TemporaryDirectory()
        self.addCleanup(container.cleanup)
        self.path = Path(container.name)
        self.names = {"verify_v22.py", OFFLINE_CHECK, "web/brief.js", "field_observation.py",
                      "web/inspection23.js", "data/remote23/summary.json", "data/remote23/phenology/study.json"}
        self.write(OFFLINE_CHECK, {"version": VERSION, "passed": True})
        scenes = [{"date": (date(2024, 4, 1) + timedelta(days=i)).isoformat()} for i in range(90)]
        self.optical = {"version": VERSION, "scenes": scenes}
        self.write("data/remote23/summary.json", self.optical)

    def write(self, filename, contents):
        path = self.path / filename
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(json.dumps(contents), encoding="utf8")

    def test_canonical_release_and_review_first_templates(self):
        self.assertEqual(PACKAGE_NAME, "矿绿先锋2.2-Windows-x64.zip")
        self.assertEqual(DELIVERY_CHECK, "2.2交付核验.json")
        self.assertEqual(PREFIX, "矿绿先锋2.2/")
        self.assertNotIn("engineering_events.csv", FIELD_TEMPLATES)
        self.assertIn("field_surveys.csv", FIELD_TEMPLATES)
        validate_inputs(self.path, self.names)

    def test_an_older_or_failed_offline_report_cannot_authorize_build(self):
        for report in ({"version": "2.2.0", "passed": True}, {"version": VERSION, "passed": False}):
            self.write(OFFLINE_CHECK, report)
            with self.assertRaisesRegex(ValueError, "离线验收"):
                validate_inputs(self.path, self.names)

    def test_templates_retain_spatial_and_field_evidence_fields(self):
        source = self.path / "plots.csv"
        historic = "plot_id,planned_start,geometry_ref,stage,responsible_role,source_ref\nP-1,2024-06-01,feature-1,start,lead,note-1\n"
        source.write_text(historic, encoding="utf8")
        lines = field_template(source).decode("utf8").splitlines()
        self.assertEqual(lines[0], "plot_id,parent_plot_id,boundary_version,geometry_ref,crs,source_ref")
        self.assertEqual(lines[1], "P-1,,,feature-1,,note-1")
        self.assertEqual(source.read_text(encoding="utf8"), historic)
        source = self.path / "field_surveys.csv"
        source.write_text("survey_id,green_cover_fraction,task_id,planted_batch_id\nQ1,0.35,T1,P1\n", encoding="utf8")
        filtered = field_template(source).decode("utf8")
        self.assertNotIn("task_id", filtered)
        self.assertNotIn("planted_batch_id", filtered)
        self.assertIn("0.35", filtered)

    def test_cached_evidence_must_match_the_current_revision_and_unique_date_inventory(self):
        self.write("data/remote23/summary.json", {**self.optical, "version": "2.2.0"})
        with self.assertRaisesRegex(ValueError, "版本或时相"):
            validate_inputs(self.path, self.names)
        self.optical["scenes"][0] = self.optical["scenes"][1]
        self.write("data/remote23/summary.json", self.optical)
        with self.assertRaisesRegex(ValueError, "重复"):
            validate_inputs(self.path, self.names)

    def test_attachment_cli_limits_registration_to_field_observation_sources(self):
        state = self.path / "state"
        image = self.path / "orthophoto.tif"
        image.write_bytes(b"II*\0test-orthophoto")
        app = App(APP, state)
        source = {"id": "field-cli-smoke", "title": "现场正射影像", "issuer": "验证调查组", "date": "2025-07-11",
                  "document_version": "初版", "locator": "现场目录第1行", "scope": "监测范围"}
        handle_post(app, "sources", source)

        def cli(*args):
            return subprocess.run([sys.executable, "-B", "-X", "utf8", str(APP / "engineering_attachments.py"),
                                   str(image), "--state", str(state), *args],
                                  cwd=APP, capture_output=True, encoding="utf8", timeout=30)

        rejected = cli("--register-source", "eia-2024")
        self.assertNotEqual(rejected.returncode, 0)
        accepted = cli("--register-source", source["id"])
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        attachment = json.loads(accepted.stdout)["attachment"]
        self.assertEqual(attachment["delivery"], "external_file")
        self.assertNotIn("path", attachment)
        verified = cli("--verify-source", source["id"], "--attachment-id", attachment["attachment_id"],
                       "--version", str(attachment["version"]))
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(json.loads(verified.stdout)["status"], "verified")


if __name__ == "__main__":
    unittest.main()
