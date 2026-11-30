import { beforeAll, describe, expect, it, vi } from 'vitest';
import { PROBE_METHOD_KEPLER_PURE } from '#lib/fetch/position/format.ts';
import { AU_KM, kmToScene } from '#lib/math/units.ts';
import { SECONDS_PER_DAY, jdToEt, tdbToUtc } from '#lib/time/jd.ts';
import {
	UNCOVERABLE,
	buildChunks,
	chebyshevSub,
	conicKm,
	keplerSub,
	tdbJdToEt,
	type Conic,
	type RecordSpec,
	type ZoneSpec
} from '#lib/scene/objects/trail/harness/synthetic.ts';
import { SeededProbeStore } from '#lib/scene/objects/trail/harness/world.ts';
import {
	ProbeTrail,
	conicAnchor,
	shareUnbound,
	type CameraFrame,
	type TrailRequest,
	type TrailSample
} from './trail';
import { kmToScenePosition, probeSubPositionKm } from './propagate';

const MARS_MU = 42828.37;
const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => gm.set(499, MARS_MU));

const START = 2461200.5;
const ZONE: ZoneSpec = {
	name: 'probes/mars',
	fitCenterNaif: 499,
	startJd: START,
	chunkDays: 30,
	subDays: 1,
	chunks: 4,
	float64: false
};
const ID = 'probe-1';

function orbit(e: number, qKm: number): Conic {
	return { qKm, e, iDeg: 30, omDeg: 40, wDeg: 50, tPeriEt: tdbJdToEt(START + 40.3), mu: MARS_MU };
}

async function trailOf(
	records: RecordSpec[]
): Promise<{ trail: ProbeTrail; store: SeededProbeStore }> {
	const data = buildChunks([ZONE], records);
	const store = new SeededProbeStore(data);
	await store.load(START + 40);
	await new Promise((r) => setTimeout(r, 0));
	return { trail: new ProbeTrail(ID, store), store };
}

function request(jd: number, head: [number, number, number]): TrailRequest {
	return {
		jd,
		frameKey: 'naif-499',
		lagrange: false,
		head,
		camera: null,
		tolAngle: 0,
		frameRadius: 0
	};
}

/** The ephemeris of the record covering `et`. */
function truth(store: SeededProbeStore, et: number): [number, number, number] | null {
	const fix = store.probeInFrame(ID, et, 'naif-499');
	if (!fix) return null;
	const km = probeSubPositionKm(fix.record.probe, fix.subIdx, et, fix.record.mu);
	return km && kmToScenePosition(km);
}

function headAt(store: SeededProbeStore, jd: number): [number, number, number] {
	return truth(store, jdToEt(jd))!;
}

const kepler = (c: Conic, shift?: (s: number) => number): RecordSpec => ({
	zone: ZONE.name,
	id: ID,
	fromJd: START + 30,
	toJd: START + 60,
	sub: (s) => keplerSub(c, s, shift?.(s) ?? 0)
});

