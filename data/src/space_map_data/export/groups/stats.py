"""Per-slug stat-card facts that ride no other channel.

Counts, histograms and largest-members already have their own maps into
``write_group_bundles``; this carries the handful of page-specific numbers the
stat row needs and nothing else consumes. One optional field per fact, so a
producer sets only what its family can answer.
"""

from dataclasses import asdict, dataclass


@dataclass
class GroupExtraStats:
    """Stat-row facts for one group slug. Unset fields stay out of the bundle."""

    # Rockets: the families that flew in the last two calendar years.
    active_count: int | None = None
    # Earth orbit zones: typical perigee of the population, in km.
    median_perigee_km: float | None = None
    # Small-body flags: typical Earth MOID, in AU — how close the population comes.
    median_moid_au: float | None = None
    # Planets / dwarf planets categories: moons hosted across the category.
    moon_total: int | None = None
    # Moons category: distinct planet/dwarf hosts.
    host_count: int | None = None
    # Categories whose page is a list of child groups (Comets → split families,
    # Probes → missions): how many of them there are.
    child_group_count: int | None = None
    # Missions and the Probes category: year of the first launch.
    launch_year: int | None = None
    craft_rockets: list[str] | None = None
    # Launch vehicles: the payloads with a page, which the Payloads tab lists.
    payload_page_count: int | None = None
    # Missions: "operating" | "lost" | "ended", from the primary craft.
    mission_status: str | None = None
    # Split-comet families: year the parent comet was first observed.
    # Ring Systems: the year the earliest system was found (Saturn, 1610).
    discovery_year: int | None = None
    # Ring Systems: rows in the ring catalogue across every system — the rings
    # the tiles count plus the gaps, divisions, ringlets, regions and arcs
    # inside them.
    ring_feature_count: int | None = None
    # Ring Systems: the system reaching furthest from its host, as
    # {primary_type, primary_id, name, span_km}; the card links to its Rings tab.
    widest_rings: dict | None = None
    # Ring Systems: the catalogue tables its counts, spans and masses are read
    # off, as {title, url, organisation} — the page's own credit line, since it
    # ships none of the per-body bundles that carry them.
    ring_sources: list[dict] | None = None
    # Split-comet families: parent perihelion distance, in AU.
    perihelion_au: float | None = None
    # Sky cultures: the page's text, as {text, distribution, credit}.
    culture_text: dict | None = None
    # Star, galaxy and nebula family pages, and their category pages: the
    # reuse tier of the extrasolar values that they show.
    distribution: str | None = None
    # Constellation pages: the figure whose URL is the page's own, as
    # {culture, figure, name}.
    home_figure: dict | None = None
    # Atmospheres: how many kinds of envelope the members between them are —
    # the `atmosphere_type` vocabulary in use, from an exosphere to a stellar
    # atmosphere. The chart below plots pressure, so it says nothing about this.
    atmosphere_type_count: int | None = None
    # Atmospheres: the body whose drawn stack reaches highest, as
    # {primary_type, primary_id, name, km}. Uranus, whose stratosphere is 4,000 km
    # over a 50 km troposphere.
    tallest_atmosphere: dict | None = None
    # Oceans: every ocean on the page added up, in km³. The card reads as a
    # multiple of Earth's, which is the only figure that makes the number mean
    # anything — and Earth's is the fifth largest of the nine.
    ocean_volume_km3: float | None = None
    # Oceans: the thickest one, as {primary_type, primary_id, name, thickness_km}.
    # Not what the chart plots — that is volume, which a large cold moon wins on
    # area as much as on depth.
    deepest_ocean: dict | None = None
    # Volcanism: the bodies caught in the act, by name. A list rather than a
    # count because four is few enough that a reader wants to know which, and
    # the card puts them in its tooltip. `erupting_now` holds their global
    # names, as deployed clients read it. `erupting_now_refs` links them, as
    # {primary_type, primary_id, name}.
    erupting_now: list[str] | None = None
    erupting_now_refs: list[dict] | None = None
    # Volcanism / Tidal heating: the body losing the most heat, as
    # {primary_type, primary_id, name, watts}. Io on both, for one reason.
    hottest_body: dict | None = None
    # Volcanism: vents, edifices and thermal sources anyone has mapped, summed
    # over the members. What counts as one is each survey's definition.
    known_centres: int | None = None
    # Tectonics: how many ways a crust behaves across the members — five, with
    # Earth alone in one of them. Not the chart, which is the tally per style.
    tectonic_style_count: int | None = None
    # Tectonics: members whose crust is moving now rather than probably or once.
    tectonic_active_count: int | None = None
    # Magnetic fields: members generating one now, as opposed to induced,
    # remanent, or absent.
    dynamo_count: int | None = None
    # Magnetic fields: strongest surface field, as {..., tesla}. Non-detection
    # bounds are excluded — Titan's 0.78 nT is how tightly nobody found one.
    strongest_field: dict | None = None
    # Magnetic fields: the dipole furthest off its rotation axis, as
    # {..., degrees}. Uranus, at 59°.
    most_tilted_field: dict | None = None
    # Tidal heating: members whose heat budget the tide is, rather than
    # contributes to.
    tide_dominant_count: int | None = None
    # Radiation: members a dosimeter has actually been landed on and read out
    # as a dose to a body, by name. Three of seven, and the card names them
    # because the state of the subject is the page's first fact. Everything
    # else here is a transport code's output. `radiation_measured` holds their
    # global names, as deployed clients read it. `radiation_measured_refs`
    # links them, as {primary_type, primary_id, name}.
    radiation_measured: list[str] | None = None
    radiation_measured_refs: list[dict] | None = None
    # Radiation: the least irradiated surface, as {..., sv_per_day}. Venus,
    # nine orders below Earth's ground under a hundred thousand g/cm² of CO₂.
    # The chart cannot show it — its bar is zero pixels against the Moon's.
    quietest_surface: dict | None = None
    # Radiation: the works every dose on the page is read off, as
    # {title, url, note}. The page's own bibliography — its figures come from
    # papers rather than from a catalogue, and no member bundle carries them.
    radiation_sources: list[dict] | None = None

    # Star families: the stars that a catalogued classification puts in the
    # family, and the others that an estimate puts there. member_count is
    # their sum, as no star is in both. Stars category: the stars with a
    # family; its member_count is every star.
    published_star_count: int | None = None
    estimated_star_count: int | None = None
    # Stars category: the star with an entry and the largest radius, as
    # {primary_type, primary_id, name, radius_sun}.
    largest_star: dict | None = None
    # Planet families: the planets that measured values put in the family,
    # and the others that need an estimate. member_count is their sum.
    # Planets category: the planets with a published family, and the others
    # with an estimated family.
    published_planet_count: int | None = None
    estimated_planet_count: int | None = None
    # Planets category: its planets of the Solar System, and its exoplanets.
    # member_count is their sum.
    solar_member_count: int | None = None
    exoplanet_count: int | None = None
    # Planets category: the planet with the largest measured radius, as
    # {primary_type, primary_id, name, radius_earth}.
    largest_planet: dict | None = None
    # Planets category: the exoplanet found first, as {primary_type, primary_id,
    # name, discovery_year}.
    first_exoplanet: dict | None = None
    # Star Systems category: the systems of three or more stars.
    multiple_star_system_count: int | None = None
    # Planetary Systems category: the systems of two or more planets.
    multi_planet_system_count: int | None = None
    # Star Systems category: the system of the most stars, as {primary_type,
    # primary_id, name, stars}.
    most_stars_system: dict | None = None
    # Planetary Systems category: the exoplanet host with the most planets, as
    # {primary_type, primary_id, name, planets}.
    most_planets_system: dict | None = None
    # Planets category: the planet families that have planets.
    planet_family_count: int | None = None
    # Galaxy families: the galaxies that catalogue values put in the family,
    # and the others that only an estimate (Galaxy Zoo DESI) puts there.
    # member_count is their sum, as no galaxy is in both.
    published_galaxy_count: int | None = None
    estimated_galaxy_count: int | None = None
    # Extrasolar kind pages and the Planets page: the keys of the scatter
    # plots that the page shows (`kind_plots.PLOTS`).
    scatter_plots: list[str] | None = None
    # Extrasolar kind pages: the charts of the values of all their members
    # (`distributions.py`), each {key, unit, scale, edges, counts} or
    # {key, labels, counts}.
    value_charts: list[dict] | None = None
    # Compact, galaxy and nebula kind pages: the members that hold a record,
    # most telling first (`records.py`).
    records: list[dict] | None = None

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None}
