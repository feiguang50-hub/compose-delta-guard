# ComposeDeltaGuard

Compare two rendered Docker Compose files for changes to volumes, mount permissions, ports and service settings.

[简体中文](README.zh-CN.md) · [Example files](examples/) · [Markdown report](examples/report.md)

```sh
compose-delta-guard before.json after.json --show-storage
```

```diff
  mount.replaced
    at "/var/lib/library"
-   volume [1]  "archive_catalog"
+   volume [2]  "archive-next_catalog"
    Remaining direct mounts of old source: 0
```

Renaming the project from `archive` to `archive-next` changed the volume mounted at `/var/lib/library`. No service in the new configuration mounts the old volume directly. The diff cannot tell whether the volume still exists on the host.

## Install

Use Python 3.10+ and pipx. The demo reads the bundled files without running Docker.

```sh
pipx install https://github.com/feiguang50-hub/compose-delta-guard/releases/download/v0.4.0/compose_delta_guard-0.4.0-py3-none-any.whl
compose-delta-guard --demo --show-storage
```

## Compare directly with `--git` or `--render`

If Docker Compose is installed locally, you can skip exporting temporary snapshot files.

```sh
# Compare a Git revision against the working tree (keeps default project name)
compose-delta-guard --git HEAD --show-storage

# Compare two Git revisions in CI or after committing
compose-delta-guard --git HEAD~1..HEAD --fail-on attention

# Render two Compose files or directories directly
compose-delta-guard --render old/compose.yaml new/compose.yaml --show-storage
```

Forward the same deployment flags with `--compose-file`, `-p` / `--project-name`, `--profile`, and `--env-file`. `--env-file` paths resolve against your current working directory so untracked local `.env` files apply consistently to both archived Git revisions. `--git` extracts revisions into temporary folders sharing your directory basename so Compose derives the same default project name when `name:` is omitted.

## Compare pre-rendered snapshots (no Docker required)

Start in the old stack directory. Replace `/private` with a private folder outside the repository. **Rendered files can contain credentials.**

```sh
docker compose config --format json --output /private/before.json
```

From the new project directory, pipe the rendered configuration to the CLI.

```sh
docker compose config --format json | compose-delta-guard /private/before.json - --show-storage
```

Use the same flags you deploy with, including `-f`, `-p`, `--profile` and `--env-file`. The [project name](https://docs.docker.com/compose/how-tos/project-name/) affects default volume names. You can pass two files or replace either one with `-` for standard input.

## Report fields

| Area | Comparison |
| --- | --- |
| Storage | Match service and container target, ignoring mount order. Resolve named volumes using explicit names, external names or the project prefix. Check bind paths, read-only flags, driver options and other mount settings. Count direct references across all new services. |
| Ports | Compare host IP, published port, container port and protocol. Show additions, removals and publishing option changes. |
| Configuration | Flag changed image references, count environment additions, removals and edits, and report changed service settings or top-level definitions. Unrecognized fields appear as `other`. |

`CHECK` covers project renames, service removals, replaced or removed volume and bind mounts, mount option changes, new non-loopback bindings, port option changes and selected access settings. **New services are also checked** for published ports and settings such as `privileged`, `user`, `network_mode`, and `cap_add`. Other differences appear as `INFO`.

A line like `Mount access: read-only -> read-write` means the configured mount no longer requests read-only access. Look for it even when the source changed too. Host permissions still apply.

- `mount.moved` pairs a named volume or bind source with its new path within the same service. Each source must appear once on each side. A move from `/data` to `/data/archive` and a change from read-only to writable appear together. Ambiguous matches stay separate.
- `port.binding` reports one host address change when the service, published port, target and protocol match. Only a unique pair is combined. Two different loopback addresses are reported as a change even though both addresses stay hidden. For services with multiple bindings, `before #2` refers to the second entry in the old rendered `ports` list. JSON reports include one-based `port_positions` on each port finding.
- `mount.shadowed` warns when a new mount may hide files under a previous volume or bind mount. For example, adding a tmpfs at `/files/album` can hide the album on `/files`. Use `--show-storage` locally to inspect the two paths.
- `service.volumes_from` flags changed [inherited mounts](https://docs.docker.com/reference/compose-file/container-spec/#volumes_from). Check the source service or container and read/write permissions. The tool does not expand inherited mounts or count them as direct references.

## Markdown and JSON

```sh
compose-delta-guard --demo -f markdown > report.md
compose-delta-guard --demo -f json --fail-on attention
```

The JSON example exits with 1 because the diff contains findings marked `CHECK`. JSON contains `status` (`unchanged`, `changed` or `attention`), an `attention` count, `storage_details` and `findings`. Each finding includes `service` (null for project changes), `code`, `level` and `message`.

| Exit | Meaning |
| --- | --- |
| 0 | Comparison succeeded and the selected threshold was clear. Default `--fail-on never` always allows a successful comparison. |
| 1 | `--fail-on attention` found a CHECK or `--fail-on change` found any difference. |
| 2 | Invalid arguments or unreadable, unsupported or malformed snapshot. |

Reports retain service names, port numbers, protocol, binding scope and mount positions. Review those before sharing. By default, reports omit literal IPs, project names, mount paths, volume names, image references, environment keys and values, command lines and label contents. `--show-storage` reveals mount sources and targets in text or JSON only. In private JSON, `mount.replaced` adds `storage` with the target, old and new sources and the remaining direct mount count. For `mount.moved`, `storage` contains the shared source, the two targets and any setting changes. If a snapshot cannot be read, JSON returns `status: invalid` with the failing side in `source` and the process exits with 2.

## Limits and development

- Use one rendered UTF-8 YAML or JSON document per file, up to 8 MiB. Files ending in `.json` require valid JSON. Use expanded ports, mounts and environment maps. Duplicate keys and YAML aliases are rejected. The checks cover supported shapes and do not replace Compose validation.
- A missing reference does not prove deletion. Bind paths are compared as strings. Anonymous volumes have no stable source to track. Compose defaults, profiles and version differences can affect the result.
- No containers, file contents, symlinks, registry digests behind unchanged tags or backups are inspected. The CLI never deploys, migrates or modifies a stack.

In a virtual environment, run the tests and build the wheel.

```sh
python -m pip install -e . build
python -m unittest discover -s tests -v
python -m build
```

For [bug reports](https://github.com/feiguang50-hub/compose-delta-guard/issues), include two minimal snapshots with dummy values and the expected diff.
