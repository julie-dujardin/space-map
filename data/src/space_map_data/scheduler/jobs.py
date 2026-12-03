"""The scheduler's job table: which sources refresh together, and when.

Each job pairs a set of sources with a schedule (daily-at-UTC or fixed
interval). Providers carry their own freshness window and skip until it
lapses, so a daily pass over a monthly catalogue costs nothing.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from datetime import time as dtime

from space_map_data.constants.providers import PROVIDERS


@dataclass
class DailyAt:
    """Fire once a day at a fixed UTC time."""

    at: dtime

    def initial_next(self, now: datetime) -> datetime:
        target = now.replace(
            hour=self.at.hour, minute=self.at.minute, second=0, microsecond=0
        )
        # Past today's slot → run immediately on startup.
        return max(now, target)

    def advance(self, after: datetime) -> datetime:
        next_target = after.replace(
            hour=self.at.hour, minute=self.at.minute, second=0, microsecond=0
        )
        if next_target <= after:
            next_target += timedelta(days=1)
        return next_target

    def describe(self) -> str:
        return f"daily at {self.at.hour:02d}:{self.at.minute:02d} UTC"

    @property
    def period(self) -> timedelta:
        return timedelta(days=1)


@dataclass
class Every:
    """Fire on startup, then every ``interval``."""

    interval: timedelta

    def initial_next(self, now: datetime) -> datetime:
        return now

    def advance(self, after: datetime) -> datetime:
        return after + self.interval

    def describe(self) -> str:
        return f"every {self.interval}"

    @property
    def period(self) -> timedelta:
        return self.interval


Schedule = DailyAt | Every


@dataclass
class Job:
    name: str
    sources: tuple[str, ...]
    schedule: Schedule
    next_run: datetime = field(init=False)

    def init(self, now: datetime) -> None:
        self.next_run = self.schedule.initial_next(now)

    def label(self) -> str:
        return self.name


# Every source in ALL_SOURCES belongs to exactly one job — a provider that
# nobody schedules silently rots, which is what this table exists to prevent.
# Grouping is by what the data is, and each group runs often enough that its
# slowest member can expire: providers carry their own freshness window and
# skip until it lapses, so a daily pass over a monthly catalogue costs nothing.
JOBS: list[Job] = [
    Job(
        name="celestrak",
        sources=(PROVIDERS.CELESTRAK,),
        schedule=DailyAt(dtime(hour=12, minute=0)),
    ),
    # Space-Track GP fetch — kept off the top/bottom of the hour per their API
    # guidelines (they explicitly reject :00/:30 for hourly element queries).
    Job(
        name="spacetrack",
        sources=(PROVIDERS.SPACETRACK,),
        schedule=DailyAt(dtime(hour=12, minute=17)),
    ),
    # Local syntheses, scheduled behind the element fetch they consume. None of
    # them can skip wholesale; each short-circuits per probe on a stored hash.
    Job(
        name="ephemerides",
        sources=(
            PROVIDERS.SPICE_SPACETRACK_TLE,
            PROVIDERS.SPICE_PROBES_PROPAGATION,
            PROVIDERS.SPICE_DEEPCAT,
            PROVIDERS.SPICE_SMALL_BODY_CHEBYSHEV,
        ),
        schedule=DailyAt(dtime(hour=13, minute=0)),
    ),
    Job(
        name="earth_clouds",
        sources=(PROVIDERS.EARTH_CLOUDS,),
        schedule=Every(timedelta(hours=3)),
    ),
    # Object catalogues. Freshness windows run from a day (GCAT, SBDB) to a
    # month (SsODNet, AsterSat).
    Job(
        name="catalogues",
        sources=(
            PROVIDERS.GCAT,
            PROVIDERS.GCAT_DEEP,
            PROVIDERS.SBDB,
            PROVIDERS.SBDB_MOONS,
            PROVIDERS.ASTERSAT,
            PROVIDERS.JOHNSTON,
            PROVIDERS.SSODNET,
            PROVIDERS.JPL_SATELLITE_DISCOVERY,
            PROVIDERS.JPL_SATELLITE_PHYSICAL,
        ),
        schedule=DailyAt(dtime(hour=3, minute=0)),
    ),
    # Ordered: SIMBAD reads the three catalogues, and Gaia reads SIMBAD.
    Job(
        name="exoplanets",
        sources=(
            PROVIDERS.EXOPLANET_ARCHIVE,
            PROVIDERS.EXOPLANET_EU,
            PROVIDERS.OPEN_EXOPLANET_CATALOGUE,
            PROVIDERS.EXOPLANET_SIMBAD,
            PROVIDERS.EXOPLANET_GAIA,
            PROVIDERS.NAME_EXO_WORLDS,
        ),
        schedule=DailyAt(dtime(hour=6, minute=0)),
    ),
    # Kernels and reference tables. The slowest window here is GVP at 45 days;
    # the rest are one-shots that re-check cheaply and repair a missing file.
    Job(
        name="references",
        sources=(
            PROVIDERS.SPICE,
            PROVIDERS.SPICE_PROBES,
            PROVIDERS.SPICE_HORIZONS_SYNTH,
            PROVIDERS.IAU_NOMENCLATURE,
            PROVIDERS.GVP,
            PROVIDERS.INGENUITY,
            PROVIDERS.EARTH_WATER,
            PROVIDERS.TEXTURE_SOURCES,
            PROVIDERS.BJJ_RINGS,
            PROVIDERS.LAUNCH_PERFORMANCE,
            PROVIDERS.PSG_ATMOSPHERE,
            PROVIDERS.MANUAL,
        ),
        schedule=DailyAt(dtime(hour=4, minute=0)),
    ),
    # Ordered: Wikidata fetches the entities of the star and planet items,
    # Wikipedia reads the entity files Wikidata writes, and Commons reads both.
    # Wikidata resolves its other QIDs against the ingest database, so this job
    # only finds new entities where that database is current.
    Job(
        name="wiki",
        sources=(
            PROVIDERS.WIKIDATA_STARS,
            PROVIDERS.WIKIDATA_EXOPLANETS,
            PROVIDERS.WIKIDATA,
            PROVIDERS.WIKIPEDIA,
            PROVIDERS.COMMONS,
        ),
        schedule=DailyAt(dtime(hour=5, minute=0)),
    ),
    # Large mirrors that never expire — scheduled for the first fill and for
    # repair after a partial one, not for updates.
    Job(
        name="models",
        sources=(
            PROVIDERS.NASA_3D,
            PROVIDERS.ESA_3D,
            PROVIDERS.BODY_SHAPES,
            PROVIDERS.DAMIT,
            PROVIDERS.TEXTURE_FILES,
        ),
        schedule=Every(timedelta(days=7)),
    ),
    # Star catalogues. Only the IAU name list, SIMBAD, WDS, MSC, ORB6 and SBX
    # change. The scheduler's record limit stops a Gaia table after its first
    # chunks, and the XP metallicities fetch nothing under it, so fill the
    # Gaia tables from the CLI. Ordered: the Gaia tables after gaia_dr3_source
    # read its chunks, the SIMBAD and Gaia queries of PASTEL, the GCVS and
    # SPICY read the stellar parameter catalogues, SIMBAD reads the IAU names,
    # the Gaia rows of the named stars come from SIMBAD, and their distances
    # from those rows.
    Job(
        name="stars",
        sources=(
            PROVIDERS.GAIA_DR3_SOURCE,
            PROVIDERS.GAIA_ASTROPHYSICAL_PARAMETERS,
            PROVIDERS.GAIA_FLAME_SPEC,
            PROVIDERS.GAIA_FIDELITY,
            PROVIDERS.GAIA_XP_METALLICITY,
            PROVIDERS.GAIA_CROSS_MATCH,
            PROVIDERS.GAIA_TWO_BODY_ORBIT,
            PROVIDERS.GAIA_BINARY_MASSES,
            PROVIDERS.GAIA_OBA_GOLDEN_SAMPLE,
            PROVIDERS.CDS_STAR_CATALOGUES,
            PROVIDERS.STELLAR_PARAMETER_CATALOGUES,
            PROVIDERS.STELLAR_MODEL_CATALOGUES,
            PROVIDERS.PASTEL_SIMBAD,
            PROVIDERS.GCVS_SIMBAD,
            PROVIDERS.SPICY_GAIA,
            PROVIDERS.IAU_STAR_NAMES,
            PROVIDERS.SIMBAD_STARS,
            PROVIDERS.GAIA_NAMED_STARS,
            PROVIDERS.BAILER_JONES_DISTANCES,
            PROVIDERS.ULTRACOOLSHEET,
            PROVIDERS.WDS,
            PROVIDERS.MSC,
            PROVIDERS.EL_BADRY_BINARIES,
            PROVIDERS.ORB6,
            PROVIDERS.SBX,
            PROVIDERS.OBRIEN_WHITE_DWARFS,
        ),
        schedule=Every(timedelta(days=7)),
    ),
    # Catalogues of the other objects outside the solar system. Each manifest
    # entry carries its own refresh time, and most have none. Ordered: the
    # SIMBAD query of the ATNF pulsars reads the stellar remnant catalogues.
    Job(
        name="deep_sky",
        sources=(
            PROVIDERS.GALAXY_CATALOGUES,
            PROVIDERS.STAR_CLUSTER_CATALOGUES,
            PROVIDERS.NEBULA_CATALOGUES,
            PROVIDERS.STELLAR_REMNANT_CATALOGUES,
            PROVIDERS.ATNF_SIMBAD,
            PROVIDERS.BLACK_HOLE_CATALOGUES,
            PROVIDERS.TRANSIENT_CATALOGUES,
            PROVIDERS.SIMBAD_OBJECTS,
            PROVIDERS.WIKIDATA_SIMBAD_IDS,
        ),
        schedule=Every(timedelta(days=7)),
    ),
    # Sky cultures, each at a pinned commit, so a pass fetches only after a
    # change of the commit. Ordered: the SIMBAD names come from Bucur's files.
    Job(
        name="skycultures",
        sources=(
            PROVIDERS.STELLARIUM_SKYCULTURES,
            PROVIDERS.BUCUR_CONSTELLATIONS,
            PROVIDERS.SKYCULTURE_SIMBAD,
        ),
        schedule=Every(timedelta(days=7)),
    ),
    # Dust maps for the 3D Milky Way, 25 GB in all. They never expire. The
    # scheduler's record limit stops a provider before its first fetch, so fill
    # them from the CLI.
    Job(
        name="dust_maps",
        sources=(
            PROVIDERS.EDENHOFER_DUST,
            PROVIDERS.BAYESTAR_DUST,
            PROVIDERS.DECAPS_DUST,
            PROVIDERS.PLANCK_DUST,
            PROVIDERS.GAIA_EXTINCTION_MAP,
            PROVIDERS.EXPLORE_DUST,
            PROVIDERS.DHARMAWARDENA_DUST,
        ),
        schedule=Every(timedelta(days=7)),
    ),
    # Ionised gas for the 3D Milky Way, 4.4 GB, filled from the CLI like the dust.
    Job(
        name="emission_maps",
        sources=(
            PROVIDERS.MCCALLUM_HALPHA,
            PROVIDERS.FINKBEINER_HALPHA,
            PROVIDERS.WISE_HII,
        ),
        schedule=Every(timedelta(days=7)),
    ),
]


def revisit_period(source: str) -> timedelta:
    """How long a lapsed source waits, at most, for the scheduler's next pass."""
    for job in JOBS:
        if source in job.sources:
            return job.schedule.period
    raise KeyError(f"{source} is not scheduled")
