import { afterEach, describe, expect, it, vi } from 'vitest';
import { Vector3 } from 'three';
import type { ShapeFile, ShapeHeader } from '#lib/fetch/extrasolar/nebulae.ts';
import { handoverShare, HANDOVER_FAR, HANDOVER_NEAR } from '#lib/scene/glow/regions.ts';
import { icrsToTree, type Vec3 } from '#lib/scene/starfield/tree.ts';
import {
	ShapeLayer,
	meetsCone,
	principalAxes,
	shapeBands,
	shapeFrame,
	shapeShare,
	type ViewCone
} from './shapes';
import type { LineTable } from './colour';

const net = vi.hoisted(() => ({
	fetched: [] as { file: string; signal: AbortSignal; resolve: (f: unknown) => void }[]
}));

vi.mock('#lib/fetch/extrasolar/files.ts', async (importActual) => ({
	...(await importActual<typeof import('#lib/fetch/extrasolar/files.ts')>()),
	fetchExtrasolarMetadata: async () => ({
		shapes: {
			token: 't',
			path: 'shapes/{file}',
			index: [{ id: 7, file: 'crab' }],
			lines: TABLE,
			sprite_lines: { halpha: 1 }
		}
	})
}));

vi.mock('#lib/fetch/extrasolar/nebulae.ts', async (importActual) => ({
	...(await importActual<typeof import('#lib/fetch/extrasolar/nebulae.ts')>()),
	fetchShape: (file: string, signal: AbortSignal) =>
		new Promise((resolve) => net.fetched.push({ file, signal, resolve }))
}));

const TABLE: LineTable = {
	halpha: { display_per_cgs: 9e4, rgb: [1, 0, 0], k: 0.8 },
	hbeta: { display_per_cgs: 6e4, rgb: [0, 0.5, 1], k: 1.2 }
};

const HEADER: ShapeHeader = {
	kind: 'measured',
	source: 's',
	brightness: null,
	assumes: [],
	lacks: [],
	bands: [
		{ id: 'halpha', lines: ['halpha'], total: { flux_cgs: 1e-10, observed: false, citation: '' } },
		{ id: 'hbeta', lines: ['hbeta'], total: null }
	],
	role: 'whole',
	regions: [],
	referenceDistancePc: 2000,
	depthScalesWithDistance: false,
	centreIcrsDeg: null,
	gaussians: 2
};

const apply = (frame: { elements: ArrayLike<number> }, v: Vec3): Vec3 => {
	const e = frame.elements;
	return [0, 1, 2].map((j) => e[j] * v[0] + e[3 + j] * v[1] + e[6 + j] * v[2]) as Vec3;
};

describe('the place of a shape', () => {
	it('lays its axes east, north and away at its nebula, scaled on the sky to the adopted distance', () => {
		// At ra 0, dec 0, 1000 pc: east is +y, north +z, away +x.
		const placed = shapeFrame(HEADER, [1000, 0, 0])!;
		expect(placed.distance).toBe(1000);
		expect(placed.origin).toEqual([1000, 0, 0]);
		const [east, north, away] = [
			[1, 0, 0],
			[0, 1, 0],
			[0, 0, 1]
		].map((v) => apply(placed.frame, v as Vec3).map((c) => c + 0));
		expect(east[1]).toBeCloseTo(0.5, 12);
		expect(north[2]).toBeCloseTo(0.5, 12);
		// The depth does not scale: the header says it is measured.
		expect(away[0]).toBeCloseTo(1, 12);
	});

	it('scales its depth too where the header says so', () => {
		const placed = shapeFrame({ ...HEADER, depthScalesWithDistance: true }, [4000, 0, 0])!;
		expect(apply(placed.frame, [0, 0, 1])[0]).toBeCloseTo(2, 12);
	});

	it('sits in the direction of the header’s centre when it names one, at its nebula’s distance', () => {
		const header = { ...HEADER, centreIcrsDeg: [83.6330565, 22.014498] as [number, number] };
		const at = icrsToTree(83.6, 22.0, 3000);
		const placed = shapeFrame(header, at)!;
		const centre = icrsToTree(83.6330565, 22.014498, 3000);
		placed.origin.forEach((c, j) => expect(c).toBeCloseTo(centre[j], 9));
		expect(placed.distance).toBeCloseTo(3000, 9);
		// The sky axes scale to that distance.
		expect(Math.hypot(...apply(placed.frame, [1, 0, 0]))).toBeCloseTo(1.5, 9);
		// East is the way right ascension grows, and north, east and away right-handed.
		const east = new Vector3(...apply(placed.frame, [1, 0, 0]));
		const ahead = new Vector3(...icrsToTree(83.6330565 + 1e-4, 22.014498, 2000)).sub(
			new Vector3(...centre)
		);
		expect(east.dot(ahead)).toBeGreaterThan(0);
		const north = new Vector3(...apply(placed.frame, [0, 1, 0]));
		const away = new Vector3(...apply(placed.frame, [0, 0, 1]));
		const unit = (v: Vector3) => v.clone().normalize();
		expect(unit(east).cross(unit(north)).dot(unit(away))).toBeCloseTo(1, 9);
	});

	it('has none at the Sun', () => {
		expect(shapeFrame(HEADER, [0, 0, 0])).toBeNull();
	});
});

