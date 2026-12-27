"""Match by service and container target. Keep raw model values out of findings."""

import json
from collections import Counter

from .model import endpoint, physical


def storage(doc, mount):
    kind = mount["type"]
    source = mount.get("source")
    if kind == "volume" and source:
        source = physical(doc, source)
    return kind, source


def mount_settings(doc, mount):
    result = {k: v for k, v in mount.items() if k not in {"source", "type", "target"}}
    result.setdefault("read_only", "false")
    if mount["type"] == "volume" and "source" in mount:
        definition = doc["volumes"][mount["source"]]
        result["definition"] = {k: v for k, v in definition.items() if k != "name"}
    return result


def mounts(doc):
    result = {}
    for name, service in doc["services"].items():
        for index, mount in enumerate(service.get("volumes", []), 1):
            result[name, mount["target"]] = index, mount
    return result


def describe(index, mount, doc, details):
    kind, source = storage(doc, mount)
    label = f"{kind} [{index}]"
    if details:
        label += " " + json.dumps(source) + " to " + json.dumps(mount["target"])
    return label


def changes_to_storage(old, new, details, add):
    a, b = mounts(old), mounts(new)
    used = Counter(storage(new, m) for _, m in b.values())
    for key in sorted(a.keys() | b.keys()):
        service, _ = key
        if key not in a:
            i, current = b[key]
            label = describe(i, current, new, details)
            add(service, "mount.added", f"New mount {label}. Check its initial contents.")
            continue

        i, previous = a[key]
        orig = describe(i, previous, old, details)
        identity = storage(old, previous)
        if key in b:
            j, current = b[key]
            if identity == storage(new, current):
                if mount_settings(old, previous) != mount_settings(new, current):
                    add(
                        service,
                        "mount.settings",
                        f"Old mount {orig}: options or definition changed. Verify access and driver settings.",
                        True,
                    )
                continue
            code = "mount.replaced"
            message = (
                f"Same target: old {orig} replaced by new {describe(j, current, new, details)}."
            )
        else:
            code = "mount.removed"
            message = f"Old mount {orig} no longer attached at that service and target."
        kind, source = identity
        persistent = kind in {"volume", "bind"}
        if persistent and source:
            count = used[identity]
            if count:
                message += (
                    f" Old source still referenced by {count} new mount(s). Verify the move."
                )
            else:
                message += (
                    " No new service references the old source. Check the backup and data path."
                )
        add(service, code, message, persistent)


def bindings(service):
    return {endpoint(p): p for p in service.get("ports", [])}


def changes_to_ports(service, left, right, add):
    a, b = bindings(left), bindings(right)
    for k in sorted(a.keys() ^ b.keys()):
        target, protocol, published, scope, _ = k
        added = k in b
        code = "port.added" if added else "port.removed"
        label = "Added" if added else "Removed"
        message = f"{label} {scope} host port {published} to {target}/{protocol}."
        add(service, code, message, added and scope != "loopback")

    def options(port):
        return {
            k: v
            for k, v in port.items()
            if k not in {"protocol", "target", "published", "host_ip"}
        }

    if any(options(a[k]) != options(b[k]) for k in a.keys() & b.keys()):
        add(service, "port.settings", "Port metadata or publishing mode changed.", True)


def compare(old, new, details=False):
    findings = []

    def add(service, code, message, warn=False):
        findings.append(
            dict(
                service=service,
                code=code,
                message=message,
                level="attention" if warn else "change",
            )
        )

    if old.get("name") != new.get("name"):
        add(None, "project.name", "Project name changed. Check project-scoped resources.", True)
    changes_to_storage(old, new, details, add)
    a, b = old["services"], new["services"]
    for service in sorted(a.keys() | b.keys()):
        if service not in b:
            add(service, "service.removed", "Service removed or renamed.", True)
            changes_to_ports(service, a[service], {}, add)
            continue
        left, right = a.get(service, {}), b[service]
        changes_to_ports(service, left, right, add)
        if service not in a:
            add(service, "service.added", "Service added or renamed.")
            continue
        if left.get("image") != right.get("image"):
            add(service, "image.changed", "Image reference changed. Review upgrade notes.")
        x, y = left.get("environment", {}), right.get("environment", {})
        if x != y:
            count = sum(x[k] != y[k] for k in x.keys() & y.keys())
            add(
                service,
                "environment.changed",
                f"Environment: {len(y.keys() - x.keys())} added, {len(x.keys() - y.keys())} removed, {count} changed.",
            )
        for key in sorted(
            (left.keys() | right.keys()) - {"image", "environment", "ports", "volumes"}
        ):
            if left.get(key) == right.get(key):
                continue
            known = {
                "command",
                "entrypoint",
                "network_mode",
                "networks",
                "user",
                "privileged",
                "devices",
                "cap_add",
                "restart",
                "healthcheck",
                "configs",
                "secrets",
                "read_only",
                "build",
                "labels",
                "depends_on",
                "deploy",
                "container_name",
            }
            label = key if key in known else "other"
            add(
                service,
                "service." + label,
                f"Service setting changed ({label}).",
                key
                in {"privileged", "user", "cap_add", "network_mode", "devices", "read_only"},
            )
    for key in sorted((old.keys() | new.keys()) - {"name", "services"}):
        if old.get(key) != new.get(key):
            label = key if key in {"volumes", "networks", "configs", "secrets"} else "other"
            add(None, "project." + label, f"Project definitions changed ({label}).")
    findings.sort(key=lambda f: (f["level"], f["service"] or "", f["code"]))
    return findings
