"""Readers that turn each 3D source, a downloaded file or the model a paper prints,
into weighted samples in the shape frame.

Frame: pc about the shape's centre, x east, y north, z away from the observer. Each
reader states how the source's own axes map to it, its scale, and what it lacks.
Archives are read in memory, member by member. Mesh text is parsed as numbers
only, so no XML parser sees it.
"""

import gzip
import logging
import re
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, TypedDict

import numpy as np
from astropy.io import fits
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import KDTree

from space_map_data.extrasolar.nebulae.shapes.fit import sample_surface
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

NEBULAE_DIR = SOURCES_CATALOGUES_DIR / "nebulae"
PC_CM = 3.0856775814913673e18
PC_M = PC_CM / 100.0
ARCSEC = np.pi / 180.0 / 3600.0
# Points spread over a surface before the fit, per shape.
SURFACE_SAMPLES = 400_000

DAVIDSON_1987 = "Davidson 1987, AJ 94, 964 (Table III), ADS 1987AJ.....94..964D"
DAVIDSON_FESEN_1985 = (
    "Davidson & Fesen 1985, ARA&A 23, 119, doi 10.1146/annurev.aa.23.090185.001003"
)
MACALPINE_UOMOTO_1991 = "MacAlpine & Uomoto 1991, AJ 102, 218, doi 10.1086/115868"
MARTIN_2021 = (
    "Martin, Milisavljevic & Drissen 2021, MNRAS 502, 1864, doi 10.1093/mnras/staa4046"
)
MONTEIRO_2025 = "Monteiro et al. 2025, MNRAS, arXiv 2503.20640"
MONREAL_IBERO_WALSH_2020 = (
    "Monreal-Ibero & Walsh 2020, A&A 634, A47, doi 10.1051/0004-6361/201936845"
)
DELANEY_2010 = "DeLaney et al. 2010, ApJ 725, 2038, doi 10.1088/0004-637X/725/2/2038"
STEFFEN_2014 = "Steffen et al. 2014, MNRAS 442, 3316, arXiv 1407.4096"
SMITH_2006 = "Smith 2006, ApJ 644, 1151, doi 10.1086/503766"
DANEHKAR_2022 = "Danehkar 2022, ApJS 260, 14, doi 10.3847/1538-4365/ac5cca"
ATNF = "ATNF Pulsar Catalogue (Manchester et al. 2005), PSR B0531+21"
ACKER_1992 = (
    "Acker et al. 1992, Strasbourg-ESO Catalogue of Galactic PNe (V/84), "
    "ADS 1992secg.book.....A"
)
THORSTENSEN_2001 = (
    "Thorstensen, Fesen & van den Bergh 2001, AJ 122, 297, doi 10.1086/321138"
)
# The reference codes of Acker 1992 that are private communications of its own
# authors (`refs.dat`).
ACKER_OWN = frozenset({"91.30002", "CS90"})
_LINKS = (
    (re.compile(r"\bdoi (\S+)"), "https://doi.org/"),
    (re.compile(r"\barXiv (\S+)"), "https://arxiv.org/abs/"),
    (re.compile(r"\bADS (\S+)"), "https://ui.adsabs.harvard.edu/abs/"),
)
_AUTHORS_YEAR = re.compile(r"^.*?\b\d{4}\b")


class Work(TypedDict):
    short: str
    citation: str
    url: str | None


def work(citation: str) -> Work:
    """A work as a client credits it, from the citation of one work: `short` (its
    authors and year), `citation`, and `url` from the DOI, arXiv id or ADS bibcode
    the citation names, else null."""
    short = _AUTHORS_YEAR.match(citation)
    if short is None:
        raise ValueError(f"no year in the citation {citation!r}")
    url = next(
        (
            base + found[1]
            for pattern, base in _LINKS
            if (found := pattern.search(citation))
        ),
        None,
    )
    return {"short": short[0], "citation": citation, "url": url}


def cited(citation: str, *works: str) -> dict[str, Any]:
    """The `citation` and `works` of a total or an extinction: `works` are the
    citations of the works behind its value, the `citation` itself by default."""
    return {"citation": citation, "works": [work(w) for w in works or (citation,)]}


@dataclass
class Geometry:
    """Weighted samples of one source in the shape frame, with what the shape file
    says about them.

    `weights` is N x B, the light of each sample in each band in one unit; a 1-D
    array is one band. `cell` is the side of one sample's cell along x, y, z in pc.
    `regions` splits the shape into a coarse file and one detail file per octant
    about the centre. `smooth` marks a surface or a model, whose light runs on
    across the fit's cuts.
    """

    key: str
    points: np.ndarray
    weights: np.ndarray
    cell: np.ndarray
    budget: int
    header: dict[str, Any]
    bands: list[dict[str, Any]]
    identity: dict[str, Any]
    regions: bool = False
    smooth: bool = False

    def __post_init__(self):
        self.weights = self.weights.reshape(len(self.points), -1)
        for band, total in zip(self.bands, self.weights.sum(axis=0), strict=True):
            if not total > 0:
                raise ValueError(f"{self.key}: band {band['id']} has no light")


def _rotation(inclination_deg: float, pa_deg: float) -> np.ndarray:
    """Matrix from a model frame with its symmetry axis on +z to the shape frame.

    At inclination 0 the model's +z points at the observer, +y north and +x west.
    The axis then tilts by the inclination towards north and turns by the position
    angle from north through east, so it ends at (sin i sin PA, sin i cos PA, -cos i).
    """
    i, pa = np.radians(inclination_deg), np.radians(pa_deg)
    start = np.array(((-1.0, 0, 0), (0, 1.0, 0), (0, 0, -1.0)))
    tilt = np.array(
        ((1.0, 0, 0), (0, np.cos(i), -np.sin(i)), (0, np.sin(i), np.cos(i)))
    )
    turn = np.array(
        ((np.cos(pa), np.sin(pa), 0), (-np.sin(pa), np.cos(pa), 0), (0, 0, 1.0))
    )
    return turn @ tilt @ start


def _components(n: int, triangles: np.ndarray) -> np.ndarray:
    """Label of the connected part of the mesh that each vertex belongs to."""
    edges = np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]]])
    graph = coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), shape=(n, n))
    return connected_components(graph, directed=False)[1]


