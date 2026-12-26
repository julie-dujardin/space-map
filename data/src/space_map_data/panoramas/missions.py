"""Which page each panorama traverse belongs to, and which world it is on.

The mission slug on a panorama entry names a traverse, not an object. The link
to the page of its probe or of its whole mission lives here, next to the slugs
the pipeline mints.
"""

# Panorama mission slug -> probe id. NAIF ids are recycled between missions
# (-76 was Mariner 10 before Curiosity), so what a traverse is keyed on is the
# probe registry's own frozen identifier.
MISSION_PROBE: dict[str, int] = {
    "curiosity": 100265984,
    "perseverance": 113246208,
    "spirit": 87605248,
    "opportunity": 87719936,
    "insight": 109899776,
    "phoenix": 93814784,
    "pathfinder": 78118912,
    "viking1": 47378432,
    "viking2": 47562752,
    "zhurong": 113217538,
    "yutu": 103280641,
    "yutu-2": 110784513,
    "surveyor1": 32206848,
    "surveyor3": 33525760,
    "surveyor5": 34115584,
    "surveyor6": 34361344,
    "surveyor7": 34611200,
    "venera13": 55275522,
    "venera14": 55296002,
    "huygens": 89915392,
    "philae": 88694784,
}

# Panorama mission slug -> page of the whole mission, for a traverse that readers
# know by its mission and not by the craft that stayed at the site. The slug is
# `mission-` and the `mission_slug` of the probe registry.
MISSION_PAGE: dict[str, str] = {
    "viking1": "mission-viking-1",
    "viking2": "mission-viking-2",
    "apollo11": "mission-apollo-11",
    "apollo12": "mission-apollo-12",
    "apollo14": "mission-apollo-14",
    "apollo15": "mission-apollo-15",
    "apollo16": "mission-apollo-16",
    "apollo17": "mission-apollo-17",
    "venera13": "mission-venera-13",
    "venera14": "mission-venera-14",
}

# Which world each traverse is on. The export drops a panorama that names no
# body, so a mission missing here is one whose panoramas cannot reach the map.
MISSION_BODIES: dict[str, str] = {
    "curiosity": "naif-499",
    "perseverance": "naif-499",
    "spirit": "naif-499",
    "opportunity": "naif-499",
    "insight": "naif-499",
    "phoenix": "naif-499",
    "pathfinder": "naif-499",
    "viking1": "naif-499",
    "viking2": "naif-499",
    "zhurong": "naif-499",
    "yutu": "naif-301",
    "yutu-2": "naif-301",
    "surveyor1": "naif-301",
    "surveyor3": "naif-301",
    "surveyor5": "naif-301",
    "surveyor6": "naif-301",
    "surveyor7": "naif-301",
    "apollo11": "naif-301",
    "apollo12": "naif-301",
    "apollo14": "naif-301",
    "apollo15": "naif-301",
    "apollo16": "naif-301",
    "apollo17": "naif-301",
    "venera13": "naif-299",
    "venera14": "naif-299",
    "huygens": "naif-606",
    "philae": "spkid-1000012",
}


# A lander never moved, so one published position covers everything it saw.
LANDERS = {
    "insight": {
        "latitude": 4.502384,
        "longitude": 135.623447,
        "elevation_m": -2613.426,
        "elevation_datum": "Mars MOLA areoid",
        "source_url": "https://doi.org/10.1029/2020EA001248",
    },
    "phoenix": {
        "latitude": 68.218830,
        "longitude": 234.250778,
        "elevation_m": None,
        "elevation_datum": None,
        "source_url": "https://an.rsl.wustl.edu/phx2008/help/landing_site.htm",
    },
    "pathfinder": {
        "latitude": 19.17,
        "longitude": 326.79,
        "elevation_m": None,
        "elevation_datum": None,
        "source_url": "https://planetarydata.jpl.nasa.gov/img/data/mpf/imp/mpim_0001/catalog/mission.cat",
    },
}
# Perseverance's raw-image feed is the one archive that dates every sol of the
# mission, including the sols no mosaic was delivered for.
FRAME = {
    "latitude_type": "planetocentric",
    "longitude_direction": "east",
    "longitude_range": [0, 360],
}


def lander_position(mission: str | None) -> dict | None:
    """The one place a lander saw everything from, or None for a rover."""
    if mission not in LANDERS:
        return None
    site = LANDERS[mission]
    return {
        **FRAME,
        "latitude": site["latitude"],
        "longitude": site["longitude"],
        "elevation_m": site["elevation_m"],
        "elevation_datum": site["elevation_datum"],
        "method": "published landing site; the lander never moved",
        "reference_point": "lander",
        "uncertainty_m": None,
        "source_url": site["source_url"],
    }


def body_id(mission: str | None) -> str | None:
    """The body a mission's panoramas stand on."""
    return MISSION_BODIES.get(mission or "")


def probe_id(mission: str | None) -> str | None:
    """The `probe-<id>` whose traverse this mission is, when one is known."""
    probe = MISSION_PROBE.get(mission or "")
    return None if probe is None else f"probe-{probe}"


def page_id(mission: str | None) -> str | None:
    """The page that a traverse belongs to and is named after: `mission-<slug>`
    or `probe-<id>`. None where neither is on record."""
    return MISSION_PAGE.get(mission or "") or probe_id(mission)
