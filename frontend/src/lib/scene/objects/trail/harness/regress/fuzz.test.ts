/**
 * Seeded histories with steps that layer 2 does not take: jumps onto a
 * sub-chunk or chunk edge (±1 ms, ±5 ms), dates outside the coverage, play
 * both ways up to 1 y/s, hide and show again and again, planner-warmed
 * chunks, and camera moves on a paused clock. After each step the trail is
 * checked against the ephemeris (I1-I5) and against a rewrite from nothing
 * over the same store (I6).
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, scenarios, utc, type Scenario } from '../scenarios';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import {
	cameraOffset,
	checkChords,
	checkCoverage,
	checkCrossings,
	checkHead,
	checkOnPath,
	describe as say,
	polylineGapPx,
	projector,
	sameTrail,
	spheresAround,
	truthInFrame,
	worst,
	type Violation
} from '../oracle';
import type { Vec3 } from '../synthetic';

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

interface Fuzz {
	name: string;
	/** TDB days from START the history roams; wider than the data. */
	range: [number, number];
	/** Sub-chunk grid of the probe's zone, days. */
	grid: number;
	zone: string;
	chunkDays: number;
	zones?: (string | null)[];
}

const WORLDS: Fuzz[] = [
	{ name: 'ellipse', range: [58, 152], grid: 1, zone: 'probes/mars', chunkDays: 30 },
	{ name: 'high-e', range: [58, 152], grid: 1, zone: 'probes/mars', chunkDays: 30 },
	{ name: 'jump', range: [95, 106], grid: 1, zone: 'probes/mars', chunkDays: 30 },
	{ name: 'gap', range: [97, 105], grid: 1, zone: 'probes/mars', chunkDays: 30 },
	{ name: 'hyperbolic', range: [95, 106], grid: 1, zone: 'probes/mars', chunkDays: 30 },
	{ name: 'float32-cheb', range: [58, 302], grid: 1, zone: 'probes/jupiter', chunkDays: 365 },
	{ name: 'stamped-moon', range: [58, 152], grid: 0.5, zone: 'probes/earth-moon', chunkDays: 30 },
	{ name: 'passenger', range: [89, 111], grid: 1, zone: 'probes/mars', chunkDays: 30 },
	{ name: 'takeover', range: [89, 111], grid: 0.75, zone: 'probes/mars', chunkDays: 30 },
	{ name: 'takeover/gap', range: [89, 111], grid: 0.75, zone: 'probes/mars', chunkDays: 30 },
	{ name: 'cheb-step', range: [89, 111], grid: 1, zone: 'probes/mars', chunkDays: 30 },
	{
		name: 'capture/after',
		range: [80, 140],
		grid: 1,
		zone: 'probes/mars',
		chunkDays: 30,
		zones: [null, 'naif-4']
	}
];

const SEEDS = 6;
const STEPS = 24;
const SEC = 1 / 86400;

interface Found {
	what: string;
	at: string;
}

