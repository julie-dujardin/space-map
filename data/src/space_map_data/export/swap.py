"""Replace a served directory with a staged one, and undo a stopped replacement.

The served directory is renamed to `old`, and `staging` takes its place. A stop
between the two renames leaves `old`, and `recover` puts it back.

The replaced tree is renamed to `<old>-<id>` and removed by a process that
outlives the export: a network mount unlinks a million files in most of an
hour. `recover` starts a removal that stopped again.
"""

import fcntl
import glob
import json
import logging
import shutil
import subprocess
import uuid
from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import contextmanager
from pathlib import Path

from space_map_data.export.extrasolar import container
from space_map_data.extrasolar.store import fsync_dir

logger = logging.getLogger(__name__)

LOCK_FILE = ".lock"
METADATA_FILE = "metadata.json"
# Hex digits of the id in the name of a moved-aside tree. `recover` removes
# only such names: a tree that someone put beside them is not the export's.
ID_DIGITS = 12


class ExportRefused(Exception):
    """An export that may not run: another export holds the tree, an input is
    stale, or the root is not allowed."""


@contextmanager
def locked(root: Path) -> Generator[None]:
    """Hold the export tree below `root` against every other export. Each one
    clears what a stopped run left in `root/v1/`, which a live run would lose."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / LOCK_FILE).open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ExportRefused(f"another export writes to {root}") from None
        yield


def _unit(trash: Path) -> str | None:
    """Start a unit of the user's systemd that removes `trash` and return its
    name, None where systemd starts none. A unit is not in the control group
    of the export: a service that runs the export kills every process of its
    group when it ends, a detached one too."""
    runner = shutil.which("systemd-run")
    if runner is None:
        return None
    name = f"space-map-remove-{trash.name.lstrip('.')}"
    # Absolute: a unit does not start in the directory of this process.
    removal = ["rm", "-rf", "--", str(trash.absolute())]
    # systemd would replace a `${NAME}` of the path, and `rm` would get another.
    options = ["--user", "--quiet", "--collect", "--expand-environment=no"]
    try:
        subprocess.run(
            [runner, *options, f"--unit={name}", *removal],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning(
            "no systemd unit removes %s: %s",
            trash,
            error.stderr.strip()
            if isinstance(error, subprocess.CalledProcessError)
            else error,
        )
        return None
    return name


def _remove(trash: Path) -> None:
    """Remove the tree `trash` in a process that outlives this one: a systemd
    unit, else a child in a session of its own. Two removals of one tree do
    no harm, so nothing checks for one that still runs."""
    unit = _unit(trash)
    if unit is None:
        try:
            # The shell exits at once, so no child of this process is left.
            subprocess.run(
                ["sh", "-c", 'rm -rf -- "$1" &', "sh", str(trash)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as error:
            logger.warning("%s stays until the next export: %s", trash, error)
            return
    logger.info(
        "removing %s in the background (%s); the next export removes what a"
        " stop leaves of it",
        trash,
        "a detached process" if unit is None else f"systemd unit {unit}",
    )


def _discard(old: Path) -> None:
    """Free the name `old` and remove its tree without waiting for the removal."""
    trash = old.with_name(f"{old.name}-{uuid.uuid4().hex[:ID_DIGITS]}")
    old.rename(trash)
    _remove(trash)


def recover(live: Path, old: Path, leftovers: Iterable[Path] = ()) -> None:
    """Undo what a stopped export left: restore or drop `old`, drop `leftovers`,
    and start the removals of replaced trees that stopped again."""
    moved_aside = f"{glob.escape(old.name)}-{'[0-9a-f]' * ID_DIGITS}"
    for trash in sorted(old.parent.glob(moved_aside)):
        logger.warning("%s is still there: its removal stopped or still runs", trash)
        _remove(trash)
    if old.exists():
        if live.exists():
            logger.warning("removing the replaced export %s", old)
            _discard(old)
        else:
            logger.warning("restoring %s, which a stopped swap left", old)
            old.rename(live)
    for path in leftovers:
        if path.exists():
            logger.warning("removing what a failed export left: %s", path)
            shutil.rmtree(path)


def swap(live: Path, staging: Path, old: Path) -> None:
    """Put `staging` in place of `live`. A failed rename puts `live` back. The
    replaced tree is removed in the background (`_remove`)."""
    replaced = live.exists()
    if replaced:
        live.rename(old)
    try:
        staging.rename(live)
    except BaseException:
        if replaced:
            old.rename(live)
        raise
    fsync_dir(live.parent)
    if replaced:
        _discard(old)


def publish[I, K](
    root: Path,
    name: str,
    read: Callable[[], I],
    write_files: Callable[[Path, I], Mapping[K, container.Written]],
    metadata_of: Callable[[Mapping[K, container.Written], str, I], dict],
) -> dict:
    """Write `root/v1/<name>/` and return its metadata. The caller holds the lock.

    `read` returns the inputs and may refuse: it runs after the recovery of a
    stopped swap and before anything is staged. `write_files` writes the container
    files into the staging directory. The token covers them, and `metadata_of`
    gets it with the written files.
    """
    live = root / "v1" / name
    staging = root / "v1" / f".{name}-staging"
    old = root / "v1" / f".{name}-old"
    recover(live, old, (staging,))
    inputs = read()
    staging.mkdir(parents=True)
    try:
        files = write_files(staging, inputs)
        token = container.token_of(list(files.values()))
        for written in files.values():
            container.patch_token(staging, written, token)
        metadata = metadata_of(files, token, inputs)
        (staging / METADATA_FILE).write_text(json.dumps(metadata, indent=1))
        swap(live, staging, old)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return metadata
