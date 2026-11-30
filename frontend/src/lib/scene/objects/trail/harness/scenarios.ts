/**
 * Synthetic scenes for the trail harness: the Sun, Earth and Moon, Mars and
 * Jupiter on analytic orbits, and one probe per scenario with an ephemeris
 * built to stress one part of the trail code. Each scenario names the dates
 * to check, the camera, and the time span its trail must cover.
 */

import { PROBE_METHOD_KEPLER_PURE } from '#lib/fetch/position/format.ts';
import type { KeplerPureElts, LandedRecord } from '#lib/fetch/position/probes/parse.ts';
import { kmToScene, AU_KM } from '#lib/math/units.ts';
import { bodyQuaternion, type Orientation } from '#lib/math/orientation.ts';
import { earthHeliocentric } from '#lib/scene/objects/trail/lagrange-frame.ts';
import { ObjectType } from '#lib/types/objects.ts';
import { SECONDS_PER_DAY, tdbToUtc } from '#lib/time/jd.ts';
import { Vector3 } from 'three';
import {
	UNCOVERABLE,
	buildChunks,
	chebyshevSub,
	conicKm,
	etToTdbJd,
	keplerSub,
	tdbJdToEt,
	type Conic,
	type KmAt,
	type RecordSpec,
	type SyntheticData,
	type Vec3,
	type ZoneSpec
} from './synthetic';
import type { Camera, FixedBody } from './world';
import type { TruthRide } from './oracle';
import type { PassengerGraft } from '#lib/fetch/position/probes/passenger.ts';

/** GM in km³/s² the scenarios fit with; tests load the same into the GM table. */
export const GM = new Map<number, number>([
	[10, 1.32712440041e11],
	[399, 398600.435],
	[301, 4902.8],
	[499, 42828.37],
	[599, 1.26686534e8]
]);

/** TDB JD of chunk 0 in every zone. */
export const START = 2461200.5;
const DAY = SECONDS_PER_DAY;
const DEG = Math.PI / 180;

const MARS_ORIENTATION: Orientation = {
	pole_ra_0: 317.68143,
	pole_ra_1: -0.1061,
	pole_dec_0: 52.8865,
	pole_dec_1: -0.0609,
	w0: 176.63,
	w1: 350.89198226,
	w2: 0
};

/** Scene units from ECLIPJ2000 km. */
export function kmScene(p: Readonly<Vec3>): Vec3 {
	return [kmToScene(p[0]), kmToScene(p[2]), -kmToScene(p[1])];
}

/** ECLIPJ2000 km from scene units. */
function sceneKm(p: Readonly<Vec3>): Vec3 {
	const k = AU_KM / kmToScene(AU_KM);
	return [p[0] * k, -p[2] * k, p[1] * k];
}

function circle(rKm: number, periodDays: number, phaseDeg: number): (jd: number) => Vec3 {
	return (jd) => {
		const th = phaseDeg * DEG + ((2 * Math.PI) / periodDays) * (jd - START);
		return kmScene([rKm * Math.cos(th), rKm * Math.sin(th), 0]);
	};
}

const zero = (): Vec3 => [0, 0, 0];

const marsHelio = circle(1.52368 * AU_KM, 686.98, 40);

export const FIXED: FixedBody[] = [
	{
		id: 'naif-10',
		parentId: 'naif-0',
		objectType: ObjectType.STAR,
		radiusKm: 695700,
		offset: zero
	},
	{
		id: 'naif-3',
		parentId: 'naif-10',
		objectType: ObjectType.BARYCENTER,
		radiusKm: NaN,
		offset: (jd) => {
			const { lon, r } = earthHeliocentric(jd);
			return kmScene([r * AU_KM * Math.cos(lon), r * AU_KM * Math.sin(lon), 0]);
		}
	},
	{
		id: 'naif-399',
		parentId: 'naif-3',
		objectType: ObjectType.PLANET,
		radiusKm: 6371,
		offset: zero
	},
	{
		id: 'naif-301',
		parentId: 'naif-3',
		objectType: ObjectType.MOON,
		radiusKm: 1737.4,
		offset: circle(384400, 27.3217, 10)
	},
	{
		id: 'naif-4',
		parentId: 'naif-10',
		objectType: ObjectType.BARYCENTER,
		radiusKm: NaN,
		offset: marsHelio
	},
	{
		id: 'naif-499',
		parentId: 'naif-4',
		objectType: ObjectType.PLANET,
		radiusKm: 3389.5,
		offset: zero,
		orientation: MARS_ORIENTATION
	},
	{
		id: 'naif-5',
		parentId: 'naif-10',
		objectType: ObjectType.BARYCENTER,
		radiusKm: NaN,
		offset: circle(5.2026 * AU_KM, 4332.6, 200)
	},
	{
		id: 'naif-599',
		parentId: 'naif-5',
		objectType: ObjectType.PLANET,
		radiusKm: 69911,
		offset: zero
	}
];

