/**
 * Worlds and measures the regress tests share, kept out of the one-off
 * red-team repros.
 */

import { AU_KM } from '#lib/math/units.ts';
import { earthHeliocentric } from '#lib/scene/objects/trail/lagrange-frame.ts';
import { etToTdbJd, tdbToUtc } from '#lib/time/jd.ts';
import { GM, START, ZONES, scenarios, utc, type Scenario } from './scenarios';
import {
	UNCOVERABLE,
	buildChunks,
	chebyshevSub,
	conicKm,
	keplerSub,
	tdbJdToEt,
	type Conic,
	type RecordSpec,
	type Vec3,
	type ZoneSpec
} from './synthetic';
import type { ProbeTrail } from './probe-trail-harness';
import type { Camera } from './world';

const DAY = 86400;
const PROBE = 'probe-1001';
const MARS_MU = GM.get(499)!;
const dayOf = (et: number) => (et - tdbJdToEt(START)) / DAY;

const ZONE_LIST = [ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars];

/** A Mars orbiter on a Kepler fit whose period is `days`: its trail spans
 *  more than a 30-day chunk, so it holds chunks past the clock's window. */
function slowMars(days: number, e = 0.5): Scenario {
	const mu = GM.get(499)!;
	const a = Math.cbrt(mu * ((days * 86400) / (2 * Math.PI)) ** 2);
	const conic: Conic = {
		qKm: a * (1 - e),
		e,
		iDeg: 40,
		omDeg: 20,
		wDeg: 80,
		tPeriEt: tdbJdToEt(START + 3.3),
		mu
	};
	const data = buildChunks(ZONE_LIST, [
		{
			zone: ZONES.mars.name,
			id: 'probe-1001',
			fromJd: START,
			toJd: START + 360,
			sub: (s) => keplerSub(conic, s)
		}
	]);
	const base = scenarios().find((x) => x.name === 'ellipse')!;
	const camera: Camera = {
		...base.camera,
		eye: base.camera.eye.map((x) => (x * a) / 3790) as [number, number, number]
	};
	return {
		name: `slow-mars-${days}`,
		data,
		probeId: 'probe-1001',
		activeSystemId: null,
		frameKey: 'naif-499',
		jds: [utc(START + 200.3)],
		camera,
		spanDays: days
	};
}

/** Days from the head back to the oldest drawn vertex. */
export function drawnDays(t: ProbeTrail | null): number {
	if (!t || t.verts.length < 2) return 0;
	return t.jd - t.verts[t.verts.length - 1].jd;
}

export interface W {
	s: Scenario;
	/** Days from START the clock stays within. */
	range: [number, number];
	zone: string;
	chunkDays: number;
	subDays: number;
	zones?: (string | null)[];
	/** NAIF id whose GM may arrive late. */
	gm?: number;
	/** Stamped fit centre that may be promoted late. */
	stamp?: string;
}

function marsConic(days: number, e: number, tPeri = START + 3.3): Conic {
	const a = Math.cbrt(MARS_MU * ((days * DAY) / (2 * Math.PI)) ** 2);
	return {
		qKm: a * (1 - e),
		e,
		iDeg: 40,
		omDeg: 20,
		wDeg: 80,
		tPeriEt: tdbJdToEt(tPeri),
		mu: MARS_MU
	};
}

function cameraFor(aKm: number): Camera {
	const base = scenarios().find((x) => x.name === 'ellipse')!;
	return {
		...base.camera,
		eye: base.camera.eye.map((x) => (x * aKm) / 3790) as [number, number, number]
	};
}

function scenario(name: string, conic: Conic, records: RecordSpec[], zones = ZONE_LIST): Scenario {
	const a = conic.qKm / (1 - conic.e);
	return {
		name,
		data: buildChunks(zones, records),
		probeId: 'probe-1001',
		activeSystemId: null,
		frameKey: 'naif-499',
		jds: [utc(START + 100.3)],
		camera: cameraFor(a),
		spanDays: (2 * Math.PI * Math.sqrt((a * a * a) / conic.mu)) / DAY
	};
}

/** A Mars orbiter on Kepler sub-chunks whose revolution spans several of
 *  them. `phase` steps the fit at every sub-chunk edge, as real fits do. */
