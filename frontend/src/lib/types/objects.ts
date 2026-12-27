import type { SatRec } from 'satellite.js';
import type { SGP4Inputs } from '#lib/math/orbit/sgp4.ts';
import type { Quaternion } from 'three';
import { OrbitalSource, type OrbitArchive } from '#lib/fetch/position/format.ts';
import type {
	LandedHeading,
	NutPrec,
	NutPrecSums,
	Orientation,
	PointingSpec
} from '#lib/math/orientation.ts';
import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import type { AttitudeTrack } from '#lib/fetch/attitude/track.ts';
import type { ProbeTrail } from '#lib/fetch/position/probes/trail.ts';
import type { ExtrasolarRecord } from '#lib/fetch/extrasolar/lookup.ts';
import type { NeutronStar } from '#lib/scene/black-hole/compact.ts';
import type { DiskRecord } from '#lib/scene/black-hole/disk.ts';
import type { Planet, PlanetHost } from '#lib/fetch/extrasolar/planets.ts';

export interface OrbitalElements {
	a: number; // semi-major axis (AU)
	e: number; // eccentricity
	i: number; // inclination (degrees)
	om: number; // longitude of ascending node (degrees)
	w: number; // argument of perihelion (degrees)
	ma: number; // mean anomaly at epoch (degrees)
	n: number; // mean motion (degrees/day)
	/** Julian date of the elements: UTC for TLE elements (`equatorial`), as the
	 *  TLE gives it; TDB for the others, as the ephemerides give it. */
	epoch: number;
	/**
	 * Secular drift rates (deg/day) applied to om and w. Populated for SPICE
	 * moons via the Method C mean-element fit so the propagated orbit tracks
	 * J2-driven nodal/apsidal precession. Absent (or zero) means the angles
	 * are static — the default for Horizons/SBDB-sourced bodies.
	 */
	omDot?: number;
	wDot?: number;
	// Parabolic orbits (e=1): a/ma/n are not available; use q and tp instead
	q?: number; // perihelion distance (AU) — only for parabolic orbits
	/** Julian date of perihelion passage, on the time scale of `epoch`. Only for
	 *  parabolic orbits. */
	tp?: number;
	/**
	 * True when i/om/w are referenced to Earth's mean equator of J2000 instead of
	 * the ecliptic. TLE-sourced Earth satellites (CelesTrak) are in TEME, treated
	 * here as equatorial; everything else (Horizons/SPICE) is ecliptic J2000.
	 */
	equatorial?: boolean;
}

