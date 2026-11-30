/**
 * Layer 2 of the probe trail harness (PLAN.md §6): seeded random histories
 * through the real placer and trail refresh. Play at several speeds, reverse,
 * scrub, jump, focus changes, hide and show, zone flips with the clock
 * paused, late chunks and a late GM table. After each step the drawn trail is
 * compared with a fresh load at the same date and store state.
 *
 * - I4: the head is the body, on the frame's ephemeris.
 * - I6: the trail equals the fresh load's.
 * - I8: a hidden trail costs no evaluations over a probe with no trail. A
 *   hidden trail keeps its hold for a grace period, so the twins can start a
 *   frame with different chunks, and one places the probe where the other
 *   waits for its chunk: those frames are counted apart.
 * - I9: the gated trail equals an ungated rewrite, within the drift allowance.
 * - No shrink: while the clock plays, a chunk that arrives or leaves takes
 *   nothing off the trail that its window still asks for.
 * - Sun holds: a heliocentric trail keeps no interplanetary chunk past the
 *   clock's chunk and its neighbours.
 */

import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { chunkIndexForJd } from '#lib/fetch/metadata.ts';
import {
	CAPTURE_TP,
	FIXED,
	GM,
	INTER_CHUNK_DAYS,
	START,
	ZONES,
	captureData,
	scenarios,
	type Scenario
} from './scenarios';
import { SUN_ID } from '#lib/constants.ts';
import { detachTrail, openTrailWorld, readProbeTrail, redrawUngated } from './probe-trail-harness';
import {
	cameraOffset,
	checkChords,
	checkCoverage,
	checkCrossings,
	checkHead,
	checkNoShrink,
	checkOnPath,
	describe as say,
	polylineGapPx,
	projector,
	sameTrail,
	spheresAround,
	truthInFrame,
	worst,
	type Violation
} from './oracle';
import { evals, type SyntheticData, type Vec3 } from './synthetic';
import { Report } from './report';
import { TRAIL_DRIFT_PX, type Camera, type TrailWorld } from './world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeEach(() => {
	gm.clear();
	for (const [k, v] of GM) gm.set(k, v);
});

