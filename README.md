# ComposeDeltaGuard

A directory rename can leave an app looking at an empty volume. Both versions still say `catalog:/var/lib/library`. Here’s what Docker Compose resolved in the [example](examples/).

```diff
  mount.replaced
    at "/var/lib/library"
-   volume [1]  "archive_catalog"
+   volume [2]  "archive-next_catalog"
    Direct mounts of the old source after this change: 0
```

That’s a different volume on the same path. The old data may still be there. Check the project name and the backup before starting the new stack.

[简体中文](README.zh-CN.md) · [Redacted report](examples/report.md)

## Reproduce the diff

Use Python 3.10+ and pipx. The demo reads the bundled snapshots without contacting Docker.

```sh
pipx install https://github.com/feiguang50-hub/compose-delta-guard/releases/download/v0.2.1/compose_delta_guard-0.2.1-py3-none-any.whl
compose-delta-guard --demo --show-storage
```

Look for port 8090 too. It switched from loopback to a wildcard binding. Actual reachability depends on the host and network.

## Check a real upgrade

Start in the old stack directory. Replace `/private` with a private folder outside the repository. **Rendered files can contain credentials.**

```sh
docker compose config --format json --output /private/before.json
```

In the new stack directory, pipe the proposed configuration straight into the comparison.

```sh
docker compose config --format json | compose-delta-guard /private/before.json - --show-storage
```

Use the same flags you deploy with, including `-f`, `-p`, `--profile` and `--env-file`. Let any change to the [project name](https://docs.docker.com/compose/how-tos/project-name/) show up. You can pass two files or replace either one with `-` for standard input.

## What gets reported

| Area | Comparison |
| --- | --- |
| Storage | Match service and container target, ignoring mount order. Resolve named volumes using explicit names, external names or the project prefix. Check bind paths, read-only flags, driver options and other mount settings. Count direct references across all new services. |
| Ports | Compare host IP, published port, container port and protocol. Show additions, removals and publishing option changes. |
| Configuration | Flag changed image references, count environment additions, removals and edits, and report changed service settings or top-level definitions. Unrecognized fields appear as `other`. |

`CHECK` covers project renames, service removals, replaced or removed volume and bind mounts, mount option changes, new non-loopback bindings, port option changes and selected access settings. **New services are also checked** for published ports and settings such as `privileged`, `user`, `network_mode`, and `cap_add`. Other differences appear as `INFO`.

A line like `Mount access: read-only -> read-write` means the configured mount no longer requests read-only access. Look for it even when the source changed too. Host permissions still apply.

- `mount.shadowed` warns when a new mount may hide files under a previous volume or bind mount. For example, adding a tmpfs at `/files/album` can hide the album on `/files`. Use `--show-storage` locally to inspect the two paths.
- `service.volumes_from` flags changed [inherited mounts](https://docs.docker.com/reference/compose-file/container-spec/#volumes_from). Check the source service or container and read/write permissions. The tool does not expand inherited mounts or count them as direct references.

## Share or automate a review

```sh
compose-delta-guard --demo -f markdown > report.md
compose-delta-guard --demo -f json --fail-on attention
```

The second example exits with **1** by design. JSON contains `status` (`unchanged`, `changed` or `attention`), an `attention` count, `storage_details` and `findings`. Each finding includes `service` (null for project changes), `code`, `level` and `message`.

| Exit | Meaning |
| --- | --- |
| 0 | Comparison succeeded and the selected threshold was clear. Default `--fail-on never` always allows a successful comparison. |
| 1 | `--fail-on attention` found a CHECK or `--fail-on change` found any difference. |
| 2 | Invalid arguments or unreadable, unsupported or malformed snapshot. |

Reports retain service names, port numbers, protocol, binding scope and mount positions. Review those before sharing. By default, reports omit literal IPs, project names, mount paths, volume names, image references, environment keys and values, command lines and label contents. `--show-storage` reveals mount sources and targets in text or JSON only. In private JSON, `mount.replaced` adds `storage` with the target, old and new sources and the remaining direct mount count.

## Limits and development

- Use one rendered UTF-8 YAML or JSON document per file, up to 8 MiB. Files ending in `.json` require valid JSON. Use expanded ports, mounts and environment maps. Duplicate keys and YAML aliases are rejected. The checks cover supported shapes and do not replace Compose validation.
- A missing reference does not prove deletion. Bind paths are compared as strings. Anonymous volumes have no stable source to track. Compose defaults, profiles and version differences can affect the result.
- No containers, file contents, symlinks, registry digests behind unchanged tags or backups are inspected. The CLI never deploys, migrates or modifies a stack.

To run the tests and build a wheel in a virtual environment:

```sh
python -m pip install -e . build
python -m unittest discover -s tests -v
python -m build
```

For a missed change or false alert, please [open an issue](https://github.com/feiguang50-hub/compose-delta-guard/issues) with a minimal **synthetic** pair of snapshots and the expected finding. Keep real snapshots private.