/** Unified body data from the binary export. */
export interface BodyData extends OrbitalElements {
	id: string; // prefixed ID, e.g. "naif-499", "spkid-20134340" — matches backend Object.id and /data/v1/objects/ filenames
	name: string | null;
	/**
	 * `true` for promoted bodies the data side flagged as minor — currently
	 * designation-only moons (e.g. `naif-65289`/`S2020 S48`). Renders as a
	 * collapsed halo by default; expands and shows the label on hover. Set
	 * from the labels file's `m` flag at chunk parse time, alongside `name`.
	 */
	isMinor?: boolean;
	objectType: ObjectType;
	/** Colour of the halo and the line of a star on a drawn orbit. Others go by type. */
	starColor?: string;
	/** Measured surface colour, set by the system file or on focus by
	 *  `loadBodyTexture`. It sets the brightness of the ground
	 *  (`surface-albedo.ts`). The point cloud and label keep their tint by type
	 *  via `resolveBodyColor`. */
	color?: string;
	/** V-band geometric albedo: of a planet or a moon, and of a small body
	 *  where the hex of `color` cannot hold it. */
	geometricAlbedo?: number;
	/** Factor on the lunar weight of the ground (`__global__.lunar_weight_scale`),
	 *  set on focus by `loadBodyTexture`. Absent where no disk-resolved fit is
	 *  published. */
	lunarWeightScale?: number;
	parentId: string; // always "naif-{n}" — parents are always major bodies / barycenters
	/** Probe-only: parent set at scene-load, never mutated by the per-frame
	 *  zone re-resolution. A mismatch with `parentId` marks the probe as
	 *  flying past — used by the hide-threshold to skip transient flybys. */
	loadParentId?: string;
	radiusKm: number;
	/** True iff the object has a localized detail bundle in at least one
	 *  language. Sourced from the `has_localized` uint8 column on the binary
	 *  chunk. Frontend uses this to gate the localized bundle fetch — a
	 *  detail-bundle fetch for `false` rows would 404. */
	hasLocalized: boolean;
	/** SBDB bits: 0 = NEO, 1 = PHA. Zero on non-SBDB bodies. Drives the orbit
	 *  worker's NEO/PHA per-point visibility mask. */
	flags?: number;
	/**
	 * SGP4 satellite record from satellite.js. Populated only for Earth
	 * satellites (SGP4 format chunks). When present, position propagation
	 * goes through sgp4() instead of the Kepler solver, capturing J2 and drag
	 * effects that the mean-motion Kepler step ignores.
	 */
	/** SGP4 record for Earth satellites. A lazy accessor on rows from the
	 *  elements files, so 20k records are not built at load; `omm` holds the
	 *  inputs so the point-cloud workers build their own. */
	satrec?: SatRec;
	omm?: SGP4Inputs;
	/**
	 * The orbit taken about the Sun instead of the barycentre, for the bodies
	 * the ephemeris places against the SSB. A planet has that of its system.
	 *
	 * The inherited elements are what the body is *drawn* from, and they are
	 * fitted to an SSB-relative state — which is not an orbit, so the fit is only
	 * good for the instant it was taken at. Anything propagating years ahead, or
	 * quoting the orbit, needs these instead. Absent for every body already referenced to the Sun,
	 * which is most of the catalogue.
	 */
	helioElements?: OrbitalElements;
	/**
	 * Chunk-level validity window (JD TDB) — inherited from the chunk header.
	 * Callers must skip propagation (and hide the body) when the current jd
	 * falls outside `[validityStart, validityEnd]`. `±Infinity` = unbounded
	 * (Kepler/parabolic orbits have no hard cutoff); tight windows come from
	 * SGP4 where extrapolation past the epoch spread produces nonsense.
	 */
	validityStart: number;
	validityEnd: number;
	/**
	 * Provider that produced these orbital elements — inherited from the chunk
	 * header byte (binary format v3+). Drives the dynamic attribution bar; for
	 * placeholder bodies built from global JSON the enum is parsed from
	 * `global.orbit.source` instead.
	 */
	orbitalSource: OrbitalSource;
	/** Archive a probe's trajectory is credited to, from its chunk header.
	 *  Every other source names one archive for all its bodies. */
	orbitArchive?: OrbitArchive;
	/** A planet of another star with a surface map and a radius: it draws a
	 *  sphere, as a planet of the solar system does. */
	mapped?: boolean;
	/** The catalogue has no orbit for this object. It has a page and never a place. */
	pageOnly?: true;
	/**
	 * Days from J2000 to when the body came into existence (moon/sat discovery
	 * or launch). The render gate hides it while `jd - 2451545 < visibleFromDays`.
	 * NaN/undefined = always visible. Only elements-backed bodies carry it.
	 */
	visibleFromDays?: number;
}

/** Why a body has no place at the scene date. */
export type Unplaced =
	/** The catalogue has no orbit for it. */
	| 'never'
	/** The date is before its launch or discovery. */
	| 'not-yet'
	/** Its ephemeris does not reach the date. */
	| 'no-data'
	/** Its data for the date, or that of a body it is placed from, is on its
	 *  way, or will be asked for again after a load that failed. */
	| 'loading'
	/** The body it hangs off has no place. */
	| 'parent'
	/** The propagator gave no result. */
	| 'failed';

