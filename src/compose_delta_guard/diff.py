"""Match by service and container target. Keep raw model values out of findings."""

import json
from collections import Counter, defaultdict
from pathlib import PurePosixPath, PureWindowsPath

from .model import endpoint, physical

ACCESS = {
    "privileged": "Check whether the container needs privileged access.",
    "user": "Verify the process user and file ownership on mounted storage.",
    "cap_add": "Review the requested Linux capabilities.",
    "cap_drop": "Review the Linux capabilities being dropped.",
    "network_mode": "Check network isolation and which interfaces are reachable.",
    "devices": "Review which host devices are available to the container.",
    "read_only": "Check which paths the container needs to write.",
    "volumes_from": "Check which service supplies the inherited mounts and with what access.",
    "tmpfs": "Check whether temporary storage hides files or replaces persistent storage.",
}

KNOWN = {
    "command",
    "entrypoint",
    "networks",
    "restart",
    "healthcheck",
    "configs",
    "secrets",
    "build",
    "labels",
    "depends_on",
    "deploy",
    "container_name",
}


def storage(doc, mount):
    kind = mount["type"]
    source = mount.get("source")
    if kind == "volume" and source:
        source = physical(doc, source)
    return kind, source


def mount_settings(mount):
    result = {k: v for k, v in mount.items() if k not in {"source", "type", "target"}}
    result.setdefault("read_only", "false")
    kind = mount["type"]
    if result.get(kind) == {}:
        del result[kind]
    return result


def volume_settings(doc, mount):
    if mount["type"] != "volume" or not mount.get("source"):
        return {}, {}
    definition = doc["volumes"][mount["source"]]
    driver = {k: v for k, v in definition.items() if k in {"driver", "driver_opts"}}
    other = {k: v for k, v in definition.items() if k not in {"name", "driver", "driver_opts"}}
    return driver, other


def mounts(doc):
    result = {}
    for name, service in doc["services"].items():
        for index, mount in enumerate(service.get("volumes", []), 1):
            result[name, mount["target"]] = index, mount
    return result


def quoted(value):
    # Keep international paths legible, but escape controls and text-direction overrides.
    text = json.dumps(value, ensure_ascii=False)
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


def describe(index, mount, doc, details):
    kind, source = storage(doc, mount)
    label = f"{kind} [{index}]"
    if details:
        label += " " + quoted(source) + " to " + quoted(mount["target"])
    return label


def container_path(target):
    return PurePosixPath(target) if target.startswith("/") else PureWindowsPath(target)


def parent_storage(old_paths, service, target):
    # Only the closest old mount was visible. /data does not cover /database.
    for parent in container_path(target).parents:
        item = old_paths.get((service, parent))
        if item:
            return item if item[1]["type"] in {"bind", "volume"} else None
    return None


def access_change(previous, current):
    # Only describe the configured flag. Filesystem permissions may still deny writes.
    if any(m["type"] not in {"bind", "volume"} for m in (previous, current)):
        return None
    before, after = (
        "read-only" if m.get("read_only") == "true" else "read-write"
        for m in (previous, current)
    )
    return None if before == after else f"{before} -> {after}"


def unique_pairs(left, right):
    """Match a removed entry to one added entry only when neither is ambiguous."""
    for identity, old_keys in left.items():
        new_keys = right.get(identity, ())
        if len(old_keys) == len(new_keys) == 1:
            yield old_keys[0], new_keys[0]


def moves(old, new, a, b):
    def by_source(doc, entries):
        groups = defaultdict(list)
        for key, (_, mount) in entries.items():
            kind, source = storage(doc, mount)
            if kind in {"volume", "bind"} and source:
                groups[key[0], kind, source].append(key)
        return groups

    # A target still present on both sides takes precedence (including source swaps).
    pairs = unique_pairs(by_source(old, a), by_source(new, b))
    return {after: before for before, after in pairs if before not in b and after not in a}


def setting_changes(old, new, previous, current):
    before, after = mount_settings(previous), mount_settings(current)
    changes = []
    access = access_change(previous, current)
    if access:
        changes.append(f"Mount access: {access}.")
        del before["read_only"], after["read_only"]
    if before != after:
        changes.append("Mount options changed.")
    old_driver, old_volume = volume_settings(old, previous)
    new_driver, new_volume = volume_settings(new, current)
    if old_driver != new_driver:
        changes.append("Volume driver settings changed.")
    if old_volume != new_volume:
        changes.append("Volume definition changed.")
    return changes


