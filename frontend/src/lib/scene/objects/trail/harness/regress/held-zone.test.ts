/**
 * A trail holds chunks only in the zones it reads. A Mars orbiter fit against
 * Mars both in the interplanetary zone (ranked first, one chunk covers the
 * whole orbit) and in the Mars zone (30-day chunks) reads only the first, so
 * no Mars chunk past the clock's window is held. Dawn at Ceres needs the
 * data.
 *
 * Invariant (REWRITE "Held chunks"): a visible trail holds the chunks its
 * window needs.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { chunkIndexForJd } from '#lib/fetch/metadata.ts';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { sameTrail } from '../oracle';
import { FIXED, GM, START, ZONES, kmScene, utc } from '../scenarios';
import { buildChunks, keplerSub, tdbJdToEt, type Conic } from '../synthetic';
import { DIR, FAR, fixedBodies, init, params, sourceFor } from '../data-kit';
import type { Camera, ChunkSource, FixedBody } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PROBE = 'probe-1001';
const DAYS = 58;

const drawnDays = (t: { jd: number; verts: { jd: number }[] }) =>
	t.verts.length < 2 ? 0 : t.jd - t.verts[t.verts.length - 1].jd;

describe('a frame fit in two zones', () => {
	beforeAll(() => {
		for (const [k, v] of GM) gm.set(k, v);
	});

	it('holds no chunk of the zone it does not read', async () => {
		const mu = GM.get(499)!;
		const a = Math.cbrt(mu * ((DAYS * 86400) / (2 * Math.PI)) ** 2);
		const conic: Conic = {
			qKm: a * 0.5,
			e: 0.5,
			iDeg: 40,
			omDeg: 20,
			wDeg: 80,
			tPeriEt: tdbJdToEt(START + 3.3),
			mu
		};
		const record = (zone: string, fitCenter?: string) => ({
			zone,
			id: PROBE,
			fromJd: START,
			toJd: START + 360,
			sub: (s: number) => keplerSub(conic, s),
			fitCenter
		});
		const zones = [ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars];
		const both = buildChunks(zones, [
			record(ZONES.inter.name, 'naif-499'),
			record(ZONES.mars.name)
		]);
		const one = buildChunks(zones, [record(ZONES.inter.name, 'naif-499')]);
		const camera: Camera = {
			around: 'naif-499',
			eye: kmScene([0, -0.5 * a, 3 * a]),
			target: [0, 0, 0],
			fovDeg: 50,
			heightPx: 1080
		};
		const jd = utc(START + 200.3);
		const open = async (src: ChunkSource) => {
			const world = await openTrailWorld(src, FIXED, camera, jd, {
				activeSystemId: 'naif-4',
				focusedId: PROBE
			});
			await world.settledFrame(jd);
			await world.settledFrame(jd);
			return { world, trail: readProbeTrail(world, PROBE)! };
		};
		const withBoth = await open(both);
		const alone = await open(one);
		const center = chunkIndexForJd(both.params.get(ZONES.mars.name)!, jd);
		const resident = withBoth.world.store.residentIndices(ZONES.mars.name);
		const far = resident.filter((i) => Math.abs(i - center) > 1);
		process.stdout.write(
			`[held-zone] ${drawnDays(withBoth.trail).toFixed(1)} d, ${withBoth.trail.verts.length} verts; ` +
				`Mars zone resident [${resident}] (clock chunk ${center}); same as without that zone: ` +
				`${sameTrail(withBoth.trail, alone.trail)}\n`
		);
		expect(drawnDays(withBoth.trail), 'days drawn').toBeGreaterThan(DAYS - 1);
		expect(sameTrail(withBoth.trail, alone.trail), 'drawn from the first zone only').toBe(true);
		expect(far, 'Mars chunks held past the clock window').toEqual([]);
	});
});

const DAWN = 'probe-101912576';
const SMALL = 'probes/small-bodies';

describe.skipIf(!DIR)('real data: Dawn at Ceres, records in two zones', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set([DAWN]));
		fixed = fixedBodies();
	}, 300_000);

	it.each([[2459790.3], [2460237.9]])(
		'holds only chunks its trail draws from (jd %f)',
		{ timeout: 120_000 },
		async (jd) => {
			const open = async (src: ChunkSource) => {
				const world = await openTrailWorld(src, fixed, FAR, jd, { focusedId: DAWN });
				await world.settledFrame(jd);
				await world.settledFrame(jd);
				return { world, trail: readProbeTrail(world, DAWN)! };
			};
			const full = sourceFor(new Set([DAWN]));
			const withAll = await open(full);
			const own = new Map([...full.params].filter(([zone]) => zone !== SMALL));
			const without = await open({ params: own, chunk: (z, i) => full.chunk(z, i) });
			const center = chunkIndexForJd(params.get(SMALL)!, jd);
			const resident = withAll.world.store.residentIndices(SMALL);
			const far = resident.filter((i) => Math.abs(i - center) > 1);
			const unread = sameTrail(withAll.trail, without.trail);
			process.stdout.write(
				`[held-zone Dawn] jd ${jd}: frame ${withAll.trail.frameKey}, ${drawnDays(withAll.trail).toFixed(1)} d, ` +
					`${withAll.trail.verts.length} vertices; small-bodies resident [${resident}] (clock chunk ${center}); ` +
					`same without small-bodies: ${unread}\n`
			);
			expect(withAll.trail.verts.length).toBeGreaterThan(2);
			expect.soft(unread ? far : [], 'small-bodies chunks held and not read').toEqual([]);
		}
	);
});
