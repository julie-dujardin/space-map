"""Simplifies and compresses mesh tiles, with glTF-Transform.

It runs on Node, which must be on the machine.
"""

import json
import shutil
import subprocess
from pathlib import Path

# All that the script loads. Another version can give other bytes:
# `_STRUCTURES_RECIPE` goes up with it.
_PACKAGES = (
    "@gltf-transform/core@4.5.1",
    "@gltf-transform/extensions@4.5.1",
    "@gltf-transform/functions@4.5.1",
    "draco3dgltf@1.5.9",
    "meshoptimizer@1.0.1",
    "sharp@0.34.5",
)
_SCRIPT = Path(__file__).with_name("pack.mjs")


def check() -> None:
    """Raise where this machine cannot pack."""
    _run(timeout=300)


def pack(raw: Path, out: Path, models: list[dict]) -> dict[str, dict]:
    """Write each ``{level}/{x}/{y}.glb`` of ``raw`` to ``out``, compressed, and
    return the ``triangles``, ``box`` and ``bytes`` of each by that name.

    Each of ``models`` has a ``path``, the ``tile`` of the finest level that it
    is in and its ``matrix`` there. All levels of the tile show it.
    """
    job = json.dumps({"raw": str(raw), "out": str(out), "models": models})
    _run(job, timeout=3600)
    return json.loads((raw / "packed.json").read_text())


def _run(*job: str, timeout: int) -> None:
    """Run the script. Without a job it only loads its packages, which npx
    fetches once."""
    npx = shutil.which("npx")
    if npx is None:
        raise RuntimeError("npx is not on PATH: install Node to build structures")
    result = subprocess.run(
        [
            npx,
            "--yes",
            *(f"--package={package}" for package in _PACKAGES),
            "--",
            "node",
            str(_SCRIPT),
            *job,
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"{_SCRIPT.name} failed: {result.stderr[-2000:]}")
