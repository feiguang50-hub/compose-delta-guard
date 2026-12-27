"""Terminal, Markdown and machine-readable reports."""

import argparse
import json
import sys
from pathlib import Path

from .diff import compare
from .model import SnapshotError, read


def render(findings, fmt, details):
    count = sum(f["level"] == "attention" for f in findings)
    status = "attention" if count else "changed" if findings else "unchanged"
    if fmt == "json":
        return json.dumps(
            dict(status=status, attention=count, storage_details=details, findings=findings),
            indent=2,
        )
    md = fmt == "markdown"
    title = "ComposeDeltaGuard"
    lines = [
        ("# " if md else "") + title,
        "",
        f"{len(findings)} {'change' if len(findings) == 1 else 'changes'} / "
        f"{count} {'needs' if count == 1 else 'need'} attention",
        "",
    ]
    if details:
        lines.extend(["Private report: includes storage names and paths.", ""])
    for item in findings:
        label = item["service"] or "(project)"
        if md:
            label = f"`{label}`"
        prefix = "CHECK" if item["level"] == "attention" else "INFO"
        lines.append(f"- {prefix} {label} / {item['code']} - {item['message']}")
    if not findings:
        lines.append("No differences found in the compared model.")
    if any(item["code"].startswith("mount.") for item in findings):
        lines.extend(
            [
                "",
                "Mount numbers are 1-based within each service's old or new list.",
                "Snapshots only. A missing reference does not mean data was deleted.",
            ]
        )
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
    parser.add_argument("before", nargs="?", help="Current rendered YAML or JSON snapshot.")
    parser.add_argument("after", nargs="?", help="Proposed rendered YAML or JSON snapshot.")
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
