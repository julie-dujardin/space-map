"""Wikidata topic pages of the kind pages' value charts.

`VALUE_CHART_PAGES` links a chart's title (key "") and its labels, as the
chart's `labels` give them. A locale gets a link where the item has an article
in it; coverage as of 2026-12-16 in the comment of each row.
"""

VALUE_CHART_PAGES: dict[str, dict[str, str]] = {
    "planet_discovery_method": {
        # methods of detecting exoplanets — en fr ja zh ar ru pt it es pl
        "": "Q591022",
        "transit": "Q2069919",  # transit method — ar ru de
        "radial velocity": "Q2273386",  # Doppler spectroscopy — en fr ja zh ar ru pt it es
        # gravitational microlensing — en fr zh ar pt de it es pl
        "microlensing": "Q1028022",
        "imaging": "Q15279026",  # direct imaging — none
        # transit-timing variation — en fr zh ar it es
        "transit timing variations": "Q2945337",
        "astrometry": "Q181505",  # astrometry — all 12
        "pulsar timing": "Q42364577",  # pulsar timing — en
    },
    # Wikidata has no item for a white-dwarf class (DA, DB, …).
    "white_dwarf_class": {
        # stellar classification — en fr ja zh ar ru pt de it es he
        "": "Q25377588",
    },
    "x_ray_binary_compact_object": {
        "": "Q368442",  # compact object — en fr ja zh ar ru pt de it es pl
        "black-hole": "Q1047034",  # stellar black hole — all 12
        "neutron-star": "Q4202",  # neutron star — all 12
    },
    "x_ray_binary_variability": {
        "transient": "Q8041583",  # X-ray transient — en ar
    },
    "nebula_opacity_class": {
        "": "Q127432494",  # Lynds' Catalogue of Dark Nebulae — en
    },
    # No title link: star system (Q595871) is the page's own item, and multiple
    # star (Q878367) redirects to it in en.
    "star_system_size": {
        "2": "Q50053",  # binary star — all 12
        "3": "Q2088753",  # triple star system — en zh de it; en, de redirects
    },
}