function keplerMars(days: number, e: number, phase = 0): Scenario {
	const conic = marsConic(days, e);
	return scenario(`kepler-${days}d${phase ? '-jumps' : ''}`, conic, [
		{
			zone: ZONES.mars.name,
			id: 'probe-1001',
			fromJd: START,
			toJd: START + 360,
			sub: (s) => keplerSub(conic, s, phase * Math.sin(s / 7000))
		}
	]);
}

/** The same on Chebyshev sub-chunks. */
function chebMars(days: number, e: number, nSeg = 16): Scenario {
	const conic = marsConic(days, e);
	return scenario(`cheb-${days}d`, conic, [
		{
			zone: ZONES.mars.name,
			id: 'probe-1001',
			fromJd: START,
			toJd: START + 360,
			sub: (s, en) => chebyshevSub((et) => conicKm(conic, et), s, en, nSeg, true)
		}
	]);
}

/** A zone ahead of Mars in the metadata order, stamped to Mars: its records
 *  outrank the Mars zone's own. */
const STAMPED: ZoneSpec = {
	name: 'probes/stamped',
	fitCenterNaif: 10,
	startJd: START,
	chunkDays: 90,
	subDays: 0.75,
	chunks: 4,
	float64: true
};

/** One frame in two zones: a stamped record (0.75-day grid, 90-day chunks)
 *  outranks the Mars zone's (1-day grid, 30-day chunks) and has holes the
 *  Mars zone answers in. */
function twoZone(days: number, e: number): Scenario {
	const conic = marsConic(days, e);
	const path = (et: number) => conicKm(conic, et);
	const hole = (s: number) => Math.floor((s - tdbJdToEt(START)) / (0.75 * DAY)) % 5 === 3;
	return scenario(
		`two-zone-${days}d`,
		conic,
		[
			{
				zone: STAMPED.name,
				id: 'probe-1001',
				fromJd: START,
				toJd: START + 360,
				fitCenter: 'naif-499',
				sub: (s, en) => (hole(s) ? UNCOVERABLE : chebyshevSub(path, s, en, 8, false))
			},
			{
				zone: ZONES.mars.name,
				id: 'probe-1001',
				fromJd: START,
				toJd: START + 360,
				sub: (s) => keplerSub(conic, s)
			}
		],
		[STAMPED, ...ZONE_LIST]
	);
}

export function worlds(): W[] {
	const by = (n: string) => scenarios().find((x) => x.name === n)!;
	const mars = { zone: 'probes/mars', chunkDays: 30, subDays: 1 };
	return [
		{ s: slowMars(300, 0.2), range: [2, 358], ...mars },
		{ s: slowMars(58), range: [62, 358], ...mars },
		{ s: keplerMars(3.3, 0.6), range: [2, 358], ...mars },
		{ s: keplerMars(3.3, 0.6, 0.02), range: [2, 358], ...mars },
		{ s: keplerMars(0.4, 0.3, 0.01), range: [2, 358], ...mars },
		{ s: chebMars(2.7, 0.5), range: [2, 358], ...mars },
		{ s: chebMars(45, 0.3), range: [2, 358], ...mars },
		{ s: twoZone(2.7, 0.5), range: [2, 358], ...mars, stamp: 'naif-499' },
		{ s: twoZone(20, 0.4), range: [2, 358], ...mars, stamp: 'naif-499' },
		{
			s: by('stamped-moon'),
			range: [58, 152],
			zone: 'probes/earth-moon',
			chunkDays: 30,
			subDays: 0.5,
			gm: 301,
			stamp: 'naif-301'
		},
		{ s: by('lagrange'), range: [2, 358], zone: 'probes/earth-moon', chunkDays: 30, subDays: 0.5 },
		{ s: by('gap'), range: [89, 111], ...mars },
		{ s: by('jump'), range: [89, 111], ...mars },
		{ s: by('high-e'), range: [61, 149], ...mars },
		{ s: by('takeover/gap'), range: [91, 109], ...mars },
		{ s: by('cheb-step'), range: [91, 109], ...mars },
		{
			s: by('capture/after'),
			range: [80, 140],
			...mars,
			zones: [null, 'naif-4']
		},
		{
			s: by('helio'),
			range: [-1400, 1400],
			zone: 'probes/interplanetary',
			chunkDays: 364,
			subDays: 7
		},
		{
			s: by('escape'),
			range: [-2000, 360],
			zone: 'probes/interplanetary',
			chunkDays: 364,
			subDays: 7
		}
	];
}