function mulberry32(seed: number): () => number {
	let a = seed >>> 0;
	return () => {
		a = (a + 0x6d2b79f5) >>> 0;
		let t = a;
		t = Math.imul(t ^ (t >>> 15), t | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
	};
}

interface HistoryWorld {
	name: string;
	data: SyntheticData;
	probeId: string;
	planet: string;
	camera: Camera;
	range: [number, number];
	/** Zone preferences the history flips between. */
	zones: (string | null)[];
	zone: string;
	spanDays: number;
	/** GM entry missing at boot and loaded by a step. */
	lateGm?: number;
	lagrange?: boolean;
}

function fromScenario(
	s: Scenario,
	range: [number, number],
	zone: string,
	extra: Partial<HistoryWorld> = {}
): HistoryWorld {
	return {
		name: s.name,
		data: s.data,
		probeId: s.probeId,
		planet: s.frameKey,
		camera: s.camera,
		range,
		zones: [s.activeSystemId],
		zone,
		spanDays: s.spanDays,
		lagrange: s.lagrange,
		...extra
	};
}

const byName = new Map(scenarios().map((s) => [s.name, s]));
const capture = byName.get('capture/after')!;
const WORLDS: HistoryWorld[] = [
	fromScenario(byName.get('ellipse')!, [START + 62, START + 148], 'probes/mars'),
	{
		...fromScenario(capture, [CAPTURE_TP - 10, CAPTURE_TP + 35], 'probes/mars'),
		name: 'capture',
		camera: { ...capture.camera, eye: capture.camera.eye.map((x) => x * 4) as Vec3 },
		data: captureData().data,
		zones: [null, 'naif-4']
	},
	fromScenario(byName.get('stamped-moon')!, [START + 62, START + 148], 'probes/earth-moon', {
		name: 'stamped-moon/gm-late',
		lateGm: 301
	}),
	fromScenario(byName.get('lagrange')!, [START + 100, START + 300], 'probes/earth-moon'),
	fromScenario(
		byName.get('helio')!,
		[START - INTER_CHUNK_DAYS * 2, START + INTER_CHUNK_DAYS * 2],
		ZONES.inter.name
	)
];

const SEEDS = 8;
const STEPS = 18;

interface Tally {
	checks: number;
	i6: number;
	i6Px: number;
	i6At: string;
	i4: Violation | null;
	i9: number;
	i9Px: number;
	i9At: string;
	i1: Violation | null;
	i2: Violation | null;
	i3: Violation | null;
	i5: Violation | null;
	i8: number;
	/** Hidden-trail evaluations on frames the twins start with different
	 *  chunks. */
	i8Store: number;
	shrink: Violation | null;
	/** Checkpoints of a heliocentric trail with an interplanetary chunk
	 *  resident past the clock's window, and the worst such list. */
	sunHeld: number;
	sunHeldAt: string;
}

const report = new Report('layer2-history', [
	'world',
	'checks',
	'I6 differ',
	'I6 worst px (seed step)',
	'I9 stale',
	'I9 worst px (seed step)',
	'I4',
	'I8 extra evals',
	'I8 chunks differ',
	'I1 (history)',
	'I2 (history)',
	'I3 (history)',
	'I5 (history)',
	'no shrink',
	'Sun holds'
]);
afterAll(() => report.flush());

const better = (a: Violation | null, b: Violation | null): Violation | null =>
	worst([a, b].filter((v): v is Violation => v !== null));

/** Both worlds take every step: the bare twin has no trail and gives the
 *  evaluation baseline for I8. */
class Pair {
	pendingHolds: [string, number][] = [];
	visible = true;
	constructor(
		readonly w: HistoryWorld,
		readonly main: TrailWorld,
		readonly bare: TrailWorld
	) {}

	/** A chunk came in during the last frame. */
	arrived = false;

	/** One frame in both worlds. `slide` marks a frame of a playing clock,
	 *  where a chunk that comes or goes must not shorten the trail. */
	async frame(jd: number, tally: Tally, slide = false): Promise<void> {
		const version = this.main.store.version;
		const hidden =
			!this.visible && !(this.main.bodyObjects.get(this.w.probeId)?.trail?.visible ?? false);
		const before = slide && !hidden ? readProbeTrail(this.main, this.w.probeId) : null;
		const apart = resident(this.main) !== resident(this.bare);
		evals.n = 0;
		await this.main.frame(jd);
		const a = evals.n;
		evals.n = 0;
		await this.bare.frame(jd);
		if (hidden && apart) tally.i8Store += a - evals.n;
		else if (hidden) tally.i8 += a - evals.n;
		this.arrived = this.main.store.version !== version;
		// Chunks came in after the last frame, or left in this one.
		const changed = version !== this.lastVersion || this.arrived;
		this.lastVersion = version;
		if (!before || !changed) return;
		const after = readProbeTrail(this.main, this.w.probeId);
		if (after && this.main.bodyObjects.get(this.w.probeId)?.trail?.visible) {
			tally.shrink = better(tally.shrink, worst(checkNoShrink(before, after, this.w.spanDays)));
		}
	}

	/** Store version the last frame started from. */
	private lastVersion = NaN;

	both(fn: (w: TrailWorld) => void): void {
		fn(this.main);
		fn(this.bare);
	}
}

/** The resident chunks of every zone. */
function resident(w: TrailWorld): string {
	return [...w.data.params.keys()].map((z) => w.store.residentIndices(z).join(',')).join('|');
}

async function openPair(w: HistoryWorld, jd: number): Promise<Pair> {
	const opts = { activeSystemId: w.zones[0], focusedId: w.probeId };
	const main = await openTrailWorld(w.data, FIXED, w.camera, jd, opts);
	const bare = await openTrailWorld(w.data, FIXED, w.camera, jd, opts);
	detachTrail(bare, w.probeId);
	return new Pair(w, main, bare);
}

async function checkpoint(p: Pair, tally: Tally, where: string): Promise<void> {
	const { w, main } = p;
	if (p.pendingHolds.length > 0) return;
	// I6 holds for a settled store: a chunk that came in during the last frame
	// is drawn from on the next one, as it is in the app.
	for (let k = 0; k < 6 && p.arrived; k++) await p.frame(main.jd, tally, true);
	const line = main.bodyObjects.get(w.probeId)?.trail;
	if (!line?.visible) return;
	const trail = readProbeTrail(main, w.probeId);
	if (!trail || trail.verts.length === 0) return;
	tally.checks++;
	const jd = main.jd;
	if (trail.frameKey === SUN_ID) {
		const params = w.data.params.get(ZONES.inter.name)!;
		const center = chunkIndexForJd(params, jd);
		const past = main.store
			.residentIndices(ZONES.inter.name)
			.filter((i) => Math.abs(i - center) > 1);
		if (past.length > 0) {
			tally.sunHeld++;
			tally.sunHeldAt ||= `${where}: chunk ${center}, also [${past}]`;
		}
	}
	const truth = truthInFrame(main, w.probeId, trail.frameKey, w.lagrange ? jd : undefined);
	const proj = projector(w.camera, cameraOffset(main, trail.frameKey));
	tally.i4 = better(tally.i4, worst(checkHead(trail, truth, proj)));
	tally.i1 = better(tally.i1, worst(checkOnPath(trail, truth, proj)));
	tally.i2 = better(tally.i2, worst(checkChords(trail, truth, proj)));
	tally.i3 = better(
		tally.i3,
		worst(checkCrossings(trail, truth, spheresAround(main, trail.frameKey)))
	);
	if (trail.frameKey === w.planet) {
		tally.i5 = better(tally.i5, worst(checkCoverage(trail, truth, w.spanDays)));
	}
	const ungated = redrawUngated(main, w.probeId);
	if (ungated) {
		const px = polylineGapPx(trail, ungated, proj);
		if (px > TRAIL_DRIFT_PX + 0.05) {
			tally.i9++;
			if (px > tally.i9Px) {
				tally.i9Px = px;
				tally.i9At = where;
			}
		}
	}
	const fresh = await openTrailWorld(w.data, FIXED, w.camera, jd, {
		activeSystemId: main.activeSystemId,
		focusedId: main.focusedId
	});
	await fresh.settledFrame(jd);
	const ref = readProbeTrail(fresh, w.probeId);
	if (!ref) return;
	if (!sameTrail(trail, ref)) {
		tally.i6++;
		const px = polylineGapPx(trail, ref, proj);
		if (px > tally.i6Px) {
			tally.i6Px = px;
			tally.i6At = where;
		}
	}
}

async function runHistory(w: HistoryWorld, seed: number, tally: Tally): Promise<void> {
	const rnd = mulberry32(seed * 7919 + w.name.length);
	const [lo, hi] = w.range;
	const pick = <T>(xs: readonly T[]): T => xs[Math.floor(rnd() * xs.length)];
	const clamp = (t: number) => Math.min(hi, Math.max(lo, t));
	if (w.lateGm !== undefined) gm.delete(w.lateGm);
	let jd = lo + rnd() * (hi - lo);
	const p = await openPair(w, jd);
	await p.frame(jd, tally);
	for (let step = 0; step < STEPS; step++) {
		const where = `${seed}/${step}`;
		const action = pick([
			'play',
			'play',
			'reverse',
			'scrub',
			'jump',
			'jump-late',
			'focus',
			'toggle',
			'zone',
			'gm',
			'cross'
		]);
		switch (action) {
			case 'play':
			case 'reverse': {
				const speed = pick([1 / 86400, 1 / 24, 1, 7]);
				const frames = 5 + Math.floor(rnd() * 30);
				const dt = ((action === 'play' ? 1 : -1) * speed) / 60;
				for (let k = 0; k < frames; k++) {
					jd = clamp(jd + dt);
					await p.frame(jd, tally, true);
				}
				break;
			}
			case 'scrub':
				for (let k = 0; k < 6; k++) {
					jd = clamp(jd + (rnd() - 0.5) * 0.4);
					await p.frame(jd, tally);
				}
				break;
			case 'jump':
				jd = lo + rnd() * (hi - lo);
				await p.frame(jd, tally);
				break;
			case 'jump-late': {
				jd = lo + rnd() * (hi - lo);
				const params = w.data.params.get(w.zone)!;
				const idx = chunkIndexForJd(params, jd);
				for (const n of [idx - 1, idx + 1]) {
					if (!w.data.chunk(w.zone, n) || p.main.store.residentIndices(w.zone).includes(n))
						continue;
					p.both((x) => x.store.hold(w.zone, n));
					p.pendingHolds.push([w.zone, n]);
				}
				await p.frame(jd, tally);
				for (let k = 0; k < 4; k++) {
					jd = clamp(jd + 1 / 1440);
					await p.frame(jd, tally, true);
				}
				for (const [zone, n] of p.pendingHolds) p.both((x) => x.store.release(zone, n));
				p.pendingHolds = [];
				await p.frame(jd, tally, true);
				break;
			}
			case 'focus': {
				const id = pick([w.probeId, w.planet]);
				p.both((x) => (x.focusedId = id));
				await p.frame(jd, tally);
				break;
			}
			case 'toggle':
				p.visible = !p.visible;
				p.main.setTrailVisible(w.probeId, p.visible);
				await p.frame(jd, tally);
				break;
			case 'zone': {
				const zone = pick(w.zones);
				p.both((x) => (x.activeSystemId = zone));
				await p.frame(jd, tally);
				break;
			}
			case 'gm':
				for (const [k, v] of GM) gm.set(k, v);
				await p.frame(jd, tally);
				break;
			case 'cross': {
				// Settle a day before a chunk edge, then play over it at 1 d/s.
				const params = w.data.params.get(w.zone)!;
				const edge = params.start_jd + (chunkIndexForJd(params, jd) + 1) * params.chunk_days;
				if (edge + 1 > hi) break;
				jd = edge - 1;
				for (let k = 0; k < 4; k++) await p.frame(jd, tally);
				for (let k = 0; k < 120; k++) {
					jd += 1 / 60;
					await p.frame(jd, tally, true);
				}
				break;
			}
		}
		await checkpoint(p, tally, where);
	}
}

describe.each(WORLDS)('$name', (w) => {
	it('draws the same trail as a fresh load after any history', { timeout: 120_000 }, async () => {
		const tally: Tally = {
			checks: 0,
			i6: 0,
			i6Px: 0,
			i6At: '',
			i4: null,
			i9: 0,
			i9Px: 0,
			i9At: '',
			i1: null,
			i2: null,
			i3: null,
			i5: null,
			i8: 0,
			i8Store: 0,
			shrink: null,
			sunHeld: 0,
			sunHeldAt: ''
		};
		for (let seed = 1; seed <= SEEDS; seed++) await runHistory(w, seed, tally);
		report.add([
			w.name,
			tally.checks,
			tally.i6,
			`${tally.i6Px.toFixed(1)} (${tally.i6At})`,
			tally.i9,
			`${tally.i9Px.toFixed(1)} (${tally.i9At})`,
			say(tally.i4),
			tally.i8,
			tally.i8Store,
			say(tally.i1),
			say(tally.i2),
			say(tally.i3),
			say(tally.i5),
			say(tally.shrink),
			tally.sunHeld > 0 ? `${tally.sunHeld} (${tally.sunHeldAt})` : 'ok'
		]);
		expect.soft(tally.i6, 'I6 histories that differ from a fresh load').toBe(0);
		expect.soft(tally.i9, 'I9 stale gated rewrites').toBe(0);
		expect.soft(say(tally.i4), 'I4 head').toBe('ok');
		expect.soft(tally.i8, 'I8 evals on hidden trails').toBe(0);
		expect.soft(say(tally.i1), 'I1 on path').toBe('ok');
		expect.soft(say(tally.i2), 'I2 chord vs dense truth').toBe('ok');
		expect.soft(say(tally.i3), 'I3 no phantom crossing').toBe('ok');
		expect.soft(say(tally.i5), 'I5 coverage of the export').toBe('ok');
		expect.soft(say(tally.shrink), 'no shrink on chunk arrival or eviction').toBe('ok');
		expect.soft(tally.sunHeldAt, 'heliocentric trail holds past the clock window').toBe('');
	});
});
