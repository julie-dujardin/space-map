/**
 * A trail hidden for a frame or two (a focus switch, a halo fade) keeps the
 * chunks it holds for HOLD_GRACE_MS, so it draws its whole window again when
 * shown; hidden for longer, it lets go of them.
 */

import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, ZONES, scenarios } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { checkNoShrink, describe as say, worst } from '../oracle';
import { HOLD_GRACE_MS } from '#lib/fetch/position/probes/trail.ts';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

afterEach(() => {
	vi.restoreAllMocks();
});

const s = scenarios().find((x) => x.name === 'lagrange')!;
const ZONE = ZONES.earthMoon.name;

async function hideFor(ms: number) {
	let now = 1e6;
	vi.spyOn(performance, 'now').mockImplementation(() => now);
	const jd = s.jds[0];
	const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
	await world.settledFrame(jd);
	await world.settledFrame(jd);
	const before = readProbeTrail(world, s.probeId)!;
	const held = world.store.residentIndices(ZONE);
	world.setTrailVisible(s.probeId, false);
	await world.frame(jd);
	now += ms;
	await world.frame(jd);
	const whileHidden = world.store.residentIndices(ZONE);
	world.setTrailVisible(s.probeId, true);
	await world.frame(jd);
	const after = readProbeTrail(world, s.probeId)!;
	return {
		held,
		whileHidden,
		shrink: say(worst(checkNoShrink(before, after, s.spanDays)))
	};
}

describe('a trail hidden and shown again', () => {
	it('within the grace keeps its chunks and its window', async () => {
		const r = await hideFor(HOLD_GRACE_MS / 4);
		process.stdout.write(
			`[hide-grace short] held [${r.held}] hidden [${r.whileHidden}] ${r.shrink}\n`
		);
		expect(r.held.length, 'chunks held past the clock window').toBeGreaterThan(3);
		expect.soft(r.whileHidden, 'chunks while hidden').toEqual(r.held);
		expect.soft(r.shrink, 'window on the first frame shown').toBe('ok');
	});

	it('past the grace lets its chunks go', async () => {
		const r = await hideFor(HOLD_GRACE_MS * 2);
		process.stdout.write(`[hide-grace long] held [${r.held}] hidden [${r.whileHidden}]\n`);
		expect.soft(r.whileHidden.length, 'chunks while hidden').toBeLessThanOrEqual(3);
	});
});