describe('ProbeTrail', () => {
	it('spans one period of a closed orbit, every sample on the ephemeris', async () => {
		const c = orbit(0.3, 5000);
		const { trail, store } = await trailOf([kepler(c)]);
		const jd = tdbToUtc(START + 40.6);
		const win = trail.window(request(jd, headAt(store, jd)))!;
		const a = c.qKm / (1 - c.e);
		const period = 2 * Math.PI * Math.sqrt((a * a * a) / MARS_MU);
		const oldest = win.samples[win.samples.length - 1];
		expect(jdToEt(jd) - oldest.et).toBeGreaterThanOrEqual(period * 0.999);
		expect(jdToEt(jd) - oldest.et).toBeLessThan(period * 1.05);
		for (const s of win.samples) {
			const p = truth(store, s.et)!;
			expect(Math.hypot(p[0] - s.x, p[1] - s.y, p[2] - s.z)).toBeLessThan(kmToScene(1e-6));
		}
		expect(win.gaps).toEqual([]);
	});

	it('leaves a gap where the data jumps at a Kepler edge', async () => {
		const c = orbit(0.01, 3800);
		const edge = tdbJdToEt(START + 41);
		const { trail, store } = await trailOf([kepler(c, (s) => (s >= edge - 1 ? 2.5 : 0))]);
		const jd = tdbToUtc(START + 41) + 0.01;
		const win = trail.window(request(jd, headAt(store, jd)))!;
		expect(win.gaps.length).toBe(1);
		const g = win.gaps[0];
		const newer = win.samples[g - 1];
		const older = win.samples[g];
		expect(newer.et).toBeGreaterThan(edge);
		expect(older.et).toBeLessThan(edge);
	});

	it('draws a hyperbola back over its whole record, not over a period', async () => {
		const c = orbit(1.8, 4500);
		const record: RecordSpec = {
			zone: ZONE.name,
			id: ID,
			fromJd: START + 39,
			toJd: START + 42,
			sub: (s, e) => chebyshevSub((et) => conicKm(c, et), s, e, 48, true)
		};
		const { trail, store } = await trailOf([record]);
		const jd = tdbToUtc(START + 40.5);
		const win = trail.window(request(jd, headAt(store, jd)))!;
		const oldest = win.samples[win.samples.length - 1];
		expect(oldest.et).toBeLessThan(tdbJdToEt(START + 39) + 1);
	});

	it('draws nothing from a Kepler-pure fit with no GM', async () => {
		const record: RecordSpec = {
			zone: ZONE.name,
			id: ID,
			fromJd: START + 30,
			toJd: START + 60,
			sub: (s) => ({ ...keplerSub(orbit(0.1, 4000), s), method: PROBE_METHOD_KEPLER_PURE })
		};
		const { trail } = await trailOf([record]);
		gm.delete(499);
		try {
			expect(trail.window(request(tdbToUtc(START + 40.5), [1, 0, 0]))).toBeNull();
		} finally {
			gm.set(499, MARS_MU);
		}
	});

	it('gives the same samples however the clock got to a date', async () => {
		const c = orbit(0.6, 4200);
		const jd = tdbToUtc(START + 40.7);
		const { trail: fresh, store } = await trailOf([kepler(c)]);
		const ref = fresh.window(request(jd, headAt(store, jd)))!;
		const { trail: played } = await trailOf([kepler(c)]);
		for (let k = 30; k >= 0; k--) {
			const t = jd - k / 1440;
			played.window(request(t, headAt(store, t)));
		}
		const got = played.window(request(jd, headAt(store, jd)))!;
		const key = (s: TrailSample[]) => s.map((v) => `${v.et}:${v.x}`).join(',');
		expect(key(got.samples)).toBe(key(ref.samples));
		expect(got.gaps).toEqual(ref.gaps);
	});

	it('keeps its window while no sample comes in or leaves', async () => {
		const c = orbit(0.3, 5000);
		const { trail, store } = await trailOf([kepler(c)]);
		const jd = tdbToUtc(START + 40.6);
		const first = trail.window(request(jd, headAt(store, jd)));
		const t = jd + 1e-3 / SECONDS_PER_DAY;
		expect(trail.window(request(t, headAt(store, t)))).toBe(first);
	});
});

describe('ProbeTrail.turnShare', () => {
	const c = orbit(0.3, 5000);
	const still: CameraFrame = { id: 'still', at: (_et, x, y, z) => [x, y, z] };
	/** Days of the Mars zone from START, as ET. */
	const day = (d: number) => tdbJdToEt(START + d);
	const holed = (from: number, to: number): RecordSpec => ({
		...kepler(c),
		sub: (sEt) => (sEt >= day(from) && sEt < day(to) ? UNCOVERABLE : keplerSub(c, sEt))
	});
	async function shareAt(records: RecordSpec[], crossDay: number): Promise<number> {
		const { trail, store } = await trailOf(records);
		const jd = tdbToUtc(START + 55);
		trail.window({
			...request(jd, headAt(store, jd)),
			envelope: { inside: (et) => et < day(crossDay), frame: still, spin: 0, lon: () => 0 }
		});
		return trail.turnShare();
	}

	it('is 1 for a craft inside throughout, across a hole', async () => {
		expect(await shareAt([holed(45, 46)], Infinity)).toBe(1);
	});

	it('is the share of the last 22.5 days inside', async () => {
		// Inside up to day 50.3, read at day 55: 17.8 of 22.5 days.
		expect(await shareAt([kepler(c)], 50.3)).toBeCloseTo(17.8 / 22.5, 5);
	});

	it('counts a hole as the data after it', async () => {
		const want = 17.8 / 22.5;
		expect(await shareAt([holed(40, 41)], 50.3), 'inside both sides').toBeCloseTo(want, 5);
		expect(await shareAt([holed(52, 53)], 50.3), 'outside both sides').toBeCloseTo(want, 5);
		// Across the crossing, the hole counts as outside, where its data ends.
		expect(await shareAt([holed(50, 51)], 50.3)).toBeCloseTo(17.5 / 22.5, 5);
	});
});