const ZONES: Record<string, ZoneSpec> = {
	earthMoon: {
		name: 'probes/earth-moon',
		fitCenterNaif: 399,
		startJd: START,
		chunkDays: 30,
		subDays: 0.5,
		chunks: 12,
		float64: false
	},
	inter: {
		name: 'probes/interplanetary',
		fitCenterNaif: 10,
		startJd: START,
		chunkDays: 364,
		subDays: 7,
		chunks: 2,
		float64: true
	},
	jupiter: {
		name: 'probes/jupiter',
		fitCenterNaif: 599,
		startJd: START,
		chunkDays: 365,
		subDays: 1,
		chunks: 2,
		float64: false
	},
	mars: {
		name: 'probes/mars',
		fitCenterNaif: 499,
		startJd: START,
		chunkDays: 30,
		subDays: 1,
		chunks: 12,
		float64: false
	}
};

/** Zones in the export's metadata order. */
const ZONE_LIST = [ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars];

export interface Scenario {
	name: string;
	data: SyntheticData;
	probeId: string;
	/** The zone preference that picks the frame to check. */
	activeSystemId: string | null;
	frameKey: string;
	jds: number[];
	camera: Camera;
	/** Days the trail must cover back from `jd`. */
	spanDays: number;
	lagrange?: boolean;
	/** Frame dates leading up to the check (the landed case needs the play). */
	history?: (jd: number) => number[];
	/** Rides to register, for a carried craft. */
	rides?: PassengerGraft[];
	/** The ride the truth follows: carrier and window (UTC JD, grace included). */
	truthRide?: TruthRide;
}

/** UTC JD of a TDB JD, for dates on the sub-chunk grid. */
export const utc = (tdbJd: number): number => tdbToUtc(tdbJd);

function lookAt(around: string, eye: Vec3, target: Vec3 = [0, 0, 0]): Camera {
	return { around, eye: kmScene(eye), target: kmScene(target), fovDeg: 50, heightPx: 1080 };
}

const MARS_MU = GM.get(499)!;
const PROBE = 'probe-1001';

function marsRecord(
	conic: Conic,
	fromJd: number,
	toJd: number,
	phaseShift?: (s: number) => number
): RecordSpec {
	return {
		zone: ZONES.mars.name,
		id: PROBE,
		fromJd,
		toJd,
		sub: (s) => keplerSub(conic, s, phaseShift?.(s) ?? 0)
	};
}

/** Osculating period of a path at `et`, days. */
function osculatingDays(fn: KmAt, et: number, mu: number): number {
	const r = fn(et);
	const a = fn(et - 1);
	const b = fn(et + 1);
	const v = [0, 1, 2].map((k) => (b[k] - a[k]) / 2);
	const energy = (v[0] ** 2 + v[1] ** 2 + v[2] ** 2) / 2 - mu / Math.hypot(...r);
	const sma = -mu / (2 * energy);
	return (2 * Math.PI * Math.sqrt((sma * sma * sma) / mu)) / DAY;
}

/** TDB JD of a UTC JD near the scenario dates. */
const tdbOf = (utcJd: number): number => utcJd + (START - utc(START));

function periodDays(c: Conic): number {
	const a = c.qKm / (1 - c.e);
	return (2 * Math.PI * Math.sqrt((a * a * a) / c.mu)) / DAY;
}