export interface PositionedBody {
	data: BodyData;
	/**
	 * Scene coordinates at the date of the last placement. Null while the body
	 * has no known place: nothing draws it and nothing frames it. Only
	 * `lib/scene/position` writes it. The frame loop skips hidden bodies on some
	 * frames, so a reader that needs a body at a date asks `ctx.place`.
	 */
	readonly position: [number, number, number] | null;
	/** Why `position` is null. Undefined while it is not, and before the first placement. */
	readonly unplaced?: Unplaced;
	/** Elements used for orbit drawing — may differ from `data` (e.g. planets borrowing barycenter elements). */
	orbitElements?: OrbitalElements;
	/** Body the orbit curve is drawn about. Undefined: the Solar System barycentre. */
	orbitCenterId?: string;
	/** Place of `orbitCenterId`, written with `position`. Null while that body
	 *  has no place: the curve is not drawn. */
	readonly orbitCenter?: [number, number, number] | null;
	/** Body the bright end of the trail sits on, for a planet that borrows the
	 *  elements of its barycentre: the curve passes through the barycentre, not
	 *  through the planet. Undefined: the trail ends on the body. */
	trailAnchorId?: string;
	/** Place of `trailAnchorId`, written with `position`. */
	trailAnchor?: [number, number, number];
	/** Elements of the body at `jd`, from the ephemeris. The trail asks again as
	 *  the date moves. Null when a record, a GM or an orbit is missing at that
	 *  date: the caller keeps the elements it has. `planner`: read as the trip
	 *  planner does, which for a probe also sees the chunks it pinned. */
	rederiveElements?: (jd: number, planner?: boolean) => OrbitalElements | null;
	/** The Sun-centred orbit at `jd` or at the nearest date the ephemeris covers:
	 *  {@link BodyData.helioElements} for any date. Null for a body that goes
	 *  round another, and while the Sun's record is not loaded. */
	helioElementsAt?: (jd: number) => OrbitalElements | null;
	/** A probe's trail, sampled from its ephemeris when drawn. Takes
	 *  precedence over `orbitElements` in the trail builder. */
	probeTrail?: ProbeTrail;
	/** ET of touchdown while a probe stands on a body. */
	landedFromEt?: number;
	/** Radius of `orbitCenterId`'s body in scene units, for a probe trail; 0
	 *  when it has none. */
	orbitCenterRadius?: number;
	/** Probe sits at Sun–Earth L1/L2 this frame, so its Earth-relative trail
	 *  is a halo loop: drawn co-rotating with the Sun–Earth line and sized to
	 *  one halo period instead of the geocentric osculating orbit. */
	lagrangeTrail?: boolean;
	/** IAU pole + spin polynomial. Drives mesh orientation and body-fixed coords. */
	orientation?: Orientation;
	/** IAU nutation/precession sums (per-body coefficients + system-shared angles). */
	nutPrec?: NutPrec;
	/** Nutation sums that wait on the angles of a global.json that has not
	 *  loaded. The body is not drawn till it does: its spin is off by its terms
	 *  (Mimas's by 45° in 2026), and it would be seen to turn. */
	nutPrecAwaited?: NutPrecSums;
	/** Semi-axes (km) of the ellipsoid the mesh is drawn as. Unset while the
	 *  mesh is a sphere. */
	drawnRadii?: { a: number; b: number; c: number };
	/**
	 * Per-spacecraft pointing spec (export `pointing`). Set on focus when the
	 * model loads; drives the focused model's attitude instead of the default
	 * south-toward-parent. Cleared on unfocus.
	 */
	pointing?: PointingSpec;
	/** Debug-menu live override; takes precedence over `pointing` when set, and
	 *  clearing it restores the config/default attitude. */
	pointingOverride?: PointingSpec;
	/** Refit-from-CK attitude stream. Loaded lazily on focus; drives the model's
	 *  orientation directly over its coverage window, ahead of `pointing`. */
	attitudeTrack?: AttitudeTrack;
	/** Where a landed craft's front faces, per landing that states it (curated
	 *  events `site.heading_deg`), in date order. Set on focus with the model. */
	landedHeadings?: LandedHeading[];
	/** Model→body base rotation (`frame_map`) of the loaded model bundle. Set on
	 *  focus when the model loads; the probe north reference reads it. Cleared on
	 *  unfocus. */
	modelBaseFrame?: Quaternion;
	/** Set on an object of the extrasolar catalogue (see {@link StarAnchor}). */
	extrasolar?: StarAnchor;
	/** Set on a halo of the view (`starfield/candidates.ts`): the scene place
	 *  of its name-tree row. Such a body has no `extrasolar`. */
	rowPlace?: Readonly<[number, number, number]>;
	/** The radius of a place (a galaxy, a group, a star cluster) of the
	 *  extrasolar catalogue in pc: what the halo hands over to as it grows, as
	 *  a planet's disc does. Absent where none is known. */
	placeRadiusPc?: number;
	/** Set on a planet of the extrasolar catalogue (see {@link PlanetAnchor}). */
	exoplanet?: PlanetAnchor;
}