describe('the handover from sprite to shape', () => {
	it('shares the light, so the two sum to one at every distance', () => {
		const nebula = { scale: 2, sprite: true };
		for (const d of [0, 50, HANDOVER_NEAR * 2, 150, 200, HANDOVER_FAR * 2, 1e4]) {
			expect(shapeShare(d, nebula) + handoverShare(d, 2)).toBeCloseTo(1, 12);
		}
		expect(shapeShare(HANDOVER_FAR * 2 + 1, nebula)).toBe(0);
		expect(shapeShare(HANDOVER_NEAR * 2 - 1, nebula)).toBe(1);
	});

	it('draws a shape at full light where its nebula has no sprite', () => {
		expect(shapeShare(1e6, { scale: 2, sprite: false })).toBe(1);
	});
});

describe('the light of a shape', () => {
	it('takes each total at 10 pc, and a band with no total as dark', () => {
		const bands = shapeBands(HEADER, 1000, TABLE, 'true')!;
		// 1e-10 erg cm⁻² s⁻¹ from the Sun at 1000 pc, at 10 pc: times (1000/10)².
		expect(bands.colour[0][0]).toBeCloseTo(9e4 * 1e-10 * 1e4, 12);
		expect(bands.colour[1]).toEqual([0, 0, 0]);
		expect(bands.k).toEqual([0.8, 0]);
		expect(bands.observed).toEqual([false, false]);
		const narrow = shapeBands(HEADER, 1000, TABLE, 'narrowband')!;
		expect(narrow.colour[0][1]).toBeCloseTo(9e4 * 1e-10 * 1e4, 12);
	});

	it('is none with no total, as Cas A', () => {
		const dark = { bands: HEADER.bands.map((b) => ({ ...b, total: null })) };
		expect(shapeBands(dark, 1000, TABLE, 'true')).toBeNull();
	});

	it('marks a band whose total still holds the Sun’s dust', () => {
		const observed = {
			bands: [{ ...HEADER.bands[0], total: { flux_cgs: 1, observed: true, citation: '' } }]
		};
		expect(shapeBands(observed, 1000, TABLE, 'true')!.observed).toEqual([true]);
	});
});

describe('the axes of a Gaussian', () => {
	it('give back its covariance', () => {
		const cov = new Float32Array([4, 1, 0.5, 3, -0.2, 2, 1, 0, 0, 1, 0, 1]);
		const axes = principalAxes(cov);
		for (let i = 0; i < 2; i++) {
			const a = axes.subarray(9 * i, 9 * i + 9);
			const sum = (p: number, q: number) => a[p] * a[q] + a[3 + p] * a[3 + q] + a[6 + p] * a[6 + q];
			const got = [sum(0, 0), sum(0, 1), sum(0, 2), sum(1, 1), sum(1, 2), sum(2, 2)];
			got.forEach((g, j) => expect(g).toBeCloseTo(cov[6 * i + j], 5));
		}
	});
});

/** Looking along +x, 60 degrees to the corners. */
const AHEAD: ViewCone = { axis: [1, 0, 0], cosHalf: Math.cos(Math.PI / 6) };
const BEHIND: ViewCone = { axis: [-1, 0, 0], cosHalf: Math.cos(Math.PI / 6) };