const ODYSSEY_LIKE: Conic = {
	qKm: 3790 * 0.99,
	e: 0.01,
	iDeg: 93,
	omDeg: 30,
	wDeg: 270,
	tPeriEt: tdbJdToEt(START + 0.3),
	mu: MARS_MU
};

const ELLIPTIC_MARS: Conic = {
	qKm: 4000,
	e: 0.9,
	iDeg: 60,
	omDeg: 120,
	wDeg: 40,
	tPeriEt: tdbJdToEt(START + 100.4),
	mu: MARS_MU
};

function ellipse(): Scenario {
	const data = buildChunks(ZONE_LIST, [marsRecord(ODYSSEY_LIKE, START + 60, START + 150)]);
	return {
		name: 'ellipse',
		data,
		probeId: PROBE,
		activeSystemId: 'naif-4',
		frameKey: 'naif-499',
		jds: [utc(START + 100.37), utc(START + 101) + 0.002, utc(START + 120) + 0.004],
		camera: lookAt('naif-499', [0, -6000, 18000]),
		spanDays: periodDays(ODYSSEY_LIKE)
	};
}

function highE(): Scenario {
	const data = buildChunks(ZONE_LIST, [marsRecord(ELLIPTIC_MARS, START + 60, START + 150)]);
	return {
		name: 'high-e',
		data,
		probeId: PROBE,
		activeSystemId: 'naif-4',
		frameKey: 'naif-499',
		jds: [utc(START + 100.4) + 0.01, utc(START + 101.9)],
		camera: lookAt('naif-499', [0, -20000, 60000]),
		spanDays: periodDays(ELLIPTIC_MARS)
	};
}

/** Chebyshev record of `fn`, dense around `peakEt`. */
function chebRecord(
	zone: ZoneSpec,
	fn: KmAt,
	fromJd: number,
	toJd: number,
	peakEt: number,
	dense: number,
	sparse: number,
	extra: Partial<RecordSpec> = {}
): RecordSpec {
	return {
		zone: zone.name,
		id: PROBE,
		fromJd,
		toJd,
		sub: (s, e) => {
			const near = peakEt > s - zone.subDays * DAY && peakEt < e + zone.subDays * DAY;
			return chebyshevSub(fn, s, e, near ? dense : sparse, !zone.float64);
		},
		...extra
	};
}

function flyby(name: string, e: number): Scenario {
	const tp = tdbJdToEt(START + 100.5);
	const c: Conic = { qKm: 4500, e, iDeg: 25, omDeg: 70, wDeg: 10, tPeriEt: tp, mu: MARS_MU };
	const data = buildChunks(ZONE_LIST, [
		chebRecord(ZONES.mars, (et) => conicKm(c, et), START + 96, START + 105, tp, 96, 8)
	]);
	const tpJd = utc(START + 100.5);
	return {
		name,
		data,
		probeId: PROBE,
		activeSystemId: 'naif-4',
		frameKey: 'naif-499',
		jds: [tpJd - 0.02, tpJd + 0.01, tpJd + 0.2],
		camera: lookAt('naif-499', [0, -15000, 45000]),
		spanDays: 1
	};
}

function jump(): Scenario {
	const edge = START + 101;
	const edgeEt = tdbJdToEt(edge);
	const data = buildChunks(ZONE_LIST, [
		marsRecord(ODYSSEY_LIKE, START + 60, START + 150, (s) => (s >= edgeEt - 1 ? 2.5 : 0))
	]);
	return {
		name: 'jump',
		data,
		probeId: PROBE,
		activeSystemId: 'naif-4',
		frameKey: 'naif-499',
		jds: [utc(edge) + 0.01, utc(edge) + 0.04],
		camera: lookAt('naif-499', [0, -6000, 18000]),
		spanDays: periodDays(ODYSSEY_LIKE)
	};
}

function gap(): Scenario {
	const hole = START + 101;
	const holeEt = tdbJdToEt(hole);
	const record = marsRecord(ELLIPTIC_MARS, START + 60, START + 150);
	const inner = record.sub;
	record.sub = (s, e) => (Math.abs(s - holeEt) < 1 ? UNCOVERABLE : inner(s, e));
	const data = buildChunks(ZONE_LIST, [record]);
	return {
		name: 'gap',
		data,
		probeId: PROBE,
		activeSystemId: 'naif-4',
		frameKey: 'naif-499',
		jds: [utc(hole + 1.6), utc(hole + 1) + 0.0005],
		camera: lookAt('naif-499', [0, -20000, 60000]),
		spanDays: periodDays(ELLIPTIC_MARS)
	};
}

