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

from compose_delta_guard.__main__ import main, render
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

    def test_pipe_either_snapshot_as_json_or_yaml(self):
        for before, after, data in [
            ("-", self.b, self.a.read_bytes()),
            (self.a, "-", self.b.read_bytes()),
            (self.a, "-", b"{name: alpha, services: {web: {image: app}}}"),
        ]:
            with self.subTest(before=before, after=after):
                p = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "compose_delta_guard",
                        str(before),
                        str(after),
                        "--fail-on",
                        "change",
                        "-f",
                        "json",
                    ],
                    input=data,
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual((p.returncode, p.stderr), (0, b""))
                self.assertEqual(json.loads(p.stdout)["findings"], [])
        with self.assertRaises(SystemExit) as exc:
            cli("-", "-")
        self.assertEqual(exc.exception.code, 2)

    def test_private_volume_diff_and_port_transition(self):
        _, output, _ = cli("--demo", "--show-storage")
        self.assertIn('at "/var/lib/library"', output)
        self.assertIn('-   volume [1]  "archive_catalog"', output)
        self.assertIn('+   volume [2]  "archive-next_catalog"', output)
        self.assertIn("loopback -> wildcard", output)
        self.assertIn("Remaining direct mounts of old source: 0", output)
        self.assertNotIn("demo-only", output)
        report = json.loads(cli("--demo", "--show-storage", "-f", "json")[1])
        delta = next(row["storage"] for row in report["findings"] if "storage" in row)
        self.assertEqual(delta["remaining_mounts"], 0)
        self.assertEqual(delta["target"], "/var/lib/library")
        for fmt in ("text", "markdown", "json"):
            _, public, _ = cli("--demo", "-f", fmt)
            for private in ("archive_catalog", "archive-next_catalog", "/var/lib/library"):
                self.assertNotIn(private, public)

    def test_demo_matches_the_diff_in_both_readmes(self):
        output = cli("--demo", "--show-storage")[1]
        for name in ("README.md", "README.zh-CN.md"):
            doc = (EXAMPLES.parent / name).read_text("utf-8")
            snippet = doc.split("```diff\n")[1].split("```")[0]
            self.assertIn(snippet, output)

    def test_version_works_without_snapshots(self):
        with self.assertRaises(SystemExit) as exit_call:
            with redirect_stdout(io.StringIO()) as output:
                main(["--version"])
        self.assertEqual(exit_call.exception.code, 0)
        self.assertRegex(output.getvalue(), r"^compose-delta-guard \d+\.\d+\.\d+\n$")

    def test_access_change_is_visible_with_and_without_source_change(self):
        old = stack()
        old["services"]["web"]["volumes"][0]["read_only"] = True
        self.a.write_text(json.dumps(old), encoding="utf8")
        for replacement in (False, True):
            new = stack()
            if replacement:
                new["volumes"]["db"]["name"] = SECRET
            self.b.write_text(json.dumps(new), encoding="utf8")
            for fmt in ("text", "markdown", "json"):
                code, public, err = cli(self.a, self.b, "--fail-on", "attention", "-f", fmt)
                self.assertEqual((code, err), (1, ""))
                self.assertIn("read-only -> read-write", public)
                self.assertNotIn(SECRET, public)
                self.assertNotIn("/data", public)
            for fmt in ("text", "json"):
                private = cli(self.a, self.b, "--show-storage", "-f", fmt)[1]
                self.assertIn("read-only -> read-write", private)
                self.assertIn("/data", private)
                if replacement:
                    self.assertIn(SECRET, private)

    def test_move_preserves_access_change_without_exposing_paths(self):
        old = stack()
        old["services"]["web"]["volumes"][0]["read_only"] = True
        new = stack()
        new["services"]["web"]["volumes"][0]["target"] = "/照片/" + SECRET
        new["volumes"]["db"]["driver_opts"] = {"key": SECRET + "_option"}
        self.a.write_text(json.dumps(old), encoding="utf8")
        self.b.write_text(json.dumps(new), encoding="utf8")
        for fmt in ("text", "markdown", "json"):
            code, public, err = cli(self.a, self.b, "--fail-on", "attention", "-f", fmt)
            self.assertEqual((code, err), (1, ""))
            self.assertIn("mount.moved", public)
            self.assertIn("read-only -> read-write", public)
            self.assertIn("driver settings", public)
            for private in [SECRET, "/data", "alpha_db"]:
                self.assertNotIn(private, public)
        raw = cli(self.a, self.b, "--show-storage")[1]
        self.assertIn('-   [1]  "/data"', raw)
        self.assertIn('+   [1]  "/照片/', raw)
        self.assertNotIn(SECRET + "_option", raw)
        doc = json.loads(cli(self.a, self.b, "--show-storage", "-f", "json")[1])
        self.assertEqual(doc["attention"], 1)
        move = next(row for row in doc["findings"] if row["code"] == "mount.moved")
        self.assertEqual(move["storage"]["before"]["target"], "/data")
        self.assertEqual(move["storage"]["after"]["target"], "/照片/" + SECRET)
        self.assertNotIn(SECRET + "_option", str(doc))

    def test_invalid_snapshot_returns_json_without_the_original_text(self):
        self.b.write_text('{"services":{"bad":"' + SECRET + '",}}', encoding="utf8")
        rc, out, err = cli(self.a, self.b, "-f", "json")
        self.assertEqual((rc, err), (2, ""))
        data = json.loads(out)
        self.assertEqual((data["status"], data["source"]), ("invalid", "after"))
        self.assertNotIn(SECRET, out)

    def test_unrecognized_mount_access_is_not_guessed(self):
        doc = stack()
        doc["services"]["web"]["volumes"][0]["read_only"] = SECRET
        self.b.write_text(json.dumps(doc), encoding="utf8")
        code, out, err = cli(self.a, self.b)
        self.assertEqual(code, 2)
        self.assertNotIn(SECRET, err + out)
        self.assertIn("read_only", err)

    def test_markdown_example_is_the_current_shareable_report(self):
        expected = (EXAMPLES / "report.md").read_text(encoding="utf-8")
        self.assertEqual(cli("--demo", "-f", "markdown")[1], expected)

    def test_control_characters_in_private_diff_stay_escaped(self):
        new = stack()
        new["volumes"]["db"]["name"] = "new\nfake\x1b[31m"
        old = stack()
        self.a.write_text(json.dumps(old), encoding="utf8")
        self.b.write_text(json.dumps(new), encoding="utf8")
        out = cli(self.a, self.b, "--show-storage")[1]
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\nfake", out)
        self.assertIn(r"new\nfake\u001b[31m", out)

    def test_empty_json_ipam_matches_omitted_yaml_ipam(self):
        self.a.write_text(
            "services: {app: {image: app}}\nnetworks: {default: {name: nas_default}}",
            encoding="utf8",
        )
        net = {"name": "nas_default", "ipam": {}}
        doc = {"services": {"app": {"image": "app"}}, "networks": {"default": net}}
        self.b.write_text(json.dumps(doc), encoding="utf8")
        self.assertEqual(cli(self.a, self.b, "--fail-on", "change")[0], 0)
        net["ipam"] = {"driver": "custom"}
        self.b.write_text(json.dumps(doc), encoding="utf8")
        self.assertIn("project.networks", cli(self.a, self.b)[1])

    def test_demo_is_the_same_public_example_and_rejects_paths(self):
        args = ("-f", "json", "--fail-on", "attention")
        expected = cli(EXAMPLES / "before.yaml", EXAMPLES / "after.json", *args)
        self.assertEqual(cli("--demo", *args), expected)
        for paths in ((), (self.a,), ("--demo", self.a, self.b)):
            with self.subTest(paths=paths), self.assertRaises(SystemExit) as exc:
                cli(*paths)
            self.assertEqual(exc.exception.code, 2)

    def test_new_service_access_and_ports_trigger_attention(self):
        settings = {
            "privileged": True,
            "network_mode": "host",
            "cap_add": ["SYS_ADMIN"],
            "user": "0",
            "devices": [SECRET],
            "volumes_from": [SECRET],
            "ports": [{"target": 80, "published": "9000"}],
        }
        for key, value in settings.items():
            with self.subTest(key=key):
                doc = {
                    "name": "alpha",
                    "services": {"web": {"image": "app"}, "job": {key: value}},
                }
                self.b.write_text(json.dumps(doc), encoding="utf8")
                rc, out, err = cli(self.a, self.b, "--fail-on", "attention", "-f", "json")
                self.assertEqual((rc, err), (1, ""))
                self.assertNotIn(SECRET, out)
                codes = [
                    f["code"] for f in json.loads(out)["findings"] if f["level"] == "attention"
                ]
                self.assertEqual(codes, ["port.added" if key == "ports" else "service." + key])

    def test_unescaped_yaml_matches_json_surrogate_pair(self):
        doc = stack()
        web = doc["services"]["web"]
        web["volumes"] = [{"type": "bind", "source": "/data/🐳", "target": "/files"}]
        web["environment"] = {"🐳": "🐳"}
        web["privileged"] = True
        self.b.write_text(json.dumps(doc), encoding="utf8")
        for escaped in (True, False):
            self.a.write_text(json.dumps(doc, ensure_ascii=escaped), encoding="utf8")
            self.assertEqual(cli(self.a, self.b, "--fail-on", "change")[0], 0)

    def test_invalid_escapes_and_malformed_json_never_print_values(self):
        for path, raw in (
            (self.a, r'services: {web: {image: "SECRET\U00110000"}}'),
            (self.a, r'services: {web: {image: "SECRET\udc01"}}'),
            (self.b, r'{"services":{"web":{"image":"SECRET\ud800"}}}'),
            (self.b, '{"services":{"web":{"image":"SECRET",}}}'),
            (self.b, '{"services":{"web":{"image":"SECRET","image":"x"}}}'),
            (self.b, '{"services":{"web":{"image":"SECRET","other":NaN}}}'),
        ):
            with self.subTest(raw=raw):
                path.write_text(raw, encoding="utf8")
                rc, out, err = cli(path, path)
                self.assertEqual((rc, out), (2, ""))
                self.assertNotIn("SECRET", err)
                self.assertNotIn("Traceback", err)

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
        self.assertEqual(len(report["findings"]), 6)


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
        self.assertIn("No direct mounts of the old source remain", str(compare(self.a, self.b)))

    def test_mount_change_reports_access_and_other_settings(self):
        self.web["volumes"][0]["read_only"] = "true"
        self.b["volumes"]["db"]["driver_opts"] = {"device": SECRET}
        self.assertIn("mount.settings", self.codes())
        result = str(compare(self.a, self.b, True))
        self.assertIn("read-write -> read-only", result)
        self.assertIn("driver settings", result)
        self.assertNotIn(SECRET, result)

    def test_distinguish_driver_options_from_mount_options(self):
        self.web["volumes"][0]["volume"] = {"nocopy": "true"}
        first = compare(self.a, self.b)[0]["message"]
        self.assertIn("Mount options changed", first)
        self.assertNotIn("driver", first)
        self.b["volumes"]["db"]["labels"] = {"owner": SECRET}
        self.b["volumes"]["db"]["driver"] = SECRET
        for private in (False, True):
            changes = compare(self.a, self.b, private)
            msg = next(row["message"] for row in changes if row["code"] == "mount.settings")
            self.assertIn("Mount options changed", msg)
            self.assertIn("Volume definition changed", msg)
            self.assertIn("driver settings", msg)
            self.assertNotIn(SECRET, str(changes))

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

    def test_equivalent_defaults_and_capability_order(self):
        web = self.a["services"]["web"]
        web["cap_add"] = ["CHOWN", "SETUID"]
        self.web["cap_add"] = ["SETUID", "CHOWN"]
        self.web["volumes"][0]["volume"] = {}
        self.web["privileged"] = "false"
        web["ports"] = [{"target": "80"}]
        self.web["ports"] = [{"target": "80", "mode": "ingress"}]
        self.assertEqual(self.codes(), [])
        self.web["cap_add"].append("NET_ADMIN")
        self.web["ports"][0]["mode"] = "host"
        self.web["volumes"][0]["volume"]["nocopy"] = "true"
        self.assertEqual(self.codes(), ["mount.settings", "port.settings", "service.cap_add"])

    def test_inherited_mount_removal_and_mode_change(self):
        self.a["services"]["web"]["volumes_from"] = ["db:rw"]
        self.web["volumes_from"] = ["db"]
        self.assertEqual(self.codes(), [])
        for refs in ([], ["db:ro"]):
            self.web["volumes_from"] = refs
            self.assertEqual(self.codes(), ["service.volumes_from"])
            self.assertEqual(compare(self.a, self.b)[0]["level"], "attention")

    def test_new_child_mount_can_hide_existing_data(self):
        for parent, target in (("/data/", "/data/photos/raw"), (r"C:\Data", r"c:\data\Photos")):
            with self.subTest(target=target):
                for doc in (self.a, self.b):
                    doc["services"]["web"]["volumes"][0]["target"] = parent
                self.web["volumes"].append({"type": "tmpfs", "target": target})
                self.assertEqual(self.codes(), ["mount.shadowed"])
                finding = compare(self.a, self.b)[0]
                self.assertEqual(finding["level"], "attention")
                self.assertNotIn(target, finding["message"])
                self.web["volumes"].pop()

    def test_sibling_or_other_service_does_not_shadow(self):
        self.web["volumes"].append({"type": "tmpfs", "target": "/database"})
        self.b["services"]["other"] = {"volumes": [{"type": "tmpfs", "target": "/data/sub"}]}
        self.assertEqual(self.codes(), ["mount.added", "service.added", "mount.added"])

    def test_no_move_guess_for_repeated_or_anonymous_sources(self):
        for source in [{"source": "db"}, {}]:
            self.a["services"]["web"]["volumes"] = [
                {"type": "volume", "target": "/data", **source},
                {"type": "volume", "target": "/more", **source},
            ]
            self.web["volumes"] = [{"type": "volume", "target": "/new", **source}]
            self.assertEqual(self.codes(), ["mount.removed", "mount.removed", "mount.added"])
            if not source:
                self.a["services"]["web"]["volumes"].pop()
                self.assertNotIn("mount.moved", self.codes())

    def test_bind_move_nested_under_retained_volume(self):
        prior = self.a["services"]["web"]["volumes"]
        prior.append({"type": "bind", "source": "/host", "target": "/cache"})
        self.web["volumes"].append({"type": "bind", "source": "/host", "target": "/data/sub"})
        self.assertEqual(self.codes(), ["mount.moved", "mount.shadowed"])
        self.assertNotIn("/host", str(compare(self.a, self.b)))

    def test_moving_below_previous_path_is_not_shadowing_by_itself(self):
        self.web["volumes"][0]["target"] = "/data/sub"
        self.assertEqual(self.codes(), ["mount.moved"])

    def test_port_address_changes_are_paired_only_when_unique(self):
        left = self.a["services"]["web"]
        left["ports"] = [{"target": "8080", "host_ip": "127.0.0.1"}]
        self.web["ports"] = [{"target": "8080", "host_ip": "127.0.0.2"}]
        self.assertEqual(self.codes(), ["port.binding"])
        (item,) = compare(self.a, self.b)
        self.assertEqual(item["level"], "change")
        self.assertIn("loopback", item["message"])
        self.assertNotIn("127.0.0.", str(item))
        self.web["ports"][0]["mode"] = "host"
        (changed,) = compare(self.a, self.b)
        self.assertIn("publishing mode", changed["message"])
        self.assertEqual(changed["level"], "attention")
        left["ports"].append({"target": "8080", "host_ip": "127.0.0.3"})
        self.assertEqual(self.codes(), ["port.added", "port.removed", "port.removed"])

    def test_ambiguous_port_bindings_retain_one_based_positions_in_every_format(self):
        def binding(address):
            return {"target": "443", "published": "8443", "host_ip": address}

        self.a["services"]["web"]["ports"] = [binding("127.0.0.2"), binding("127.0.0.1")]
        self.web["ports"] = [binding("127.0.0.3"), binding("127.0.0.4")]
        self.assertEqual(
            self.codes(), ["port.added", "port.added", "port.removed", "port.removed"]
        )
        findings = compare(self.a, self.b)
        self.assertEqual(
            [f["port_positions"] for f in findings],
            [{"after": 1}, {"after": 2}, {"before": 1}, {"before": 2}],
        )
        for fmt in ("json", "text", "markdown"):
            report = render(findings, fmt, False)
            for side in ("before", "after"):
                for index in (1, 2):
                    self.assertIn(f"{side} #{index}", report)
            self.assertNotIn("127.0.0.", report)

    def test_port_metadata_keeps_its_position_after_reordering(self):
        left = self.a["services"]["web"]
        left["ports"] = [{"target": "80"}, {"target": "444"}]
        self.web["ports"] = [{"target": "444", "mode": "host"}, {"target": "80"}]
        (row,) = compare(self.a, self.b)
        self.assertEqual(row["code"], "port.settings")
        self.assertEqual(row["port_positions"], {"before": 2, "after": 1})
        self.assertIn("before #2 -> after #1", row["message"])
        self.web["ports"][0]["host_ip"] = "192.0.2.33"
        (row,) = compare(self.a, self.b)
        self.assertEqual(row["code"], "port.binding")
        self.assertEqual(row["port_positions"], {"before": 2, "after": 1})
        self.assertNotIn("192.0.2.33", str(row))

    def test_ipv6_loopback_to_wildcard(self):
        self.a["services"]["web"]["ports"] = [
            {"target": "53", "protocol": "udp", "host_ip": "::1"}
        ]
        self.web["ports"] = [{"target": "53", "protocol": "udp", "host_ip": "::"}]
        self.assertEqual(self.codes(), ["port.binding"])
        self.assertEqual(compare(self.a, self.b)[0]["level"], "attention")

    def test_new_service_does_not_hide_publication(self):
        self.b["services"]["cache"] = {"ports": [{"target": "80", "published": "9010-9020"}]}
        self.assertIn("port.added", self.codes())

    def test_removing_service_also_reports_missing_binding(self):
        self.a["services"]["cache"] = {"ports": [{"target": "80", "published": "8080"}]}
        self.assertEqual(self.codes(), ["service.removed", "port.removed"])


if __name__ == "__main__":
    unittest.main()