describe('shareUnbound', () => {
	/** Answers by date, newest first; dates past the list are not read. */
	const grid = (answers: number[]) => {
		const out = new Int8Array(16).fill(-1);
		answers.forEach((a, j) => (out[j] = a));
		return out;
	};
	const N = -1;

	it('is 0 bound, 1 unbound', () => {
		expect(shareUnbound(grid(new Array(8).fill(0)), 0.5)).toBe(0);
		expect(shareUnbound(grid(new Array(8).fill(1)), 0.5)).toBe(1);
	});

	it('starts no escape from one unbound date, however few answer', () => {
		expect(shareUnbound(grid([0, 1, 0]), 0.5)).toBe(0);
		expect(shareUnbound(grid([1]), 1)).toBe(0);
		expect(shareUnbound(grid([0, 1, 0, 0, 0, 0, 0, 0]), 0.5)).toBe(0);
	});

	it('reads past a hole', () => {
		const answers = [1, 1, N, N, N, N, N, 1, 1, 1, 1, 1, 1];
		expect(shareUnbound(grid(answers), 0.5)).toBe(1);
	});

	it('counts what does not answer as bound under half the weight', () => {
		// 1.5 dates unbound of 3.5: a share of 3/7, a third of the way.
		expect(shareUnbound(grid([1, 1]), 0.5)).toBeCloseTo(1 / 3, 12);
	});

	it('moves continuously with the date', () => {
		/** By grid date: bound to 90, none to 96, unbound after. */
		const u = (n: number) => (n < 90 ? 0 : n < 96 ? N : 1);
		const at = (t: number) => {
			const k = Math.floor(t);
			const answers = Array.from({ length: 16 }, (_, j) => u(k - j));
			return shareUnbound(grid(answers), t - k);
		};
		let worst = 0;
		let was = at(80);
		for (let t = 80.001; t < 130; t += 0.001) {
			const now = at(t);
			worst = Math.max(worst, Math.abs(now - was));
			was = now;
		}
		expect(worst).toBeLessThan(0.002);
		expect(at(129)).toBe(1);
	});
});

describe('conicAnchor', () => {
	const SUN_MU = 132712440041.94;
	const IZONE: ZoneSpec = {
		name: 'probes/interplanetary',
		fitCenterNaif: 10,
		startJd: START - 364,
		chunkDays: 364,
		subDays: 0.25,
		chunks: 3,
		float64: true
	};
	/** An escape some 70 AU out by START. */
	const hyp: Conic = {
		qKm: AU_KM,
		e: 3,
		iDeg: 10,
		omDeg: 40,
		wDeg: 300,
		tPeriEt: tdbJdToEt(START - 3000),
		mu: SUN_MU
	};
	const FROM = START + 10;
	/** The record from `FROM`, its first `bad` days fit ringing off the path:
	 *  each sub-chunk runs out 10 million km along the Sun line. */
	function probeWith(bad: number) {
		const badTo = tdbJdToEt(FROM + bad);
		const off = (sEt: number, eEt: number) => (et: number) => {
			const p = conicKm(hyp, et);
			if (sEt >= badTo) return p;
			const k = (1e7 * (et - sEt)) / (eEt - sEt) / Math.hypot(...p);
			return [p[0] * (1 + k), p[1] * (1 + k), p[2] * (1 + k)] as [number, number, number];
		};
		const data = buildChunks(
			[IZONE],
			[
				{
					zone: IZONE.name,
					id: ID,
					fromJd: FROM,
					toJd: START + 300,
					sub: (sEt, eEt) => chebyshevSub(off(sEt, eEt), sEt, eEt, 2, false)
				}
			]
		);
		return data.chunk(IZONE.name, 1)!.probes[0];
	}
	/** km between the anchored hyperbola and the path, 100 d before the data:
	 *  the fit's own error grows to about a km there, an anchor on a bad state
	 *  misses by over 100,000. */
	function miss(bad: number): number | null {
		const probe = probeWith(bad);
		const a = conicAnchor(probe, SUN_MU, probe.subStartEt[0]);
		if (!a) return null;
		const et = tdbJdToEt(FROM - 100);
		const p = a.kmAt(a.anomalyAt(et));
		const q = conicKm(hyp, et);
		return Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2]);
	}

	it('anchors on the oldest state of good data', () => {
		expect(miss(0)).toBeLessThan(10);
	});

	it('anchors on a later state past a bad one', () => {
		expect(miss(0.25)).toBeLessThan(10);
		expect(miss(1.5)).toBeLessThan(10);
	});

	it('gives none where every state it tries is bad', () => {
		expect(miss(3)).toBeNull();
	});
});
