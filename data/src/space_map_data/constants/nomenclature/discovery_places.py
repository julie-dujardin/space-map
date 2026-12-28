"""Which place of ``observatories.yaml`` made a discovery.

Each source names places in its own way, so each kind of discovery has a map
from those names to slugs. A telescope is named only where the source tells
which one it was. A name that stands for several places has no slug.
"""

import re

# The Minor Planet Center credits some surveys under several names.
_ASTEROID_CREDITS = {
    "CSS": "Catalina Sky Survey",
    "Cerro Tololo-DECam": "DECam",
    "ESA OGS": "ESA Optical Ground Station",
    "Gaia-GBOT": "Gaia Ground Based Optical Tracking",
    "Mt. Lemmon Survey": "Mount Lemmon Survey",
    "OAM": "Observatorio Astronómico de Mallorca",
    "OAM Observatory": "Observatorio Astronómico de Mallorca",
    "SDSS Collaboration": "Sloan Digital Sky Survey",
}

# (slug of the site, credited survey) -> slug of its telescope. Only surveys that
# used one telescope of the site.
_SURVEY_TELESCOPES = {
    ("haleakala", "Pan-STARRS 1"): "pan-starrs",
    ("haleakala", "Pan-STARRS 2"): "pan-starrs",
    ("mount-lemmon", "Mount Lemmon Survey"): "mount-lemmon-survey",
    ("palomar", "NEAT"): "samuel-oschin-telescope",
    ("palomar", "Palomar Transient Factory"): "samuel-oschin-telescope",
    ("palomar", "Zwicky Transient Facility"): "samuel-oschin-telescope",
    ("cerro-tololo", "DECam NEO Survey"): "blanco-telescope",
    ("cerro-tololo", "DECam"): "blanco-telescope",
    ("cerro-tololo", "Dark Energy Survey"): "blanco-telescope",
    ("apache-point", "Sloan Digital Sky Survey"): "sdss-telescope",
    ("teide", "ESA Optical Ground Station"): "esa-optical-ground-station",
}

# Survey in the name of a comet -> slug. Surveys with telescopes in several places
# (ATLAS, NEAT, Catalina, MASTER) are left out.
_COMET_NAMES = {
    "Spacewatch": "kitt-peak",
    "PANSTARRS": "pan-starrs",
    "LINEAR": "lincoln-laboratory-test-site",
    "Lemmon": "mount-lemmon",
    "LONEOS": "anderson-mesa",
    "Siding Spring": "siding-spring",
    "Bok": "bok-telescope",
    "Palomar": "samuel-oschin-telescope",
    "ZTF": "samuel-oschin-telescope",
    "La Sagra": "la-sagra",
    "TOTAS": "esa-optical-ground-station",
    "SONEAR": "sonear",
    "Lulin": "lulin",
    "ODAS": "calern",
}
# In C/1949 N1 (Bappu-Bok-Newkirk), Bok is a person.
_COMET_NAME = re.compile(rf"(?<!Bappu-)\b({'|'.join(_COMET_NAMES)})\b")

# Facility of the NASA Exoplanet Archive -> slug, or -> {part of the telescope's
# name: slug}, where "" is any other telescope.
_EXOPLANET_PLACES: dict[str, str | dict[str, str]] = {
    "Anglo-Australian Telescope": "anglo-australian-telescope",
    "Apache Point Observatory": {
        "ARC 3.5": "arc-3-5m",
        "Sloan": "sdss-telescope",
        "": "apache-point",
    },
    "Arecibo Observatory": "arecibo-telescope",
    "Atacama Large Millimeter Array (ALMA)": "alma",
    "Bohyunsan Optical Astronomical Observatory": "bohyunsan",
    "Calar Alto Observatory": {"3.5 m": "calar-alto-3-5m", "": "calar-alto"},
    "Cerro Tololo Inter-American Observatory": {
        "1.5 m": "smarts-1-5m",
        "": "cerro-tololo",
    },
    "European Southern Observatory": {"VLT": "very-large-telescope"},
    "Fred Lawrence Whipple Observatory": {
        "Tillinghast": "tillinghast-telescope",
        "": "whipple",
    },
    "Gemini Observatory": {"North": "gemini-north", "South": "gemini-south"},
    "Haleakala Observatory": {"1.8": "pan-starrs", "": "haleakala"},
    "Haute-Provence Observatory": {"1.93 m": "ohp-1-93m", "": "haute-provence"},
    "Infrared Survey Facility": "sutherland",
    "KELT-South": "sutherland",
    "Kitt Peak National Observatory": "kitt-peak",
    "La Silla Observatory": {
        "3.6 m": "eso-3-6m",
        "Euler": "euler-telescope",
        "MPG/ESO": "mpg-eso-telescope",
        "1.52 m": "e152",
        "Transiting Planets and Planetesimals": "trappist",
        "": "la-silla",
    },
    "Large Binocular Telescope Observatory": "large-binocular-telescope",
    "Las Campanas Observatory": {
        "Magellan": "magellan-telescopes",
        "": "las-campanas",
    },
    "Leoncito Astronomical Complex": {"Sahade": "sahade-telescope", "": "el-leoncito"},
    "Lick Observatory": {
        "Shane": "shane-telescope",
        "Coude Auxiliary": "coude-auxiliary-telescope",
        "Automated Planet Finder": "automated-planet-finder",
        "": "lick",
    },
    # Its two telescopes are on two sites.
    "Lowell Observatory": {
        "Perkins": "anderson-mesa",
        "Lowell Discovery": "lowell-discovery-telescope",
    },
    "MOA": "moa-telescope",
    "Mauna Kea Observatory": {"CFHT": "cfht", "UKIRT": "ukirt", "": "maunakea"},
    "McDonald Observatory": {
        "Hobby-Eberly": "hobby-eberly-telescope",
        "Harlan J. Smith": "harlan-j-smith-telescope",
        "": "mcdonald",
    },
    "NASA Infrared Telescope Facility (IRTF)": "irtf",
    "Next-Generation Transit Survey (NGTS)": "ngts",
    "OGLE": "warsaw-telescope",
    "Okayama Astrophysical Observatory": {
        "1.88 m": "okayama-1-88m",
        "": "okayama-observatory",
    },
    "Palomar Observatory": {"Hale": "hale-telescope", "": "palomar"},
    "Paranal Observatory": {
        "Vista": "vista",
        "VLT": "very-large-telescope",
        "Very Large Telescope": "very-large-telescope",
        "": "paranal",
    },
    "Parkes Observatory": "parkes-radio-telescope",
    "Roque de los Muchachos Observatory": {
        "Galileo": "galileo-national-telescope",
        "": "roque-de-los-muchachos",
    },
    "SPECULOOS Southern Observatory": "speculoos",
    "South African Radio Astronomy Observatory (SARAO)": "meerkat",
    "Subaru Telescope": "subaru",
    "SuperWASP-North": "roque-de-los-muchachos",
    "SuperWASP-South": "sutherland",
    "Thueringer Landessternwarte Tautenburg": "tautenburg",
    "United Kingdom Infrared Telescope": "ukirt",
    "University of Canterbury Mt John Observatory": {
        "McLellan": "mclellan-telescope",
        "": "mount-john",
    },
    "W. M. Keck Observatory": "keck",
    "WASP-South": "sutherland",
    "Xinglong Station": {"2.16 m": "xinglong-2-16m", "": "xinglong"},
    "Yunnan Astronomical Observatory": {"Lijiang": "lijiang-2-4m"},
    "Zwicky Transient Facility": "samuel-oschin-telescope",
}

