"""Render Compose files or Git revisions through docker compose config."""

import io
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from .model import SnapshotError

LIMIT = 8 * 1024 * 1024


class RenderSideError(SnapshotError):
    """Snapshot error annotated with the failing side (before or after)."""

    def __init__(self, side, message):
        super().__init__(message)
        self.side = side


def _clean_stderr(raw):
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw or "")
    text = re.sub(r"\s+", " ", text).strip()
    text = "".join(c if c.isprintable() else "?" for c in text)
    if len(text) > 300:
        return text[:297] + "..."
    return text


def build_compose_command(
    target,
    *,
    compose_files=(),
    project_name=None,
    profiles=(),
    env_files=(),
    compose_bin=("docker", "compose"),
):
    """Build a safe argv list for docker compose config --format json."""
    cmd = list(compose_bin)
    if compose_files:
        for file_path in compose_files:
            cmd.extend(["-f", str(file_path)])
    elif Path(target).is_file():
        cmd.extend(["-f", str(target)])
    if project_name is not None:
        cmd.extend(["-p", str(project_name)])
    for profile in profiles:
        cmd.extend(["--profile", str(profile)])
    for env_file in env_files:
        cmd.extend(["--env-file", str(env_file)])
    cmd.extend(["config", "--format", "json"])
    return cmd


def render_compose(
    target,
    *,
    cwd=None,
    compose_files=(),
    project_name=None,
    profiles=(),
    env_files=(),
    runner=subprocess.run,
):
    """Run docker compose config --format json and return raw UTF-8 JSON bytes."""
    target_path = Path(target)
    if not target_path.exists():
        raise SnapshotError(f"Compose path does not exist: {target}")
    if target_path.is_file() and compose_files:
        raise SnapshotError("--compose-file can only be used with directories or --git.")
    if target_path.is_dir():
        run_cwd = Path(cwd).resolve() if cwd is not None else target_path.resolve()
    else:
        run_cwd = Path(cwd).resolve() if cwd is not None else target_path.resolve().parent
    cmd = build_compose_command(
        target_path.resolve(),
        compose_files=compose_files,
        project_name=project_name,
        profiles=profiles,
        env_files=env_files,
    )
    try:
        result = runner(cmd, cwd=str(run_cwd), capture_output=True, check=False)
    except FileNotFoundError:
        msg = "docker compose is required for --render and --git modes."
        raise SnapshotError(msg) from None
    except OSError as exc:
        raise SnapshotError(f"Failed to run docker compose: {exc}") from None
    if result.returncode != 0:
        detail = _clean_stderr(result.stderr)
        suffix = f": {detail}" if detail else "."
        raise SnapshotError(f"docker compose config failed{suffix}")
    raw = result.stdout
    stdout = raw if isinstance(raw, bytes) else str(raw).encode("utf-8")
    if len(stdout) > LIMIT:
        raise SnapshotError("Snapshot exceeds 8 MiB.")
    return stdout


def _validate_ref(ref):
    if not ref or ref != ref.strip() or ref.startswith("-"):
        raise SnapshotError(f"Invalid Git reference: {ref!r}.")
    if any(ch in ref for ch in ("\0", "\n", "\r")):
        raise SnapshotError(f"Invalid Git reference: {ref!r}.")
    return ref


def parse_git_spec(spec):
    """Parse REF (vs working tree) or BASE..HEAD into (before_ref, after_ref | None)."""
    if not spec or spec != spec.strip() or spec.startswith("-"):
        raise SnapshotError("Invalid --git revision spec.")
    if "..." in spec:
        raise SnapshotError("Three-dot ranges (...) are not supported in --git. Use BASE..HEAD.")
    if ".." in spec:
        parts = spec.split("..")
        if len(parts) != 2:
            raise SnapshotError("Invalid --git range. Use REF or BASE..HEAD.")
        return _validate_ref(parts[0]), _validate_ref(parts[1])
    return _validate_ref(spec), None