const CAPTURE_TP = START + 7 * 14;

/** Hyperbolic approach to Mars, captured at periapsis into an ellipse. The
 *  interplanetary record ends at capture; the Mars record starts 3 d before. */
function captureData(): { data: SyntheticData; hyper: Conic; orbit: Conic } {
	const tp = tdbJdToEt(CAPTURE_TP);
	const base = { qKm: 4500, iDeg: 30, omDeg: 50, wDeg: 80, tPeriEt: tp, mu: MARS_MU };
	const hyper: Conic = { ...base, e: 1.4 };
	const orbit: Conic = { ...base, e: 0.8 };
	const helio: KmAt = (et) => {
		const m = sceneKm(marsHelio(tdbToUtc(etToTdbJd(et))));
		const p = conicKm(hyper, et);
		return [m[0] + p[0], m[1] + p[1], m[2] + p[2]];
	};
	const records: RecordSpec[] = [
		chebRecord(ZONES.inter, helio, START, CAPTURE_TP, tp, 7 * 24 * 4, 14),
		{
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: CAPTURE_TP - 3,
			toJd: CAPTURE_TP + 40,
			sub: (s, e) =>
				s < tp - 1 ? chebyshevSub((et) => conicKm(hyper, et), s, e, 96, true) : keplerSub(orbit, s)
		}
	];
	return { data: buildChunks(ZONE_LIST, records), hyper, orbit };
}

function capture(
	name: string,
	activeSystemId: string | null,
	frameKey: string,
	dt: number
): Scenario {
	const { data, orbit } = captureData();
	const tp = utc(CAPTURE_TP);
	return {
		name,
		data,
		probeId: PROBE,
		activeSystemId,
		frameKey,
		jds: [tp + dt],
		camera:
			frameKey === 'naif-10'
				? lookAt('naif-499', [0, -200000, 600000])
				: lookAt('naif-499', [0, -30000, 90000]),
		spanDays: frameKey === 'naif-10' ? 2 : Math.min(periodDays(orbit), tp + dt - (tp - 3))
	};
}

/** A halo about Sun–Earth L2, co-rotating with the Sun–Earth line. */
function lagrange(): Scenario {
	const halo: KmAt = (et) => {
		const jd = tdbToUtc(etToTdbJd(et));
		const { lon } = earthHeliocentric(jd);
		const ph = ((2 * Math.PI) / 180) * (jd - START);
		const along = 1.5e6 + 2e5 * Math.cos(ph);
		const side = 7e5 * Math.sin(ph);
		const up = 4e5 * Math.cos(ph);
		return [
			along * Math.cos(lon) - side * Math.sin(lon),
			along * Math.sin(lon) + side * Math.cos(lon),
			up
		];
	};
	const data = buildChunks(ZONE_LIST, [
		{
			zone: ZONES.earthMoon.name,
			id: PROBE,
			fromJd: START,
			toJd: START + 360,
			sub: (s, e) => chebyshevSub(halo, s, e, 1, true)
		}
	]);
	return {
		name: 'lagrange',
		data,
		probeId: PROBE,
		activeSystemId: null,
		frameKey: 'naif-399',
		jds: [utc(START + 150.3)],
		camera: lookAt('naif-399', [0, 3e6, 0.1e6]),
		spanDays: 200,
		lagrange: true
	};
}

const LANDING = START + 101;