/** An object of the extrasolar catalogue as a focus target. Its record gives
 *  its place, and a drawn orbit moves it from there. The starfield draws it. */
export interface StarAnchor {
	homeGalaxy?: boolean;
	id: number;
	record: ExtrasolarRecord;
	/** Scene position (barycentre origin); null when the object has no place. */
	scene: [number, number, number] | null;
	/** Tree position (pc) of a star the starfield draws; null when the record
	 *  gives no distance, or for an object with no point: a resolved star
	 *  system or a held star has a scene place, and no tree place. A held host
	 *  that takes over its point has the point's. */
	tree: [number, number, number] | null;
	/** Absolute G as the render tree rounds it; null when the record has none. */
	absMag: number | null;
	/** A galaxy or a star cluster: the render class (`galaxy`, `star_cluster`)
	 *  of its row, which a tree holds at `tree` (pc) and which gives the point
	 *  its magnitude and colour. Absent for a star, whose row has `absMag`. */
	rowClass?: string;
	/** The render tree that holds that row (`mw`, `gx`); set with `rowClass`. */
	rowTree?: string;
	/** The ID that draws its light: its own, the primary of a node, or for a
	 *  held star its node, whose primary it is when the node is resolved. A
	 *  held host that takes over its point draws its own and the point's. */
	point: number;
	/** BP − RP; null when unknown. */
	colour: number | null;
	/** Radius in km of the sphere drawn, null for no sphere; effective
	 *  temperature in K, null when unknown. */
	radiusKm: number | null;
	teff: number | null;
	/** Scene place now of a star on a drawn orbit. Absent: it stays at `tree`. */
	drawnAt?: Readonly<[number, number, number]>;
	/** The share of its light that draws, 0 to 1: a point and the pair it holds
	 *  hand over by it. Absent: all of it. */
	light?: number;
	/** Semi-major axis of the pair of a star on a drawn orbit (AU). Both members
	 *  take their tiers by it, as a page frames them by it. A star of the focused
	 *  system on no orbit takes its distance from the centre. */
	pairAxis?: number;
	/** Set on a lens body, a black hole or a neutron star (`compact.ts`): its
	 *  Schwarzschild radius in km, null for a hole with no mass. The lens quad
	 *  draws it (`scene/black-hole/`), with no sphere, point or light of the
	 *  starfield. */
	lensRsKm?: number | null;
	/** Set on a neutron star, with `lensRsKm`. */
	neutronStar?: NeutronStar;
	/** The disk of a black hole that has one. */
	holeDisk?: DiskRecord;
}

/** An object of the extrasolar catalogue — see {@link StarAnchor}. */
export function isExtrasolar(body: PositionedBody): boolean {
	return body.data.objectType === ObjectType.EXTRASOLAR;
}

/** A planet of the extrasolar catalogue, from its system file. It orbits the
 *  body `x-<host>`; its page is `/x/<host>/b/<number>`. */
export interface PlanetAnchor {
	host: number;
	number: number;
	/** Key of the system file. */
	system: number;
	planet: Planet;
	/** The star it orbits, as the system file gives it. */
	hostRecord: PlanetHost;
}

/** A planet of the extrasolar catalogue — see {@link PlanetAnchor}. */
export function isExoplanet(body: PositionedBody): boolean {
	return body.data.objectType === ObjectType.EXOPLANET;
}

/**
 * ObjectType ordinals — matches ObjectType StrEnum order in Python.
 * Used as uint8 values in elements.bin.
 */
