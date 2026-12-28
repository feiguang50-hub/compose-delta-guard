## Compose review

7 changes, 3 to review

### Review before deploying

| Scope | Change | Details |
|---|---|---|
| Project | `project.name` | Project name changed. Default volume prefixes may change. |
| `library` | `mount.replaced` | volume [1] -> volume [2] at the same target. No direct mounts of the old source remain. |
| `library` | `port.added` | Host 8090 -> 8080/tcp, loopback -> wildcard. May be reachable beyond localhost. |

### Other changes

| Scope | Change | Details |
|---|---|---|
| Project | `project.volumes` | Top-level volumes changed. |
| `library` | `environment.changed` | 1 environment variable changed. |
| `library` | `image.changed` | Image reference changed. |
| `library` | `port.removed` | Removed loopback binding, host 8090 -> 8080/tcp. |

Mount numbers refer to positions in each service's volumes list, starting at 1.
