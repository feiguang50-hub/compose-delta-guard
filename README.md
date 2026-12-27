# ComposeDeltaGuard

[简体中文](README.zh-CN.md) · [Example report](examples/report.md) · [MIT](LICENSE)

**Will the upgraded container still open the same data?** Compare two rendered Docker Compose configurations before deploying to a home server or NAS. The CLI runs offline and needs no Docker socket.

Imagine moving a stack from `archive` to `archive-next`. Both files still mount `catalog` at `/var/lib/library`. The default volume name can change with the project. The upgraded service may open an empty library while your original data stays on the old volume.

## Try the example

Use Python 3.10+ and run these commands in the repository root. Use `pipx install .` for an isolated CLI or `python -m pip install .` inside a virtual environment.

```sh
pipx install .
compose-delta-guard examples/before.yaml examples/after.json
```

The [before](examples/before.yaml) and [after](examples/after.json) snapshots use fictitious data. The first three findings explain what to check before starting the upgraded service.

```text
7 changes / 3 need attention

- CHECK (project) / project.name - Project name changed. Check project-scoped resources.
- CHECK library / mount.replaced - Same target: old volume [1] replaced by new volume [2]. No new service references the old source. Check the backup and data path.
- CHECK library / port.added - Added wildcard host port 8090 to 8080/tcp.
```

The full report also shows the old loopback binding was removed. A wildcard binding may make the service reachable beyond localhost. Actual reachability depends on the host and network.

## Review your stack

1. Create a private directory outside the repository. Replace `/private` below with that directory. Render only trusted Compose files. **Snapshots can contain passwords, tokens and private paths.** Keep them out of Git, logs and uploaded artifacts.
2. In the current stack directory, run the first command **before editing**. In the proposed stack's directory, run the second command. Use the same `-f`, `-p`, `--profile` and `--env-file` choices you will use for each deployment. Do not force matching project names if the deployment directory will actually change the name.
3. Compare locally. Use `--show-storage` privately to identify the old volume or bind path. If a source changed unexpectedly, check your project name, path resolution and backups before proceeding.

```sh
docker compose config --format json --output /private/before.json
docker compose config --format json --output /private/after.json
compose-delta-guard /private/before.json /private/after.json --show-storage
```

Docker documents [config rendering](https://docs.docker.com/reference/cli/docker/compose/config/), [project names](https://docs.docker.com/compose/how-tos/project-name/) and [volume names](https://docs.docker.com/reference/compose-file/volumes/).

## What gets reported

| Area | Comparison |
| --- | --- |
| Storage | Match service and container target, ignoring mount order. Resolve named volumes using explicit names, external names or the project prefix. Check bind paths, read-only flags, driver options and other mount settings. Count remaining references across all new services. |
| Ports | Compare host IP, published port, container port and protocol. Show additions, removals and publishing option changes. |
| Configuration | Flag changed image references, count environment additions, removals and edits, and report changed service settings or top-level definitions. Unrecognized fields appear as `other`. |

`CHECK` covers project renames, service removals, replaced or removed volume and bind mounts, mount option changes, new non-loopback bindings, port option changes and selected access settings such as `privileged` and `user`. `INFO` covers the other differences. Review both.

## Share or automate a review

```sh
compose-delta-guard examples/before.yaml examples/after.json -f markdown > report.md
compose-delta-guard examples/before.yaml examples/after.json -f json --fail-on attention
```

The second example exits with **1** by design. JSON contains `status` (`unchanged`, `changed` or `attention`), an `attention` count, `storage_details` and `findings`. Each finding includes `service` (null for project changes), `code`, `level` and `message`.

| Exit | Meaning |
| --- | --- |
| 0 | Comparison succeeded and the selected threshold was clear. Default `--fail-on never` always allows a successful comparison. |
| 1 | `--fail-on attention` found a CHECK or `--fail-on change` found any difference. |
| 2 | Invalid arguments or unreadable, unsupported or malformed snapshot. |

Reports retain service names, port numbers, protocol, binding scope and mount positions. Review those before sharing. By default, reports omit literal IPs, project names, mount paths, volume names, image references, environment keys and values, command lines and label contents. `--show-storage` reveals mount sources and targets in text or JSON only.

## Limits and development

- Use one rendered UTF-8 YAML or JSON document per file, up to 8 MiB. Use expanded ports, mounts and environment maps. Duplicate keys and YAML aliases are rejected. The checks cover supported shapes and do not replace Compose validation.
- A missing reference does not prove deletion. Bind paths are compared as strings. Anonymous volumes have no stable source to track. Compose defaults, profiles and version differences can affect the result.
- No containers, file contents, symlinks, registry digests behind unchanged tags or backups are inspected. The CLI never deploys, migrates or modifies a stack.

To run the tests and build a wheel in a virtual environment:

```sh
python -m pip install -e . build
python -m unittest discover -s tests -v
python -m build
```

For a missed change or false alert, please [open an issue](https://github.com/feiguang50-hub/compose-delta-guard/issues) with a minimal **synthetic** pair of snapshots and the expected finding. Keep real snapshots private.
