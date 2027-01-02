"""Category groups: the top-level browse tree behind /g/cat-<slug>.

Wikidata-backed nodes whose members are child groups (zones, families, sat
classes) or bodies (planets). Names are set here, not from the singular
lower-case Wikidata label ("planet").
"""

from dataclasses import dataclass

from space_map_data.models.object.sbdb import OrbitClass

CATEGORY_SLUG_PREFIX = "cat-"

# Derived from the SBDB display names so the set can't drift from the enum;
# every other member (Centaurs and TNOs included) counts as an asteroid in
# the browse tree.
COMET_ORBIT_CLASSES: frozenset[OrbitClass] = frozenset(
    c for c in OrbitClass if "Comet" in c.value
)


@dataclass(frozen=True)
class CategorySpec:
    slug: str  # cat-<name>
    name: str  # display name (English; not the singular Wikidata label)
    wikidata_qid: str


ASTRONOMICAL_OBJECTS_SLUG = f"{CATEGORY_SLUG_PREFIX}astronomical-objects"
SOLAR_SYSTEM_SLUG = f"{CATEGORY_SLUG_PREFIX}solar-system"
SATELLITE_SYSTEMS_SLUG = f"{CATEGORY_SLUG_PREFIX}satellite-systems"
STARS_SLUG = f"{CATEGORY_SLUG_PREFIX}stars"
GALAXIES_SLUG = f"{CATEGORY_SLUG_PREFIX}galaxies"
STAR_SYSTEMS_SLUG = f"{CATEGORY_SLUG_PREFIX}star-systems"
PLANETARY_SYSTEMS_SLUG = f"{CATEGORY_SLUG_PREFIX}planetary-systems"
CONSTELLATIONS_SLUG = f"{CATEGORY_SLUG_PREFIX}constellations"
NEBULAE_SLUG = f"{CATEGORY_SLUG_PREFIX}nebulae"
PLANETS_SLUG = f"{CATEGORY_SLUG_PREFIX}planets"
DWARF_PLANETS_SLUG = f"{CATEGORY_SLUG_PREFIX}dwarf-planets"
MOONS_SLUG = f"{CATEGORY_SLUG_PREFIX}moons"
RING_SYSTEMS_SLUG = f"{CATEGORY_SLUG_PREFIX}ring-systems"
ASTEROIDS_SLUG = f"{CATEGORY_SLUG_PREFIX}asteroids"
COMETS_SLUG = f"{CATEGORY_SLUG_PREFIX}comets"
SATELLITES_SLUG = f"{CATEGORY_SLUG_PREFIX}satellites"
DEBRIS_SLUG = f"{CATEGORY_SLUG_PREFIX}debris"
PROBES_SLUG = f"{CATEGORY_SLUG_PREFIX}probes"
SPACECRAFT_SLUG = f"{CATEGORY_SLUG_PREFIX}spacecraft"
ROCKETS_SLUG = f"{CATEGORY_SLUG_PREFIX}rockets"
SURFACE_FEATURES_SLUG = f"{CATEGORY_SLUG_PREFIX}surface-features"
STRUCTURE_ACTIVITY_SLUG = f"{CATEGORY_SLUG_PREFIX}structure-activity"
ATMOSPHERES_SLUG = f"{CATEGORY_SLUG_PREFIX}atmospheres"
OCEANS_SLUG = f"{CATEGORY_SLUG_PREFIX}oceans"
VOLCANISM_SLUG = f"{CATEGORY_SLUG_PREFIX}volcanism"
TECTONICS_SLUG = f"{CATEGORY_SLUG_PREFIX}tectonics"
MAGNETIC_FIELDS_SLUG = f"{CATEGORY_SLUG_PREFIX}magnetic-fields"
TIDAL_HEATING_SLUG = f"{CATEGORY_SLUG_PREFIX}tidal-heating"
RADIATION_SLUG = f"{CATEGORY_SLUG_PREFIX}radiation"