async function run(w: Fuzz, s: Scenario, seed: number, found: Found[]): Promise<number> {
	const rnd = mulberry32(seed * 104729 + w.name.length * 31);
	const pick = <T>(xs: readonly T[]): T => xs[Math.floor(rnd() * xs.length)];
	const [lo, hi] = [utc(START + w.range[0]), utc(START + w.range[1])];
	const clamp = (t: number) => Math.min(hi, Math.max(lo, t));
	let jd = clamp(s.jds[0] + (rnd() - 0.5) * 4);
	const world = await openTrailWorld(s.data, FIXED, s.camera, jd, {
		activeSystemId: s.activeSystemId,
		focusedId: s.probeId,
		rides: s.rides
	});
	await world.frame(jd);
	let visible = true;
	let checks = 0;
	const trace: string[] = [];
	for (let step = 0; step < STEPS; step++) {
		const action = pick([
			'play',
			'play',
			'reverse',
			'edge',
			'edge',
			'chunk-edge',
			'jump',
			'blink',
			'focus',
			'zone',
			'warm',
			'zoom'
		]);
		trace.push(action);
		switch (action) {
			case 'play':
			case 'reverse': {
				const perFrame = pick([SEC / 60, SEC, 60 * SEC, 1 / 60, 0.5, 365.25 / 60]);
				const frames = 3 + Math.floor(rnd() * 25);
				for (let k = 0; k < frames; k++) {
					jd = clamp(jd + (action === 'play' ? perFrame : -perFrame));
					await world.frame(jd);
				}
				break;
			}
			case 'edge':
			case 'chunk-edge': {
				const g = action === 'edge' ? w.grid : w.chunkDays;
				const k = Math.round((w.range[0] + rnd() * (w.range[1] - w.range[0])) / g);
				jd = clamp(utc(START + k * g) + pick([0, 1e-3, -1e-3, 5e-3, -5e-3, 0.1, -0.1]) * SEC);
				await world.frame(jd);
				// Then creep over it.
				const dir = pick([1, -1]);
				for (let i = 0; i < 4; i++) {
					jd = clamp(jd + dir * pick([1e-3, 4e-3, 1]) * SEC);
					await world.frame(jd);
				}
				break;
			}
			case 'jump':
				jd = lo + rnd() * (hi - lo);
				await world.frame(jd);
				break;
			case 'blink':
				for (let i = 0; i < 3; i++) {
					visible = !visible;
					world.setTrailVisible(s.probeId, visible);
					jd = clamp(jd + pick([0, SEC, 0.01]));
					await world.frame(jd);
				}
				if (!visible) {
					visible = true;
					world.setTrailVisible(s.probeId, true);
					await world.frame(jd);
				}
				break;
			case 'focus':
				world.focusedId = pick([s.probeId, s.frameKey]);
				await world.frame(jd);
				break;
			case 'zone':
				world.activeSystemId = pick(w.zones ?? [s.activeSystemId]);
				await world.frame(jd);
				break;
			case 'warm': {
				const params = s.data.params.get(w.zone)!;
				const idx = Math.floor(rnd() * params.chunks);
				if (s.data.chunk(w.zone, idx)) {
					world.store.warm(w.zone, idx);
					(world.store as unknown as { heldGen: number }).heldGen++;
				}
				await world.frame(jd);
				break;
			}
			case 'zoom': {
				const k = pick([0.5, 0.7, 1.5, 2]);
				world.camera = { ...world.camera, eye: world.camera.eye.map((x) => x * k) as Vec3 };
				world.pausedFrame();
				break;
			}
		}
		// A chunk that came in during the last frame is drawn from on the next.
		await world.frame(jd);
		const at = `${w.name} seed ${seed} step ${step} (${trace.slice(-3).join('>')}) jd ${jd.toFixed(6)}`;
		const line = world.bodyObjects.get(s.probeId)?.trail;
		if (!line?.visible) continue;
		const trail = readProbeTrail(world, s.probeId);
		const fresh = redrawUngated(world, s.probeId);
		if (!trail || !fresh) continue;
		checks++;
		const proj = projector(world.camera, cameraOffset(world, trail.frameKey));
		if (!sameTrail(trail, fresh)) {
			found.push({
				what: `I6 ${trail.verts.length} vs ${fresh.verts.length} verts, ${polylineGapPx(trail, fresh, proj).toFixed(2)} px`,
				at
			});
		}
		if (trail.verts.length === 0) continue;
		const truth = truthInFrame(world, s.probeId, trail.frameKey, undefined, s.truthRide);
		const vs: (Violation | null)[] = [
			worst(checkHead(trail, truth, proj)),
			worst(checkOnPath(trail, truth, proj)),
			worst(checkChords(trail, truth, proj)),
			worst(checkCrossings(trail, truth, spheresAround(world, trail.frameKey)))
		];
		if (trail.frameKey === s.frameKey && w.name !== 'capture/after' && w.name !== 'cheb-step') {
			vs.push(worst(checkCoverage(trail, truth, s.spanDays)));
		}
		for (const v of vs) if (v) found.push({ what: say(v), at });
	}
	return checks;
}

describe.each(WORLDS)('$name', (w) => {
	it('holds I1-I6 through adversarial histories', { timeout: 300_000 }, async () => {
		const s = scenarios().find((x) => x.name === w.name)!;
		const found: Found[] = [];
		let checks = 0;
		for (let seed = 1; seed <= SEEDS; seed++) checks += await run(w, s, seed, found);
		const kinds = new Map<string, number>();
		for (const f of found) kinds.set(f.what.slice(0, 2), (kinds.get(f.what.slice(0, 2)) ?? 0) + 1);
		process.stdout.write(
			`[fuzz ${w.name}] ${checks} checks, ${found.length} violations ` +
				`${JSON.stringify([...kinds])}\n` +
				found
					.slice(0, 10)
					.map((f) => `    ${f.what} @ ${f.at}\n`)
					.join('')
		);
		expect(found.map((f) => `${f.what} @ ${f.at}`)).toEqual([]);
	});
});