/** Straight descent onto a site on Mars, then a static landed record. */
function landed(): Scenario {
	const R = 3389.5;
	const lat = 18.4 * DEG;
	const lon = 77.5 * DEG;
	const fixedKm = new Vector3(
		R * Math.cos(lat) * Math.cos(lon),
		R * Math.sin(lat),
		-R * Math.cos(lat) * Math.sin(lon)
	);
	const siteAt = (jd: number): Vec3 => {
		const v = fixedKm.clone().applyQuaternion(bodyQuaternion(MARS_ORIENTATION, jd));
		return [v.x, -v.z, v.y];
	};
	const landEt = tdbJdToEt(LANDING);
	const s0 = siteAt(utc(LANDING));
	const up = s0.map((x) => x / R) as Vec3;
	const side = norm(cross(up, [0, 0, 1]));
	const v: Vec3 = [0, 1, 2].map((k) => 0.6 * up[k] + 0.8 * side[k]) as Vec3;
	const path: KmAt = (et) => {
		if (et >= landEt) return siteAt(tdbToUtc(etToTdbJd(et)));
		const dt = landEt - et;
		return [s0[0] + 2 * dt * v[0], s0[1] + 2 * dt * v[1], s0[2] + 2 * dt * v[2]];
	};
	const record: LandedRecord = {
		bodyNaifId: 499,
		isStatic: true,
		isDestroyed: false,
		startEt: landEt,
		endEt: landEt + 10 * DAY,
		latRefDeg: 18.4,
		lngRefDeg: 77.5,
		altRefM: 0,
		sampleEt: new Float64Array(0),
		sampleLatDeg: new Float32Array(0),
		sampleLngDeg: new Float32Array(0),
		sampleAltM: new Float32Array(0)
	};
	const data = buildChunks(ZONE_LIST, [
		{
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: LANDING - 2,
			toJd: LANDING + 2,
			sub: (s, e) => chebyshevSub(path, s, e, 24, true),
			landed: record
		}
	]);
	const land = utc(LANDING);
	return {
		name: 'landed+6h',
		data,
		probeId: PROBE,
		activeSystemId: 'naif-4',
		frameKey: 'naif-499',
		jds: [land + 0.25],
		camera: lookAt('naif-499', [0, -4000, 12000]),
		spanDays: 0,
		history: (jd) => {
			const out: number[] = [];
			for (let t = land - 0.1; t < jd; t += 1 / 720) out.push(t);
			return out;
		}
	};
}

const JUNO_LIKE: Conic = {
	qKm: 75700,
	e: 0.98,
	iDeg: 90,
	omDeg: 260,
	wDeg: 180,
	tPeriEt: tdbJdToEt(START + 150.5),
	mu: GM.get(599)!
};

function float32Cheb(): Scenario {
	const data = buildChunks(ZONE_LIST, [
		chebRecord(
			ZONES.jupiter,
			(et) => conicKm(JUNO_LIKE, et),
			START + 60,
			START + 300,
			JUNO_LIKE.tPeriEt,
			96,
			6
		)
	]);
	const pj = utc(START + 150.5);
	return {
		name: 'float32-cheb',
		data,
		probeId: PROBE,
		activeSystemId: 'naif-5',
		frameKey: 'naif-599',
		jds: [pj + 0.05, pj + 24],
		camera: lookAt('naif-599', [0, -1e6, 3e6]),
		spanDays: Math.min(periodDays(JUNO_LIKE), 89)
	};
}

/** A lunar orbiter stamped to the Moon in the Earth zone, Kepler-pure: its
 *  mean motion comes from the Moon's GM. */
function stampedMoon(): Scenario {
	const c: Conic = {
		qKm: 1837 * 0.99,
		e: 0.01,
		iDeg: 90,
		omDeg: 15,
		wDeg: 0,
		tPeriEt: tdbJdToEt(START + 100.2),
		mu: GM.get(301)!
	};
	const pure = (s: number): KeplerPureElts => {
		const k = keplerSub(c, s);
		return {
			method: PROBE_METHOD_KEPLER_PURE,
			aKm: k.aKm,
			e: k.e,
			iRad: k.iRad,
			om0: k.om0,
			w0: k.w0,
			m0: k.m0,
			tAnchorOffsetS: 0
		};
	};
	const data = buildChunks(ZONE_LIST, [
		{
			zone: ZONES.earthMoon.name,
			id: PROBE,
			fromJd: START + 60,
			toJd: START + 150,
			sub: (s) => pure(s),
			fitCenter: 'naif-301'
		}
	]);
	return {
		name: 'stamped-moon',
		data,
		probeId: PROBE,
		activeSystemId: 'naif-3',
		frameKey: 'naif-301',
		jds: [utc(START + 100.37), utc(START + 101) + 0.003],
		camera: lookAt('naif-301', [0, -3000, 9000]),
		spanDays: periodDays(c)
	};
}

