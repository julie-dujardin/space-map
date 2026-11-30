/**
 * A Mars orbiter (3.7 h) whose last day of data is not an orbit: a fit that
 * falls in from 220,000 km to where the orbit is at the day's end, like
 * MAVEN's last Mars sub-chunk, whose two-body energy reads open. The trail
 * spans the last turn the positions sweep: the fall and the end of the orbit
 * before it, not one chunk of the frame's loops.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, ZONES, kmScene, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import {
	cameraOffset,
	checkChords,
	checkCoverage,
	describe as say,
	projector,
	revolutionDays,
	truthInFrame,
	turns,
	worst
} from '../oracle';
import {
	buildChunks,
	chebyshevSub,
	conicKm,
	keplerSub,
	tdbJdToEt,
	type Conic,
	type Vec3
} from '../synthetic';
import type { Camera } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const PROBE = 'probe-1002';
const MU = GM.get(499)!;
const FROM = START + 31;
const TO = START + 41;
const A_KM = 5730;
const ORBIT: Conic = {
	qKm: A_KM * (1 - 0.368),
	e: 0.368,
	iDeg: 75,
	omDeg: 30,
	wDeg: 60,
	tPeriEt: tdbJdToEt(FROM),
	mu: MU
};
const PERIOD_DAYS = (2 * Math.PI * Math.sqrt(A_KM ** 3 / MU)) / 86400;
const LAST_ET = tdbJdToEt(TO - 1);

/** Decelerates along a line from 220,000 km out onto the orbit at `end`. */
function fallIn(start: number, end: number): (et: number) => Vec3 {
	const p = conicKm(ORBIT, end);
	const dir = [0.6, 0.48, 0.64];
	return (et) => {
		const u = 1 - (et - start) / (end - start);
		return [
			p[0] + 2.2e5 * dir[0] * u * u,
			p[1] + 2.2e5 * dir[1] * u * u,
			p[2] + 2.2e5 * dir[2] * u * u
		];
	};
}

const data = buildChunks(
	[ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
	[
		{
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: FROM,
			toJd: TO,
			sub: (s, e) =>
				s >= LAST_ET - 1 ? chebyshevSub(fallIn(s, e), s, e, 8, false) : keplerSub(ORBIT, s)
		}
	]
);
const camera: Camera = {
	around: 'naif-499',
	eye: kmScene([0, -3e4, 9e4]),
	target: [0, 0, 0],
	fovDeg: 50,
	heightPx: 1080
};

describe('an orbiter whose head sub-chunk reads open but is not one orbit', () => {
	it('spans its last revolution', async () => {
		const jd = utc(TO - 0.1);
		const world = await openTrailWorld(data, FIXED, camera, jd, {
			activeSystemId: 'naif-4',
			focusedId: PROBE
		});
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		const trail = readProbeTrail(world, PROBE)!;
		expect(trail.frameKey).toBe('naif-499');
		const drawn = jd - trail.verts[trail.verts.length - 1].jd;
		const truth = truthInFrame(world, PROBE, trail.frameKey);
		const proj = projector(camera, cameraOffset(world, trail.frameKey));
		process.stdout.write(
			`[unsteady-orbit] period ${PERIOD_DAYS.toFixed(4)} d, drawn ${drawn.toFixed(4)} d, ` +
				`${trail.verts.length} verts, ${turns(trail).toFixed(1)} turns, scale ${trail.scale}/${trail.viewScale}\n`
		);
		const rev = revolutionDays(truth, jd, 30);
		expect(rev.closed, 'the truth closes a turn').toBe(true);
		// The tail sample opens the leaf that holds the window's start.
		expect.soft(drawn, 'days drawn').toBeLessThan(rev.days + PERIOD_DAYS * 0.1);
		expect.soft(turns(trail), 'turns').toBeLessThan(1.05);
		expect.soft(say(worst(checkCoverage(trail, truth, rev.days))), 'I5').toBe('ok');
		expect.soft(trail.viewScale, 'camera tolerance scale').toBe(1);
		expect.soft(say(worst(checkChords(trail, truth, proj))), 'I2').toBe('ok');
	});
});
