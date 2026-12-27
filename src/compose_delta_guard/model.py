"""Read Compose's rendered model, not raw Compose source or .env files."""

import ipaddress
import re
from pathlib import Path

import yaml


class SnapshotError(ValueError):
    pass


class Loader(yaml.BaseLoader):
    # Keep identifiers like "on" and "yes" intact. Rendered models need no aliases.
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise SnapshotError("Expand YAML aliases with docker compose config.")
        return super().compose_node(parent, index)

    def construct_scalar(self, node):
        # A missing variable and the literal string "null" have distinct meanings.
        if node.style is None and node.value in {"", "~", "null", "Null", "NULL"}:
            return None
        return super().construct_scalar(node)

    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep)
            if not isinstance(key, str) or key in result or key == "<<":
                raise SnapshotError("Duplicate, merged or non-string mapping key.")
            result[key] = self.construct_object(value_node, deep)
        return result


def mapping(obj):
    if not isinstance(obj, dict):
        raise SnapshotError("Expected a mapping. Render with docker compose config first.")
    return obj


def items(obj, key):
    values = obj.get(key, [])
    if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
        raise SnapshotError(
            "Use rendered long-form ports and mounts from docker compose config."
        )
    return values


def scalar(value):
    if not isinstance(value, str) or not value.strip():
        raise SnapshotError("A required identifier is empty or invalid.")
    return value


def physical(doc, source):
    """Resolve a named volume to the engine name, independently of its local alias."""
    volumes = doc.get("volumes", {})
    if source not in volumes:
        raise SnapshotError("A named volume lacks a top-level definition.")
    spec = volumes[source]
    if "name" in spec:
        return scalar(spec["name"])
    if scalar(spec.get("external", "false")).lower() == "true":
        return source
    project = scalar(doc.get("name"))
    return project + "_" + source


def endpoint(port):
    target = scalar(port.get("target"))
    published = port.get("published", "")
    protocol = port.get("protocol", "tcp")
    ip = port.get("host_ip", "")
    if protocol not in ("tcp", "udp", "sctp"):
        raise SnapshotError("Unsupported port protocol.")
    for number in [target, published] if published != "" else [target]:
        if not isinstance(number, str) or not re.fullmatch(r"[0-9]{1,5}(-[0-9]{1,5})?", number):
            raise SnapshotError("Expected numeric ports or a port range.")
        bounds = list(map(int, number.split("-")))
        if max(bounds) > 65535 or bounds[0] > bounds[-1]:
            raise SnapshotError("Invalid port range.")
    try:
        addr = ipaddress.ip_address(scalar(ip)) if ip != "" else None
    except ValueError:
        raise SnapshotError("Invalid host IP.") from None
    if addr is None or addr.is_unspecified:
        scope = "wildcard"
    elif addr.is_loopback:
        scope = "loopback"
    else:
        scope = "specific IP"
    return target, protocol, published or "dynamic", scope, str(addr)


def validate(doc):
    services = mapping(doc.get("services"))
    if not services:
        raise SnapshotError("Expected at least one rendered service.")
    if "name" in doc:
        scalar(doc["name"])
    for key, val in mapping(doc.get("volumes", {})).items():
        scalar(key)
        if val is None:
            doc["volumes"][key] = {}
        else:
            mapping(val)
    for name, service in services.items():
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name):
            raise SnapshotError("Expected a valid Compose service name.")
        mapping(service)
        if "image" in service:
            scalar(service["image"])
        mapping(service.get("environment", {}))
        targets = set()
        for mount in items(service, "volumes"):
            target = scalar(mount.get("target"))
            if target in targets:
                raise SnapshotError("More than one mount uses the same container target.")
            targets.add(target)
            kind = scalar(mount.get("type"))
            if kind not in {"volume", "bind", "tmpfs", "image", "npipe", "cluster"}:
                raise SnapshotError("Unsupported mount kind.")
            if "source" in mount or kind == "bind":
                scalar(mount.get("source"))
            if kind == "volume" and "source" in mount:
                physical(doc, mount["source"])
        seen = set()
        for port in items(service, "ports"):
            key = endpoint(port)
            if key in seen:
                raise SnapshotError("Repeated port binding. Supply the rendered Compose model.")
            seen.add(key)
    return doc


def read(path):
    try:
        limit = 8 * 1024 * 1024
        with Path(path).open("rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise SnapshotError("Snapshot exceeds 8 MiB.")
        return validate(mapping(yaml.load(raw.decode("utf-8-sig"), Loader=Loader)))
    except (yaml.YAMLError, RecursionError, UnicodeError, OSError):
        raise SnapshotError(
            "Cannot read a unique, valid UTF-8 YAML or JSON document."
        ) from None
