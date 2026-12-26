"""The arrays of a build."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np


def name_of(kind: str, block: tuple[int, int]) -> str:
    """The name of an array of a block of the photo."""
    return "{}-{}-{}".format(kind, *block)


@dataclass(frozen=True)
class Store:
    """Arrays kept on disk: a site does not fit in memory, and a stopped build
    goes on from them."""

    folder: Path

    def path(self, name: str) -> Path:
        return self.folder / f"{name}.npy"

    def get(self, name: str) -> np.ndarray:
        return np.load(self.path(name), mmap_mode="r")

    def keep(self, name: str, values: np.ndarray) -> None:
        partial_path = self.folder / f"{name}.partial.npy"
        np.save(partial_path, values)
        partial_path.replace(self.path(name))

    def made(self, name: str, make: Callable[[], np.ndarray]) -> np.ndarray:
        if not self.path(name).exists():
            self.keep(name, make())
        return self.get(name)