function marsScenario(name: string, conic: Conic, records: RecordSpec[]): Scenario {
	const a = conic.qKm / Math.abs(1 - conic.e);
	return {
		name,
		data: buildChunks(ZONE_LIST, records),
		probeId: PROBE,
		activeSystemId: null,
		frameKey: 'naif-499',
		jds: [utc(START + 100.3)],
		camera: cameraFor(a),
		spanDays: 0
	};
}

/** A closed Mars orbit on Kepler sub-chunks with an uncoverable day every
 *  `every` days. */
function holeKepler(days: number, every: number): Scenario {
	const conic = marsConic(days, 0.3);
	return marsScenario(`hole-kepler-${days}d`, conic, [
		{
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: START,
			toJd: START + 240,
			sub: (s) =>
				Math.floor(dayOf(s) + 0.5) % every === every - 2 ? UNCOVERABLE : keplerSub(conic, s)
		}
	]);
}

/** A closed Mars orbit on Chebyshev sub-chunks in several records with gaps
 *  of two days between them, and an uncoverable day in each. */
function holeCheb(days: number): Scenario {
	const conic = marsConic(days, 0.4);
	const records: RecordSpec[] = [];
	for (let from = 0; from < 240; from += 17) {
		records.push({
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: START + from,
			toJd: START + from + 15,
			sub: (s, e) =>
				Math.floor(dayOf(s) + 0.5) % 17 === 9
					? UNCOVERABLE
					: chebyshevSub((et) => conicKm(conic, et), s, e, 16, true)
		});
	}
	return marsScenario(`hole-cheb-${days}d`, conic, records);
}

/** Hyperbolic passes of Mars, one record each, days apart. */
function flybys(): Scenario {
	const records: RecordSpec[] = [];
	let first: Conic | null = null;
	for (let from = 40; from < 200; from += 11) {
		const conic: Conic = {
			qKm: 9000 + 40 * from,
			e: 1.6,
			iDeg: 30 + from / 4,
			omDeg: 20 + from,
			wDeg: 80,
			tPeriEt: tdbJdToEt(START + from + 4.4),
			mu: GM.get(499)!
		};
		first ??= conic;
		records.push({
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: START + from,
			toJd: START + from + 9,
			sub: (s, e) => chebyshevSub((et) => conicKm(conic, et), s, e, 16, true)
		});
	}
	const s = marsScenario('flybys', first!, records);
	return { ...s, camera: cameraFor(400000) };
}

/** Loops about Earth for 80 days, a spiral out over 30, then a halo about
 *  Sun–Earth L2. */
function loopsThenHalo(holes = false): Scenario {
	const mu = GM.get(399)!;
	const loop: Conic = {
		qKm: 60000,
		e: 0.6,
		iDeg: 20,
		omDeg: 30,
		wDeg: 50,
		tPeriEt: tdbJdToEt(START + 1.2),
		mu
	};
	const path = (et: number): Vec3 => {
		const jd = tdbToUtc(etToTdbJd(et));
		const { lon } = earthHeliocentric(jd);
		const ph = ((2 * Math.PI) / 180) * (jd - START);
		const along = 1.5e6 + 2e5 * Math.cos(ph);
		const side = 7e5 * Math.sin(ph);
		const up = 4e5 * Math.cos(ph);
		const halo: Vec3 = [
			along * Math.cos(lon) - side * Math.sin(lon),
			along * Math.sin(lon) + side * Math.cos(lon),
			up
		];
		const u = Math.min(1, Math.max(0, (dayOf(et) - 80) / 30));
		const w = u * u * (3 - 2 * u);
		const l = conicKm(loop, et);
		return [0, 1, 2].map((k) => (1 - w) * l[k] + w * halo[k]) as Vec3;
	};
	const base = scenarios().find((x) => x.name === 'lagrange')!;
	return {
		...base,
		name: holes ? 'loops-halo-holes' : 'loops-halo',
		data: buildChunks(ZONE_LIST, [
			{
				zone: ZONES.earthMoon.name,
				id: PROBE,
				fromJd: START,
				toJd: START + 360,
				// With holes: half a day in every eleven is uncoverable.
				sub: (s, e) =>
					holes && Math.floor(dayOf(s) * 2 + 0.5) % 22 === 7
						? UNCOVERABLE
						: chebyshevSub(path, s, e, 8, true)
			}
		])
	};
}

