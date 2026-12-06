"""The record of the level-2 image bakes (`scripts/bake_galaxy_images.py`).

Three JSON-lines files in a state directory, a line per galaxy and attempt,
each with the galaxy's `id`, `name` and the bake's `token`: `baked.jsonl`
(the bake's sizes, seconds, map summary and flags), `unbaked.jsonl` (its
`outcome` and `error`) and `flags.jsonl` (the flags again, for a person to
read). The lines of the first two carry `seq`, their order over both files:
a galaxy's last attempt counts, baked or not. An outcome is one of OUTCOMES:
FAILED, with the worker's `trace`; NOT_DETECTED, a galaxy too faint for a
map, which stays at level 1; NEEDS_BRICKS, a field with bricks that are not
on disk yet, with those `bricks` ([region, brick] each); or MASKED, a map
that is mostly fill past its half-light radius (`images.FILL_SHARE`), which
stays at level 1 and has no card. Only FAILED counts as a failure of the
bake. The driver lists the bricks to fetch in NEEDED_BRICKS. A line is one
append and one fsync, so a stopped run can only leave its last line torn.
"""

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

BAKED = "baked.jsonl"
UNBAKED = "unbaked.jsonl"
FLAGS = "flags.jsonl"
FAILED = "failed"
NOT_DETECTED = "not detected"
NEEDS_BRICKS = "needs bricks"
MASKED = "masked"
OUTCOMES = (FAILED, NOT_DETECTED, NEEDS_BRICKS, MASKED)
# The bricks of the NEEDS_BRICKS galaxies, one `<region> <brick>` line each.
NEEDED_BRICKS = "needed-bricks.txt"


class BakeState:
    """The state files of `directory`. A `writer` cuts a torn last line off
    each file, so that its appends start on a new line; a reader skips it."""

    def __init__(self, directory: Path, writer: bool = False) -> None:
        self.directory = directory
        if writer:
            directory.mkdir(parents=True, exist_ok=True)
            for name in (BAKED, UNBAKED, FLAGS):
                self._cut_torn(directory / name)
            self._seq = 1 + max(
                (r["seq"] for name in (BAKED, UNBAKED) for r in self._read(name)),
                default=-1,
            )

    def add(self, record: dict) -> None:
        """Record a galaxy's bake, or its `outcome` where it has no map."""
        record["seq"] = self._seq
        self._seq += 1
        if "outcome" in record:
            self._append(UNBAKED, record)
            return
        if record["flags"]:
            self._append(
                FLAGS, {k: record[k] for k in ("id", "name", "token", "flags")}
            )
        self._append(BAKED, record)

    def latest(
        self, token: str | None = None
    ) -> tuple[dict[int, dict], dict[int, dict]]:
        """The last record of each galaxy of `token`, split into the baked
        and the unbaked; `token` None is that of the last baked line."""
        baked = self._read(BAKED)
        if token is None and baked:
            token = baked[-1]["token"]
        last = {}
        for r in sorted(baked + self._read(UNBAKED), key=lambda r: r["seq"]):
            if r["token"] == token:
                last[r["id"]] = r
        done = {i: r for i, r in last.items() if "outcome" not in r}
        return done, {i: r for i, r in last.items() if "outcome" in r}

    def _append(self, name: str, record: dict) -> None:
        data = (
            json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n"
        ).encode()
        fd = os.open(
            self.directory / name, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644
        )
        try:
            while data:
                data = data[os.write(fd, data) :]
            os.fsync(fd)
        finally:
            os.close(fd)

    def _read(self, name: str) -> list[dict]:
        path = self.directory / name
        if not path.exists():
            return []
        *lines, tail = path.read_text().split("\n")
        if tail:
            logger.warning("%s: skipped a torn last line of %d bytes", path, len(tail))
        return [json.loads(line) for line in lines]

    @staticmethod
    def _cut_torn(path: Path) -> None:
        if not path.exists():
            return
        data = path.read_bytes()
        end = data.rfind(b"\n") + 1
        if end < len(data):
            logger.warning(
                "%s: cut a torn last line of %d bytes", path, len(data) - end
            )
            os.truncate(path, end)
