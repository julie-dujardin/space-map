"""The catalogues that feed the extrasolar ingest, one module each.

- `gaia`: the positionable Gaia DR4 stars, home Point source. The certain DR4
  matches of DR3 stars without a 5σ parallax never mint. The bulk download
  does not hold all of them, so those of SIMBAD stars and planet hosts come
  from gaia_named and exoplanet_gaia.
- `hipparcos`: the Hipparcos new reduction with the 1997 photometry, and the
  entries of 1997 that the new reduction drops.
- `simbad`: SIMBAD's well-known stars and their designations.
- `names`: the IAU star names. They never mint.
- `literature`: the star values of the literature table in the repo.
- `galaxies`: the galaxy list in the repo, home Redshift.
- `distances`: the distance catalogues.
- `wikidata`: the Wikidata items of stars. They never mint.
"""
