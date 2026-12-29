"""Tests for --render and --git modes using temp Git repos and mocked Docker."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from compose_delta_guard.__main__ import main
from compose_delta_guard.model import SnapshotError
from compose_delta_guard.render import (
    RenderSideError,
    build_compose_command,
    parse_git_spec,
    render_compose,
    render_git_pair,
)


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


def git_run(repo, *args):
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="Test User",
        GIT_AUTHOR_EMAIL="test@example.com",
        GIT_COMMITTER_NAME="Test User",
        GIT_COMMITTER_EMAIL="test@example.com",
    )
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        env=env,
    )


def make_doc(project, source, ro=True):
    return json.dumps(
        {
            "name": project,
            "services": {
                "app": {
                    "image": "example/app:1",
                    "volumes": [
                        {
                            "type": "volume",
                            "source": source,
                            "target": "/data",
                            "read_only": ro,
                        }
                    ],
                }
            },
            "volumes": {source: {}},
        }
    ).encode("utf-8")


class RenderHelpers(unittest.TestCase):
    def test_parse_git_spec(self):
        self.assertEqual(parse_git_spec("HEAD"), ("HEAD", None))
        self.assertEqual(parse_git_spec("HEAD~1..HEAD"), ("HEAD~1", "HEAD"))
        self.assertEqual(parse_git_spec("v1.0..main"), ("v1.0", "main"))
        for bad in ("", "  ", "-n", "--exec=sh", "HEAD...", "a..b..c", "a..", "..b", "a..-b"):
            with self.subTest(spec=bad):
                with self.assertRaises(SnapshotError):
                    parse_git_spec(bad)

    def test_build_compose_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f = root / "compose.yaml"
            f.write_text("services: {}\n", encoding="utf-8")
            cmd = build_compose_command(
                f,
                project_name="stack",
                profiles=("gpu", "prod"),
                env_files=(str(root / ".env"),),
            )
            self.assertEqual(
                cmd,
                [
                    "docker",
                    "compose",
                    "-f",
                    str(f),
                    "-p",
                    "stack",
                    "--profile",
                    "gpu",
                    "--profile",
                    "prod",
                    "--env-file",
                    str(root / ".env"),
                    "config",
                    "--format",
                    "json",
                ],
            )
            dir_cmd = build_compose_command(root, compose_files=("a.yml", "b.yml"))
            self.assertEqual(
                dir_cmd,
                ["docker", "compose", "-f", "a.yml", "-f", "b.yml", "config", "--format", "json"],
            )

    def test_render_compose_rejects_compose_file_with_file_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "compose.yaml"
            f.write_text("services: {}\n", encoding="utf-8")
            with self.assertRaises(SnapshotError):
                render_compose(f, compose_files=("other.yaml",))

    def test_render_compose_missing_docker_and_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "compose.yaml"
            f.write_text("services: {}\n", encoding="utf-8")

            def missing(*_args, **_kwargs):
                raise FileNotFoundError("docker")

            with self.assertRaisesRegex(SnapshotError, "docker compose is required"):
                render_compose(f, runner=missing)

            def fail(*_args, **_kwargs):
                return SimpleNamespace(returncode=1, stdout=b"", stderr=b"bad\nconfig\tline")

            with self.assertRaisesRegex(SnapshotError, "bad config line"):
                render_compose(f, runner=fail)


class GitRenderMode(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "media-stack"
        self.sub = self.repo / "stacks" / "photos"
        self.sub.mkdir(parents=True)
        self.compose_a = self.sub / "compose.yaml"
        self.compose_a.write_text("services:\n  app: {image: v1}\n", encoding="utf-8")
        (self.sub / ".env.local").write_text("TAG=1\n", encoding="utf-8")
        git_run(self.repo, "init", "-b", "main")
        git_run(self.repo, "add", "stacks/photos/compose.yaml")
        git_run(self.repo, "commit", "-m", "initial")
        self.compose_a.write_text("services:\n  app: {image: v2}\n", encoding="utf-8")

    def test_git_head_vs_worktree_preserves_basename_and_env_file(self):
        calls = []

        def fake_runner(cmd, **kwargs):
            if cmd[0] == "git":
                return subprocess.run(cmd, **kwargs)
            calls.append((cmd, Path(kwargs["cwd"])))
            project = Path(kwargs["cwd"]).name
            text = (Path(kwargs["cwd"]) / "compose.yaml").read_text(encoding="utf-8")
            if "v1" in text:
                return SimpleNamespace(returncode=0, stdout=make_doc(project, "db", True), stderr=b"")
            return SimpleNamespace(returncode=0, stdout=make_doc(project, "db", False), stderr=b"")

        before, after = render_git_pair(
            "HEAD",
            cwd=self.sub,
            compose_files=("compose.yaml",),
            env_files=(".env.local",),
            runner=fake_runner,
        )
        self.assertEqual(len(calls), 2)
        before_cmd, before_cwd = calls[0]
        after_cmd, after_cwd = calls[1]
        self.assertEqual(before_cwd.name, "photos")
        self.assertEqual(after_cwd, self.sub.resolve())
        expected_env = str((self.sub / ".env.local").resolve())
        self.assertIn(expected_env, before_cmd)
        self.assertIn(expected_env, after_cmd)
        self.assertEqual(json.loads(before)["name"], "photos")
        self.assertEqual(json.loads(after)["name"], "photos")

    def test_git_range_renders_both_archived_revisions(self):
        git_run(self.repo, "add", "stacks/photos/compose.yaml")
        git_run(self.repo, "commit", "-m", "second")
        self.compose_a.write_text("services:\n  app: {image: dirty}\n", encoding="utf-8")
        cwds = []

        def fake_runner(cmd, **kwargs):
            if cmd[0] == "git":
                return subprocess.run(cmd, **kwargs)
            cwds.append(Path(kwargs["cwd"]))
            text = (Path(kwargs["cwd"]) / "compose.yaml").read_text(encoding="utf-8")
            self.assertNotIn("dirty", text)
            project = Path(kwargs["cwd"]).name
            return SimpleNamespace(
                returncode=0, stdout=make_doc(project, "db", "v1" in text), stderr=b""
            )

        render_git_pair("HEAD~1..HEAD", cwd=self.sub, runner=fake_runner)
        self.assertEqual(len(cwds), 2)
        self.assertEqual([c.name for c in cwds], ["photos", "photos"])
        self.assertNotEqual(cwds[0], self.sub.resolve())
        self.assertNotEqual(cwds[1], self.sub.resolve())

    def test_git_rejects_flag_injection(self):
        with self.assertRaises(SnapshotError):
            render_git_pair("--exec=touch", cwd=self.sub)


class CliRenderFlags(unittest.TestCase):
    def test_mutually_exclusive_and_invalid_combinations(self):
        cases = [
            ("--demo", "--render", "a", "b"),
            ("--demo", "--git", "HEAD"),
            ("--render", "--git", "HEAD"),
            ("--git", "HEAD", "a", "b"),
            ("--render", "a"),
            ("--render", "-", "b"),
            ("--render", "a", "-"),
            ("--profile", "dev", "a", "b"),
            ("--env-file", ".env", "--demo"),
            ("--project-name", "p", "a", "b"),
            ("--compose-file", "c.yml", "a", "b"),
        ]
        for args in cases:
            with self.subTest(args=args):
                with self.assertRaises(SystemExit) as exc:
                    cli(*args)
                self.assertEqual(exc.exception.code, 2)

    def test_cli_render_and_git_error_json_reports_failing_side(self):
        with patch(
            "compose_delta_guard.__main__.render_git_pair",
            side_effect=RenderSideError("after", "boom"),
        ):
            code, out, _ = cli("--git", "HEAD", "-f", "json")
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "invalid")
        self.assertEqual(payload["source"], "after")
        self.assertEqual(payload["message"], "boom")

        with patch(
            "compose_delta_guard.__main__.render_compose",
            side_effect=[make_doc("alpha", "db", True), make_doc("alpha", "db", False)],
        ):
            code, out, _ = cli("--render", "a.yaml", "b.yaml", "-f", "json", "--fail-on", "attention")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["status"], "attention")
        self.assertEqual(data["findings"][0]["code"], "mount.settings")