def _safe_extract_tar(raw_bytes, dest_dir):
    root = dest_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:") as archive:
        members = archive.getmembers()
        for member in members:
            rel = PurePosixPath(member.name)
            if rel.is_absolute() or ".." in rel.parts:
                raise SnapshotError(f"Unsafe path in Git archive: {member.name}")
            if not rel.parts or member.name in {".", "./"}:
                continue
            target = (root / Path(*rel.parts)).resolve()
            if not target.is_relative_to(root):
                raise SnapshotError(f"Archive path escapes destination: {member.name}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise SnapshotError(f"Could not read archive entry: {member.name}")
                with extracted, target.open("wb") as handle:
                    handle.write(extracted.read())
            elif member.issym() or member.islnk():
                link_path = PurePosixPath(member.linkname)
                if link_path.is_absolute():
                    raise SnapshotError(f"Absolute link in Git archive: {member.name}")
                base = target.parent if member.issym() else root
                resolved = (base / Path(*link_path.parts)).resolve()
                if not resolved.is_relative_to(root):
                    raise SnapshotError(f"Link escapes destination in Git archive: {member.name}")
                if member.issym():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.symlink_to(member.linkname)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.hardlink_to(resolved)
            else:
                raise SnapshotError(f"Unsupported entry type in Git archive: {member.name}")


def _run_git(repo_dir, args, *, runner=subprocess.run):
    cmd = ["git", "-C", str(repo_dir), *args]
    try:
        return runner(cmd, capture_output=True, check=False)
    except FileNotFoundError:
        raise SnapshotError("git is required for --git mode.") from None
    except OSError as exc:
        raise SnapshotError(f"Failed to run git: {exc}") from None


def extract_git_ref(ref, *, repo_root, dest_dir, runner=subprocess.run):
    """Resolve ref to a Git tree SHA and extract it safely into dest_dir."""
    _validate_ref(ref)
    resolved = _run_git(
        repo_root,
        ["rev-parse", "--verify", "--end-of-options", f"{ref}^{{tree}}"],
        runner=runner,
    )
    if resolved.returncode != 0:
        detail = _clean_stderr(resolved.stderr)
        suffix = f": {detail}" if detail else "."
        raise SnapshotError(f"Unknown Git revision {ref!r}{suffix}")
    tree_sha = resolved.stdout.decode("utf-8", errors="strict").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{40,64}", tree_sha):
        raise SnapshotError(f"Unexpected Git object ID for {ref!r}.")
    archived = _run_git(repo_root, ["archive", "--format=tar", tree_sha], runner=runner)
    if archived.returncode != 0:
        detail = _clean_stderr(archived.stderr)
        suffix = f": {detail}" if detail else "."
        raise SnapshotError(f"git archive failed for {ref!r}{suffix}")
    _safe_extract_tar(archived.stdout, dest_dir)


def render_git_pair(
    spec,
    *,
    cwd=None,
    compose_files=(),
    project_name=None,
    profiles=(),
    env_files=(),
    runner=subprocess.run,
):
    """Render before/after Compose JSON bytes from a Git ref or range."""
    before_ref, after_ref = parse_git_spec(spec)
    work_dir = Path(cwd or Path.cwd()).resolve()
    top = _run_git(work_dir, ["rev-parse", "--show-toplevel"], runner=runner)
    if top.returncode != 0:
        detail = _clean_stderr(top.stderr)
        suffix = f": {detail}" if detail else "."
        raise SnapshotError(f"Not inside a Git repository{suffix}")
    repo_root = Path(top.stdout.decode("utf-8", errors="strict").strip()).resolve()
    try:
        rel_subdir = work_dir.relative_to(repo_root)
    except ValueError:
        raise SnapshotError("Working directory is outside the Git repository root.") from None

    # Resolve env files against the caller's working directory so untracked local
    # .env files apply consistently to both archived Git revisions.
    resolved_env_files = tuple(str((work_dir / p).resolve()) for p in env_files)
    # Keep relative compose_files relative so each revision renders its own copy.
    compose_args = tuple(str(p) for p in compose_files)

    with tempfile.TemporaryDirectory(prefix="compose-delta-guard-") as tmp:
        tmp_path = Path(tmp)
        # Preserve the repo/subdirectory basename so Docker Compose derives the
        # same default project name as the working tree when `name:` is omitted.
        try:
            before_root = tmp_path / "before" / repo_root.name
            extract_git_ref(
                before_ref, repo_root=repo_root, dest_dir=before_root, runner=runner
            )
            before_dir = before_root / rel_subdir
            before_bytes = render_compose(
                before_dir,
                cwd=before_dir,
                compose_files=compose_args,
                project_name=project_name,
                profiles=profiles,
                env_files=resolved_env_files,
                runner=runner,
            )
        except SnapshotError as exc:
            raise RenderSideError("before", str(exc)) from None

        try:
            if after_ref is None:
                after_bytes = render_compose(
                    work_dir,
                    cwd=work_dir,
                    compose_files=compose_args,
                    project_name=project_name,
                    profiles=profiles,
                    env_files=resolved_env_files,
                    runner=runner,
                )
            else:
                after_root = tmp_path / "after" / repo_root.name
                extract_git_ref(
                    after_ref, repo_root=repo_root, dest_dir=after_root, runner=runner
                )
                after_dir = after_root / rel_subdir
                after_bytes = render_compose(
                    after_dir,
                    cwd=after_dir,
                    compose_files=compose_args,
                    project_name=project_name,
                    profiles=profiles,
                    env_files=resolved_env_files,
                    runner=runner,
                )
        except SnapshotError as exc:
            raise RenderSideError("after", str(exc)) from None

    return before_bytes, after_bytes
