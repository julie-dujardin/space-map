"""The rules that tell from a catalogue whether a star is a white dwarf.

A star is confirmed when the first spectral class of the catalogues of
spectra, in the source order of the White-dwarf fit table, names a white
dwarf alone (`alone`): its `class_basis` (`constants.stars.class_basis`) is
CONFIRMED on the row of that catalogue. With no class from a spectrum, it is a
CANDIDATE, on the Gentile Fusillo et al. 2021 row, when that catalogue gives
it a probability of being a white dwarf over MIN_PWD. Either way, the row
with the basis gives the star the Metadata class WHITE_DWARF, and with it the
white-dwarf family: published when confirmed, estimated for a candidate. Any
other star has no White-dwarf
fit row, so a spectrum that shows no white dwarf, or one with a companion,
drops the star. The class that Vincent et al. 2024 give from Gaia XP spectra
is no spectrum here.
"""

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

# The selection of high-confidence candidates that Gentile Fusillo et al.
# 2021 advise: about 359,000 stars, 91% of those with an SDSS spectrum
# confirmed.
MIN_PWD = 0.75
# Classes that classify nothing. Gentile Fusillo et al. 2021 print
# "Unreliable" in a six-byte field.
UNCLASSIFIED = frozenset({"", "Unreli", "UNKN", "UNCLASS", "JUNK"})
# Classes of a spectrum that shows no white dwarf.
NOT_WHITE_DWARF = frozenset({"STAR", "QSO", "GALAXY", "EXGAL"})
# A white dwarf with a companion in the same spectrum: a main-sequence star
# (DA_MS, WD+MS) or accretion (CV). The Gaia point is then the pair. An RE2
# pattern.
PAIRED = r"MS|^CV$"

# The Metadata class of a confirmed or candidate white dwarf.
WHITE_DWARF = "white dwarf"


def alone(classes: pa.Array | pa.ChunkedArray) -> np.ndarray:
    """Whether each spectral class names a white dwarf alone. Null is false."""
    paired = pc.match_substring_regex(classes, PAIRED)
    other = pc.is_in(classes, pa.array(sorted(NOT_WHITE_DWARF | UNCLASSIFIED)))
    found = pc.and_(pc.is_valid(classes), pc.invert(pc.or_(paired, other)))
    return found.fill_null(False).to_numpy(zero_copy_only=False)
