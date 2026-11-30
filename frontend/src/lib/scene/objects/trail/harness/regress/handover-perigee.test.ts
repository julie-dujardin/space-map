/**
 * A perigee pass inside the Lagrange handover does not take a month off the
 * trail in minutes. Near Earth the Sun–Earth frame sweeps a turn in hours,
 * so the Lagrange reach closes fast there; the blend towards it must not
 * follow that.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it):
 * Genesis swings past Earth on 2004-09-08 nine days after leaving L1, with a
 * Lagrange share of 0.6, played at 72 minutes a frame (1 d/s at 20 frames a
 * second) over the pass.
 *
 * Invariant: no pop, the handover's rate included ({@link playPops}), and no
 * frame drops more than its allowance of the span.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import type { FixedBody } from '../world';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';
import { playPops, spanOf } from '../pop-kit';
import { readProbeTrail } from '../probe-trail-harness';
import { HANDOVER_RATE, POP_SPAN_SHARE } from '../oracle';
import { kmToScene } from '#lib/math/units.ts';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const GENESIS = 'probe-84873216';
const FROM = 2453255.5;
const TO = 2453257.5;
const STEP = 0.05;

describe.skipIf(!DIR)('a perigee pass inside the Lagrange handover', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set([GENESIS]));
		fixed = fixedBodies();
	}, 600_000);

	const camera = () => {
		const d = kmToScene(6e6) / 4.3;
		return {
			around: 'naif-399',
			eye: [0, d * 1.5, d * 4] as [number, number, number],
			target: [0, 0, 0] as [number, number, number],
			fovDeg: 50,
			heightPx: 1080
		};
	};

	it('Genesis, 2004-09-08: no pop', { timeout: 600_000 }, async () => {
		const { world } = await openFor(fixed, GENESIS, FROM, 'naif-3', { camera: camera() });
		const r = await playPops(world, GENESIS, FROM, TO, STEP);
		process.stdout.write(
			`[handover-perigee] ${r.frames} frames, span ${r.least.toFixed(2)}–${r.most.toFixed(2)} d; pops: ${r.pops.join(' / ') || 'none'}\n`
		);
		expect(r.drawn).toBeGreaterThan(0);
		expect(r.pops).toEqual([]);
	});

	it('Genesis, 2004-09-08: the span shrinks with the date', { timeout: 600_000 }, async () => {
		const { world } = await openFor(fixed, GENESIS, FROM, 'naif-3', { camera: camera() });
		let prev: { jd: number; span: number; share: number } | null = null;
		let worst = { lost: -Infinity, allowed: 0, jd: FROM, share: NaN };
		for (let jd = FROM; jd <= TO; jd += STEP) {
			await world.settledFrame(jd);
			const t = readProbeTrail(world, GENESIS);
			if (!t || t.verts.length < 2) continue;
			const cur = { jd, span: spanOf(t), share: t.share };
			if (prev) {
				const lost = prev.span + (jd - prev.jd) - cur.span;
				const allowed = HANDOVER_RATE * (jd - prev.jd) + POP_SPAN_SHARE * prev.span;
				if (lost - allowed > worst.lost - worst.allowed)
					worst = { lost, allowed, jd, share: cur.share };
			}
			prev = cur;
		}
		process.stdout.write(
			`[handover-perigee] worst frame ${fmtJd(worst.jd)} (share ${worst.share.toFixed(2)}): ${worst.lost.toFixed(2)} d of span gone, ${worst.allowed.toFixed(2)} allowed\n`
		);
		expect(prev).not.toBeNull();
		expect(worst.lost).toBeLessThanOrEqual(worst.allowed);
	});
});