def changes_to_storage(old, new, details, add):
    a, b = mounts(old), mounts(new)
    old_paths = {(name, container_path(target)): value for (name, target), value in a.items()}
    used = Counter(storage(new, m) for _, m in b.values())
    relocated = moves(old, new, a, b)
    for key in sorted((a.keys() | b.keys()) - set(relocated.values())):
        service, target = key
        if key not in a:
            i, current = b[key]
            label = describe(i, current, new, details)
            parent = parent_storage(old_paths, service, target)
            if key in relocated:
                j, previous = a[relocated[key]]
                kind, source = storage(old, previous)
                notes = setting_changes(old, new, previous, current)
                label_move = f"[{j}]" if i == j else f"[{j}] -> [{i}]"
                message = f"{kind.capitalize()} {label_move} moved to a new container path."
                item = add(service, "mount.moved", " ".join([*notes, message]), True)
                if details:
                    item["storage"] = {
                        "type": kind,
                        "source": source,
                        "before": {"index": j, "target": previous["target"]},
                        "after": {"index": i, "target": target},
                        "changes": notes,
                    }
            if parent and (service, parent[1]["target"]) in b:
                orig = describe(*parent, old, details)
                add(
                    service,
                    "mount.shadowed",
                    f"New mount {label} may hide files under {orig}.",
                    True,
                )
            elif key not in relocated:
                add(service, "mount.added", f"Added {label}.")
            continue

        i, previous = a[key]
        orig = describe(i, previous, old, details)
        identity = storage(old, previous)
        if key in b:
            j, current = b[key]
            if identity == storage(new, current):
                changes = setting_changes(old, new, previous, current)
                if changes:
                    add(
                        service,
                        "mount.settings",
                        " ".join(changes) + f" Old mount {orig}.",
                        True,
                    )
                continue
            access = access_change(previous, current)
            code = "mount.replaced"
            message = f"{orig} -> {describe(j, current, new, details)} at the same target."
            if access:
                message = f"Mount access: {access}. " + message
        else:
            code = "mount.removed"
            message = f"Removed {orig} from this target."
        kind, source = identity
        persistent = kind in {"volume", "bind"}
        if persistent and source:
            count = used[identity]
            if count:
                noun = "mount" if count == 1 else "mounts"
                message += f" Old source still referenced by {count} direct {noun}."
            else:
                message += " No direct mounts of the old source remain."
        item = add(service, code, message, persistent)
        if details and code == "mount.replaced":
            # Explicit opt-in only. Keep the structured diff out of shared reports.
            item["storage"] = {
                "target": target,
                "before": {"type": kind, "source": source, "index": i},
                "after": {
                    "type": current["type"],
                    "source": storage(new, current)[1],
                    "index": j,
                },
                "remaining_mounts": used[identity] if persistent and source else None,
            }
            if access:
                item["storage"]["access"] = access


def bindings(service):
    return {endpoint(p): p for p in service.get("ports", [])}