export enum ObjectType {
	BARYCENTER = 0,
	LAGRANGE_POINT = 1,
	STAR = 2,
	PLANET = 3,
	DWARF_PLANET = 4,
	MOON = 5,
	ASTEROID = 6,
	ASTEROID_INNER = 7,
	ASTEROID_MAIN_BELT = 8,
	ASTEROID_TROJAN = 9,
	ASTEROID_CENTAUR = 10,
	ASTEROID_TNO = 11,
	COMET = 12,
	SPACECRAFT = 13,
	DEBRIS = 14,
	UNDOCUMENTED = 15,
	/** Frontend-only: a synthetic focus target for an IAU surface feature seated on
	 *  a host body. Never appears in binary chunks (ordinals 0–15 are the wire
	 *  format), so it can't collide with a real object type. */
	SURFACE_FEATURE = 16,
	/** Frontend-only: an object of the extrasolar catalogue (`/x/<id>`). */
	EXTRASOLAR = 17,
	/** Frontend-only: a planet of the extrasolar catalogue (`/x/<host>/b/<n>`). */
	EXOPLANET = 18
}

/** A surface feature the camera moves over: where it stands on `hostId`. */
export interface FeatureAnchor {
	hostId: string;
	/** Null for a place on the ground that is not in the nomenclature. */
	featureId: FeatureId | null;
	/** Planetographic degrees, IAU convention (lon 0–360 east-positive). */
	lat: number;
	lon: number;
	diameterM: number;
}
/**
 * Semi-major axis range (AU) for each SBDB orbit-class zone.
 * Used to gate asteroid point-cloud visibility based on camera distance.
 * Groups not defined by semi-major axis (most comets, parabolic/hyperbolic, unclassified) are omitted
 * and treated as always-visible.
 */
export const ZONE_A_RANGE: Record<string, { minA: number; maxA: number }> = {
	// Near-Earth — ranges from perihelion/aphelion constraints
	IEO: { minA: 0, maxA: 0.983 }, // Q < 0.983 → a ≤ Q
	ATE: { minA: 0.5, maxA: 1.0 }, // a < 1.0
	APO: { minA: 1.0, maxA: 3.2 }, // a > 1.0; practical upper bound
	AMO: { minA: 1.0, maxA: 3.2 }, // q > 1.017 → a > ~1.0; practical upper bound
	MCA: { minA: 1.3, maxA: 3.2 }, // a < 3.2; q > 1.3
	// Main belt — direct a ranges
	IMB: { minA: 1.666, maxA: 2.0 },
	MBA: { minA: 2.0, maxA: 3.2 },
	OMB: { minA: 3.2, maxA: 4.6 },
	// Jupiter-region comets — show alongside-ish Trojans
	// excentricity range is much higher, values fine-tuned from min perihelion/max aphelion in DB
	ETc: { minA: 0, maxA: 5.5 },
	JFC: { minA: 0, maxA: 15 },
	// Outer solar system — direct a ranges
	TJN: { minA: 4.6, maxA: 5.5 },
	CEN: { minA: 5.5, maxA: 30.1 },
	TNO: { minA: 30.1, maxA: Infinity },
	// Earth satellites — LEO to GEO (~42,200 km ≈ 0.00028 AU)
	earth: { minA: 0, maxA: 0.0003 }
};

/** SBDB orbit-class slug from `(a, e)`. Mirrors the OrbitClass rules in
 *  `data/src/space_map_data/models/object/sbdb.py` — used for bodies that
 *  don't carry the class as data (dwarf planets in `bodiesById`). */
export function sbdbOrbitClass(a: number, e: number): string | null {
	if (!Number.isFinite(a) || a <= 0 || !Number.isFinite(e)) return null;
	const q = a * (1 - e);
	const Q = a * (1 + e);
	if (Q < 0.983) return 'IEO';
	if (a < 1.0) return 'ATE';
	if (q < 1.017) return 'APO';
	if (q < 1.3) return 'AMO';
	if (q < 1.666 && a < 3.2) return 'MCA';
	if (a < 2.0) return 'IMB';
	if (a < 3.2) return 'MBA';
	if (a < 4.6) return 'OMB';
	if (a < 5.5 && e < 0.3) return 'TJN';
	if (a < 30.1) return 'CEN';
	return 'TNO';
}

/**
 * Nominal radii (km) substituted when a body's true size is unknown, keyed by
 * orbital source (checked first) then object type. Nothing is drawn at these
 * sizes — unsized bodies render as a halo only. The value only feeds
 * size-derived behaviour (camera approach distance, LOD, framing), so it's
 * picked per scale-class: metres for craft, debris and probes; tens of metres
 * for unsized moons. {@link NOMINAL_RADIUS_KM_DEFAULT} is the generic floor.
 */
