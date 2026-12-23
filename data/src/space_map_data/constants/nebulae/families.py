"""Nebula families: their Wikidata topics and their tree.

A nebula is in the family of the class its catalogues give it, and in the
families above it. Two families below a class come from the catalogue's
morphology: Bipolar Nebulae (HASH main class B) and Pulsar Wind Nebulae
(Green's filled-centre and composite remnants). A candidate is in the family
of its class, as a confirmed nebula is. A family without a parent is below the
Nebulae category page.

Each QID was read from Wikidata on 2026-12-07 (protoplanetary on 2026-12-23):
its label and its subclass of nebula, emission nebula, diffuse nebula or
reflection nebula.
"""

NEBULA_FAMILY_PAGES: dict[str, tuple[str, ...]] = {
    "diffuse": ("Q854857",),
    "h-ii-region": ("Q11282",),
    "reflection": ("Q203958",),
    "dark": ("Q204194",),
    "molecular-cloud": ("Q272447",),
    "planetary": ("Q13632",),
    "bipolar": ("Q2722426",),
    "supernova-remnant": ("Q207436",),
    "pulsar-wind": ("Q1810024",),
    "herbig-haro-object": ("Q50048",),
    "protoplanetary": ("Q2035809",),
}

# Bit n of a family mask is family n.
FAMILIES: tuple[str, ...] = tuple(NEBULA_FAMILY_PAGES)

# The /g/ page of a family is /g/nebula-<family>.
FAMILY_SLUG_PREFIX = "nebula-"

# Each family adds these. Molecular clouds stand beside the dark nebulae: the
# data keeps clouds found in CO apart from clouds seen against the stars.
PARENTS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(("h-ii-region", "reflection", "dark"), ("diffuse",)),
    "bipolar": ("planetary",),
    "pulsar-wind": ("supernova-remnant",),
}