def changes_to_ports(service, left, right, add):
    a, b = bindings(left), bindings(right)
    old_positions = {key: i for i, key in enumerate(a, 1)}
    new_positions = {key: i for i, key in enumerate(b, 1)}

    def report(code, message, warn, before=None, after=None):
        # Addresses stay private. Positions still distinguish multiple bindings
        # with the same scope and port numbers, even when pairing is ambiguous.
        positions = {}
        if before is not None:
            positions["before"] = old_positions[before]
        if after is not None:
            positions["after"] = new_positions[after]
        if len(a) > 1 or len(b) > 1:
            label = " -> ".join(f"{side} #{i}" for side, i in positions.items())
            message = f"{label}  {message}"
        add(service, code, message, warn)["port_positions"] = positions

    def by_socket(entries):
        groups = defaultdict(list)
        for binding in entries:
            groups[binding[:3]].append(binding)
        return groups

    def options(port):
        settings = {
            k: v
            for k, v in port.items()
            if k not in {"protocol", "target", "published", "host_ip"}
        }
        settings.setdefault("mode", "ingress")
        return settings

    removed, added = a.keys() - b.keys(), b.keys() - a.keys()
    pairs = sorted(unique_pairs(by_socket(removed), by_socket(added)))
    for before, after in pairs:
        removed.remove(before)
        added.remove(after)
        target, protocol, published, scope, _ = after
        message = f"Host {published} -> {target}/{protocol}"
        if before[3] == scope:
            message += f". Host address changed within the same scope ({scope})."
        else:
            message += f", {before[3]} -> {scope}."
            if before[3] == "loopback" and scope == "wildcard":
                message += " May be reachable beyond localhost."
        metadata = options(a[before]) != options(b[after])
        if metadata:
            message += " Port metadata or publishing mode changed."
        report("port.binding", message, scope != "loopback" or metadata, before, after)

    for key in sorted(removed, key=old_positions.get) + sorted(added, key=new_positions.get):
        target, protocol, published, scope, _ = key
        new = key in added
        code = "port.added" if new else "port.removed"
        action = "Added" if new else "Removed"
        message = f"{action} {scope} binding, host {published} -> {target}/{protocol}."
        if new:
            report(code, message, scope != "loopback", after=key)
        else:
            report(code, message, False, before=key)

    for key in sorted(a.keys() & b.keys(), key=new_positions.get):
        if options(a[key]) != options(b[key]):
            report("port.settings", "Port metadata or publishing mode changed.", True, key, key)


def setting(service, key):
    if key in {"cap_add", "cap_drop"}:
        return set(service.get(key, []))
    if key in {"privileged", "read_only"}:
        return service.get(key, "false")
    if key == "volumes_from":
        # A reference to "worker" inherits the same access as "worker:rw".
        return [
            ref.removesuffix(":rw") if ":" in ref.removeprefix("container:") else ref
            for ref in service.get(key, [])
        ]
    if key in {"devices", "tmpfs"}:
        return service.get(key, [])
    return service.get(key)


def changes_to_settings(service, left, right, added, add):
    # An added service still needs access and inherited storage checks.
    if added:
        keys = right.keys() & ACCESS.keys()
    else:
        keys = (left.keys() | right.keys()) - {"image", "environment", "ports", "volumes"}
    for key in sorted(keys):
        if setting(left, key) == setting(right, key):
            continue
        if key in ACCESS:
            change = (
                "Added" if key not in left else "Removed" if key not in right else "Changed"
            )
            add(service, "service." + key, f"{change} {key}. {ACCESS[key]}", True)
        else:
            label = key if key in KNOWN else "other"
            add(service, "service." + label, f"Service setting changed ({label}).")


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
        return findings[-1]

    if old.get("name") != new.get("name"):
        add(
            None,
            "project.name",
            "Project name changed. Default volume prefixes may change.",
            True,
        )
    changes_to_storage(old, new, details, add)
    a, b = old["services"], new["services"]
    for service in sorted(a.keys() | b.keys()):
        if service not in b:
            add(service, "service.removed", "Service removed or renamed.", True)
            changes_to_ports(service, a[service], {}, add)
            continue
        left, right = a.get(service, {}), b[service]
        changes_to_ports(service, left, right, add)
        changes_to_settings(service, left, right, service not in a, add)
        if service not in a:
            add(service, "service.added", "Service added or renamed.")
            continue
        if left.get("image") != right.get("image"):
            add(service, "image.changed", "Image reference changed.")
        x, y = left.get("environment", {}), right.get("environment", {})
        if x != y:
            count = sum(x[k] != y[k] for k in x.keys() & y.keys())
            added, removed = len(y.keys() - x.keys()), len(x.keys() - y.keys())
            changes = ((added, "added"), (removed, "removed"), (count, "changed"))
            totals = ", ".join(
                f"{n} environment {'variable' if n == 1 else 'variables'} {label}"
                for n, label in changes
                if n
            )
            add(service, "environment.changed", totals + ".")
    for key in sorted((old.keys() | new.keys()) - {"name", "services"}):
        if old.get(key) != new.get(key):
            label = key if key in {"volumes", "networks", "configs", "secrets"} else "other"
            add(
                None,
                "project." + label,
                f"Top-level {label} changed."
                if label != "other"
                else "Other project settings changed.",
            )
    findings.sort(key=lambda f: (f["level"], f["service"] or "", f["code"]))
    return findings
