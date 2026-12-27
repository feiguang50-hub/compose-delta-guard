"""Terminal, Markdown and machine-readable reports."""

import argparse
import json
import sys
from itertools import groupby
from pathlib import Path
from textwrap import wrap

from . import __version__
from .diff import compare
from .model import SnapshotError, read


def _storage_lines(change):
    # Use quoted paths so control characters cannot affect the terminal.
    lines = ["    at " + json.dumps(change["target"])]
    for sign, side in (("-", "before"), ("+", "after")):
        mount = change[side]
        source = mount["source"]
        name = json.dumps(source) if source is not None else "(no source)"
        lines.append(f"{sign}   {mount['type']} [{mount['index']}]  {name}")
    if "access" in change:
        lines.append(f"    Mount access: {change['access']}")
    count = change["remaining_mounts"]
    if count is not None:
        lines.append(f"    Direct mounts of the old source after this change: {count}")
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
        lines.append("Private output includes storage names and paths.")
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
        lines.extend(["", "Mount numbers start at 1 in each service's volumes list."])
        if not details and fmt == "text":
            lines.append("Run with --show-storage locally to see volume names and paths.")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="compose-delta-guard",
        description="Compare rendered Docker Compose snapshots offline. No daemon needed.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Try it without Docker or any files:
  compose-delta-guard --demo

In a private directory, save each snapshot with the matching Compose settings:
  docker compose -f OLD.yaml config --format json --output before.json
  docker compose -f NEW.yaml config --format json --output after.json
  compose-delta-guard before.json after.json --fail-on attention

Keep snapshots private. They can contain passwords and tokens.
Exit codes: 0 completed, 1 selected threshold met, 2 invalid input or usage.""",
    )
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    parser.add_argument("before", nargs="?", help="Current rendered snapshot or - for stdin.")
    parser.add_argument("after", nargs="?", help="Proposed rendered snapshot or - for stdin.")
    parser.add_argument(
        "--demo", action="store_true", help="Compare the bundled example files."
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
    if args.demo:
        if args.before or args.after:
            parser.error("--demo takes no snapshot paths.")
        examples = Path(__file__).resolve().parent / "examples"
        if examples.parent.parent.name == "src" and not examples.is_dir():
            # Source checkout or editable install.
            examples = examples.parents[2] / "examples"
        args.before, args.after = examples / "before.yaml", examples / "after.json"
    elif not args.before or not args.after:
        parser.error("Supply both snapshots, or try --demo to see an example.")
    elif args.before == args.after == "-":
        parser.error("Only one snapshot can come from stdin.")
    if args.show_storage and args.format == "markdown":
        parser.error("Markdown reports always hide storage details.")
    try:
        side = "before"
        a = read(args.before)
        side = "after"
        b = read(args.after)
        changes = compare(a, b, args.show_storage)
    except SnapshotError as exc:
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
