"""Sharper ground at launch sites and observatories, on Earth's colour pyramid.

Each site is two patches for each quarter of the pyramid: Sentinel-2 at its
full 10 m around the pads, and where an open aerial photo exists, that photo
on top. Pads near enough to share a picture are one site. A test site without a
pad is a patch of its photo alone, on the 10 m one of the site beside it.

The photo takes the colours of the season from Sentinel-2 (`photo`), and the
line where it meets Sentinel-2 runs where the ground hides it. The water mask
of the season is made anew from the near infrared (`water`), as that of the
pyramid is 92 m wide.

The buildings and trees of a photo can stand on it as mesh tiles
(`structures`), which are served and leave with it.

A site is made from the served pyramid, so a new pyramid needs its sites built
and installed again.
"""
