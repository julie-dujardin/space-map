/**
 * Played backward over an interplanetary chunk edge, a Sun-frame trail stays
 * drawn while the chunk before the clock's window is on its way: the escape
 * test reads up to seven eighths of a chunk back, into that chunk, and a date
 * it cannot answer yet keeps the last answer rather than taking the trail
 * away. Once the chunk is in, what is drawn is what a fresh load draws (I6).
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it),
 * every zone, the Sun in view: from 2 d after the start of interplanetary
 * chunk 77 (2026-10-02) back 120 d, 3 d a frame, chunk 75 in flight all the
 * way; a twin world with every chunk let in at once plays the same dates.
 *
 * Invariants: every Sun-frame trail the twin draws is drawn; after the chunk
 * lands and the world settles, each trail is the fresh one.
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

describe.skipIf(!DIR)('backward over an interplanetary chunk edge', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm);
		fixed = fixedBodies();
	}, 600_000);

	it(
		'Sun-frame trails stay drawn, then settle to the fresh ones',
		{ timeout: 900_000 },
		async () => {
			const start = source.params.get(INTERPLANETARY)!;
			const edge = start.start_jd + CHUNK * start.chunk_days;
			const from = edge + 2;
			const dates: number[] = [];
			for (let d = from; d >= edge - 120; d -= 3) dates.push(d);
			const slow = await open(from, fixed, [CHUNK - 2]);
			const fast = await open(from, fixed, []);
			const lost: string[] = [];
			let checked = 0;
			for (const jd of dates) {
				await slow.frame(jd);
				await slow.settle();
				await fast.settledFrame(jd);
				const want = sunTrails(fast);
				const got = sunTrails(slow);
				for (const id of want.keys()) {
					checked++;
					if (!got.has(id)) lost.push(`${fmtJd(jd)} ${nameOf(id)}`);
				}
			}
			process.stdout.write(
				`[escape-reverse] ${dates.length} frames, ${checked} Sun-frame trails the twin draws; not drawn while chunk ${CHUNK - 2} loads: ${lost.length}${lost.length ? ` (${lost.slice(0, 12).join(', ')}${lost.length > 12 ? ', …' : ''})` : ''}\n`
			);
			expect(checked).toBeGreaterThan(0);
			expect(lost).toEqual([]);

			const last = dates[dates.length - 1];
			slow.store.release(INTERPLANETARY, CHUNK - 2);
			await slow.settle();
			await slow.settledFrame(last);
			const fresh = await open(last, fixed, []);
			await fresh.settledFrame(last);
			const differ: string[] = [];
			const ids = new Set([...slow.bodyObjects.keys()].filter((id) => fresh.bodyObjects.has(id)));
			let compared = 0;
			for (const id of ids) {
				const a = readProbeTrail(slow, id);
				const b = readProbeTrail(fresh, id);
				if (a?.frameKey !== SUN && b?.frameKey !== SUN) continue;
				compared++;
				if (!a || !b || !sameTrail(a, b)) differ.push(nameOf(id));
			}
			process.stdout.write(
				`[escape-reverse] settled at ${fmtJd(last)}: ${compared} Sun-frame trails, ${differ.length} differ from a fresh load${differ.length ? ` (${differ.join(', ')})` : ''}\n`
			);
			expect(compared).toBeGreaterThan(0);
			expect(differ).toEqual([]);
		}
	);
});
