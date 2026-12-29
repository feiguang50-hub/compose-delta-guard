"""Terminal, Markdown and machine-readable reports."""

import argparse
import json
import sys
from itertools import groupby
from pathlib import Path
from textwrap import wrap

from . import __version__
from .diff import compare, quoted
from .model import SnapshotError, read, read_bytes
from .render import RenderSideError, render_compose, render_git_pair


def _storage_lines(change):
    # Use quoted paths so control characters cannot affect the terminal.
    if "source" in change:  # same source, different target
        lines = [f"    {change['type']}  {quoted(change['source'])}"]
        for sign, side in (("-", "before"), ("+", "after")):
            mount = change[side]
            lines.append(f"{sign}   [{mount['index']}]  {quoted(mount['target'])}")
        lines.extend("    " + note for note in change["changes"])
        return lines
    lines = ["    at " + quoted(change["target"])]
    for sign, side in (("-", "before"), ("+", "after")):
        mount = change[side]
        source = mount["source"]
        name = quoted(source) if source is not None else "(no source)"
        lines.append(f"{sign}   {mount['type']} [{mount['index']}]  {name}")
    if "access" in change:
        lines.append(f"    Mount access: {change['access']}")
    count = change["remaining_mounts"]
    if count is not None:
        lines.append(f"    Remaining direct mounts of old source: {count}")
    return lines


def _markdown(findings, summary):
    lines = ["## Compose review", "", summary]
    for level, label in (("attention", "Review before deploying"), ("change", "Other changes")):
        rows = [item for item in findings if item["level"] == level]
        if not rows:
            continue
        lines.extend(["", f"### {label}", "", "| Scope | Change | Details |", "|---|---|---|"])
        for item in rows:
            service = item["service"]
            scope = f"`{service}`" if service else "Project"
            lines.append(f"| {scope} | `{item['code']}` | {item['message']} |")
    return lines


def _terminal(findings, summary, details):
    lines = [summary]
    if details:
        lines.append("Storage names and paths are visible (--show-storage).")
    for level, label in (("attention", "CHECK"), ("change", "INFO")):
        rows = [item for item in findings if item["level"] == level]
        # The comparison already sorts each level by service. Show project
        # metadata after the specific services affected by the change.
        rows.sort(key=lambda item: item["service"] is None)
        for service, group in groupby(rows, key=lambda row: row["service"]):
            lines.extend(["", f"{label}  {service or '(project)'}"])
            for item in group:
                if details and "storage" in item:
                    lines.append("  " + item["code"])
                    lines.extend(_storage_lines(item["storage"]))
                else:
                    lines.extend(
                        wrap(
                            item["message"],
                            width=88,
                            initial_indent="  " + item["code"] + "  ",
                            subsequent_indent="    ",
                            break_long_words=False,
                            break_on_hyphens=False,
                        )
                    )
    return lines


