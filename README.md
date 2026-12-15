# Space Map

Space Map is a real-time, real-scale, fully continuous map of the solar system & milky way, mapping 260m objects and 16k surface features.

https://github.com/user-attachments/assets/46561103-cdfc-477d-8223-541ee3aa1c13

| [![Artemis 2](docs/images/artemis-2.png)](https://spacemap.co/p/121737217/Artemis%20II?at=2026-04-06T22:22:33.709Z,1.5,-14.75,2.9412e-8) | [![Mars](docs/images/mars.png)](https://spacemap.co/b/499/Mars?at=2026-06-03T05:09:05.427Z,-9.72405,91.33456,0.00093713) |
|:-:|:-:|
| [![Saturn](docs/images/saturn.png)](https://spacemap.co/b/699/Saturn?at=2020-06-02T14:10:11.542Z,39.08590,-147.48087,0.06) | [![Curiosity](docs/images/curiosity.png)](https://spacemap.co/p/100265984/Curiosity?at=2026-07-28T14:18:15.278Z,-4.78619,137.38158,0.000226772934&angle=71.4,-57.5) |

Click the images to open. Everything is clickable, including each asteroid dot in the main asteroid belt.

## Features

Space Map computes positions at any date, using orbital elements from NASA, ESA, JAXA, and the US Space Force:

| Type | Count | Source |
| --- | --- | --- |
| Galaxy groups and clusters | 105k | [Tempel et al. 2017](https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/602/A100), [eROSITA eRASS1](https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/685/A106), [Cosmicflows-4](https://edd.ifa.hawaii.edu/), [Tully 2015](https://cdsarc.cds.unistra.fr/viz-bin/cat/J/AJ/149/171) |
| [Galaxies](https://spacemap.co/g/cat-galaxies/Galaxies) | 15m | [DESI DR1](https://data.desi.lbl.gov/doc/releases/dr1/), [SDSS DR17](https://www.sdss4.org/dr17/spectro/), [NED Local Volume Sample (NASA/IPAC)](https://ned.ipac.caltech.edu/NED::LVS/), [HECATE](https://hecate.ia.forth.gr/), [Cosmicflows-4](https://edd.ifa.hawaii.edu/) |
| Star clusters | 21k | [Unified Cluster Catalogue](https://ucc.ar), [Hunt & Reffert 2024](https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/686/A42), [Bica et al. 2008](https://cdsarc.cds.unistra.fr/viz-bin/cat/J/MNRAS/389/678), [MOCAdb](https://mocadb.ca) |
| [Nebulae](https://spacemap.co/g/cat-nebulae/Nebulae) | 17k | [HASH](http://hashpn.space/), [WISE H II Regions](http://astro.phys.wvu.edu/wise/), [Wang et al. 2025](https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJS/280/16), [Dobashi et al. 2005](https://cdsarc.cds.unistra.fr/viz-bin/cat/VII/244A), [Lynds 1962](https://cdsarc.cds.unistra.fr/viz-bin/cat/VII/7A), [Green 2024](https://www.mrao.cam.ac.uk/surveys/snrs/) |
| [Stars](https://spacemap.co/g/cat-stars/Stars) | 238m | ESA ([Gaia DR4](https://www.cosmos.esa.int/web/gaia/dr4), [Hipparcos](https://www.cosmos.esa.int/web/hipparcos)), [SIMBAD (CDS)](https://simbad.cds.unistra.fr/simbad/), [APOGEE DR17 (SDSS)](https://www.sdss4.org/dr17/irspec/), [LAMOST DR10](https://www.lamost.org/dr10/) |
| [Star systems](https://spacemap.co/g/cat-star-systems/Star%20Systems) | 5.6m | [Gaia DR4 (ESA)](https://www.cosmos.esa.int/web/gaia/dr4), [Washington Double Star Catalog](http://www.astro.gsu.edu/wds/), [Multiple Star Catalogue](https://www.ctio.noirlab.edu/~atokovin/stars/) |
| [White dwarfs](https://spacemap.co/g/star-white-dwarf) | 287k | [Gentile Fusillo et al. 2021](https://cdsarc.cds.unistra.fr/viz-bin/cat/J/MNRAS/508/3877), [Vincent et al. 2024](https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/682/A5), [DESI DR1 white dwarfs](https://cygnus.astro.warwick.ac.uk/phsdaj/WhiteDwarfs/) |
| [Neutron stars](https://spacemap.co/g/star-neutron-star) | 5.2k | [ATNF Pulsar Catalogue](https://www.atnf.csiro.au/research/pulsar/psrcat/), [FAST GPPS](http://zmtt.bao.ac.cn/GPPS/GPPSnewPSR.html), [McGill Magnetar Catalog](https://www.physics.mcgill.ca/~pulsar/magnetar/main.html) |
| [Black holes](https://spacemap.co/g/star-black-hole) | 144 | [BlackCAT](https://www.astro.puc.cl/BlackCAT/), [WATCHDOG](https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJS/222/15) |
| [Planets](https://spacemap.co/g/cat-planets/Planets) | 7.5k | NASA ([NAIF SPICE kernels](https://naif.jpl.nasa.gov/naif/), [Exoplanet Archive](https://exoplanetarchive.ipac.caltech.edu/)), [Exoplanet.eu](https://exoplanet.eu/), [Open Exoplanet Catalogue](https://github.com/OpenExoplanetCatalogue/open_exoplanet_catalogue) |
| [Dwarf planets](https://spacemap.co/g/cat-dwarf-planets/Dwarf%20Planets) | 11 | [NASA JPL Horizons](https://ssd.jpl.nasa.gov/horizons/) |
| [Moons](https://spacemap.co/g/cat-moons/Moons) | 987 | NASA ([JPL Horizons](https://ssd.jpl.nasa.gov/horizons/), [Small-Body Database](https://ssd.jpl.nasa.gov/tools/sbdb_lookup.html)), [Natural Satellites Data Base](https://www.sai.msu.ru/neb/nss/) (SAI/IMCCE), [Johnston's Archive](https://www.johnstonsarchive.net/astro/asteroidmoons.html) |
| [Asteroids](https://spacemap.co/g/cat-asteroids/Asteroids) | 1.6m | [Small-Body Database](https://ssd.jpl.nasa.gov/tools/sbdb_lookup.html) |
| [Comets](https://spacemap.co/g/cat-comets/Comets) | 4k | [Small-Body Database](https://ssd.jpl.nasa.gov/tools/sbdb_lookup.html) |
| [Spacecraft](https://spacemap.co/g/cat-spacecraft/Spacecraft) | 29k | [CelesTrak](https://celestrak.org/), [Space-Track](https://www.space-track.org/), NASA ([JPL Horizons](https://ssd.jpl.nasa.gov/horizons/), [NAIF](https://naif.jpl.nasa.gov/naif/), [PDS](https://pds.nasa.gov/)), [ESA SPICE Service](https://www.cosmos.esa.int/web/spice), [JAXA DARTS](https://darts.isas.jaxa.jp/) |
| [Satellite debris](https://spacemap.co/g/cat-debris/Space%20Debris) | 43k | [CelesTrak](https://celestrak.org/), [Space-Track](https://www.space-track.org/) |
| [Surface features](https://spacemap.co/g/cat-surface-features/Surface%20features) | 16k | [Gazetteer of Planetary Nomenclature (IAU/USGS/NASA)](https://planetarynames.wr.usgs.gov/) |

See the full list at [spacemap.co/about/data](https://spacemap.co/about/data)

Each of these is displayed at its current position, and shown at its real size (when known). Click any object to focus it.

- Time control: Speed up or reverse time, go to any date.
- [Navigation to any object](https://spacemap.co/nav/naif-399/naif-499?at=2029-12-20T12:28:52.605Z,53.98086,8.01888,26.955), with transfer windows, gravity assists, and brachistochrone trajectories, real & fictional spacecraft, and [end-to-end directions](https://spacemap.co/nav/naif-399/naif-699?at=2029-12-20T12:28:04.084Z,25.07064,-78.08883,0.050851&tm=custom&talt=221099&tinc=9&route=balanced).
- 14k Streetview-like [ground level panoramas](https://spacemap.co/view) on Mars, the Moon, Titan, and Venus.
- Search: Text search & advanced filters, infinite scroll - it's 2026, time to doomscroll [potentially hazardous asteroids](https://spacemap.co/b/399?f=pha).
- Detailed facts about each object & place: mass & size, classification, date of discovery, source datasets, and more.
- Collections: See all [Starlink](https://spacemap.co/g/const-starlink), [GPS](https://spacemap.co/g/const-gps), [Geostationary](https://spacemap.co/g/class-GEO) satellites, the [Jupiter Trojan asteroids](https://spacemap.co/g/class-TJN/Jupiter%20Trojan?at=now,34.60900,58.08478,131.68), [hyperbolic comets](https://spacemap.co/g/class-HYP/Hyperbolic%20Comet?at=now,20.47956,140.22461,42.430), [Craters](https://spacemap.co/g/ft-crater), etc.

### Natural bodies

- [Data driven atmospheric rendering](https://spacemap.co/e/25544/International%20Space%20Station?at=2026-07-08T22:35:21.390Z,12.53355,29.96924,1.0570e-8) down to [ground level](https://spacemap.co/p/100265984/Curiosity?at=2026-07-28T14:18:15.278Z,-4.78619,137.38158,0.000226772934&angle=71.4,-57.5).
- High-resolution streamed textures & topography for all planets, 28 moons, and 13 minor bodies. Mars: 5m per pixel, the Moon: 100m per pixel, Mercury: 166m per pixel, Lander areas: up to 0.25m per pixel.
- 3D models for 10k [asteroids](https://spacemap.co/s/20101955/101955%20Bennu?at=now,-0.99190,142.87246,4.7560e-8), [comets](https://spacemap.co/s/1000012/67P%2FChuryumov%E2%80%93Gerasimenko?at=now,48.95132,65.96561,3.7911e-7), and [moons](https://spacemap.co/b/618/Pan?at=now,20.79260,41.75821,0.0000048744); colors for 138k small bodies from [TrueColorTools](https://github.com/Askaniy/TrueColorTools).
- System-scale lighting with [sunsets](https://spacemap.co/b/499/f/2757/Ius%20Chasma?at=2026-09-04T13:39:41.441Z,-7.24695,-84.38910,0.00022899629&angle=69.5,-129.6), [accurate eclipses](https://spacemap.co/b/399/Earth?at=2027-08-02T10:00:00.000Z,28.17996,30.91585,0.00082651), [self-shadowing](https://spacemap.co/b/301/f/6163/Tycho?at=2026-11-02T01:28:08.771Z,-43.41251,-11.30359,0.000116983752&angle=76.4,-26.4), [ringshine](https://spacemap.co/b/699/Saturn?at=2020-11-17T22:58:33.684Z,11.90051,-20.83658,0.010587), and [planetshine](https://spacemap.co/b/401/Phobos?at=2026-11-01T21:27:18.499Z,21.10221,-22.17875,0.0000022496).
- Rich data on [planetary ring systems](https://spacemap.co/g/cat-ring-systems) from [NASA PDS](https://pds-rings.seti.org/saturn/saturn_rings_table.html), the [atmospheres & interiors](https://spacemap.co/g/cat-structure-activity) of 21 planets and moons from 100+ papers.

### Probes

- Historical positions for Earth satellites & probes from [1959](https://spacemap.co/b/399/Earth?at=1959-06-30T23:46:01.557Z,42.14541,151.20487,0.0023256), in flight and on the ground. Coverage is limited for early & non-US/EU/JA spacecraft.
- Historical attitude & orientation for 26 probes and 5 landers.
- Over 290 spacecraft with 3D models: [ISS](https://spacemap.co/e/25544/International%20Space%20Station?at=now,35.24905,-17.25253,1.3451e-8), [Hubble](https://spacemap.co/e/20580/Hubble%20Space%20Telescope?at=now,19.83363,-95.19624,1.9914e-9), [James Webb](https://spacemap.co/p/115347456/James%20Webb%20Space%20Telescope?at=now,54.61394,115.76731,1.9039e-9), [Juno](https://spacemap.co/p/107159552/Juno?at=2022-08-17T15:29:50.557Z,64.88818,-21.50912,1.0027e-9), [Cassini](https://spacemap.co/p/88592384/Cassini?at=2013-07-09T06:37:40.977Z,63.94176,-121.21263,2.1247e-9), [New Horizons](https://spacemap.co/p/104804352/New%20Horizons?at=2015-07-14T11:30:51.731Z,45.06167,34.07062,8.5505e-10), [Voyager 2](https://spacemap.co/p/49000448/Voyager%202?at=1989-08-25T02:58:36.961Z,76.62626,0.66449,1.4615e-9).

### More

- [Compare any object that renders on the map](https://spacemap.co/compare) in a side-by-side, to-scale comparison with everyday objects.
- Deep links: Easily share what you're looking at.
- Images from Wikimedia Commons for 15k objects, descriptions from Wikipedia for 92k. Metadata from Wikidata and [Jonathan C. McDowell's GCAT](https://planet4589.org/space/gcat/index.html).
- Localization: Full localization in 12 languages, with content from Wikipedia. UI elements were localized by Claude Opus & Fable.
- Credits & sources: see full attributions in the [credits page](https://spacemap.co/credits).
- Performance: Load a solar system faster than your bank can show you your balance.
- Easter eggs: I won't spoil them for you.

### SDK

SpaceMap can be easily integrated into your websites with the [SpaceMap SDK](https://www.npmjs.com/package/spacemap).

- Use 3D & 2D maps and surface panoramas.
- Full control over what's rendered, camera focus & position.
- Draw on the map, and add in your own content.
- Check out [SpaceGuesser.com](https://spaceguesser.com/) for examples.

## Architecture

Space Map's frontend is built with SvelteKit and Three.js (WebGL), and is hosted on Cloudflare Workers.

Three.js has 32-bit precision for positions. To make a continuous solar system work at all scales, the map uses camera-based rendering and reverse-z logarithmic depth buffer: the world's origin is the camera. Objects that are very close to it exist in an area where lots of precision is available, and precision is not wasted on far-off objects. When this goes wrong, the effects are [very visible](https://godotengine.org/article/emulating-double-precision-gpu-render-large-worlds/).

The positions for most asteroids & comets are computed in web workers, and updated only when necessary: that's what makes real-time positions possible with 1.6m objects.

The data pipeline is built in Python. It downloads each dataset, joins them in a SQLite database, and exports them to static files. Those static files are served as static Cloudflare Workers assets: there's no backend for most of the app. This has drawbacks, but allows serving lots of data very fast, at very low cost. In particular, maintenance is very easy: all "endpoints" are served once, so there's no risk of runtime backend errors. The export format is [documented (written by AI)](docs/export-format/README.md). Search is provided by a Meilisearch database running in a VPS.

### Positions

The export pipeline compresses orbital elements from ~100GiB down to 1.9GiB, and splits them in chunks so the frontend can propagate the current position quickly. The loss in accuracy is significant, but very small for major objects: [planets, moons, and important small objects](docs/chebyshev-accuracy.md), and [spacecraft](docs/probe-accuracy.md) are typically off by meters to hundreds of meters compared to high-accuracy tracking data.

Sources for these major objects are [spice kernels](https://en.wikipedia.org/wiki/SPICE_(observation_geometry_system)), which can contain tracking data at regular intervals. This is great for irregular orbits, but scales with shorter orbital period. A satellite in low orbit will take a lot of space, but those orbits tend to be stable. The pipeline will convert this heavy format into light keplerian elements, including precession when it results in an accuracy improvement. Those elements do go stale, and the pipeline time-chunks elements. The results are very good: the Mars Reconnaissance Orbiter (MRO) goes from 10GiB to ~0.28 MiB, with a P95 accuracy loss of [only 134.4km](docs/probe-accuracy.md) at the edge of chunks (worst case). Not science grade, but good enough for visualization.

Important objects (famous probes, planets, major moons) have a higher size budget, so their positions will be more accurate.

For Earth satellites, positions are computed with [SGP4](https://en.wikipedia.org/wiki/Simplified_perturbations_models) with [satellite.js](https://github.com/shashwatak/satellite-js). Orbital elements are exported weekly from the [US Space Force](https://www.space-track.org), with a historical archive from [1959](https://spacemap.co/b/399/Earth?at=1959-06-30T23:46:01.557Z,42.14541,151.20487,0.0023256).

Orbital elements for asteroids & comets are retrieved from the [JPL Small-Body Database](https://ssd.jpl.nasa.gov/tools/sbdb_lookup.html#/), which only provides static current orbital elements. Positions for these 1.5m objects will be less accurate the further from the current date you go.

## Other space maps

- [NASA's Eyes](https://science.nasa.gov/eyes/) - NASA's map of the solar system & nearby stars
- [celestrak.keeptrack.space](https://celestrak.keeptrack.space/) - Earth satellites
- [stuffin.space](https://stuffin-space.vader.zone/) - Earth satellites, live
- [satellitemap.space](https://satellitemap.space/) - Earth satellites, live
- [Google Maps Space](https://www.google.com/maps/space/mars) - Planets & moons, not continuous
- [If the moon were one pixel](https://joshworth.com/dev/pixelspace/pixelspace_solarsystem.html) - 1D map of the solar system
- [Space Engine](https://spaceengine.org/), [Celestia](https://celestiaproject.space/), [Universe Sandbox](https://store.steampowered.com/app/230290/Universe_Sandbox/): universe simulators with desktop/mobile apps
- [Kerbal Space Program](https://www.kerbalspaceprogram.com/)'s orbit map was the original inspiration for this project
