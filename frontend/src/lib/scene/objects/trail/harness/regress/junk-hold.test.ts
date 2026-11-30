/**
 * A chunk known to hold no row of a trail's craft (or its carrier) is not
 * held for it, wherever it lies in the range the trail asks for: a stretch no
 * record answers asks for every zone of the frame, and a chunk read once and
 * found empty would otherwise stay held between the clock's chunk and a far
 * end the cap never loads, filling the zone's cap.
 *
 * The data: LICIACube's first months (2022-10 to 2023-01), every probe of the
 * export in one store, the Sun in view, fresh loads settled as a recorder
 * settles them.
 *
 * Invariant: no chunk past the clock's window is held with no row of any
 * trail that holds it. Skipped without `SPACE_MAP_PROBE_DATA`.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { holdFrameTime } from '#lib/scene/animation/frame-time.ts';
import { chunkIndexForJd } from '#lib/fetch/metadata.ts';
import { probeLoadsPending } from '#lib/scene/position/update-positions.ts';
import { openTrailWorld } from '../probe-trail-harness';
import { DIR, FAR, fixedBodies, fmtJd, init, names, source } from '../data-kit';
import type { FixedBody, TrailWorld } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

holdFrameTime();

/** LICIACube's first months, where fresh loads kept such chunks. */
const DATES = [2459870.5, 2459915.5, 2459960.5];

async function settle(world: TrailWorld, jd: number): Promise<void> {
	let quiet = 0;
	for (let n = 0; n < 80 && quiet < 2; n++) {
		await world.frame(jd);
		for (const [id, bo] of world.bodyObjects) {
			if (bo.trail) bo.trail.visible = world.placed(id) !== null;
		}
		world.pausedFrame();
		await world.settle();
		quiet = probeLoadsPending(world.store, world.bodyObjects).length > 0 ? 0 : quiet + 1;
	}
}

/** Held chunks past the clock's window with no row of any trail holding them. */
function junk(world: TrailWorld, jd: number): { zone: string; idx: number; owners: string[] }[] {
	const holds = (
		world.store as unknown as { ownerHolds: Map<string, Map<string, [number, number]>> }
	).ownerHolds;
	const out: { zone: string; idx: number; owners: string[] }[] = [];
	for (const [zone, params] of source.params) {
		const c = chunkIndexForJd(params, jd);
		for (const idx of world.store.residentIndices(zone)) {
			if (Math.abs(idx - c) <= 1) continue;
			const ids = new Set(source.chunk(zone, idx)?.ids ?? []);
			const owners: string[] = [];
			let used = false;
			for (const [owner, ranges] of holds) {
				const r = ranges.get(zone);
				if (!r || idx < r[0] || idx > r[1]) continue;
				owners.push(owner);
				if (ids.has(owner)) used = true;
			}
			if (!used && owners.length > 0) out.push({ zone, idx, owners });
		}
	}
	return out;
}

describe.skipIf(!DIR)('held chunks with no row of their trail', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm);
		fixed = fixedBodies();
	}, 300_000);

	it('are not kept by a fresh load', { timeout: 600_000 }, async () => {
		const lines: string[] = [];
		let worst = 0;
		for (const jd of DATES) {
			const world = await openTrailWorld(source, fixed, FAR, jd, {
				activeSystemId: null,
				focusedId: 'naif-10'
			});
			await settle(world, jd);
			await settle(world, jd);
			const j = junk(world, jd);
			worst = Math.max(worst, j.length);
			const zones = [...new Set(j.map((x) => x.zone))];
			const owners = [...new Set(j.flatMap((x) => x.owners))].map((o) => names.get(o)?.name ?? o);
			lines.push(
				`${fmtJd(jd)}: ${j.length} held chunks with no row of their trail${j.length ? ` (${zones.map((z) => `${z.slice(7)} [${j.filter((x) => x.zone === z).map((x) => x.idx)}]`).join(' ')}, held by ${owners.join(', ')})` : ''}`
			);
		}
		process.stdout.write(lines.map((l) => `[junk-hold] ${l}\n`).join(''));
		expect(worst, 'held chunks with no row of their trail').toBe(0);
	});
});