def render(findings, fmt, details):
    count = sum(f["level"] == "attention" for f in findings)
    status = "attention" if count else "changed" if findings else "unchanged"
    if fmt == "json":
        return json.dumps(
            dict(status=status, attention=count, storage_details=details, findings=findings),
            indent=2,
        )
    if not findings:
        return "No differences in the rendered configuration."
    total = len(findings)
    summary = f"{total} {'change' if total == 1 else 'changes'}, {count} to review"
    if fmt == "markdown":
        lines = _markdown(findings, summary)
    else:
        lines = _terminal(findings, summary, details)
    if any(item["code"].startswith("mount.") for item in findings):
        lines.extend(
            [
                "",
                "Mount numbers refer to positions in each service's volumes list, starting at 1.",
            ]
        )
        if not details and fmt == "text":
            lines.append("Use --show-storage to include volume names and paths.")
    return "\n".join(lines)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(
        prog="compose-delta-guard",
        description="Compare two files produced by docker compose config.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Bundled example
  compose-delta-guard --demo

Compare the deployed and proposed configurations
  docker compose -f OLD.yaml config --format json --output before.json
  docker compose -f NEW.yaml config --format json --output after.json
  compose-delta-guard before.json after.json --fail-on attention

Compare two Compose files or directories via docker compose config
  compose-delta-guard --render OLD.yaml NEW.yaml --show-storage

Compare a Git revision against the working tree (or BASE..HEAD)
  compose-delta-guard --git HEAD --show-storage
  compose-delta-guard --git HEAD~1..HEAD --fail-on attention

Snapshots can contain passwords and tokens. Keep them private.
Exit codes: 0 completed, 1 selected threshold met, 2 invalid input or usage.""",
    )
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    parser.add_argument(
        "before", nargs="?", help="Current rendered snapshot (or raw path with --render) or -."
    )
    parser.add_argument(
        "after", nargs="?", help="Proposed rendered snapshot (or raw path with --render) or -."
    )
    parser.add_argument(
        "--demo", action="store_true", help="Compare the bundled example files."
    )
    parser.add_argument(
        "--render",
        action="store_true",
        help="Render before and after Compose files or directories with docker compose config.",
    )
    parser.add_argument(
        "--git",
        metavar="SPEC",
        help="Compare a Git revision against the working tree, or BASE..HEAD.",
    )
    parser.add_argument(
        "--compose-file",
        action="append",
        default=[],
        metavar="PATH",
        help="Compose file(s) to pass with -f in --git or directory --render mode.",
    )
    parser.add_argument(
        "-p",
        "--project-name",
        metavar="NAME",
        help="Explicit Compose project name for --render or --git mode.",
    )
    parser.add_argument(
        "--profile",
        action="append",
        default=[],
        metavar="NAME",
        help="Compose profile(s) to enable in --render or --git mode.",
    )
    parser.add_argument(
        "--env-file",
        action="append",
        default=[],
        metavar="PATH",
        help="Environment file(s) to pass to docker compose in --render or --git mode.",
    )
    parser.add_argument(
        "-f",
        "--format",
        choices=["text", "markdown", "json"],
        default="text",
        help="Report format (default: text).",
    )
    parser.add_argument(
        "--fail-on",
        choices=["attention", "change", "never"],
        default="never",
        help="Exit 1 on CHECK findings, any difference, or neither (default: never).",
    )
    parser.add_argument(
        "--show-storage",
        action="store_true",
        help="Private local report only: include storage names and paths.",
    )
    args = parser.parse_args(argv)
    modes = sum((args.demo, args.render, bool(args.git)))
    if modes > 1:
        parser.error("Use only one of --demo, --render or --git.")
    render_flags = bool(
        args.compose_file or args.project_name is not None or args.profile or args.env_file
    )
    if render_flags and not (args.render or args.git):
        parser.error(
            "--compose-file, --project-name, --profile and --env-file require --render or --git."
        )
    if args.demo:
        if args.before or args.after:
            parser.error("--demo takes no snapshot paths.")
        examples = Path(__file__).resolve().parent / "examples"
        if examples.parent.parent.name == "src" and not examples.is_dir():
            # Source checkout or editable install.
            examples = examples.parents[2] / "examples"
        args.before, args.after = examples / "before.yaml", examples / "after.json"
    elif args.git is not None:
        if args.before or args.after:
            parser.error("--git takes no snapshot paths.")
    elif args.render:
        if not args.before or not args.after:
            parser.error("--render requires both before and after paths.")
        if args.before == "-" or args.after == "-":
            parser.error("--render does not accept stdin (-).")
    elif not args.before or not args.after:
        parser.error("Provide both snapshots, --render, --git or --demo.")
    elif args.before == args.after == "-":
        parser.error("Only one snapshot can come from stdin.")
    if args.show_storage and args.format == "markdown":
        parser.error("Markdown reports always hide storage details.")
    side = "before"
    try:
        if args.git is not None:
            raw_a, raw_b = render_git_pair(
                args.git,
                compose_files=args.compose_file,
                project_name=args.project_name,
                profiles=args.profile,
                env_files=args.env_file,
            )
            a = read_bytes(raw_a, is_json=True)
            side = "after"
            b = read_bytes(raw_b, is_json=True)
        elif args.render:
            env_files = tuple(str(Path(p).resolve()) for p in args.env_file)
            raw_a = render_compose(
                args.before,
                compose_files=args.compose_file,
                project_name=args.project_name,
                profiles=args.profile,
                env_files=env_files,
            )
            a = read_bytes(raw_a, is_json=True)
            side = "after"
            raw_b = render_compose(
                args.after,
                compose_files=args.compose_file,
                project_name=args.project_name,
                profiles=args.profile,
                env_files=env_files,
            )
            b = read_bytes(raw_b, is_json=True)
        else:
            a = read(args.before)
            side = "after"
            b = read(args.after)
        changes = compare(a, b, args.show_storage)
    except RenderSideError as exc:
        side = exc.side
        if args.format == "json":
            print(
                json.dumps(
                    {"status": "invalid", "source": side, "message": str(exc), "findings": []}
                )
            )
        else:
            print(f"Invalid {side} snapshot. {exc}", file=sys.stderr)
        return 2
    except SnapshotError as exc:
        if args.format == "json":
            print(
                json.dumps(
                    {"status": "invalid", "source": side, "message": str(exc), "findings": []}
                )
            )
        else:
            print(f"Invalid {side} snapshot. {exc}", file=sys.stderr)
        return 2
    print(render(changes, args.format, args.show_storage))
    if args.fail_on == "change" and changes:
        return 1
    if args.fail_on == "attention" and any(i["level"] == "attention" for i in changes):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
