/**
 * The fade is a function of the line drawn at the date, also while the
 * window holds and only the head and the tip move: a young trail must not
 * saw in brightness between rewrites.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it):
 * Europa Clipper's Earth flyby from 2026-12-02 06:00, its trail half a day
 * long, 900,000 km from Earth, played at an hour a frame; and New Horizons
 * in the Sun frame a few days after launch, at 3 hours a frame. Every frame
 * against the drawn line ({@link checkFade}), and the last against a fresh
 * world at its date.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import type { FixedBody } from '../world';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';
import { readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
import { checkFade, describe as say } from '../oracle';
import { kmToScene } from '#lib/math/units.ts';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

interface Case {
	name: string;
	id: string;
	frame: string;
	system: string | null;
	camKm: number;
	from: number;
	step: number;
	frames: number;
}

const CASES: Case[] = [
	{
		name: 'Europa Clipper, Earth flyby',
		id: 'probe-119541760',
		frame: 'naif-399',
		system: 'naif-3',
		camKm: 9e5,
		from: 2461376.75,
		step: 1 / 24,
		frames: 6
	},
	{
		name: 'New Horizons after launch',
		id: 'probe-104804352',
		frame: 'naif-10',
		system: null,
		camKm: 3e8,
		from: 2453761.5,
		step: 1 / 8,
		frames: 12
	}
];

/** Full-trail alpha at a share of the drawn length from the head. */
function alphaAt(t: ProbeTrail, share: number): number {
	const ramp = (t.ramp ?? []).filter((v) => !v.hidden);
	const along = [0];
	for (let k = 1; k < ramp.length; k++) {
		const [a, b] = [ramp[k - 1].pos, ramp[k].pos];
		along.push(along[k - 1] + Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]));
	}
	const want = share * along[along.length - 1];
	let k = 1;
	while (k < along.length - 1 && along[k] < want) k++;
	const u = (want - along[k - 1]) / Math.max(along[k] - along[k - 1], 1e-30);
	return ramp[k - 1].alpha + u * (ramp[k].alpha - ramp[k - 1].alpha);
}

describe.skipIf(!DIR)('the fade of a held trail', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(CASES.map((c) => c.id)));
		fixed = fixedBodies();
	}, 600_000);

	for (const c of CASES) {
		const camera = () => {
			const d = kmToScene(c.camKm) / 4.3;
			return {
				around: c.frame,
				eye: [0, d * 1.5, d * 4] as [number, number, number],
				target: [0, 0, 0] as [number, number, number],
				fovDeg: 50,
				heightPx: 1080
			};
		};

		it(`${c.name}: follows the drawn line on every frame`, { timeout: 600_000 }, async () => {
			const { world } = await openFor(fixed, c.id, c.from, c.system, { camera: camera() });
			const off: string[] = [];
			let drawn = 0;
			let last: ProbeTrail | null = null;
			for (let k = 0; k <= c.frames; k++) {
				const jd = c.from + k * c.step;
				await world.settledFrame(jd);
				const t = readProbeTrail(world, c.id);
				if (!t || t.verts.length < 2) continue;
				expect(t.frameKey).toBe(c.frame);
				drawn++;
				last = t;
				const v = checkFade(t);
				if (v) off.push(`${fmtJd(jd)} ${say(v)}`);
			}
			expect(last).not.toBeNull();
			const fresh = await openFor(fixed, c.id, last!.jd, c.system, { camera: camera() });
			const f = fresh.trail!;
			const diffs = [0.25, 0.5, 0.75].map((s) => alphaAt(last!, s) - alphaAt(f, s));
			process.stdout.write(
				`[fade-held] ${c.name}: ${drawn} frames, ${off.length} off the drawn line${off.length ? ` (${off[0]})` : ''}; held − fresh at 25/50/75 % at ${fmtJd(last!.jd)}: ${diffs.map((d) => d.toFixed(4)).join(' / ')}\n`
			);
			expect(drawn).toBeGreaterThan(1);
			expect(off).toEqual([]);
			for (const d of diffs) expect(Math.abs(d)).toBeLessThan(0.01);
		});
	}
});
