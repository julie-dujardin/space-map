/**
 * A chunk still on its way is unknown, not a chunk with no data: in the
 * frames between a load (or a jump) and the arrival of the clock's neighbour
 * chunks, a trail asks for nothing a load with them in would not, and an
 * escaping craft is not drawn as a bound stub of its escape trail.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it),
 * every zone, the Sun in view:
 * - every trail shown, every chunk but the clock's kept in flight for three
 *   frames, then let in: the chunks asked for are those a load that had the
 *   neighbours at once asks for;
 * - the five escaping craft at 2026-11-29 and 2026-10-07 (63 and 10 days
 *   into their interplanetary chunk), with the two chunks before the clock's
 *   in flight: no trail, or one of at least 90 % of the settled length.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { holdFrameTime } from '#lib/scene/animation/frame-time.ts';
import { chunkIndexForJd } from '#lib/fetch/metadata.ts';
import { chunkKey } from '#lib/fetch/position/chunk-window.ts';
import { AU_KM, kmToScene } from '#lib/math/units.ts';
import { attachProbeTrails, readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
import { DIR, FAR, fixedBodies, fmtJd, index, init, names, source } from '../data-kit';
import { TrailWorld, type FixedBody } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

holdFrameTime();

const JDS = [2461373.5, 2461320.5, 2461600.5, 2458999.5];
const ESCAPING = ['Voyager 1', 'Voyager 2', 'Pioneer 10', 'Pioneer 11', 'New Horizons'];
const INTERPLANETARY = 'probes/interplanetary';
const AU = kmToScene(AU_KM);

function lengthAu(t: ProbeTrail | null): number {
	if (!t) return 0;
	let d = 0;
	for (let k = 1; k < t.verts.length; k++) {
		if (t.breaks.includes(k - 1)) continue;
		const [a, b] = [t.verts[k - 1].pos, t.verts[k].pos];
		d += Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
	}
	return d / AU;
}

/** A Sun-view world at `jd` with every trail shown; `held` chunks stay in
 *  flight for three frames. The chunks asked for and those resident once
 *  settled. */
async function load(
	jd: number,
	fixed: FixedBody[],
	inFlight: (zone: string, idx: number, center: number) => boolean
): Promise<{ world: TrailWorld; asked: Set<string>; early: Map<string, ProbeTrail | null> }> {
	const world = new TrailWorld(source, fixed, FAR);
	world.activeSystemId = null;
	const asked = new Set<string>();
	const inner = world.store as unknown as {
		fetchChunk: (z: string, p: unknown, i: number) => Promise<unknown>;
	};
	const real = inner.fetchChunk.bind(world.store);
	inner.fetchChunk = (z, p, i) => {
		asked.add(chunkKey(z, i));
		return real(z, p, i);
	};
	const held: [string, number][] = [];
	for (const [zone, params] of source.params) {
		const c = chunkIndexForJd(params, jd);
		for (let k = c - 40; k <= c + 3; k++) {
			if (k < 0 || k >= params.chunks || !inFlight(zone, k, c)) continue;
			world.store.hold(zone, k);
			held.push([zone, k]);
		}
	}
	await world.store.load(jd);
	await world.settle();
	attachProbeTrails(world, jd, true);
	world.focusedId = 'naif-10';
	const visibility = () => {
		for (const [id, bo] of world.bodyObjects) {
			if (bo.trail) bo.trail.visible = world.placed(id) !== null;
		}
	};
	for (let k = 0; k < 3; k++) {
		await world.frame(jd);
		visibility();
		world.pausedFrame();
		await world.settle();
	}
	const early = new Map<string, ProbeTrail | null>();
	for (const id of world.bodyObjects.keys()) early.set(id, readProbeTrail(world, id));
	for (const [zone, k] of held) world.store.release(zone, k);
	for (let k = 0; k < 8; k++) {
		await world.frame(jd);
		visibility();
		world.pausedFrame();
		await world.settle();
	}
	return { world, asked, early };
}

function notHeld(world: TrailWorld, asked: Set<string>): string[] {
	return [...asked].filter((key) => {
		const at = key.lastIndexOf(':');
		return !world.store.residentIndices(key.slice(0, at)).includes(Number(key.slice(at + 1)));
	});
}

describe.skipIf(!DIR)('a chunk on its way is unknown', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm);
		fixed = fixedBodies();
	}, 600_000);

	it(
		'no chunk asked for that a load with the neighbours in does not ask for',
		{ timeout: 900_000 },
		async () => {
			const extra: string[] = [];
			for (const jd of JDS) {
				const slow = await load(jd, fixed, (_z, k, c) => k !== c);
				const fast = await load(jd, fixed, () => false);
				const more = notHeld(slow.world, slow.asked).filter(
					(key) => !notHeld(fast.world, fast.asked).includes(key)
				);
				process.stdout.write(
					`[load-unknown] ${fmtJd(jd)}: ${slow.asked.size} chunks asked for while the neighbours load (${fast.asked.size} with them in); not held once settled and not asked for with them in: ${more.join(', ') || '-'}\n`
				);
				extra.push(...more.map((k) => `${fmtJd(jd)} ${k}`));
			}
			expect(extra).toEqual([]);
		}
	);

	it(
		'an escaping craft is not drawn as a stub while its chunk loads',
		{ timeout: 900_000 },
		async () => {
			const ids = [...names]
				.filter(([id, n]) => id.startsWith('probe-') && ESCAPING.includes(n.name) && index.has(id))
				.map(([id]) => id);
			expect(ids.length).toBe(ESCAPING.length);
			let worst = 1;
			for (const jd of [2461373.5, 2461320.5]) {
				const c = chunkIndexForJd(source.params.get(INTERPLANETARY)!, jd);
				const { world, early } = await load(
					jd,
					fixed,
					(zone, k) => zone === INTERPLANETARY && (k === c - 1 || k === c - 2)
				);
				for (const id of ids) {
					const settled = readProbeTrail(world, id);
					const loading = early.get(id) ?? null;
					const share =
						loading && loading.verts.length >= 2 ? lengthAu(loading) / lengthAu(settled) : 1;
					worst = Math.min(worst, share);
					process.stdout.write(
						`[load-unknown] ${fmtJd(jd)} ${names.get(id)!.name}: ${loading && loading.verts.length >= 2 ? `${lengthAu(loading).toFixed(2)} AU` : 'no trail'} while chunk ${c - 1} loads, ${lengthAu(settled).toFixed(2)} AU settled\n`
					);
				}
			}
			expect(worst, 'share of the settled length drawn while it loads').toBeGreaterThan(0.9);
		}
	);
});