# Part of a facility in Johnston's archive -> slug. One text can list many places,
# with typing errors.
_MOON_PLACES = {
    "Abastumani": "abastumani",
    "Arecibo": "arecibo-telescope",
    "CFHT": "cfht",
    "Calern": "calern",
    "Cerro Paranal": "paranal",
    "Cerro Tololo": "cerro-tololo",
    "Clay Telescope": "magellan-telescopes",
    "Crimean Astrophysical": "nauchny",
    "Gemini North": "gemini-north",
    "Gemini/": "gemini-north",  # "Subaru/Gemini/Magellen telescopes, Mauna Kea"
    "Goldstone": "goldstone",
    "Haute-Provence": "haute-provence",
    "Keck II": "keck",
    "La Silla": "la-silla",
    "La Sille": "la-silla",
    "Magellan": "magellan-telescopes",
    "Magellen": "magellan-telescopes",
    "Maidanak": "maidanak",
    "Makes": "les-makes",
    "Mayall Telescope": "mayall-telescope",
    "McDonald": "mcdonald",
    "Modra": "modra",
    "Nice Observatory": "nice-observatory",
    "Ondrejov": "ondrejov",
    "Ondrojov": "ondrejov",
    "PROMPT": "prompt",
    "Perth Observatory": "perth-observatory",
    "Pic du Midi": "pic-du-midi",
    "Roque de los Muchachos": "roque-de-los-muchachos",
    "Sierra Nevada Observatory": "sierra-nevada",
    "Simeiz": "simeiz",
    "Skalnate Pleso": "skalnate-pleso",
    "Subaru": "subaru",
    "Teide Observatory": "teide",
    "Vatican Advanced Technology Telescope": "vatt",
    "Very Large Telescope": "very-large-telescope",
}


def asteroid_credit(site: str, discoverers: str) -> tuple[str, list[str]]:
    """The slug of the telescope that made a discovery at a listed place, else of
    the place itself, and the discoverers: people, or one survey or observatory."""
    name = _ASTEROID_CREDITS.get(discoverers, discoverers)
    return _SURVEY_TELESCOPES.get((site, name), site), name.split(", ")


def comet_places(name: str) -> dict[str, str]:
    """The places that a comet is named after, as {survey in its name: slug}."""
    return {survey: _COMET_NAMES[survey] for survey in _COMET_NAME.findall(name)}


def exoplanet_place(facility: str, telescope: str) -> str | None:
    """The slug of the place that found an exoplanet."""
    place = _EXOPLANET_PLACES.get(facility)
    if not isinstance(place, dict):
        return place
    return next((slug for part, slug in place.items() if part in telescope), None)


def moon_places(facility: str) -> set[str]:
    """The slugs of the listed places among those that found an asteroid's moon."""
    return {slug for part, slug in _MOON_PLACES.items() if part in facility}


def all_slugs() -> set[str]:
    """Every slug that this module names."""
    exoplanets = (
        slug
        for place in _EXOPLANET_PLACES.values()
        for slug in (place.values() if isinstance(place, dict) else (place,))
    )
    return {
        *_SURVEY_TELESCOPES.values(),
        *(site for site, _ in _SURVEY_TELESCOPES),
        *_COMET_NAMES.values(),
        *exoplanets,
        *_MOON_PLACES.values(),
    }
