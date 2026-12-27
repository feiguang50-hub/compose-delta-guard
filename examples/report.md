# ComposeDeltaGuard

7 changes / 3 need attention

- CHECK `(project)` / project.name - Project name changed. Check project-scoped resources.
- CHECK `library` / mount.replaced - Same target: old volume [1] replaced by new volume [2]. No new service references the old source. Check the backup and data path.
- CHECK `library` / port.added - Added wildcard host port 8090 to 8080/tcp.
- INFO `(project)` / project.volumes - Project definitions changed (volumes).
- INFO `library` / environment.changed - Environment: 0 added, 0 removed, 1 changed.
- INFO `library` / image.changed - Image reference changed. Review upgrade notes.
- INFO `library` / port.removed - Removed loopback host port 8090 to 8080/tcp.

Mount numbers are 1-based within each service's old or new list.
Snapshots only. A missing reference does not mean data was deleted.
