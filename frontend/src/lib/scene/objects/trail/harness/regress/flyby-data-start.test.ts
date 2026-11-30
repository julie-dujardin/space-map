/**
 * A craft arriving from deep space has spent no time in the Lagrange
 * envelope before its Earth-frame data starts: where it has data in another
 * frame over the days before, and none in Earth's, it is outside. Its
 * Lagrange share is then at most the share of the ramp its data covers, and
 * a capsule and its carrier on one path draw with one share. A hole with no
 * data anywhere still counts as the data that ends it (`halo-share-hole`).
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it):
 * the Earth flybys of OSIRIS-REx (2017), its capsule (2023, after a 3-day
 * hole in every frame), Europa Clipper (2026), Juno (2013) and Lucy (2024),
 * a little after the data starts and near perigee.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { sceneToKm } from '../oracle';
import { kmToScene } from '#lib/math/units.ts';
import { anyRecordTruth, DIR, fixedBodies, fmtJd, init, nameOf, openFor } from '../data-kit';
import { readProbeTrail } from '../probe-trail-harness';
import type { Camera, FixedBody } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const out = (s: string) => process.stdout.write(s + '\n');
const EARTH = 'naif-399';
const RAMP_DAYS = 22.5;

const camera = (): Camera => {
	const d = kmToScene(3e6) / 4.3;
	return { around: EARTH, eye: [0, d * 1.5, d * 4], target: [0, 0, 0], fovDeg: 50, heightPx: 1080 };
};

interface Arrival {
	name: string;
	id: string;
	/** UTC JD a little after the Earth-frame data starts, and near perigee. */
	early: number;
	perigee: number;
}

const OSIRIS_REX = 'probe-107429888';
const CAPSULE = 'probe-107429889';

const ARRIVALS: Arrival[] = [
	{ name: 'OSIRIS-REx, 2017 flyby', id: OSIRIS_REX, early: 2458014.63, perigee: 2458019.2 },
	{ name: 'OSIRIS-REx capsule, 2023 return', id: CAPSULE, early: 2460207.63, perigee: 2460210.78 },
	{
		name: 'Europa Clipper, 2026 flyby',
		id: 'probe-119541760',
		early: 2461376.63,
		perigee: 2461378.2
	},
	{ name: 'Juno, 2013 flyby', id: 'probe-107159552', early: 2456572.63, perigee: 2456575.3 },
	{ name: 'Lucy, 2024 flyby', id: 'probe-120614912', early: 2460655.13, perigee: 2460657.7 }
];

describe.skipIf(!DIR)('a flyby whose data in the frame starts in the envelope', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set([...ARRIVALS.map((a) => a.id), OSIRIS_REX]));
		fixed = fixedBodies();
	}, 600_000);

	/** First date of the Earth-frame data in the 30 d before `jd`. */
	const dataStart = (id: string, jd: number): number => {
		const truth = anyRecordTruth(id, EARTH);
		let lo = jd;
		while (jd - lo < 30 && truth(lo - 0.01)) lo -= 0.01;
		return lo;
	};

	const shareAt = async (id: string, jd: number) => {
		const { world } = await openFor(fixed, id, jd, 'naif-3', { camera: camera() });
		const trail = readProbeTrail(world, id);
		expect(trail?.frameKey).toBe(EARTH);
		return trail!;
	};

	for (const a of ARRIVALS) {
		it(`${a.name}: no more share than its data's time in the envelope`, async () => {
			const start = dataStart(a.id, a.early);
			for (const jd of [a.early, a.perigee]) {
				const trail = await shareAt(a.id, jd);
				const most = (jd - start) / RAMP_DAYS;
				const far = trail.verts[trail.verts.length - 1];
				const truth = anyRecordTruth(a.id, EARTH)(far.jd);
				const offKm = truth
					? sceneToKm(
							Math.hypot(far.pos[0] - truth[0], far.pos[1] - truth[1], far.pos[2] - truth[2])
						)
					: NaN;
				out(
					`[flyby-data-start] ${nameOf(a.id)} ${fmtJd(jd)}: data since ${fmtJd(start)} (${(jd - start).toFixed(2)} d), share ${trail.share.toFixed(4)}, at most ${most.toFixed(4)} by time; far end ${(jd - far.jd).toFixed(2)} d back drawn ${Math.round(offKm)} km from its inertial place`
				);
				expect.soft(trail.share, `share at ${fmtJd(jd)}`).toBeLessThanOrEqual(most + 0.02);
			}
		});
	}

	it('the capsule and its carrier, on one path, draw with one share', async () => {
		const jd = 2460210.03;
		const bus = await shareAt(OSIRIS_REX, jd);
		const capsule = await shareAt(CAPSULE, jd);
		out(
			`[flyby-data-start] ${fmtJd(jd)}: OSIRIS-REx share ${bus.share.toFixed(4)}, its capsule ${capsule.share.toFixed(4)}`
		);
		expect(Math.abs(bus.share - capsule.share)).toBeLessThan(0.05);
	});
});