const NOMINAL_RADIUS_KM_BY_SOURCE: Partial<Record<OrbitalSource, number>> = {
	[OrbitalSource.SPICE_PROBE]: 0.005,
	[OrbitalSource.SBDB_MOON]: 0.01,
	[OrbitalSource.ASTERSAT]: 0.01
};
const NOMINAL_RADIUS_KM_BY_TYPE: Partial<Record<ObjectType, number>> = {
	[ObjectType.SPACECRAFT]: 0.005,
	[ObjectType.DEBRIS]: 0.005,
	// Metres-scale so min-zoom lets the camera reach the surface at the feature;
	// arrival framing is sized from the feature diameter separately.
	[ObjectType.SURFACE_FEATURE]: 0.001,
	// No drawn size: the Sun's radius stands in.
	[ObjectType.EXTRASOLAR]: 695_700,
	// Jupiter's radius stands in for a planet with no radius.
	[ObjectType.EXOPLANET]: 71_492
};
const NOMINAL_RADIUS_KM_DEFAULT = 0.1;

/**
 * The body's radius in km: the measured value when known, else a nominal
 * stand-in (see {@link NOMINAL_RADIUS_KM_BY_SOURCE}). Safe wherever a size is
 * needed for camera/LOD/framing — it never implies a drawn surface.
 */
export function effectiveRadiusKm(
	data: Pick<BodyData, 'radiusKm' | 'orbitalSource' | 'objectType'>
): number {
	if (Number.isFinite(data.radiusKm) && data.radiusKm > 0) return data.radiusKm;
	return (
		NOMINAL_RADIUS_KM_BY_SOURCE[data.orbitalSource] ??
		NOMINAL_RADIUS_KM_BY_TYPE[data.objectType] ??
		NOMINAL_RADIUS_KM_DEFAULT
	);
}

/** A planet of another star with no map, or an object of another star with
 *  no known size: the scene draws no disc for it, so nothing frames on its size. */
export function isDiscless(data: Pick<BodyData, 'radiusKm' | 'objectType' | 'mapped'>): boolean {
	const t = data.objectType;
	const radiusKnown = Number.isFinite(data.radiusKm) && data.radiusKm > 0;
	if (t === ObjectType.EXOPLANET) return !data.mapped;
	return t === ObjectType.EXTRASOLAR && !radiusKnown;
}

/** Radius in km of the body's sphere: a neutron star's, a black hole's
 *  Schwarzschild radius, 0 for any other discless body. The disc of a lens
 *  body takes over from its halo on screen (`lensDiscRadius`). */
export function discRadiusKm(body: PositionedBody): number {
	const anchor = body.extrasolar;
	if (anchor?.neutronStar) return anchor.neutronStar.drawnKm;
	if (anchor?.lensRsKm) return anchor.lensRsKm;
	return isDiscless(body.data) ? 0 : effectiveRadiusKm(body.data);
}

/** Returns true for any asteroid subtype. */
export function isAsteroid(type: ObjectType): boolean {
	return type >= ObjectType.ASTEROID && type <= ObjectType.ASTEROID_TNO;
}
/** Returns true for types that get rendered as individual 3D bodies (not points). */

export function isMajorBody(type: ObjectType): boolean {
	return (
		type === ObjectType.STAR ||
		type === ObjectType.PLANET ||
		type === ObjectType.DWARF_PLANET ||
		type === ObjectType.MOON
	);
}

/** Natural celestial bodies — stars, planets, moons, asteroids, comets (not craft/debris/features). */
export function isNaturalBody(type: ObjectType): boolean {
	return isMajorBody(type) || isAsteroid(type) || type === ObjectType.COMET;
}

/** String-typed counterpart of {@link isNaturalBody} for `GlobalObjectData.type`. */
export function isNaturalBodyType(type: string | undefined): boolean {
	if (!type) return false;
	const key = type.toUpperCase() as keyof typeof ObjectType;
	const ordinal = ObjectType[key];
	return typeof ordinal === 'number' && isNaturalBody(ordinal);
}
