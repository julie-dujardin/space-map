import { Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { SUN_ABS_G, SUN_TEFF } from '#lib/constants.ts';
import type { ExtrasolarLookup, ExtrasolarRecord } from '#lib/fetch/extrasolar/lookup.ts';
import { equatorialToScene, SOLAR_RADIUS_KM } from '#lib/math/units.ts';
import { makeStarBody } from '#lib/scene/focus/star-focus.ts';
import { SUN_HDR_MULTIPLIER } from '#lib/scene/objects/sun.ts';
import { BH1_HOLE, BH1_STAR, gaiaBh1Lookup } from './__fixtures__/gaia-bh1';
import {
	BAND_KELVIN,
	diskAngles,
	diskAxis,
	diskBox,
	diskModel,
	DiskModel,
	diskProfile,
	type DiskRecord,
	DISK_NODE_CONVENTION,
	eddingtonScale,
	holeDisk,
	QUIESCENT_KELVIN
} from './disk';
import { diskLevel } from './disk-glsl';
import { diskCrossing, diskShift, rayPlane } from './disk-crossing';

const RECORD: DiskRecord = {
	state: 'bright',
	innerKm: null,
	outerKm: 1.25e6,
	inclination: 27.5,
	positionAngle: 40,
	nodeSource: 'jet',
	absMag: 1,
	assumed: ['outer_radius'],
	references: [
		{
			source: 'literature',
			reference: 'disk2022',
			short: 'Disk et al. 2022',
			title: 'A disk',
			url: 'https://example.org/disk'
		}
	]
};
const QUIET: DiskRecord = {
	state: 'quiescent',
	innerKm: 2e4,
	outerKm: 1.2e6,
	inclination: 51,
	positionAngle: 90,
	nodeSource: null,
	absMag: 8,
	assumed: [],
	references: []
};
const RS_KM = 62.6;
const SIGHT = [0.3, -0.5, 0.8] as const;

async function record(lookup: ExtrasolarLookup, id: number): Promise<ExtrasolarRecord> {
	const found = await lookup.lookup(id);
	if (found.kind !== 'live') throw new Error(`no record ${id}`);
	return found.record;
}

describe('the disk of a record', () => {
	it('reads the disk item of the hole and leaves a star with none', async () => {
		const lookup = gaiaBh1Lookup(undefined, RECORD);
		const hole = await record(lookup, BH1_HOLE);
		const disk = holeDisk(hole)!;
		expect(disk.state).toBe('bright');
		expect(disk.innerKm).toBeNull();
		expect(disk.outerKm).toBe(1.25e6);
		expect(disk.inclination).toBeCloseTo(27.5, 5);
		expect(disk.positionAngle).toBeCloseTo(40, 5);
		expect(disk.nodeSource).toBe('jet');
		expect(disk.absMag).toBeCloseTo(1, 5);
		expect(disk.assumed).toEqual(['outer_radius']);
		expect(disk.references).toEqual(RECORD.references);
		expect(makeStarBody(hole, null).extrasolar!.holeDisk).toEqual(disk);
		const star = await record(lookup, BH1_STAR);
		expect(holeDisk(star)).toBeNull();
		expect(makeStarBody(star, null).extrasolar!.holeDisk).toBeUndefined();
	});

	it('is null on an export with no disk columns', async () => {
		const hole = await record(gaiaBh1Lookup(), BH1_HOLE);
		expect(holeDisk(hole)).toBeNull();
		expect(makeStarBody(hole, null).extrasolar!.holeDisk).toBeUndefined();
	});

	it('takes the convention for a node that nobody measured', async () => {
		const unmeasured: DiskRecord = {
			...RECORD,
			nodeSource: null,
			assumed: ['outer_radius', 'position_angle']
		};
		const hole = await record(gaiaBh1Lookup(undefined, unmeasured, null), BH1_HOLE);
		const disk = holeDisk(hole)!;
		expect(disk.positionAngle).toBe(DISK_NODE_CONVENTION);
		expect(disk.nodeSource).toBeNull();
		expect(disk.assumed).toEqual(['outer_radius', 'position_angle']);
	});

	it('names a measured node of a kind it does not know as measured', async () => {
		// The fixture writes `other` as the source, which is no kind it names.
		const unknown: DiskRecord = { ...RECORD, nodeSource: 'other' };
		const hole = await record(gaiaBh1Lookup(undefined, unknown, 40), BH1_HOLE);
		expect(holeDisk(hole)!.nodeSource).toBe('other');
		const unmeasured = await record(gaiaBh1Lookup(undefined, RECORD, null), BH1_HOLE);
		expect(holeDisk(unmeasured)!.nodeSource).toBeNull();
	});

	it('draws no disk on a hole with no mass', async () => {
		const hole = await record(gaiaBh1Lookup(null, RECORD), BH1_HOLE);
		expect(makeStarBody(hole, null).extrasolar!.holeDisk).toBeUndefined();
	});
});

describe('the spin axis', () => {
	it('points at the Sun face on, and away from it at 180°', () => {
		const sight = new Vector3(...SIGHT).normalize();
		expect(diskAxis(0, 77, SIGHT).dot(sight)).toBeCloseTo(-1, 12);
		expect(diskAxis(180, 77, SIGHT).dot(sight)).toBeCloseTo(1, 12);
	});

	it('is at the inclination from the direction of the Sun', () => {
		const sight = new Vector3(...SIGHT).normalize();
		for (const i of [10, 51, 90, 126.6]) {
			expect(-diskAxis(i, 200, SIGHT).dot(sight)).toBeCloseTo(Math.cos((i * Math.PI) / 180), 12);
		}
	});

	it('gives back its angles', () => {
		for (const [i, node] of [
			[10, 0],
			[51, 90],
			[90, 233],
			[126.6, 97.8]
		]) {
			const got = diskAngles(diskAxis(i, node, SIGHT).toArray(), SIGHT);
			expect(got.inclination).toBeCloseTo(i, 9);
			expect(got.positionAngle).toBeCloseTo(node, 9);
		}
	});

	it('has a direction at a celestial pole', () => {
		const pole = equatorialToScene(0, 0, 1, new Vector3());
		const axis = diskAxis(60, 30, pole.toArray());
		expect(axis.length()).toBeCloseTo(1, 12);
		expect(-axis.dot(pole)).toBeCloseTo(0.5, 12);
	});
});

describe('the disk model', () => {
	const model = new DiskModel(RECORD, RS_KM, SIGHT);
	const band = (kelvin: number) => 1 / Math.expm1(BAND_KELVIN / kelvin);

	it('is hottest at 49/36 of the innermost stable orbit and cold at it', () => {
		expect(diskProfile(3)).toBe(0);
		const peak = (3 * 49) / 36;
		expect(diskProfile(peak)).toBeGreaterThan(diskProfile(peak * 0.98));
		expect(diskProfile(peak)).toBeGreaterThan(diskProfile(peak * 1.02));
	});

	it("gives the record's magnitude at the record's inclination", () => {
		// The band light of one face, on rings of its own, against the Sun's disc.
		let light = 0;
		const steps = 20000;
		const span = Math.log(model.outerRs / model.innerRs);
		for (let k = 0; k < steps; k++) {
			const rs = model.innerRs * Math.exp(((k + 0.5) / steps) * span);
			light += band(model.temperature(rs)) * 2 * rs * rs * (span / steps);
		}
		const seen = light * RS_KM ** 2 * Math.cos((RECORD.inclination * Math.PI) / 180);
		const sun = SOLAR_RADIUS_KM ** 2 * band(SUN_TEFF);
		expect(SUN_ABS_G - 2.5 * Math.log10(seen / sun)).toBeCloseTo(RECORD.absMag, 2);
		expect(model.clamped).toBe(false);
		expect(model.magnitude(Math.cos((RECORD.inclination * Math.PI) / 180))).toBeCloseTo(
			RECORD.absMag,
			12
		);
	});

	it('dims as its face turns away, to a floor edge on', () => {
		expect(model.magnitude(1)).toBeLessThan(model.magnitude(0.5));
		expect(model.magnitude(0.5) - model.magnitude(1)).toBeCloseTo(2.5 * Math.log10(2), 12);
		expect(model.magnitude(0)).toBe(model.magnitude(0.05));
		expect(model.magnitude(-0.5)).toBe(model.magnitude(0.5));
	});

	it('is brighter per area for a brighter record', () => {
		const dim = new DiskModel({ ...RECORD, absMag: 3 }, RS_KM, SIGHT);
		expect(dim.tempScale).toBeLessThan(model.tempScale);
	});

	it('has the colour of a hot body, its largest channel at 1', () => {
		expect(Math.max(...model.colour)).toBeCloseTo(1, 12);
		expect(model.colour[2]).toBeGreaterThan(model.colour[0]);
	});

	it('cuts the profile at the edges of a truncated disk', () => {
		const dim = { ...RECORD, absMag: 3 };
		const cut = diskModel({ ...dim, innerKm: 1000 * RS_KM }, RS_KM, SIGHT)!;
		expect(cut.innerRs).toBeCloseTo(1000, 9);
		// The same light from less area: a hotter scale.
		expect(cut.tempScale).toBeGreaterThan(new DiskModel(dim, RS_KM, SIGHT).tempScale);
	});

	it('is as hot as a thin disk at a tenth of the Eddington rate about 10 M☉', () => {
		// 5e6 K at 5 r_s (appearance.md, section 3).
		const kelvin = eddingtonScale(29.53) * 0.1 ** 0.25 * diskProfile(5);
		expect(kelvin).toBeGreaterThan(4.5e6);
		expect(kelvin).toBeLessThan(5.5e6);
	});

	it('stops at the Eddington rate, and says so', () => {
		const over = new DiskModel({ ...RECORD, absMag: -6 }, RS_KM, SIGHT);
		expect(over.clamped).toBe(true);
		expect(over.tempScale).toBe(eddingtonScale(RS_KM));
		// The light drawn is the bound's, not the record's.
		expect(over.absMag).toBeGreaterThan(-2);
		expect(over.absMag).toBeLessThan(RECORD.absMag);
		expect(over.magnitude(Math.cos((RECORD.inclination * Math.PI) / 180))).toBeCloseTo(
			over.absMag,
			12
		);
	});

	it('is no disk where the outer edge is inside the inner one', () => {
		expect(diskModel({ ...RECORD, outerKm: 2 * RS_KM }, RS_KM, SIGHT)).toBeNull();
		expect(diskModel({ ...RECORD, innerKm: 2e6 }, RS_KM, SIGHT)).toBeNull();
	});
});

describe('a quiescent disk', () => {
	const model = new DiskModel(QUIET, 6.6 * 2.953, SIGHT);

	it('has one temperature on the cold branch, set by its magnitude and area', () => {
		expect(model.flat).toBe(true);
		expect(model.clamped).toBe(false);
		expect(model.temperature(model.innerRs)).toBe(model.temperature(model.outerRs));
		expect(model.tempScale).toBeGreaterThan(QUIESCENT_KELVIN[0]);
		expect(model.tempScale).toBeLessThan(3100);
		expect(model.absMag).toBeCloseTo(QUIET.absMag, 6);
		// Orange.
		expect(model.colour[0]).toBe(1);
		expect(model.colour[2]).toBeLessThan(0.5);
	});

	it('stays on the cold branch for any magnitude, and says so', () => {
		const bright = new DiskModel({ ...QUIET, absMag: 2 }, 6.6 * 2.953, SIGHT);
		expect(bright.clamped).toBe(true);
		expect(bright.tempScale).toBe(QUIESCENT_KELVIN[1]);
		expect(bright.absMag).toBeGreaterThan(2);
		const faint = new DiskModel({ ...QUIET, absMag: 12 }, 6.6 * 2.953, SIGHT);
		expect(faint.clamped).toBe(true);
		expect(faint.tempScale).toBe(QUIESCENT_KELVIN[0]);
		expect(faint.absMag).toBeLessThan(12);
	});
});

describe('the light of disk gas', () => {
	/** The largest level that draws: a quarter of the largest half float. */
	const MOST = 16376;
	const ratio = (kelvin: number) =>
		Math.expm1(BAND_KELVIN / SUN_TEFF) / Math.expm1(BAND_KELVIN / kelvin);

	it("is a star surface's level times the Planck ratio to the Sun, from 2,500 K to 1e8 K", () => {
		for (let k = 0; k <= 400; k++) {
			const kelvin = 2500 * (1e8 / 2500) ** (k / 400);
			const exact = Math.min(SUN_HDR_MULTIPLIER * ratio(kelvin), MOST);
			const error = Math.abs(diskLevel(BAND_KELVIN / kelvin) / exact - 1);
			expect(error, `${kelvin} K`).toBeLessThan(1e-5);
		}
		expect(diskLevel(BAND_KELVIN / SUN_TEFF)).toBeCloseTo(SUN_HDR_MULTIPLIER, 4);
	});

	it('rises with the temperature up to the end of the half floats', () => {
		let last = 0;
		for (const kelvin of [300, 1e3, 3e3, 1e4, 1e5, 1e6, 1e7, 1e8, 1e9, 1e11]) {
			const level = diskLevel(BAND_KELVIN / kelvin);
			expect(level).toBeGreaterThanOrEqual(last);
			last = level;
		}
		expect(diskLevel(BAND_KELVIN / 1e6)).toBeLessThan(MOST);
		expect(last).toBe(MOST);
		// The bloom's 2.7 times more stays a half float.
		expect(last * 3.7).toBeLessThan(65504);
	});
});

describe('the shift of the disk', () => {
	it('is the square root of 1 − 3/2r face on from far away', () => {
		expect(diskShift(0, 1, 1 / 3, 0)).toBeCloseTo(Math.SQRT1_2, 12);
		expect(diskShift(0, 1, 1e-9, 0)).toBeCloseTo(1, 6);
	});

	it('is a blueshift on the side that comes at the observer', () => {
		// Edge on from far away, a ray that passes at b = 10 on either side.
		const e2 = 1 / 100;
		expect(diskShift(0, e2, 0.1, -1)).toBeGreaterThan(1);
		expect(diskShift(0, e2, 0.1, 1)).toBeLessThan(diskShift(0, e2, 0.1, 0));
	});

	it('is a blueshift for an observer deep in the well', () => {
		expect(diskShift(1 / 1.01, 1, 1e-3, 0)).toBeGreaterThan(9);
	});
});

describe('the box of the disk on the screen', () => {
	const FULL = 1;

	it('is the screen from inside the disk and from close to it', () => {
		expect(diskBox(100, 50, 0.5, FULL)).toBeNull();
		expect(diskBox(100, 105, 0.5, FULL)).toBeNull();
		expect(diskBox(100, 400, 0.5, FULL)).not.toBeNull();
	});

	it('is narrow across an edge-on disk and square on a face-on one', () => {
		const edge = diskBox(1000, 1e5, 0.02, FULL)!;
		const face = diskBox(1000, 1e5, 1, FULL)!;
		expect(edge.across).toBeLessThan(edge.along / 5);
		expect(face.across).toBeCloseTo(face.along, 5);
	});

	it('holds both images of the disk at every tilt', () => {
		const axis = new Vector3(0, 1, 0);
		for (const outer of [6, 1000]) {
			for (const r of [outer * 1.3, outer * 3, outer * 300]) {
				for (const tilt of [0, 60, 85, 90, 120]) {
					const t = (tilt * Math.PI) / 180;
					// The camera in the plane of x and the axis; the disk's long axis is z.
					const hole = new Vector3(-Math.sin(t), -Math.cos(t), 0).multiplyScalar(r);
					const box = diskBox(outer, r, Math.cos(t), FULL);
					if (!box) continue;
					const toward = hole.clone().normalize();
					const along = new Vector3(0, 0, 1);
					const across = new Vector3().crossVectors(along, toward);
					for (let k = 0; k < 90; k++) {
						// Just outside the box's edge, all the way round.
						const a = (k / 90) * 2 * Math.PI;
						const scale = 1.001 / Math.max(Math.abs(Math.cos(a)), Math.abs(Math.sin(a)));
						const ray = toward
							.clone()
							.addScaledVector(along, box.along * scale * Math.cos(a))
							.addScaledVector(across, box.across * scale * Math.sin(a))
							.normalize();
						const plane = rayPlane(hole, ray, axis);
						for (const order of [0, 1]) {
							const u = diskCrossing(r, plane.psi, plane.turn + order * Math.PI);
							const on = u !== null && u <= 1 / 3 && u >= 1 / outer;
							expect(on, `outer ${outer} r ${r} tilt ${tilt} at ${k}`).toBe(false);
						}
					}
				}
			}
		}
	}, 60_000);
});
