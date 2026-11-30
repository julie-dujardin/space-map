/**
 * A Sun-frame trail whose escape share waits for a chunk on its way is drawn
 * after a seek only as a fresh load with the same chunks in flight draws it:
 * the share answered before the seek is of other dates, where the craft may
 * have been bound or escaping, so it does not stand in.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it),
 * every zone, the Sun in view: from 2 d after the start of interplanetary
 * chunk 77 (2026-10-02), a seek back one chunk (to 2 d into chunk 76, chunk
 * 75 in flight) and one back two (to 50 d into chunk 75, chunk 74 in flight).
 *
 * Invariant: every Sun-frame trail drawn after the seek is drawn by the fresh
 * load, and the same.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { holdFrameTime } from '#lib/scene/animation/frame-time.ts';
import { attachProbeTrails, readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
import { DIR, FAR, fixedBodies, fmtJd, init, nameOf, source } from '../data-kit';
import { sameTrail } from '../oracle';
import { TrailWorld, type FixedBody } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

holdFrameTime();

const INTERPLANETARY = 'probes/interplanetary';
const CHUNK = 77;
const SUN = 'naif-10';

/** A Sun-view world at `jd` with every trail shown; `held` chunks of the
 *  interplanetary zone stay in flight until released. */
async function open(jd: number, fixed: FixedBody[], held: number[]): Promise<TrailWorld> {
	const world = new TrailWorld(source, fixed, FAR);
	world.activeSystemId = null;
	for (const k of held) world.store.hold(INTERPLANETARY, k);
	await world.store.load(jd);
	await world.settle();
	attachProbeTrails(world, jd, true);
	world.focusedId = SUN;
	await world.frame(jd);
	await world.settle();
	return world;
}

const drawn = (t: ProbeTrail | null): t is ProbeTrail => t !== null && t.verts.length >= 2;

function sunTrails(world: TrailWorld): Map<string, ProbeTrail> {
	const out = new Map<string, ProbeTrail>();
	for (const id of world.bodyObjects.keys()) {
		const t = readProbeTrail(world, id);
		if (drawn(t) && t.frameKey === SUN) out.set(id, t);
	}
	return out;
}

describe.skipIf(!DIR)('a seek back over interplanetary chunks in flight', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm);
		fixed = fixedBodies();
	}, 600_000);

	it(
		'draws only what a fresh load with the same chunks in flight draws',
		{ timeout: 900_000 },
		async () => {
			const start = source.params.get(INTERPLANETARY)!;
			const edge = (idx: number) => start.start_jd + idx * start.chunk_days;
			const from = edge(CHUNK) + 2;
			const seeks = [
				{ jd: edge(CHUNK - 1) + 2, held: CHUNK - 2 },
				{ jd: edge(CHUNK - 2) + 50, held: CHUNK - 3 }
			];
			const wrong: string[] = [];
			let before = 0;
			let compared = 0;
			for (const { jd, held } of seeks) {
				const world = await open(from, fixed, []);
				before += sunTrails(world).size;
				world.store.hold(INTERPLANETARY, held);
				await world.frame(jd);
				await world.settle();
				await world.settledFrame(jd);
				const fresh = await open(jd, fixed, [held]);
				await fresh.settledFrame(jd);
				const got = sunTrails(world);
				const want = sunTrails(fresh);
				for (const [id, t] of got) {
					compared++;
					const f = want.get(id);
					if (!f) wrong.push(`${fmtJd(jd)} ${nameOf(id)}: drawn, the fresh load draws none`);
					else if (!sameTrail(t, f)) wrong.push(`${fmtJd(jd)} ${nameOf(id)}: differs`);
				}
				world.store.release(INTERPLANETARY, held);
				fresh.store.release(INTERPLANETARY, held);
				await world.settle();
				await fresh.settle();
			}
			process.stdout.write(
				`[escape-seek] ${before} Sun-frame trails before the seeks, ${compared} after; drawn unlike a fresh load: ${wrong.length}${wrong.length ? ` (${wrong.slice(0, 12).join(', ')}${wrong.length > 12 ? ', …' : ''})` : ''}\n`
			);
			expect(before).toBeGreaterThan(0);
			expect(wrong).toEqual([]);
		}
	);
});