/** A record of a Mars-relative path in `zone`. */
function chebAbout(zone: ZoneSpec, id: string, fn: KmAt, fromJd: number, toJd: number): RecordSpec {
	return { zone: zone.name, id, fromJd, toJd, sub: (s, e) => chebyshevSub(fn, s, e, 16, true) };
}

/** A craft with no record of its own, carried by another from mid sub-chunk:
 *  the carrier's record answers only from the ride's start. */
function passenger(): Scenario {
	const carrier = 'probe-1002';
	const rider = 'probe-1003';
	const path: KmAt = (et) => conicKm(ELLIPTIC_MARS, et);
	const data = buildChunks(ZONE_LIST, [
		chebAbout(ZONES.mars, carrier, path, START + 90, START + 110)
	]);
	const from = utc(START + 100.5);
	const to = utc(START + 105);
	return {
		name: 'passenger',
		data,
		probeId: rider,
		activeSystemId: 'naif-4',
		frameKey: 'naif-499',
		jds: [utc(START + 101.3), utc(START + 100.7)],
		camera: lookAt('naif-499', [0, -20000, 60000]),
		spanDays: periodDays(ELLIPTIC_MARS),
		rides: [{ id: rider, carriedFrom: { object_id: carrier, start_jd: from, end_jd: to } }],
		truthRide: { carrierId: carrier, fromJd: from, toJd: to + 7 }
	};
}

/** A zone ahead of Mars in the metadata order, on a 0.75 d grid, whose
 *  records are stamped to Mars: they outrank the Mars zone's own. */
const STAMPED: ZoneSpec = {
	name: 'probes/stamped',
	fitCenterNaif: 10,
	startJd: START,
	chunkDays: 0.75 * 400,
	subDays: 0.75,
	chunks: 1,
	float64: true
};

/** A higher-ranked record ends mid sub-chunk of the Mars record: the Mars
 *  piece starts there. With `hole`, the Mars sub-chunk under that end is
 *  uncoverable. */
function takeover(name: string, hole: boolean): Scenario {
	const path: KmAt = (et) => conicKm(ELLIPTIC_MARS, et);
	const holeEt = tdbJdToEt(START + 100);
	const mars = chebAbout(ZONES.mars, PROBE, path, START + 90, START + 110);
	const inner = mars.sub;
	if (hole) mars.sub = (s, e) => (Math.abs(s - holeEt) < 1 ? UNCOVERABLE : inner(s, e));
	const stamped: RecordSpec = {
		...chebAbout(STAMPED, PROBE, path, START + 98.25, START + 100.5),
		fitCenter: 'naif-499'
	};
	const data = buildChunks([STAMPED, ...ZONE_LIST], [stamped, mars]);
	return {
		name,
		data,
		probeId: PROBE,
		activeSystemId: 'naif-4',
		frameKey: 'naif-499',
		jds: [utc(START + 101.3), utc(START + (hole ? 101.05 : 100.8))],
		camera: lookAt('naif-499', [0, -20000, 60000]),
		spanDays: periodDays(ELLIPTIC_MARS)
	};
}

/** A position step between two fit segments inside one sub-chunk, off the
 *  dyadic grid (segment 13 of 24). */
function chebStep(): Scenario {
	const stepSub = tdbJdToEt(START + 100);
	const off: Vec3 = [0, 0, 200];
	const at = (et: number, s: number, seg: number): Vec3 => {
		const p = conicKm(ODYSSEY_LIKE, et);
		const shifted = s > stepSub + 1 || (Math.abs(s - stepSub) < 1 && seg >= 13);
		return shifted ? [p[0] + off[0], p[1] + off[1], p[2] + off[2]] : p;
	};
	const data = buildChunks(ZONE_LIST, [
		{
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: START + 90,
			toJd: START + 110,
			sub: (s, e) => chebyshevSub((et, seg) => at(et, s, seg), s, e, 24, true)
		}
	]);
	const edge = utc(START + 100 + 13 / 24);
	const jds = [edge + 0.5 / 24, edge + 1.2 / 24];
	// Past the step the path is the conic moved by `off`: its osculating
	// period, which the trail spans, is not the conic's.
	const shifted: KmAt = (et) => {
		const p = conicKm(ODYSSEY_LIKE, et);
		return [p[0] + off[0], p[1] + off[1], p[2] + off[2]];
	};
	const spans = jds.map((jd) => osculatingDays(shifted, tdbJdToEt(tdbOf(jd)), MARS_MU));
	return {
		name: 'cheb-step',
		data,
		probeId: PROBE,
		activeSystemId: 'naif-4',
		frameKey: 'naif-499',
		jds,
		camera: lookAt('naif-499', [0, -6000, 18000]),
		spanDays: Math.min(...spans)
	};
}