describe('the view cone', () => {
	it('meets a ball whose edge is inside it, or that holds the camera', () => {
		expect(meetsCone(AHEAD, [0, 0, 0], [10, 0, 0], 1)).toBe(true);
		expect(meetsCone(AHEAD, [0, 0, 0], [0, 10, 0], 1)).toBe(false);
		// 40 degrees off the axis: its edge, 11.5 degrees nearer, is inside 30.
		const off: [number, number, number] = [Math.cos(0.7) * 10, Math.sin(0.7) * 10, 0];
		expect(meetsCone(AHEAD, [0, 0, 0], off, 2)).toBe(true);
		expect(meetsCone(AHEAD, [0, 0, 0], off, 1)).toBe(false);
		expect(meetsCone(BEHIND, [0, 0, 0], [10, 0, 0], 1)).toBe(false);
		expect(meetsCone(BEHIND, [0, 0, 0], [0.5, 0, 0], 1)).toBe(true);
	});
});

describe('the shape layer', () => {
	const BUDGET = 1e6;

	afterEach(() => {
		net.fetched.length = 0;
	});

	const file = (header: ShapeHeader = HEADER): ShapeFile => ({
		header,
		centres: new Float32Array([0, 0, 0, 0.1, 0, 0]),
		covariances: new Float32Array([0.01, 0, 0, 0.01, 0, 0.01, 0.01, 0, 0, 0.01, 0, 0.01]),
		shares: new Float32Array([0.5, 0, 0.5, 0])
	});

	async function layer(sprite: boolean, onChange = () => {}) {
		const shapes = new ShapeLayer(onChange);
		expect(shapes.fileOf(7)).toBeUndefined();
		await vi.waitFor(() => expect(shapes.fileOf(7)).toBe('crab'));
		shapes.setNebulae([{ id: 7, file: 'crab', at: [2000, 0, 0], scale: 1, sprite }]);
		return shapes;
	}

	/** Resolve the `i`th fetch, and wait for its load to finish. */
	async function serve(i: number, shape: ShapeFile | null) {
		net.fetched[i].resolve(shape);
		await new Promise((resolve) => setTimeout(resolve, 0));
	}

	it('loads a shape before the handover starts, and stops the load as the camera leaves', async () => {
		const shapes = await layer(true);
		expect(shapes.update([2000 - 500, 0, 0], 1000, AHEAD, BUDGET)).toEqual([]);
		expect(net.fetched).toHaveLength(0);
		// Past the handover's far end, inside the preload.
		shapes.update([2000 - (HANDOVER_FAR + 5), 0, 0], 1000, AHEAD, BUDGET);
		expect(net.fetched.map((f) => f.file)).toEqual(['crab']);
		shapes.update([2000 - 1000, 0, 0], 1000, AHEAD, BUDGET);
		expect(net.fetched[0].signal.aborted).toBe(true);
	});

	it('draws a loaded shape with its share, ready for its sprite, and drops it far away', async () => {
		let calls = 0;
		const shapes = await layer(true, () => calls++);
		const near: Vec3 = [2000 - 90, 0, 0];
		shapes.update(near, 1000, AHEAD, BUDGET);
		expect(shapes.ready(7)).toBe(false);
		await serve(0, file());
		const epoch = shapes.epoch;
		const before = calls;
		const [draw] = shapes.update(near, 1000, AHEAD, BUDGET);
		expect(draw.share).toBeCloseTo(1 - handoverShare(90, 1), 12);
		expect(draw.set.at.length).toBe(6);
		// The sprite hands over only now.
		expect(shapes.ready(7)).toBe(true);
		expect(shapes.epoch).toBe(epoch + 1);
		expect(calls).toBe(before + 1);
		expect(shapes.update([2000 - 1000, 0, 0], 1000, AHEAD, BUDGET)).toEqual([]);
		expect(shapes.ready(7)).toBe(false);
		expect(shapes.epoch).toBe(epoch + 2);
	});

	it('leaves the sprite whole when the shape does not load', async () => {
		const shapes = await layer(true);
		shapes.update([2000 - 90, 0, 0], 1000, AHEAD, BUDGET);
		await serve(0, null);
		expect(shapes.update([2000 - 90, 0, 0], 1000, AHEAD, BUDGET)).toEqual([]);
		expect(shapes.ready(7)).toBe(false);
	});

	it('never loads again a shape with no band to draw, as Cas A', async () => {
		const shapes = await layer(false);
		const dark = { ...HEADER, bands: HEADER.bands.map((b) => ({ ...b, total: null })) };
		shapes.update([1000, 0, 0], 4000, AHEAD, BUDGET);
		await serve(0, file(dark));
		expect(shapes.update([1000, 0, 0], 4000, AHEAD, BUDGET)).toEqual([]);
		shapes.update([1000, 0, 0], 4000, AHEAD, BUDGET);
		expect(net.fetched).toHaveLength(1);
	});

	it('stops drawing a shape whose nebula is gone, and its sprite follows', async () => {
		const shapes = await layer(false);
		shapes.update([1000, 0, 0], 4000, AHEAD, BUDGET);
		await serve(0, file());
		expect(shapes.update([1000, 0, 0], 4000, AHEAD, BUDGET)).toHaveLength(1);
		const epoch = shapes.epoch;
		shapes.setNebulae([]);
		expect(shapes.epoch).toBe(epoch + 1);
		expect(shapes.ready(7)).toBe(false);
		expect(shapes.update([1000, 0, 0], 4000, AHEAD, BUDGET)).toEqual([]);
	});

	it('loads a shape with no sprite once it is a few pixels wide', async () => {
		const shapes = await layer(false);
		// 1 pc at 1000 pc and 1000 px per radian: a pixel.
		shapes.update([1000, 0, 0], 1000, AHEAD, BUDGET);
		expect(net.fetched).toHaveLength(0);
		shapes.update([1000, 0, 0], 4000, BEHIND, BUDGET);
		expect(net.fetched).toHaveLength(0);
		shapes.update([1000, 0, 0], 4000, AHEAD, BUDGET);
		expect(net.fetched).toHaveLength(1);
	});

	describe('a split shape', () => {
		// Two octants, east (0) and west (1), a coarse Gaussian each; the camera is
		// nearer the east one.
		const coarse: ShapeHeader = {
			...HEADER,
			role: 'coarse',
			regions: [
				{ region: 0, file: 'crab.0', coarse: [0, 1] },
				{ region: 1, file: 'crab.1', coarse: [1, 1] }
			]
		};
		const split = (): ShapeFile => ({
			header: coarse,
			centres: new Float32Array([0, 0.5, 0, 0, -0.5, 0]),
			covariances: new Float32Array([0.04, 0, 0, 0.04, 0, 0.04, 0.04, 0, 0, 0.04, 0, 0.04]),
			shares: new Float32Array([0.5, 0, 0.5, 0])
		});
		const detail = (y: number): ShapeFile => ({
			header: { ...HEADER, role: 'detail' },
			centres: new Float32Array([0, y, 0.1, 0, y, -0.1]),
			covariances: new Float32Array([0.01, 0, 0, 0.01, 0, 0.01, 0.01, 0, 0, 0.01, 0, 0.01]),
			shares: new Float32Array([0.25, 0, 0.25, 0])
		});
		// At ra 0, dec 0 east is +y: the camera sits 2 pc before the shape, off
		// its east side.
		const cam: Vec3 = [998, 0.3, 0];

		async function loaded(budget: number) {
			const shapes = await layer(false);
			shapes.setNebulae([{ id: 7, file: 'crab', at: [1000, 0, 0], scale: 1, sprite: false }]);
			// The shape 25 px wide, its octants' Gaussians under DETAIL_PX.
			shapes.update(cam, 50, AHEAD, budget);
			await serve(0, split());
			return shapes;
		}

		it('takes the detail of the octants widest on screen while the budget holds', async () => {
			// Each detail takes 1 more Gaussian than its coarse run: room for one.
			const shapes = await loaded(3);
			shapes.update(cam, 4e6, AHEAD, 3);
			expect(net.fetched.map((f) => f.file)).toEqual(['crab', 'crab.0']);
			await serve(1, detail(0.5));
			const [draw] = shapes.update(cam, 4e6, AHEAD, 3);
			expect(draw.set.at.length / 3).toBe(3);
			// The detail's light is the coarse run's.
			const light = draw.set.weights.filter((_, i) => i % 4 === 0).reduce((a, b) => a + b, 0);
			expect(light).toBeCloseTo(1, 6);
		});

		it('keeps a loaded detail while its shape stays, so a turn fetches nothing again', async () => {
			const shapes = await loaded(BUDGET);
			shapes.update(cam, 4e6, AHEAD, BUDGET);
			await serve(1, detail(0.5));
			await serve(2, detail(-0.5));
			expect(shapes.update(cam, 4e6, AHEAD, BUDGET)[0].set.at.length / 3).toBe(4);
			expect(shapes.update(cam, 4e6, BEHIND, BUDGET)[0].set.at.length / 3).toBe(2);
			expect(shapes.update(cam, 4e6, AHEAD, BUDGET)[0].set.at.length / 3).toBe(4);
			expect(net.fetched).toHaveLength(3);
		});
	});
});
