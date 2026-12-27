## Compose review

7 changes, 3 to review

### Review before deploying

| Scope | Change | Details |
|---|---|---|
| Project | `project.name` | Project renamed. Check the prefix on named volumes. |
| `library` | `mount.replaced` | Same target, different source. volume [1] -> volume [2]. No new service mounts the old source directly. |
| `library` | `port.added` | Host 8090 -> 8080/tcp, loopback -> wildcard. This port may now be reachable beyond localhost. |

### Other changes

| Scope | Change | Details |
|---|---|---|
| Project | `project.volumes` | Project definitions changed (volumes). |
| `library` | `environment.changed` | 1 environment variable changed. |
| `library` | `image.changed` | Image reference changed. |
| `library` | `port.removed` | Removed loopback binding, host 8090 -> 8080/tcp. |

Mount numbers start at 1 in each service's volumes list.