/** Interplanetary chunk length, days. */
export const INTER_CHUNK_DAYS = 364;

/** A heliocentric orbit of about 3.3 years on a zone whose chunks reach
 *  years either side: the trail spans one chunk, which the clock's window
 *  holds. */
function helio(): Scenario {
	const zone: ZoneSpec = {
		name: ZONES.inter.name,
		fitCenterNaif: 10,
		startJd: START - INTER_CHUNK_DAYS * 4,
		chunkDays: INTER_CHUNK_DAYS,
		subDays: 7,
		chunks: 8,
		float64: true
	};
	const c: Conic = {
		qKm: 1.5 * AU_KM,
		e: 0.32,
		iDeg: 8,
		omDeg: 70,
		wDeg: 150,
		tPeriEt: tdbJdToEt(START - 200),
		mu: GM.get(10)!
	};
	const data = buildChunks(
		[zone],
		[chebAbout(zone, PROBE, (et) => conicKm(c, et), zone.startJd, START + INTER_CHUNK_DAYS * 4)]
	);
	return {
		name: 'helio',
		data,
		probeId: PROBE,
		activeSystemId: null,
		frameKey: 'naif-10',
		jds: [utc(START + 100.3), utc(START - 0.2), utc(START + 0.2)],
		camera: lookAt('naif-10', [0, 0, 8 * AU_KM]),
		spanDays: INTER_CHUNK_DAYS
	};
}

/** A heliocentric escape at about 60 AU, on a zone whose chunks reach years
 *  back: the store holds one year either side, the trail asks for five. */
function escape(): Scenario {
	const zone: ZoneSpec = {
		name: ZONES.inter.name,
		fitCenterNaif: 10,
		startJd: START - 364 * 8,
		chunkDays: 364,
		subDays: 7,
		chunks: 10,
		float64: true
	};
	const c: Conic = {
		qKm: 5 * AU_KM,
		e: 3,
		iDeg: 20,
		omDeg: 40,
		wDeg: 300,
		tPeriEt: tdbJdToEt(START - 15 * 365.25),
		mu: GM.get(10)!
	};
	const data = buildChunks(
		[zone],
		[chebAbout(zone, PROBE, (et) => conicKm(c, et), zone.startJd, START + 364)]
	);
	return {
		name: 'escape',
		data,
		probeId: PROBE,
		activeSystemId: null,
		frameKey: 'naif-10',
		jds: [utc(START + 100), utc(START + 300)],
		camera: lookAt('naif-10', [0, 0, 120 * AU_KM]),
		spanDays: 0
	};
}

export function scenarios(): Scenario[] {
	return [
		ellipse(),
		highE(),
		flyby('hyperbolic', 1.8),
		flyby('near-parabolic', 1),
		jump(),
		gap(),
		capture('capture/sun-frame', null, 'naif-10', -0.5),
		capture('capture/mars-zoom', 'naif-4', 'naif-499', -0.5),
		capture('capture/after', null, 'naif-499', 0.3),
		lagrange(),
		landed(),
		float32Cheb(),
		stampedMoon(),
		passenger(),
		takeover('takeover', false),
		takeover('takeover/gap', true),
		chebStep(),
		escape(),
		helio()
	];
}

function cross(a: Vec3, b: Vec3): Vec3 {
	return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}
function norm(a: Vec3): Vec3 {
	const l = Math.hypot(...a);
	return [a[0] / l, a[1] / l, a[2] / l];
}

export { CAPTURE_TP, LANDING, ZONES, captureData };
