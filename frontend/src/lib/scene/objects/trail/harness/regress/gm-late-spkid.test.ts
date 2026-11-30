/**
 * The GM table arrives after the first frames, for a probe whose fit centre
 * has a legacy asteroid SPK id (naif + 18e6, as for Eros or Bennu). The store
 * reads a missing GM again by the rule that read it, both keys of the SPK id,
 * so once the GM is in, the probe and its trail are what a fresh load draws.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { IdType } from '#lib/fetch/position/format.ts';
import { FIXED, GM, scenarios } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { sameTrail, sceneToKm } from '../oracle';
import { ProbeStore } from '#lib/fetch/position/probes/store.ts';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const SPKID = 20000433;
const LEGACY_NAIF = SPKID - 18_000_000;
const MIN = 1 / 1440;

beforeEach(() => {
	gm.clear();
	for (const [k, v] of GM) gm.set(k, v);
});

/** The stamped-moon scenario (Kepler-pure about a stamped body), with the
 *  stamp given as a legacy SPK id. `stamp` false keeps the plain NAIF stamp. */
function stamped(stamp: boolean) {
	const s = scenarios().find((x) => x.name === 'stamped-moon')!;
	if (stamp) {
		for (const byIdx of s.data.chunks.values()) {
			for (const chunk of byIdx.values()) {
				for (const probe of chunk.probes) {
					if (probe.fitCenter) {
						probe.fitCenter = { ...probe.fitCenter, idType: IdType.SPKID, idValue: SPKID };
					}
				}
			}
		}
	}
	return s;
}

describe.each([
	['legacy SPK id stamp', true, LEGACY_NAIF],
	['NAIF stamp (control)', false, 301]
] as const)('GM late, %s', (_name, stamp, gmKey) => {
	it('places the probe and draws its trail once the GM is in', async () => {
		const s = stamped(stamp);
		const jd = s.jds[0];
		const open = () =>
			openTrailWorld(s.data, FIXED, s.camera, jd, {
				activeSystemId: s.activeSystemId,
				focusedId: s.probeId
			});
		gm.delete(301);
		gm.delete(gmKey);
		const world = await open();
		for (let k = 0; k < 3; k++) await world.frame(jd + k * MIN);
		// The GM table lands; the clock plays on for ten minutes.
		gm.set(gmKey, GM.get(301)!);
		for (let k = 3; k <= 10; k++) await world.frame(jd + k * MIN);
		const late = readProbeTrail(world, s.probeId)!;
		const fresh = await open();
		await fresh.frame(jd + 10 * MIN);
		const ref = readProbeTrail(fresh, s.probeId)!;
		const headKm =
			late.body && ref.body
				? sceneToKm(Math.hypot(...late.body.map((x, k) => x - ref.body![k])))
				: NaN;
		process.stdout.write(
			`[gm-late ${stamp ? 'spkid' : 'naif'}] head ${headKm.toFixed(1)} km from a fresh load's; ` +
				`vertices ${late.verts.length} vs fresh ${ref.verts.length}\n`
		);
		expect.soft(ref.verts.length, 'fresh load draws a trail').toBeGreaterThan(10);
		expect.soft(headKm, 'head vs fresh load, km').toBeLessThan(1);
		expect.soft(late.verts.length, 'vertices drawn').toBe(ref.verts.length);
		expect.soft(sameTrail(late, ref), 'I6 same as a fresh load').toBe(true);
	});
});

describe('NAIF stamp in the legacy SPK id range, GM missing', () => {
	it('keeps its held records until the GM comes, and rebuilds them then', async () => {
		const naif = 20065803;
		const s = scenarios().find((x) => x.name === 'stamped-moon')!;
		for (const byIdx of s.data.chunks.values()) {
			for (const chunk of byIdx.values()) {
				for (const probe of chunk.probes) {
					if (probe.fitCenter) probe.fitCenter = { ...probe.fitCenter, idValue: naif };
				}
			}
		}
		// Another body's GM sits under the legacy reading of the id.
		gm.set(naif - 18_000_000, 1);
		const world = await openTrailWorld(s.data, FIXED, s.camera, s.jds[0], {
			activeSystemId: s.activeSystemId,
			focusedId: s.probeId
		});
		const collect = vi.spyOn(
			ProbeStore.prototype as unknown as { collectFramed: () => void },
			'collectFramed'
		);
		const ask = () => world.store.framedRecords(s.probeId, s.frameKey, -Infinity, Infinity);
		ask();
		const first = collect.mock.calls.length;
		ask();
		ask();
		expect(collect.mock.calls.length, 'collects while nothing changed').toBe(first);
		gm.set(naif, GM.get(301)!);
		const records = ask();
		expect(collect.mock.calls.length, 'collects once the GM is in').toBeGreaterThan(first);
		expect(records[0]?.mu).toBe(GM.get(301));
	});
});