/** An L2 craft that looped about Earth every 6.7 days until day 66.5, with
 *  no data for the half day after, then its halo. */
export function loopsHoleHalo(): Scenario {
	const T0 = 67;
	const loop: Conic = {
		qKm: 60000,
		e: 0.6,
		iDeg: 20,
		omDeg: 30,
		wDeg: 50,
		tPeriEt: tdbJdToEt(START + 1.2),
		mu: GM.get(399)!
	};
	const path = (et: number): Vec3 => {
		if (dayOf(et) < T0 - 0.25) return conicKm(loop, et);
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
	const base = scenarios().find((x) => x.name === 'lagrange')!;
	return {
		...base,
		name: 'loops-hole-halo',
		data: buildChunks(ZONE_LIST, [
			{
				zone: ZONES.earthMoon.name,
				id: PROBE,
				fromJd: START,
				toJd: START + 360,
				sub: (s, e) =>
					Math.abs(dayOf(s) - (T0 - 0.5)) < 0.01 ? UNCOVERABLE : chebyshevSub(path, s, e, 8, true)
			}
		])
	};
}

const INTER: ZoneSpec = { ...ZONES.inter, startJd: START - 364 * 2, chunks: 4 };
const SMALL: ZoneSpec = {
	name: 'probes/small-bodies',
	fitCenterNaif: 10,
	startJd: START - 364 * 2,
	chunkDays: 28,
	subDays: 1,
	chunks: 52,
	float64: true
};

/** A Sun-frame craft 40 AU out whose speed swings about the escape speed
 *  every 200 days, in two zones: interplanetary records with gaps between
 *  them, and a daily zone that covers everything. */
export function sunTwoZone(): Scenario {
	const MU = GM.get(10)!;
	const R0 = 40 * AU_KM;
	const vEsc = Math.sqrt((2 * MU) / R0);
	const P = 200 * DAY;
	const path = (et: number): Vec3 => {
		const t = et - tdbJdToEt(START);
		const s = vEsc * (t - ((0.15 * P) / (2 * Math.PI)) * Math.cos((2 * Math.PI * t) / P));
		return [R0 + 0.8 * s, 0.6 * s, 0];
	};
	const records: RecordSpec[] = [];
	for (let from = -728; from < 728; from += 154) {
		records.push({
			zone: INTER.name,
			id: PROBE,
			fromJd: START + from,
			toJd: START + from + 119,
			sub: (s, e) => chebyshevSub(path, s, e, 8, false)
		});
	}
	records.push({
		zone: SMALL.name,
		id: PROBE,
		fromJd: SMALL.startJd,
		toJd: START + 728,
		sub: (s, e) => chebyshevSub(path, s, e, 2, false)
	});
	const base = scenarios().find((x) => x.name === 'escape')!;
	return {
		...base,
		name: 'sun-two-zone',
		data: buildChunks([INTER, SMALL], records)
	};
}

export function worlds4(): W[] {
	const mars = { zone: 'probes/mars', chunkDays: 30, subDays: 1 };
	return [
		{ s: holeKepler(20, 23), range: [2, 238], ...mars },
		{ s: holeKepler(2.7, 5), range: [2, 238], ...mars },
		{ s: holeCheb(3.3), range: [2, 236], ...mars },
		{ s: holeCheb(12), range: [2, 236], ...mars },
		{ s: flybys(), range: [41, 196], ...mars },
		{ s: loopsThenHalo(), range: [2, 358], zone: 'probes/earth-moon', chunkDays: 30, subDays: 0.5 },
		{
			s: loopsThenHalo(true),
			range: [2, 358],
			zone: 'probes/earth-moon',
			chunkDays: 30,
			subDays: 0.5
		},
		{ s: sunTwoZone(), range: [-600, 700], zone: SMALL.name, chunkDays: 28, subDays: 1 },
		{ s: sunTwoZone(), range: [-600, 700], zone: INTER.name, chunkDays: 364, subDays: 7 }
	];
}
