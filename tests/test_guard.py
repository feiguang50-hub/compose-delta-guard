"""Public CLI and storage identity regression cases. No Docker daemon required."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from pathlib import Path

from compose_delta_guard.__main__ import main
from compose_delta_guard.diff import compare
from compose_delta_guard.model import validate

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SECRET = "PRIVATE_CANARY_834"
MOUNT = {"type": "volume", "source": "db", "target": "/data"}


def stack():
    return {
        "name": "alpha",
        "services": {"web": {"image": "app", "volumes": [MOUNT.copy()]}},
        "volumes": {"db": {}},
    }


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class Snapshots(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a = Path(tmp.name) / "before.yaml"
        self.b = Path(tmp.name) / "after.json"
        self.a.write_text("name: alpha\nservices:\n  web: {image: app}\n", encoding="utf8")
        self.b.write_text(
            '{"name":"alpha","services":{"web":{"image":"app"}}}', encoding="utf8"
        )

    def test_same_model_cross_format(self):
        code, out, err = cli(self.a, self.b, "-f", "json", "--fail-on", "change")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["status"], "unchanged")

    def test_different_thresholds(self):
        self.b.write_text(
            '{"name":"alpha","services":{"web":{"image":"app:2"}}}', encoding="utf8"
        )
        for mode, expected in (("never", 0), ("attention", 0), ("change", 1)):
            code, out, _ = cli(self.a, self.b, "--fail-on", mode)
            self.assertEqual(code, expected)
            self.assertIn("image.changed", out)

    def test_omitted_env_not_equal_to_literal(self):
        self.a.write_text("services: {web: {environment: {K: null}}}", encoding="utf8")
        self.b.write_text('{"services":{"web":{"environment":{"K":"null"}}}}', encoding="utf8")
        self.assertIn("environment.changed", cli(self.a, self.b)[1])

    def test_reject_unrendered_or_invalid_config_without_echo(self):
        for raw in (
            "services: {a: {image: a}, a: {image: b}}",
            "services: {web: {ports: ['123:80']}}",
            "services: {web: {volumes: ['./data:/data']}}",
            "services: {web: {ports: [{target: 88888}]}}",
            "services: {web: {ports: [{target: 80, host_ip: invalid}]}}",
            "services: {web: {environment: ['x=abc']}}",
            "services: {web: {volumes: [{type: volume, source: db, target: /data}]}}",
            "services: {web: {volumes: [{type: tmpfs, target: /a}, {type: tmpfs, target: /a}]}}",
            "services: {web: &x {}, worker: *x}",
            "services: {web: [",
            "services: []",
            "services: {}",
        ):
            with self.subTest(raw=raw):
                self.b.write_text("name: " + SECRET + "\n" + raw, encoding="utf8")
                code, out, err = cli(self.a, self.b)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("after", err)
                self.assertNotIn(SECRET, err)

    def test_reports_are_redacted_by_default(self):
        new = stack()
        web = new["services"]["web"]
        web.update(
            image=SECRET, command=[SECRET], environment={SECRET: SECRET}, labels={"x": SECRET}
        )
        web["volumes"] = [{"type": "bind", "source": "/" + SECRET, "target": "/to/" + SECRET}]
        web["ports"] = [{"host_ip": "192.0.2.44", "target": 443, "published": "9443"}]
        new["name"] = SECRET
        self.b.write_text(json.dumps(new), encoding="utf8")
        for fmt in ["json", "text", "markdown"]:
            rc, out, err = cli(self.a, self.b, "-f", fmt)
            self.assertEqual(rc, 0)
            self.assertIn("9443", out)
            self.assertNotIn(SECRET, out + err)
            self.assertNotIn("192.0.2.44", out + err)
        self.assertIn("/" + SECRET, cli(self.a, self.b, "--show-storage")[1])
        with self.assertRaises(SystemExit) as exc:
            cli(self.a, self.b, "-f", "markdown", "--show-storage")
        self.assertEqual(exc.exception.code, 2)

    def test_examples_as_installed_module(self):
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "compose_delta_guard",
                str(EXAMPLES / "before.yaml"),
                str(EXAMPLES / "after.json"),
                "-f",
                "json",
                "--fail-on",
                "attention",
            ],
            capture_output=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertNotIn(b"demo-only", proc.stdout)
        report = json.loads(proc.stdout)
        self.assertEqual(report["attention"], 3)
        self.assertEqual(len(report["findings"]), 7)


class Identity(unittest.TestCase):
    def setUp(self):
        self.a = stack()
        self.b = deepcopy(self.a)
        self.web = self.b["services"]["web"]

    def codes(self):
        return [item["code"] for item in compare(validate(self.a), validate(self.b))]

    def test_project_rename_changes_implicit_volume(self):
        self.b["name"] = "beta"
        self.assertIn("mount.replaced", self.codes())
        d = compare(self.a, self.b, True)
        self.assertIn("alpha_db", str(d))
        self.assertIn("beta_db", str(d))

    def test_external_and_explicit_names_survive_project_rename(self):
        for spec in [{"external": "true"}, {"name": "static"}]:
            self.a["volumes"]["db"] = self.b["volumes"]["db"] = spec
            self.b["name"] = "beta"
            self.assertEqual(self.codes(), ["project.name"])

    def test_same_physical_volume_different_alias(self):
        self.web["volumes"][0]["source"] = "new"
        self.b["volumes"] = {"new": {"name": "alpha_db"}}
        self.assertEqual(self.codes(), ["project.volumes"])

    def test_volume_driver_settings(self):
        self.b["volumes"]["db"]["driver_opts"] = {"device": SECRET}
        self.assertIn("mount.settings", self.codes())
        self.assertNotIn(SECRET, str(compare(self.a, self.b, True)))

    def test_service_renamed_and_mount_moved(self):
        self.b["services"]["new"] = self.b["services"].pop("web")
        self.web["volumes"][0]["target"] = "/moved"
        self.assertIn("service.removed", self.codes())
        self.assertIn("still referenced by 1", str(compare(self.a, self.b)))

    def test_no_remaining_references(self):
        self.web["volumes"] = []
        self.assertEqual(self.codes(), ["mount.removed"])
        self.assertIn("No new service", str(compare(self.a, self.b)))

    def test_bind_root_changed(self):
        for doc, root in [(self.a, "/photos"), (self.b, "/moved")]:
            doc["services"]["web"]["volumes"] = [
                {"type": "bind", "source": root, "target": "/media"}
            ]
        self.assertEqual(self.codes(), ["mount.replaced"])

    def test_mount_and_port_order(self):
        original = self.a["services"]["web"]
        original["volumes"].append({"type": "tmpfs", "target": "/cache"})
        original["ports"] = [
            {"target": "80", "published": "8080"},
            {"target": "80", "published": "8081"},
        ]
        self.web["volumes"] = list(reversed(original["volumes"]))
        self.web["ports"] = list(reversed(original["ports"]))
        self.assertEqual(self.codes(), [])

    def test_ipv6_loopback_to_wildcard(self):
        self.a["services"]["web"]["ports"] = [
            {"target": "53", "protocol": "udp", "host_ip": "::1"}
        ]
        self.web["ports"] = [{"target": "53", "protocol": "udp", "host_ip": "::"}]
        self.assertEqual(self.codes(), ["port.added", "port.removed"])
        self.assertEqual(compare(self.a, self.b)[0]["level"], "attention")

    def test_new_service_does_not_hide_publication(self):
        self.b["services"]["cache"] = {"ports": [{"target": "80", "published": "9010-9020"}]}
        self.assertIn("port.added", self.codes())

    def test_removing_service_also_reports_missing_binding(self):
        self.a["services"]["cache"] = {"ports": [{"target": "80", "published": "8080"}]}
        self.assertEqual(self.codes(), ["service.removed", "port.removed"])


if __name__ == "__main__":
    unittest.main()
