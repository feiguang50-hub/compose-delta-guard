"""Terminal, Markdown and machine-readable reports."""

import argparse
import json
import sys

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
        f"{len(findings)} changes / {count} need attention",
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
        description="Compare two rendered docker compose config snapshots offline.",
    )
    parser.add_argument("before")
    parser.add_argument("after")
    parser.add_argument("-f", "--format", choices=["text", "markdown", "json"], default="text")
    parser.add_argument("--fail-on", choices=["attention", "change", "never"], default="never")
    parser.add_argument(
        "--show-storage",
        action="store_true",
        help="Private local report only: include storage names and paths.",
    )
    args = parser.parse_args(argv)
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