CATEGORIES: tuple[CategorySpec, ...] = (
    # The root of the natural kinds. Its item has an article in all twelve
    # locales.
    CategorySpec(ASTRONOMICAL_OBJECTS_SLUG, "Astronomical Objects", "Q6999"),
    CategorySpec(SOLAR_SYSTEM_SLUG, "Solar System", "Q544"),
    # The barycenter pages: a primary with what orbits it. Its own parent is
    # the Solar System, which is one system up.
    # "satellite system" over "planetary system" (Q206717): the latter is a
    # star with its planets, this one a planetary-mass object with its moons
    # "or its barycenter", which is what these pages are. It costs coverage
    # (four locales have the article, six a label), but the well-covered item
    # describes the wrong system.
    CategorySpec(SATELLITE_SYSTEMS_SLUG, "Satellite Systems", "Q25346003"),
    CategorySpec(STARS_SLUG, "Stars", "Q523"),
    CategorySpec(GALAXIES_SLUG, "Galaxies", "Q318"),
    CategorySpec(STAR_SYSTEMS_SLUG, "Star Systems", "Q595871"),
    CategorySpec(PLANETARY_SYSTEMS_SLUG, "Planetary Systems", "Q206717"),
    CategorySpec(CONSTELLATIONS_SLUG, "Constellations", "Q8928"),
    CategorySpec(NEBULAE_SLUG, "Nebulae", "Q42372"),
    CategorySpec(PLANETS_SLUG, "Planets", "Q634"),
    CategorySpec(DWARF_PLANETS_SLUG, "Dwarf Planets", "Q2199"),  # "dwarf planet"
    CategorySpec(MOONS_SLUG, "Moons", "Q2537"),  # "natural satellite"
    # "planetary ring" over "ring system" (Q28951811): the former has an
    # article in all twelve locales; the latter's Korean sitelink is about a
    # single exoplanet candidate.
    CategorySpec(RING_SYSTEMS_SLUG, "Ring Systems", "Q179792"),
    CategorySpec(ASTEROIDS_SLUG, "Asteroids", "Q3863"),
    CategorySpec(COMETS_SLUG, "Comets", "Q3559"),
    CategorySpec(SATELLITES_SLUG, "Satellites", "Q26540"),
    # Sibling of Satellites: spent stages and breakup fragments SATCAT tracks
    # alongside working payloads.
    CategorySpec(DEBRIS_SLUG, "Space Debris", "Q275450"),
    CategorySpec(PROBES_SLUG, "Probes", "Q26529"),  # "space probe"
    CategorySpec(SPACECRAFT_SLUG, "Spacecraft", "Q40218"),
    # "launch vehicle" over "rocket" (Q41291): that one is also the weapon and
    # the engine.
    CategorySpec(ROCKETS_SLUG, "Rockets", "Q697175"),
    # Parent of the ft- feature-type pages; the QID the IAU descriptor terms
    # hang off (`?item wdt:P361 wd:Q1463003`).
    CategorySpec(SURFACE_FEATURES_SLUG, "Surface Features", "Q1463003"),
    # Third axis of the browse tree: what a body is made of and still doing,
    # vs. what it is (Planets/Moons/Comets) or has (Surface Features).
    # Members carry a property rather than belong to a kind, so a moon can
    # appear under both.
    CategorySpec(STRUCTURE_ACTIVITY_SLUG, "Structure & Activity", "Q104499"),
    # "atmosphere" over "extraterrestrial atmosphere" (Q5422261): the precise
    # term covers five of twelve locales, the generic one all twelve, and
    # this page isn't about Earth's.
    CategorySpec(ATMOSPHERES_SLUG, "Atmospheres", "Q8104"),
    # "Extraterrestrial liquid water" — the only candidate whose subject is
    # the water itself, in six of twelve locales. Alternatives are worse:
    # "ocean world" (Q1045138, 11 locales) mostly opens on a hypothetical
    # exoplanet; "List of ocean worlds..." (Q139377044) is a Wikimedia list
    # item, so every locale would read "Wikimedia list article".
    CategorySpec(OCEANS_SLUG, "Oceans", "Q1319471"),
    # One page per mechanism — volcanism (fifteen bodies, five fields) and
    # tectonics (ten bodies, two) aren't the same size; sharing a page made
    # tectonics a suffix on volcanism's rows.
    CategorySpec(VOLCANISM_SLUG, "Volcanism", "Q505748"),
    # "Tectonics" (Q193343, four locales) is still right: its lede says "the
    # field of planetary tectonics extends the concept to other planets and
    # moons". The better-covered "tectonics" (Q78125729, ten locales) is a
    # trap — its English sitelink is *Plate tectonics theory*, and Earth is
    # the only body here with plate tectonics.
    CategorySpec(TECTONICS_SLUG, "Tectonics", "Q193343"),
    # "magnetosphere" over "planetary magnetic field" (Q4274059): the precise
    # term covers French and Russian only, this one all twelve, and the page
    # lists bodies whose field is detectable from outside.
    CategorySpec(MAGNETIC_FIELDS_SLUG, "Magnetic Fields", "Q6915"),
    CategorySpec(TIDAL_HEATING_SLUG, "Tidal Heating", "Q7800788"),
    # "Cosmic radiation" over "ionizing radiation" (Q186161): both cover all
    # twelve locales, but Q186161's descriptions are a definition of the
    # quantity — electrons liberated from atoms — with nothing in them about
    # places, while every locale of this one opens on high-energy particles in
    # space. It does undercount the page: two members are dosed by their
    # planet's trapped belts rather than by galactic cosmic rays, and the page
    # charts those separately for that reason.
    CategorySpec(RADIATION_SLUG, "Radiation", "Q11547"),
)

CATEGORY_BY_SLUG: dict[str, CategorySpec] = {c.slug: c for c in CATEGORIES}

# The tabs of a category page that show the text and the pictures of another
# item, by page and tab. The downloads fetch these items as topic pages.
CATEGORY_TAB_PAGES: dict[str, dict[str, str]] = {
    # "exoplanet": all 12 locales.
    PLANETS_SLUG: {"exoplanets": "Q44559"},
}


def category_tab_key(slug: str, tab: str) -> str:
    """The key of a category tab's pictures in the group image selection."""
    return f"{slug}:{tab}"