def _surface(
    vertices: np.ndarray, triangles: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Even samples over a surface, their weights and their cell."""
    points, spacing = sample_surface(vertices, triangles, SURFACE_SAMPLES)
    return points, np.ones(len(points)), np.full(3, spacing)


EVEN = "brightness spread evenly over the surface"


# ---------------------------------------------------------------- Crab Nebula


# The file's fluxes have two modes, with 32 voxels between 100 and 300. The upper
# mode sits at lower velocities and inside the shell, mostly as pairs of equal flux
# at two velocities, with a median [S II]/H-alpha of 1600 in the authors' ratio file.
# We take it for failed line fits.
CRAB_FAILED_FIT_FLUX = 100.0
# Pixel of the SITELLE cubes and of the authors' deep frame (its WCS).
CRAB_PIXEL_ARCSEC = 0.3203
CRAB_DISTANCE_PC = 2000.0
# GPL-3: every Crab file carries the licence text and this link to the source.
CRAB_REPOSITORY = "https://github.com/thomasorb/M1_paper"
# Davidson's whole-nebula ratios to H-alpha are below 3. Kept voxels with a ratio
# above this are counted in the header and kept as the authors give them.
CRAB_HIGH_RATIO = 10.0


def crab() -> Iterator[Geometry]:
    """Martin et al. 2021: SITELLE voxels with the summed flux of five lines.

    The file's columns are (c0, c1, c2, flux). The ratio files give each voxel's
    ([N II] 6548+6584)/H-alpha and ([S II] 6716+6731)/H-alpha, which split its flux
    into three bands. The files do not define the ratios. Read so, the kept voxels
    give whole-nebula ratios within about 10% of Davidson's. c2 is the line of sight, toward the
    observer, at -8.96e-4 pc per km/s of radial velocity (3dmap_XYZvel.fits). Depth
    is velocity over the paper's expansion factor, so it does not scale with
    distance. c0 points west and c1 north, the way the authors' notebook lays the
    deep frame on the map. The file's sky step is 2.579e-3 pc, and one pixel at the
    paper's 2 kpc is 3.106e-3 pc. With the sky axes multiplied by that ratio, the
    map correlates with the deep frame at 0.72. The seven other ways to lay it give
    at most 0.15, and the unscaled map gives 0.16. The map's origin then falls
    within one 2 arcsec bin of the pulsar.
    """
    folder = NEBULAE_DIR / "martin-2021-crab"
    data = fits.getdata(folder / "3dmap_XYZflux.fits").astype(np.float64)
    ratios = [
        fits.getdata(folder / f"3dmap_XYZ{name}_ha.fits").astype(np.float64)
        for name in ("nii", "sii")
    ]
    if any(not np.array_equal(r[:, :3], data[:, :3]) for r in ratios):
        raise ValueError("crab: the ratio files do not list the flux file's voxels")
    pixel_pc = CRAB_PIXEL_ARCSEC * ARCSEC * CRAB_DISTANCE_PC
    sky = pixel_pc / np.median(np.diff(np.unique(data[:, 0])))
    failed = data[:, 3] > CRAB_FAILED_FIT_FLUX
    failed_share = data[failed, 3].sum() / data[:, 3].sum()
    logger.info(
        "crab: left out %d of %d voxels with flux above %g, %.0f%% of the flux",
        failed.sum(),
        len(data),
        CRAB_FAILED_FIT_FLUX,
        100 * failed_share,
    )
    data = data[~failed]
    nii, sii = (r[~failed, 3] for r in ratios)
    high = (nii > CRAB_HIGH_RATIO) | (sii > CRAB_HIGH_RATIO)
    high_share = data[high, 3].sum() / data[:, 3].sum()
    logger.info(
        "crab: %d kept voxels with a line ratio above %g, %.1f%% of the kept flux",
        high.sum(),
        CRAB_HIGH_RATIO,
        100 * high_share,
    )
    halpha = data[:, 3] / (1 + nii + sii)
    weights = np.column_stack((halpha, halpha * nii, halpha * sii))
    light = weights.sum(axis=0)
    shares = light / light.sum()
    points = np.column_stack((-sky * data[:, 0], sky * data[:, 1], -data[:, 2]))
    # Davidson's line set over H-beta, scaled to MacAlpine & Uomoto's H-beta.
    ratio = (800.0 + 530.0 + 285.0) / 54.0
    total = ratio * 1.78e-11
    bands = [
        {
            "id": band,
            "lines": lines,
            "total": {
                "flux_cgs": share * total,
                "observed": True,
                **cited(
                    f"{share:.1%} of the five lines' total: line set over H-beta "
                    f"from {DAVIDSON_1987}, H-beta 1.78e-11 erg cm-2 s-1 from "
                    f"{MACALPINE_UOMOTO_1991}, share from the ratio files of "
                    f"{MARTIN_2021}",
                    DAVIDSON_1987,
                    MACALPINE_UOMOTO_1991,
                    MARTIN_2021,
                ),
                "note": "Davidson estimated the H-alpha part of the five lines' "
                "total, 18%, from H-beta; he did not measure it",
            },
        }
        for band, lines, share in zip(
            ("halpha", "nii", "sii"),
            (["halpha"], ["nii_6548", "nii_6584"], ["sii_6716", "sii_6731"]),
            shares,
            strict=True,
        )
    ]
    yield Geometry(
        key="crab",
        points=points,
        weights=weights,
        # One pixel on the sky, a 35 km/s resolution element in depth.
        cell=np.array((pixel_pc, pixel_pc, 3.1e-2)),
        budget=4000,
        regions=True,
        identity={"green": "G184.6-05.8", "names": ["Crab Nebula", "M 1"]},
        header={
            "kind": "measured",
            "source": MARTIN_2021,
            "data": f"{CRAB_REPOSITORY} (3dmap_XYZflux.fits)",
            "licence": {
                "id": "GPL-3.0",
                "source": CRAB_REPOSITORY,
                "text": (folder / "LICENSE").read_text(),
            },
            "centre": {
                "what": "the Crab pulsar, at the origin of the authors' 3D map",
                "icrs_deg": [83.6330565, 22.0144980],
                "from": f"{ATNF}; the map correlated with the authors' deep frame "
                "puts its origin within 2 arcsec of the pulsar",
            },
            "reference_distance_pc": CRAB_DISTANCE_PC,
            "depth_scales_with_distance": False,
            "lighting": "emission",
            "extinction": {
                "ebv": 0.47,
                **cited(
                    f"{DAVIDSON_FESEN_1985}, as {DAVIDSON_1987} and "
                    f"{MACALPINE_UOMOTO_1991} correct with it",
                    DAVIDSON_FESEN_1985,
                ),
            },
            "brightness": "measured flux of each voxel, five lines summed, split "
            "into the three bands by the authors' ratio files",
            "assumes": [
                (
                    "homologous expansion with one expansion factor (the north-west "
                    "expands about 15% faster)"
                ),
                "a distance of 2 kpc (Trimble 1973) for the sky axes",
                (
                    f"sky axes of the file multiplied by {sky:.3f}, so that one step "
                    "is the paper's 0.32 arcsec pixel at 2 kpc; the scaled map "
                    "matches the authors' deep frame"
                ),
                (
                    f"our cut: we left out the {failed.sum()} voxels with flux above "
                    f"{CRAB_FAILED_FIT_FLUX:g}, {failed_share:.0%} of the file's flux. "
                    "They form a separate mode of the fluxes, at lower velocities "
                    "and inside the shell, with a median [S II]/H-alpha of 1600 in "
                    "the authors' ratio file. We take them for failed line fits; "
                    "the authors have not said so"
                ),
                (
                    "the ratio files hold ([N II] 6548+6584)/H-alpha and "
                    "([S II] 6716+6731)/H-alpha; over the kept voxels they give "
                    f"{light[1] / light[0]:.2f} and {light[2] / light[0]:.2f}, "
                    "against Davidson's 2.81 and 1.86 for the whole nebula"
                ),
                (
                    f"the ratio files give {high.sum()} kept voxels, "
                    f"{high_share:.1%} of the kept flux, a [N II]/H-alpha or "
                    f"[S II]/H-alpha above {CRAB_HIGH_RATIO:g}, so nearly all their "
                    "light goes to [N II] or [S II]. We keep them as the authors "
                    "give them"
                ),
            ],
            "lacks": [
                "[O III] and H-beta",
                "the faint outer shell",
                "the synchrotron glow",
            ],
        },
        bands=bands,
    )


# ---------------------------------------------------------------- NGC 3132

# Major axis of the bright rim (Monreal-Ibero & Walsh 2020, Sect. 3).
NGC3132_PA_DEG = -22.0


def ngc3132() -> Iterator[Geometry]:
    """Monteiro et al. 2025: a 101^3 gas density grid from SAM-FP velocity cubes.

    Columns x, y, z in cm and n_H in cm-3, the MOCASSIN density input. The paper
    takes line intensity as n_H squared (Sect. 3.1), so n_H squared weights each
    cell. Outside the nebula the cells are zero. x is the line of sight: only the
    projection along x shows the elliptical rim. The paper does not say how y and z
    lie on the sky. The sky plane is turned so that the rim's major axis lies at
    PA -22 deg. The mirror image and the end of the axis that goes north are the
    ones that fit the DSS2 red plate: overlap 0.92 against 0.83 for the other
    mirror image, 0.88 against 0.75 for the other end. The depth sign follows the
    paper's velocity maps: the northern part approaches. Depth is velocity times a
    constant the authors fitted at 754 pc. Under homologous expansion that constant
    is the age, which scales with distance at a fixed angular size, so depth scales.
    """
    path = NEBULAE_DIR / "monteiro-2025-ngc3132" / "ngc3132_density_structure_101.dat"
    grid = np.loadtxt(path)
    density = grid[:, 3]
    keep = density > 0
    logger.debug("ngc3132: %d of %d grid cells hold no gas", (~keep).sum(), len(keep))
    xyz = grid[keep, :3] / PC_CM
    weights = density[keep] ** 2
    line_of_sight, sky = xyz[:, 0], xyz[:, 1:] * np.array((-1.0, 1.0))
    # Turn the sky plane so the light's major axis lies at the rim's PA.
    mean = weights @ sky / weights.sum()
    d = sky - mean
    major = np.linalg.eigh((d * weights[:, None]).T @ d)[1][:, -1]
    # The end of the major axis on grid +y goes to PA -22 deg.
    major *= -np.sign(major[0])
    turn = np.radians(NGC3132_PA_DEG) - np.arctan2(major[0], major[1])
    c, s = np.cos(turn), np.sin(turn)
    east = c * sky[:, 0] + s * sky[:, 1]
    north = -s * sky[:, 0] + c * sky[:, 1]
    north_part = north > 0
    toward = np.sign(
        weights[north_part] @ line_of_sight[north_part] / weights[north_part].sum()
    )
    points = np.column_stack((east, north, -toward * line_of_sight))
    step = 2 * 5.074e17 / 100 / PC_CM
    yield Geometry(
        key="ngc3132",
        points=points,
        weights=weights,
        cell=np.full(3, step),
        budget=5000,
        identity={"png": "272.1+12.3", "names": ["NGC 3132"]},
        header={
            "kind": "measured",
            "source": MONTEIRO_2025,
            "data": "https://github.com/hektor-monteiro/NGC3132_model "
            "(mocassin_files/ngc3132_density_structure_101.dat)",
            "licence": {"id": None, "note": "the repository states no licence"},
            "centre": {"what": "the grid centre, the central star", "icrs_deg": None},
            "reference_distance_pc": 754.0,
            "depth_scales_with_distance": True,
            "lighting": "emission",
            "extinction": {
                "c_hbeta": 0.15,
                **cited(
                    f"{MONREAL_IBERO_WALSH_2020}, Table 6: the integrated spectrum "
                    "of the totals",
                    MONREAL_IBERO_WALSH_2020,
                ),
            },
            "brightness": "density squared of the grid, scaled to the H-beta total",
            "assumes": [
                (
                    "homologous expansion: depth is velocity times a constant the "
                    "authors fitted at 754 pc (Sect. 3.1) and do not print"
                ),
                "line intensity proportional to density squared, as the paper does",
                (
                    "a distance of 754 pc (De Marco et al. 2022, the companion's Gaia "
                    "distance), which sets the grid's size"
                ),
                (
                    "orientation: rim major axis at PA -22 deg (Monreal-Ibero & Walsh "
                    "2020), mirror image chosen against DSS2, depth sign from the "
                    "paper's velocity maps"
                ),
            ],
            "lacks": [
                "per-line light: it needs the paper's photoionisation model rerun",
                "dust",
                (
                    "gas beyond 0.164 pc along the line of sight: the grid ends there, "
                    "and its end slices still hold about 5% of the peak slice's light"
                ),
            ],
        },
        bands=[
            {
                "id": "hbeta",
                "lines": ["hbeta"],
                "total": {
                    "flux_cgs": 6.50e-11,
                    "observed": True,
                    **cited(MONREAL_IBERO_WALSH_2020),
                    "note": "MUSE, co-added over the main body (1.34 arcmin2)",
                },
            }
        ],
    )


# ---------------------------------------------------------------- Cas A


def _vtk_mesh(text: str) -> tuple[np.ndarray, np.ndarray]:
    """Vertices and triangles of an ASCII VTK POLYDATA file with triangle strips."""
    tokens = text.split()
    at = tokens.index("POINTS")
    n = int(tokens[at + 1])
    vertices = np.array(tokens[at + 3 : at + 3 + 3 * n], dtype=np.float64).reshape(n, 3)
    at = tokens.index("TRIANGLE_STRIPS")
    strips, size = int(tokens[at + 1]), int(tokens[at + 2])
    values = np.array(tokens[at + 3 : at + 3 + size], dtype=np.int64)
    triangles, pos = [], 0
    for _ in range(strips):
        count = values[pos]
        strip = values[pos + 1 : pos + 1 + count]
        pos += 1 + count
        for k in range(count - 2):
            triangles.append(strip[k : k + 3])
    return vertices, np.array(triangles)


def _zip_texts(path: Path, suffix: str) -> dict[str, str]:
    """Text of each archive member whose name ends with `suffix`, by base name."""
    with zipfile.ZipFile(path) as archive:
        return {
            Path(name).name: archive.read(name).decode("utf-8", "replace")
            for name in archive.namelist()
            if name.endswith(suffix) and "__MACOSX" not in name
        }


# The [Ar II] shell of the paper's spherical expansion model: radius
# (v_c - v_m) S = (859 + 4077) km/s x 0.022 arcsec per km/s.
CASA_AR_SHELL_ARCSEC = (859.0 + 4077.0) * 0.022
CASA_DISTANCE_PC = 3400.0


def casa() -> Iterator[Geometry]:
    """DeLaney et al. 2010: the optical surface of Cas A's 3D reconstruction.

    The meshes are in unstated units. The paper's [Ar II] shell is a sphere of
    108.6 arcsec; a sphere fitted to the [Ar II] mesh sets the scale. The CCO mesh
    then sits 7.5 arcsec south of the origin, where the paper puts the optical
    expansion centre about 7 arcsec north of the CCO. Mesh x is east and z north:
    the north-east jet and the south-east Fe-K both fall where the paper shows them.
    Mesh y points at the observer: the south-east Fe-K, which is blue-shifted, has
    positive y. Depth is velocity times S, the paper's fit of a sphere, so the
    shape scales with distance as a whole.
    """
    meshes = _zip_texts(
        NEBULAE_DIR / "delaney-2010-casa" / "CasA_supernova_remnant-ascii_vtks.zip",
        "-ascii.vtk",
    )
    shell, _ = _vtk_mesh(meshes["newar-ascii.vtk"])
    a = np.column_stack((2 * shell, np.ones(len(shell))))
    fit = np.linalg.lstsq(a, (shell**2).sum(axis=1), rcond=None)[0]
    radius = np.sqrt(fit[3] + fit[:3] @ fit[:3])
    pc_per_unit = CASA_AR_SHELL_ARCSEC / radius * ARCSEC * CASA_DISTANCE_PC
    vertices, triangles = _vtk_mesh(meshes["newopt-ascii.vtk"])
    vertices = vertices[:, [0, 2, 1]] * np.array((1.0, 1.0, -1.0)) * pc_per_unit
    points, weights, cell = _surface(vertices, triangles)
    yield Geometry(
        key="casa",
        points=points,
        weights=weights,
        cell=cell,
        smooth=True,
        budget=3000,
        identity={"green": "G111.7-02.1", "names": ["Cassiopeia A"]},
        header={
            "kind": "measured",
            "source": DELANEY_2010,
            "data": "https://chandra.si.edu/graphics/resources/illustrations/3d_files/"
            "CasA_supernova_remnant-ascii_vtks.zip (newopt-ascii.vtk)",
            "licence": {
                "id": None,
                "note": "NASA/CXC/SAO, MIT, T. DeLaney et al.: no claim to copyright "
                "is asserted",
            },
            "centre": {
                "what": "the optical expansion centre, about 7 arcsec north of the CCO",
                "icrs_deg": [350.8657196, 58.8137222],
                "from": f"{THORSTENSEN_2001}, Sect. 4.1: 23h23m27.77s +58d48m49.4s",
            },
            "reference_distance_pc": CASA_DISTANCE_PC,
            "depth_scales_with_distance": True,
            "lighting": "emission",
            "extinction": None,
            "brightness": EVEN,
            "assumes": [
                (
                    "free expansion from one point, depth = Doppler velocity x 0.022 "
                    "arcsec per km/s"
                ),
                (
                    f"mesh scale from the paper's [Ar II] shell of "
                    f"{CASA_AR_SHELL_ARCSEC:.1f} arcsec, at 3.4 kpc"
                ),
            ],
            "lacks": [
                "brightness over the surface",
                "a published total flux: a measurement from IPHAS is a later step",
                "the iron, silicon and argon surfaces (X-ray and infrared)",
                "which lines the optical knots emit",
            ],
        },
        bands=[{"id": "optical", "lines": [], "total": None}],
    )


# ---------------------------------------------------------------- Homunculus

# Smith 2006: polar axis 41 deg from the line of sight, along PA 310 deg. The
# north-west lobe recedes, so its +z end tilts away: 180 - 41 deg.
HOMUNCULUS_INCLINATION_DEG = 180.0 - 41.0
HOMUNCULUS_PA_DEG = 310.0
# One mesh unit is 1e15 m: the paper's velocity law is v = 600 km/s (r / 3.4e15 m).
HOMUNCULUS_UNIT_PC = 1e15 / PC_M
# Steffen et al. 2014 model the nebula at 2.3 kpc (Allen & Hillier 1993).
HOMUNCULUS_DISTANCE_PC = 2300.0


def homunculus() -> Iterator[Geometry]:
    """Steffen et al. 2014: the SHAPE mesh of the Homunculus's H2 shell.

    The OBJ has its polar axis on z, and the lobe on +z has the fewer small-scale
    features, so it is the red (north-west) lobe. The paper's mesh is in metres
    through its velocity law: at 1e15 m per unit the polar tips expand at about
    670 km/s. Depth is velocity times the nebula's age, so it does not scale with
    distance. The lobes' symmetry axis lies off the mesh origin. The origin moves to
    that axis at the waist, where eta Car is.
    """
    texts = _zip_texts(
        NEBULAE_DIR / "steffen-2014-homunculus" / "3dmodel_004.zip", ".obj"
    )
    (text,) = texts.values()
    vertices, faces = [], []
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0] == "v":
            vertices.append([float(v) for v in parts[1:4]])
        elif parts and parts[0] == "f":
            corners = [int(p.split("/")[0]) - 1 for p in parts[1:]]
            faces.extend(
                [corners[0], corners[k], corners[k + 1]]
                for k in range(1, len(corners) - 1)
            )
    model = np.array(vertices)
    # Axis: median centre of the bounding boxes of 0.5-unit slices of the lobes.
    lobes = model[(np.abs(model[:, 2]) > 1.0) & (np.abs(model[:, 2]) < 3.5)]
    cut = np.floor(lobes[:, 2] / 0.5)
    axis = np.median(
        [
            (lobes[cut == k, :2].min(axis=0) + lobes[cut == k, :2].max(axis=0)) / 2
            for k in np.unique(cut)
        ],
        axis=0,
    )
    logger.info("homunculus: symmetry axis at x, y = %.2f, %.2f mesh units", *axis)
    model[:, :2] -= axis
    turn = _rotation(HOMUNCULUS_INCLINATION_DEG, HOMUNCULUS_PA_DEG)
    points, weights, cell = _surface(
        model * HOMUNCULUS_UNIT_PC @ turn.T, np.array(faces)
    )
    yield Geometry(
        key="homunculus",
        points=points,
        weights=weights,
        cell=cell,
        smooth=True,
        budget=4000,
        identity={"names": ["Homunculus Nebula"], "illuminating_star": "eta Car"},
        header={
            "kind": "measured",
            "source": STEFFEN_2014,
            "data": "https://www.eso.org/public/products/models3d/3dmodel_004/",
            "licence": {
                "id": None,
                "note": "ESO site; the page names no licence beyond 'not for sale'",
            },
            "centre": {
                "what": "eta Car, on the lobes' symmetry axis at the waist",
                "icrs_deg": None,
            },
            "reference_distance_pc": HOMUNCULUS_DISTANCE_PC,
            "depth_scales_with_distance": False,
            "lighting": "reflection",
            "extinction": None,
            "brightness": EVEN,
            "assumes": [
                "one mesh unit is 1e15 m, the unit of the paper's velocity law",
                (
                    "a distance of 2.3 kpc for the sky axes, the one Steffen et al. "
                    "use (Allen & Hillier 1993)"
                ),
                (
                    f"origin on the lobes' symmetry axis, {np.hypot(*axis):.2f} mesh "
                    "units from the mesh origin"
                ),
                (
                    f"polar axis at 41 deg to the line of sight along PA 310 deg "
                    f"({SMITH_2006}); the turn about the axis is not given"
                ),
            ],
            "lacks": [
                "emission: the light is eta Car's, reflected by dust",
                "brightness over the surface",
                "the equatorial skirt, which has no H2 emission",
            ],
        },
        bands=[{"id": "reflected", "lines": [], "total": None}],
    )


# ---------------------------------------------------------------- Danehkar [WR] PNe


@dataclass(frozen=True)
class _Wr:
    name: str
    png: str
    pa: float
    inclination: float
    distance_pc: float
    r_opt_pc: float
    r_out_pc: float
    # Components the paper calls tenuous (halos, tenuous spheroids), outermost first.
    tenuous: int = 0
    # c(H-beta) where the paper states one (Sect. 2, from Danehkar 2021).
    c_hbeta: float | None = None


# Danehkar 2022 Table 4 (PA, i) and Table 5 (distance, r_opt, r_out of the H-alpha
# model, or of [N II] where H-alpha has none). Tenuous parts, from Sect. 4: halos
# of M 1-32, Hen 2-142, NGC 6567 (one each), NGC 6578 and NGC 6629 (two each); the
# tenuous oblate spheroid of Hb 4 (two mesh parts) and the shifted tenuous prolate
# spheroid of IC 1297.
DANEHKAR = {
    "m3-30": _Wr("M 3-30", "017.9-04.8", -45, 25, 4536, 0.207, 0.311),
    "hb4": _Wr("Hb 4", "003.1+02.9", 25, -40, 5096, 0.113, 0.415, tenuous=2),
    "ic1297": _Wr("IC 1297", "358.3-21.6", 30, -145, 4100, 0.103, 0.145, tenuous=1),
    "th2-a": _Wr("Th 2-A", "306.4-00.6", -45, -10, 2500, 0.160, 0.304),
    "pe1-1": _Wr("Pe 1-1", "285.4+01.5", -75, 75, 6569, 0.048, 0.067),
    "m1-32": _Wr(
        "M 1-32", "011.9+04.2", -40, 4, 4796, 0.103, 0.257, tenuous=1, c_hbeta=1.35
    ),
    "m3-15": _Wr("M 3-15", "006.8+04.1", 130, 4, 6825, 0.069, 0.222),
    "m1-25": _Wr("M 1-25", "004.9+04.9", 30, 65, 6682, 0.075, 0.112),
    "hen2-142": _Wr("Hen 2-142", "327.1-02.2", -45, -60, 4620, 0.044, 0.066, tenuous=1),
    "k2-16": _Wr("K 2-16", "352.9+11.4", 110, -30, 2200, 0.136, 0.176),
    "ngc6578": _Wr("NGC 6578", "010.8-01.8", -48, -45, 3680, 0.107, 0.149, tenuous=2),
    "m2-42": _Wr("M 2-42", "008.2-04.8", 50, -82, 7400, 0.072, 0.151),
    "ngc6567": _Wr("NGC 6567", "011.7-00.6", -40, 46, 3652, 0.064, 0.127, tenuous=1),
    "ngc6629": _Wr("NGC 6629", "009.4-05.0", -40, 60, 2399, 0.093, 0.149, tenuous=2),
}


def _x3d_mesh(text: str) -> tuple[np.ndarray, np.ndarray]:
    """Vertices and triangles of a MeshLab X3D IndexedFaceSet."""
    points = re.search(r'<Coordinate point="([^"]*)"', text)
    faces = re.search(r'<IndexedFaceSet[^>]*?coordIndex="([^"]*)"', text)
    if points is None or faces is None:
        raise ValueError("no IndexedFaceSet")
    vertices = np.array(points.group(1).split(), dtype=np.float64).reshape(-1, 3)
    triangles = np.array(faces.group(1).split(), dtype=np.int64).reshape(-1, 4)[:, :3]
    return vertices, triangles


def _acker_short(code: str, authors: str) -> str:
    """Authors and year of a work of Acker 1992's `refs.dat`: the surnames of its
    capitalised author list ("KALER J.B., FEIBELMAN W.A."), the year from the two
    digits that open a numeric reference code ("85..1535") or end a lettered one
    ("Ka80")."""
    names = []
    for author in authors.split(","):
        words = [w for w in author.split() if not ("." in w or len(w) == 1)]
        if words:
            names.append(" ".join(words).title())
    year = re.search(r"^\d\d|\d\d$", code)
    if year is None or not names:
        raise ValueError(f"Acker 1992 reference {code}: no authors or year")
    who = " & ".join(names) if len(names) <= 2 else f"{names[0]} et al."
    return f"{who} {1900 + int(year[0])}"


def acker_hbeta() -> dict[str, dict[str, Any]]:
    """The band total of the observed H-beta flux in erg cm-2 s-1 that Acker 1992
    compiles, by PN G designation. The citation names the works that the row's
    reference codes give in `refs.dat`; a private communication of the catalogue's
    own authors is Acker's own."""
    directory = NEBULAE_DIR / "acker-1992"
    refs: dict[str, list[str]] = {}
    with gzip.open(directory / "refs.dat.gz", "rt", encoding="latin-1") as f:
        for line in f:
            refs.setdefault(line[:8].replace(" ", ""), []).append(line[8:].strip())
    named = {}
    for code, lines in refs.items():
        text = re.sub(r"\s+", " ", " ".join(lines)).removeprefix("== ")
        authors, _, rest = text.partition("<")
        named[code] = f"{_acker_short(code, authors)}, {rest.partition('>')[0].strip()}"
    found = {}
    with gzip.open(directory / "hbeta.dat.gz", "rt", encoding="latin-1") as f:
        for line in f:
            if not line[12:18].strip():
                continue
            codes = ["".join(c.split()) for c in line[27:64].split(",") if c.strip()]
            works = [named[c] for c in codes if c in named and c not in ACKER_OWN]
            found[line[:10]] = {
                "flux_cgs": 10 ** float(line[12:18]),
                "observed": True,
                **(
                    cited(
                        f"{'; '.join(works)} (compiled in {ACKER_1992})",
                        *works,
                        ACKER_1992,
                    )
                    if works
                    else cited(ACKER_1992)
                ),
            }
    return found


def danehkar() -> Iterator[Geometry]:
    """Danehkar 2022: SHAPE meshes of 14 PNe with [WR] central stars.

    Each mesh is in its model frame, the symmetry axis on z, in unstated units. Its
    largest |z| outside the tenuous parts is the paper's r_out, which sets the
    scale; the equatorial extent then matches r_opt within about 20%. SHAPE turns
    velocity into depth by the homologous law in arcsec, so the whole shape scales
    with distance.
    """
    meshes = _zip_texts(
        NEBULAE_DIR
        / "danehkar-2022-wr-pn"
        / "astroneb"
        / "WR_PN_Kinematic_Models-1.3.zip",
        ".x3d",
    )
    hbeta = acker_hbeta()
    for key, wr in DANEHKAR.items():
        vertices, triangles = _x3d_mesh(meshes[f"{key}.x3d"])
        label = _components(len(vertices), triangles)
        reach = np.array(
            [
                np.hypot(*vertices[label == k, :2].T).max()
                for k in range(label.max() + 1)
            ]
        )
        kept = np.argsort(-reach)[wr.tenuous :]
        keep = np.isin(label, kept)
        if wr.tenuous:
            logger.info(
                "%s: left out %d tenuous mesh parts, %d of %d vertices",
                wr.name,
                wr.tenuous,
                (~keep).sum(),
                len(keep),
            )
        triangles = triangles[keep[triangles[:, 0]]]
        scale = wr.r_out_pc / np.abs(vertices[keep, 2]).max()
        turn = _rotation(wr.inclination, wr.pa)
        points, weights, cell = _surface(vertices * scale @ turn.T, triangles)
        total = hbeta.get(wr.png)
        lacks = ["brightness over the surface", "per-line light"]
        if total is None:
            lacks.append("a published H-beta total (not in Acker 1992)")
        if wr.tenuous:
            lacks.append(
                "the paper's tenuous halo or spheroid, left out: even brightness "
                "would give it most of the light"
            )
        yield Geometry(
            key=f"danehkar-{key}",
            points=points,
            weights=weights,
            cell=cell,
            smooth=True,
            budget=2000,
            identity={"png": wr.png, "names": [wr.name]},
            header={
                "kind": "measured",
                "source": DANEHKAR_2022,
                "data": f"https://zenodo.org/records/6032650 (figure5/{key}.x3d)",
                "licence": {
                    "id": None,
                    "note": "Zenodo says other-open; the repository has no licence file",
                },
                "centre": {"what": "the central star", "icrs_deg": None},
                "reference_distance_pc": wr.distance_pc,
                "depth_scales_with_distance": True,
                "lighting": "emission",
                "extinction": None
                if wr.c_hbeta is None
                else {
                    "c_hbeta": wr.c_hbeta,
                    **cited(
                        f"{DANEHKAR_2022}, Sect. 2, from Danehkar 2021", DANEHKAR_2022
                    ),
                },
                "brightness": EVEN,
                "assumes": [
                    "homologous expansion fitted by eye to P-V diagrams and channel maps",
                    (
                        f"scale: largest polar extent = r_out {wr.r_out_pc} pc at "
                        f"{wr.distance_pc:.0f} pc (Table 5)"
                    ),
                    (
                        f"axis at i = {wr.inclination} deg, PA = {wr.pa} deg (Table 4); "
                        "the sign of i and the turn about the axis are not stated"
                    ),
                ],
                "lacks": lacks,
            },
            bands=[{"id": "hbeta", "lines": ["hbeta"], "total": total}],
        )


# ---------------------------------------------------------------- PNe rebuilt from papers

SANTANDER_GARCIA_2008 = (
    "Santander-Garcia et al. 2008, A&A 485, 117, doi 10.1051/0004-6361:20079212"
)
GUERRERO_2004 = "Guerrero, Jaxon & Chu 2004, AJ 128, 1705, doi 10.1086/423913"
# Distance in AU that 1 km/s covers in a Julian year: an angle in arcsec at 1 kpc
# after division by 1000.
AU_PER_KM_S_YEAR = 3.15576e7 / 1.495978707e8
# Side of one grid cell of the meridional plane, in arcsec.
REBUILT_STEP_ARCSEC = 0.25
SOLAR_MASS_G = 1.989e33
# Gas mass per electron for solar abundances: 1.4 / 1.1 hydrogen masses.
GAS_MASS_PER_ELECTRON_G = 1.4 / 1.1 * 1.6735e-24


def _revolve(
    emissivity: Callable[[np.ndarray, np.ndarray], np.ndarray],
    reach: tuple[float, float],
    step: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Samples of an axisymmetric model with its symmetry axis on z.

    `emissivity` gives the light per unit volume at cylinder radius rho and height
    z. The meridional plane is cut into square cells of side `step` out to `reach`
    (rho, |z|). Each cell turns about the axis into samples about `step` apart,
    each ring from its own random start, so no plane through the axis holds more
    samples than another. Each sample's weight is the light of its part of the ring.
    """
    n_rho, n_z = (int(np.ceil(r / step)) + 1 for r in reach)
    rho = (np.arange(n_rho) + 0.5) * step
    z = (np.arange(-n_z, n_z) + 0.5) * step
    rho, z = (a.ravel() for a in np.meshgrid(rho, z, indexing="ij"))
    light = emissivity(rho, z) * 2 * np.pi * rho * step * step
    keep = light > 0
    rho, z, light = rho[keep], z[keep], light[keep]
    count = np.maximum(1, np.round(2 * np.pi * rho / step)).astype(np.int64)
    cell = np.repeat(np.arange(len(rho)), count)
    k = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count)
    start = np.random.default_rng(0).random(len(rho))
    phi = 2 * np.pi * (k + start[cell]) / count[cell]
    points = np.column_stack(
        (rho[cell] * np.cos(phi), rho[cell] * np.sin(phi), z[cell])
    )
    return points, (light / count)[cell]


@dataclass(frozen=True)
class _Lobes:
    """A pair of lobes on the Solf & Ulrich (1985) surface.

    The surface is r = tD^-1 (v_eq + (v_pol - v_eq) sin|theta|^gamma), with r an
    angle and theta the latitude. The wall is `thickness` thick along the surface
    normal, centred on it, and cut to the latitudes the model emits at.
    """

    age_per_kpc: float
    v_polar: float
    v_equator: float
    gamma: float
    latitudes_deg: tuple[float, float]
    thickness_arcsec: float
    density: float
    filled: float

    def speed(self, latitude_deg: np.ndarray | float) -> np.ndarray:
        """Expansion speed in km/s at a latitude."""
        sine = np.sin(np.radians(latitude_deg))
        return self.v_equator + (self.v_polar - self.v_equator) * sine**self.gamma

    def curve(self) -> np.ndarray:
        """Points of the surface in the meridional plane (rho, z), in arcsec."""
        lat = np.linspace(*self.latitudes_deg, 4000)
        r = self.age_per_kpc * self.speed(lat) * AU_PER_KM_S_YEAR / 1000.0
        lat = np.radians(lat)
        half = np.column_stack((r * np.cos(lat), r * np.sin(lat)))
        return np.r_[half, half * (1.0, -1.0)]

    def light(self, rho: np.ndarray, z: np.ndarray) -> np.ndarray:
        """Density squared times the filled fraction inside the wall, else 0."""
        distance = KDTree(self.curve()).query(np.column_stack((rho, z)))[0]
        lat = np.degrees(np.arctan2(np.abs(z), rho))
        low, high = self.latitudes_deg
        wall = (distance <= self.thickness_arcsec / 2) & (lat >= low) & (lat <= high)
        return np.where(wall, self.density**2 * self.filled, 0.0)


# Santander-Garcia et al. 2008: Table 1 (outer lobes) and Table 2 (inner lobes),
# p. 4; wall thickness, typical densities and the outer lobes' filled fraction,
# Sect. 6.2, p. 8. The inner lobes fill their walls, as the paper assumes there.
HEN2_104_LOBES = {
    "outer": _Lobes(1300, 230, 12, 3.2, (0, 52), 3.4, 350, 0.34),
    "inner": _Lobes(1100, 90, 11.3, 4.5, (25, 39), 0.9, 600, 1.0),
}
# Ionized mass of each pair of lobes, Sect. 6.2, pp. 8-9.
HEN2_104_PAPER_MASS_MSUN = {"outer": 0.08, "inner": 4.6e-3}
HEN2_104_INCLINATION_DEG = 58.0
HEN2_104_PA_DEG = 122.0
HEN2_104_DISTANCE_PC = 3300.0
# Observed totals of the nebula with the unresolved core subtracted (Sect. 2.1, p. 2).
HEN2_104_TOTALS = {"halpha": (["halpha"], 3.6e-12), "nii": (["nii_6584"], 2.1e-12)}


def _rebuilt(
    key: str,
    model: np.ndarray,
    weights: np.ndarray,
    inclination: float,
    pa: float,
    distance_pc: float,
    budget: int,
    names: list[str],
    png: str,
    header: dict[str, Any],
    bands: list[dict[str, Any]] | None = None,
) -> Geometry:
    """A rebuilt model in arcsec, turned and scaled into the shape frame, with the
    header fields that every rebuilt PN shares. Without `bands`, the one band is
    H-beta with Acker's total. Every band has the model's light."""
    pc_per_arcsec = ARCSEC * distance_pc
    lacks = list(header["lacks"])
    if bands is None:
        total = acker_hbeta().get(png)
        if total is None:
            lacks.append("a published H-beta total (not in Acker 1992)")
        bands = [{"id": "hbeta", "lines": ["hbeta"], "total": total}]
    lacks.append(
        "per-line light"
        if len(bands) == 1
        else "line ratios that change across the nebula: every band has one shape"
    )
    return Geometry(
        key=key,
        points=model * pc_per_arcsec @ _rotation(inclination, pa).T,
        weights=np.repeat(weights[:, None], len(bands), axis=1),
        cell=np.full(3, REBUILT_STEP_ARCSEC * pc_per_arcsec),
        smooth=True,
        budget=budget,
        identity={"png": png, "names": names},
        header={
            "kind": "rebuilt-from-paper",
            "data": None,
            "licence": {
                "id": None,
                "note": "built from the numbers printed in the paper; no data file",
            },
            "centre": {"what": "the central star", "icrs_deg": None},
            "reference_distance_pc": distance_pc,
            "depth_scales_with_distance": True,
            "lighting": "emission",
            **header,
            "lacks": lacks,
        },
        bands=bands,
    )


def hen2_104() -> Iterator[Geometry]:
    """Santander-Garcia et al. 2008: the outer and inner lobes of Hen 2-104.

    Each pair of lobes is a Solf & Ulrich surface with a wall of the measured
    thickness. Light per unit volume is density squared, as in the paper's own
    synthetic images (Sect. 6.2), times the filled fraction of the volume.
    """
    outer, inner = HEN2_104_LOBES["outer"], HEN2_104_LOBES["inner"]
    reach = np.max([np.abs(lobe.curve()).max(axis=0) for lobe in (outer, inner)], 0)
    reach = tuple(reach + max(outer.thickness_arcsec, inner.thickness_arcsec))
    model, weights = _revolve(
        lambda rho, z: outer.light(rho, z) + inner.light(rho, z),
        reach,
        REBUILT_STEP_ARCSEC,
    )
    # Light is density squared times volume, so a pair's light is its density times
    # its gas mass, in one unit.
    outer_light = _revolve(outer.light, reach, REBUILT_STEP_ARCSEC)[1].sum()
    outer_share = outer_light / weights.sum()
    cm_per_arcsec = ARCSEC * HEN2_104_DISTANCE_PC * PC_CM
    outer_mass = (
        outer_light / outer.density * cm_per_arcsec**3 * GAS_MASS_PER_ELECTRON_G
    ) / SOLAR_MASS_G
    paper = HEN2_104_PAPER_MASS_MSUN
    paper_share = paper["outer"] * outer.density
    paper_share /= paper_share + paper["inner"] * inner.density
    # The rings expand fastest at the inner lobes' highest latitude.
    top = inner.latitudes_deg[1]
    ring_speed = float(inner.speed(top))
    table1_ring_speed = float(replace(inner, v_polar=outer.v_polar).speed(top))
    citation = f"{SANTANDER_GARCIA_2008}, Sect. 2.1, p. 2"
    yield _rebuilt(
        "hen2-104",
        model,
        weights,
        HEN2_104_INCLINATION_DEG,
        HEN2_104_PA_DEG,
        HEN2_104_DISTANCE_PC,
        budget=3000,
        names=["Hen 2-104", "Southern Crab"],
        png="315.4+09.4",
        bands=[
            {
                "id": band,
                "lines": lines,
                "total": {
                    "flux_cgs": flux,
                    "observed": True,
                    **cited(citation, SANTANDER_GARCIA_2008),
                    "note": "the nebula only: the paper subtracts the unresolved core",
                },
            }
            for band, (lines, flux) in HEN2_104_TOTALS.items()
        ],
        header={
            "source": SANTANDER_GARCIA_2008,
            "extinction": {
                "a_v": 3.0,
                **cited(
                    f"{SANTANDER_GARCIA_2008}, Sect. 6.2: the mean of Lutz et al. 1989 "
                    "and Freitas Pacheco & Costa 1996",
                    SANTANDER_GARCIA_2008,
                ),
            },
            "brightness": "density squared times the filled fraction of the "
            "volume, one typical density per pair of lobes",
            "assumes": [
                (
                    "homologous expansion: the model's radius is an angle, velocity "
                    "times tD^-1, so all axes scale with distance"
                ),
                (
                    f"outer lobes: Solf & Ulrich surface with tD^-1 "
                    f"{outer.age_per_kpc:g} yr/kpc, v_pol {outer.v_polar:g} km/s, "
                    f"v_eq {outer.v_equator:g} km/s, gamma {outer.gamma:g}, "
                    f"latitudes up to {outer.latitudes_deg[1]:g} deg (Table 1, p. 4)"
                ),
                (
                    f"inner lobes: tD^-1 {inner.age_per_kpc:g} yr/kpc, v_pol "
                    f"{inner.v_polar:g} km/s, v_eq {inner.v_equator:g} km/s, gamma "
                    f"{inner.gamma:g}, latitudes {inner.latitudes_deg[0]:g} to "
                    f"{inner.latitudes_deg[1]:g} deg (Table 2, p. 4). Table 2 prints "
                    "210-250 as the range of v_pol, the range of Table 1. With "
                    f"{inner.v_polar:g} km/s the rings expand at {ring_speed:.0f} "
                    f"km/s at {top:g} deg, near the maximum of ~25 km/s of Sect. 3; "
                    f"{outer.v_polar:g} km/s would give {table1_ring_speed:.0f}"
                ),
                (
                    f"symmetry axis at {HEN2_104_INCLINATION_DEG:g} deg to the line "
                    f"of sight (Tables 1, 2) along PA {HEN2_104_PA_DEG:g} deg, the "
                    "nebula's long axis (Fig. 4, p. 5). The model is symmetric "
                    "about its centre, so the nearer lobe does not change it"
                ),
                (
                    f"walls {outer.thickness_arcsec:g} arcsec (outer) and "
                    f"{inner.thickness_arcsec:g} arcsec (inner) thick (Sect. 6.2, "
                    "p. 8), centred on the surface and measured along its normal"
                ),
                (
                    f"density {outer.density:g} cm-3 (outer) and {inner.density:g} "
                    "cm-3 (inner), the paper's typical values; gas fills "
                    f"{outer.filled:.0%} of the outer lobes' volume and "
                    f"{inner.filled:.0%} of the inner lobes' (Sect. 6.2, p. 8)"
                ),
                (
                    f"the outer lobes hold {outer_share:.0%} of the light. Their "
                    f"walls give them {outer_mass:.2f} Msun of gas, "
                    f"{outer_mass / paper['outer']:.1f} times the paper's "
                    f"{paper['outer']:g} Msun (Sect. 6.2, pp. 8-9). With the "
                    f"paper's masses they would hold {paper_share:.0%}"
                ),
                (
                    f"a distance of {HEN2_104_DISTANCE_PC / 1000:g} kpc, the "
                    "paper's expansion parallax (Sect. 4.2, p. 6)"
                ),
            ],
            "lacks": [
                "the polar jets and their knots: the paper shows them in figures only",
                "the rings on the inner lobes' walls: figure only (Fig. 5)",
                (
                    "the knots and filaments of the outer lobes: their gas is spread "
                    "evenly through the wall"
                ),
                "the density map of the inner lobes (Fig. 9)",
                "the core: the symbiotic Mira, its companion and their dense envelope",
            ],
        },
    )


# Guerrero et al. 2004, Table 1 (p. 5): full axes (minor, major) in arcsec, and the
# major axes' angle to the line of sight and position angle.
NGC7662_INNER_ARCSEC = (13.0, 19.7)
NGC7662_OUTER_ARCSEC = (28.0, 33.6)
NGC7662_INCLINATION_DEG = 50.0
NGC7662_PA_DEG = 45.0
NGC7662_DISTANCE_PC = 800.0
# Inner shell: thickness at 800 pc (Sect. 4, p. 4) and constant density.
NGC7662_INNER_THICKNESS_PC = 0.012
NGC7662_INNER_DENSITY = 5000.0
# Inner shell over outer shell density where they meet (Sect. 4).
NGC7662_DENSITY_CONTRAST = 2.0


def ngc7662() -> Iterator[Geometry]:
    """Guerrero et al. 2004: the inner and outer shells of NGC 7662.

    Both shells are prolate ellipsoids with the major axis on z. Table 1 gives
    each shell's outer edge. The inner shell has a constant thickness inward from
    its ellipsoid, at constant density. The outer shell fills the space between the
    two ellipsoids. Its density falls as 1/r over concentric sub-shells of the
    outer ellipsoid's shape, from the inner shell's density over the contrast at the
    inner shell's equator. Light per unit volume is density squared.
    """
    (b_in, a_in), (b_out, a_out) = (
        np.array(axes) / 2 for axes in (NGC7662_INNER_ARCSEC, NGC7662_OUTER_ARCSEC)
    )
    t = NGC7662_INNER_THICKNESS_PC / NGC7662_DISTANCE_PC / ARCSEC
    outer_density = NGC7662_INNER_DENSITY / NGC7662_DENSITY_CONTRAST

    def inside(rho, z, b, a):
        return (rho / b) ** 2 + (z / a) ** 2 <= 1

    def light(rho, z):
        inner = inside(rho, z, b_in, a_in)
        inner_shell = inner & ~inside(rho, z, b_in - t, a_in - t)
        outer_shell = inside(rho, z, b_out, a_out) & ~inner
        sub_shell = np.hypot(rho, z * b_out / a_out)
        density = np.where(inner_shell, NGC7662_INNER_DENSITY, 0.0)
        density[outer_shell] = outer_density * b_in / sub_shell[outer_shell]
        return density**2

    model, weights = _revolve(light, (b_out, a_out), REBUILT_STEP_ARCSEC)
    (inner_minor, inner_major), (outer_minor, outer_major) = (
        NGC7662_INNER_ARCSEC,
        NGC7662_OUTER_ARCSEC,
    )
    yield _rebuilt(
        "ngc7662",
        model,
        weights,
        NGC7662_INCLINATION_DEG,
        NGC7662_PA_DEG,
        NGC7662_DISTANCE_PC,
        budget=2000,
        names=["NGC 7662", "Blue Snowball"],
        png="106.5-17.6",
        header={
            "source": GUERRERO_2004,
            "extinction": {
                "c_hbeta": 0.10,
                **cited(f"{GUERRERO_2004}, Sect. 3.3", GUERRERO_2004),
            },
            "brightness": "density squared, from the paper's density profile",
            "assumes": [
                (
                    "homologous expansion: the shells' sizes are angles, so all axes "
                    "scale with distance"
                ),
                (
                    f"two prolate ellipsoids, inner {inner_minor:g} x "
                    f"{inner_major:g} arcsec and outer {outer_minor:g} x "
                    f"{outer_major:g} arcsec full axes (Table 1, p. 5). Each is its "
                    "shell's outer edge: the outer one is the outermost layer "
                    f"(Sect. 3.2, p. 2), and {inner_minor:g} arcsec fits the rim's "
                    "12.4 arcsec in the images (Sect. 3.1)"
                ),
                (
                    f"major axes at {NGC7662_INCLINATION_DEG:g} deg to the line of "
                    f"sight along PA {NGC7662_PA_DEG:g} deg, the north-east end "
                    "toward us (Table 1; Sect. 3.2, p. 2). The paper assumes the "
                    "outer shell's inclination equals the inner one's"
                ),
                (
                    f"inner shell {NGC7662_INNER_THICKNESS_PC:g} pc thick at "
                    f"{NGC7662_DISTANCE_PC:g} pc (Sect. 4, p. 4), inward from its "
                    "ellipsoid: its inner edge is the ellipsoid with semi-axes that "
                    "much shorter. The cavity inside it is empty"
                ),
                (
                    "outer shell fills the space between the two ellipsoids, as an "
                    "envelope attached to the inner shell (Sect. 3.1) and filled with "
                    "gas (abstract)"
                ),
                (
                    f"density {NGC7662_INNER_DENSITY:g} cm-3 in the inner shell "
                    "(Sect. 3.3, p. 3). In the outer shell it falls as 1/r (index "
                    "1, Sect. 3.3) on concentric sub-shells of the outer "
                    f"ellipsoid's shape, from {outer_density:g} cm-3 at the inner "
                    f"shell's equator: the density contrast of "
                    f"~{NGC7662_DENSITY_CONTRAST:g} (Sect. 4)"
                ),
                (
                    f"a distance of {NGC7662_DISTANCE_PC:g} pc (Hajian & Terzian "
                    "1996), the one the paper adopts (Sect. 3.2)"
                ),
            ],
            "lacks": [
                "the FLIERs, which the paper leaves out",
                "the faint halo, 134 arcsec across (Chu, Jacoby & Arendt 1987)",
                (
                    "the outer shell's small density jumps near 10.8 and 12.2 arcsec "
                    "and its flatter outermost part: figure only (Fig. 4)"
                ),
                "the gas in the central cavity, whose density is not determined",
            ],
        },
    )


READERS = {
    "martin-2021-crab": crab,
    "monteiro-2025-ngc3132": ngc3132,
    "delaney-2010-casa": casa,
    "steffen-2014-homunculus": homunculus,
    "danehkar-2022-wr-pn": danehkar,
    "santander-garcia-2008-hen2-104": hen2_104,
    "guerrero-2004-ngc7662": ngc7662,
}


def hash_rows() -> list[tuple[int, str, str]]:
    """HASH id, PN G designation and usual name of every HASH row."""
    rows = []
    with open(NEBULAE_DIR / "hash" / "pnmain.dat", encoding="latin-1") as f:
        for line in f:
            rows.append((int(line[0:5]), line[6:17].strip(), line[99:130].strip()))
    return rows


def green_names() -> set[str]:
    """The G designations of Green's catalogue."""
    with open(NEBULAE_DIR / "green-2024" / "snrs.dat", encoding="latin-1") as f:
        return {line[:11] for line in f if line.startswith("G")}
