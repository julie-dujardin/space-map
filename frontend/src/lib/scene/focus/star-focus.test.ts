import { describe, expect, it } from 'vitest';
import { Container } from '#lib/fetch/extrasolar/container.ts';
import { TableRow, type ExtrasolarRecord, type StarRadius } from '#lib/fetch/extrasolar/lookup.ts';
import type { ExtrasolarTable } from '#lib/fetch/extrasolar/files.ts';
import { encode, type ColumnSpec } from '#lib/fetch/extrasolar/__fixtures__/writer.ts';
import { pointSourceRecord, tableRow } from '#lib/fetch/extrasolar/__fixtures__/record.ts';
import { galaxyRecord } from '#lib/fetch/extrasolar/__fixtures__/galaxy.ts';
import {
	TUCANAE_COLUMNS,
	VIRGO_COLUMNS,
	tucanaeRecord,
	virgoRecord
} from '#lib/fetch/extrasolar/__fixtures__/places.ts';
import { idOf } from '#lib/fetch/extrasolar/__fixtures__/synthetic.ts';
import { sphericalToCartesian } from '#lib/math/spherical.ts';
import { galacticNorthVector } from '#lib/scene/camera/north-reference.ts';
import { FRAME_ELEVATION_DEG } from '#lib/scene/exoplanets/view.ts';
import { CAMERA_MAX_DISTANCE } from '#lib/scene/setup/three-boot.ts';
import { PC_SCENE } from '#lib/scene/starfield/tree.ts';
import {
	GALAXY_VIEW_DISTANCE,
	STAR_VIEW_DISTANCE,
	extrasolarView,
	loadStarBody,
	makeStarBody
} from './star-focus';
import {
	POINT,
	PULSAR,
	binaryPulsarPoint,
	heldRecord
} from '#lib/fetch/extrasolar/__fixtures__/binary-pulsar.ts';

/** A star whose Metadata row has `radius`, with Point source columns `extra`. */
function record(
	radius: StarRadius | null,
	extra: Record<string, number | null> = {},
	cls = 'star'
): ExtrasolarRecord {
	const values: Record<string, number | null> = {
		ra: 45,
		dec: 30,
		parallax: 100,
		parallax_error: 1,
		teff: 3000,
		phot_bp_mean_mag: 8,
		phot_rp_mean_mag: 5,
		...extra
	};
	const bytes = encode(
		1,
		'test',
		1,
		Object.entries(values).map(([name, value]) => ({ name, type: 'float32', values: [value] }))
	);
	const row = new TableRow(
		'point-source',
		{} as ExtrasolarTable,
		new Container(bytes.buffer as ArrayBuffer),
		0
	);
	return {
		id: 22137869,
		metadata: { name: 'Test star', class: cls, radius } as ExtrasolarRecord['metadata'],
		home: 'point-source',
		rows: new Map([['point-source', row]]),
		credits: []
	};
}

describe('a focused binary star', () => {
	const star = [
		{ name: 'ra', type: 'float64' as const, values: [45] },
		{ name: 'dec', type: 'float64' as const, values: [30] },
		{ name: 'parallax', type: 'float32' as const, values: [10] },
		{ name: 'parallax_error', type: 'float32' as const, values: [0.125] },
		{ name: 'phot_g_mean_mag', type: 'float32' as const, values: [8] }
	];
	const orbit = (type: string) => [
		{ name: 'nss_solution_type', type: 'dict' as const, values: [type] },
		{ name: 'parallax_nss', type: 'float32' as const, values: [12.5] },
		{ name: 'parallax_nss_error', type: 'float32' as const, values: [0.0625] }
	];
	const distance = (tree: number[] | null | undefined) => Math.hypot(...(tree ?? [NaN]));

	it('is placed and graded by the parallax of an astrometric orbit solution', () => {
		const body = makeStarBody(pointSourceRecord(star, [], orbit('AstroSpectroSB1')), null);
		expect(distance(body.extrasolar?.tree)).toBeCloseTo(80, 9);
		expect(body.extrasolar?.absMag).toBeCloseTo(8 + 5 * Math.log10(12.5) - 10, 2);
	});

	it('keeps the single-star parallax beside an eclipsing solution', () => {
		const body = makeStarBody(pointSourceRecord(star, [], orbit('EclipsingBinary')), null);
		expect(distance(body.extrasolar?.tree)).toBeCloseTo(100, 9);
		expect(body.extrasolar?.absMag).toBeCloseTo(8 + 5 * Math.log10(10) - 10, 2);
	});
});

describe('a focused object with no point', () => {
	/** A node or a held star at the place of its System row. */
	function pointless(cls: string, radius: StarRadius | null): ExtrasolarRecord {
		const row = tableRow('system', 3, [
			{ name: 'ra', type: 'float64', values: [45] },
			{ name: 'dec', type: 'float64', values: [30] },
			{ name: 'distance', type: 'float64', values: [10] }
		]);
		return {
			id: 7,
			metadata: { name: 'Pair', class: cls, radius } as ExtrasolarRecord['metadata'],
			rows: new Map([['system', row]]),
			home: 'system',
			credits: []
		};
	}

	it('has the place of its System row, and no tree place or light', () => {
		const body = makeStarBody(pointless('binary star', null), null);
		expect(body.extrasolar?.scene).not.toBeNull();
		expect(body.extrasolar?.tree).toBeNull();
		expect(body.extrasolar?.absMag).toBeNull();
	});

	it('gives a held star no sphere to frame, though its Metadata row has a radius', () => {
		const body = makeStarBody(pointless('star', { solar: 1.2, source: 'literature' }), null);
		expect(body.data.radiusKm).toBeNaN();
		expect(body.extrasolar?.radiusKm).toBeNull();
	});
});

describe('a held star with no place of its own', () => {
	const lookup = {
		live: async (id: number | string) =>
			Number(id) === POINT
				? ({ kind: 'live', record: binaryPulsarPoint() } as const)
				: ({ kind: 'missing' } as const)
	};

	it('has none from its own row', () => {
		expect(makeStarBody(heldRecord(PULSAR), null).extrasolar?.scene).toBeNull();
	});

	it('takes the place of its point', async () => {
		const body = await loadStarBody(heldRecord(PULSAR), null, lookup as never);
		const point = makeStarBody(binaryPulsarPoint(), null).extrasolar!.scene;
		expect(point).not.toBeNull();
		expect(body.extrasolar?.scene).toEqual(point);
	});

	it('keeps none when its point is not live', async () => {
		const body = await loadStarBody(heldRecord(PULSAR), null, {
			live: async () => ({ kind: 'missing' })
		} as never);
		expect(body.extrasolar?.scene).toBeNull();
	});

	it('keeps its body when its point fails to load', async () => {
		const body = await loadStarBody(heldRecord(PULSAR), null, {
			live: async () => Promise.reject(new Error('tile'))
		} as never);
		expect(body.extrasolar?.scene).toBeNull();
	});
});

describe('a held star with a place of its own', () => {
	/** A held star of the point whose row is a hair off the point's place. */
	function offPoint(): ExtrasolarRecord {
		const row = tableRow('system', 3, [
			{ name: 'ra', type: 'float64', values: [153.14 + 1e-7] },
			{ name: 'dec', type: 'float64', values: [53.12] },
			{ name: 'distance', type: 'float64', values: [800] },
			{ name: 'parent', type: 'id', values: [POINT] },
			{ name: 'primary', type: 'id', values: [null] }
		]);
		return { ...heldRecord(PULSAR), rows: new Map([['system', row]]) };
	}
	const live = (record: () => ExtrasolarRecord) => ({
		live: async () => ({ kind: 'live', record: record() }) as const
	});

	it('takes the place of its point', async () => {
		expect(makeStarBody(offPoint(), null).extrasolar?.scene).not.toBeNull();
		const body = await loadStarBody(offPoint(), null, live(binaryPulsarPoint) as never);
		const point = makeStarBody(binaryPulsarPoint(), null).extrasolar!.scene;
		expect(point).not.toBeNull();
		expect(body.extrasolar?.scene).toEqual(point);
	});

	it('keeps its own where its point has none', async () => {
		const own = makeStarBody(offPoint(), null).extrasolar!.scene;
		const body = await loadStarBody(offPoint(), null, live(() => heldRecord(PULSAR)) as never);
		expect(body.extrasolar?.scene).toEqual(own);
	});
});

describe('a focused stellar photosphere', () => {
	const flameSpec = { solar: 2, source: 'gaia-dr4-flame-spec' } as const;

	it('converts the Metadata radius to km for both the camera and renderer', () => {
		const body = makeStarBody(record(flameSpec), null);
		expect(body.data.radiusKm).toBe(1_391_400);
		expect(body.extrasolar?.radiusKm).toBe(body.data.radiusKm);
		expect(body.extrasolar?.teff).toBe(3000);
		expect(body.extrasolar?.colour).toBe(3);
		expect(body.extrasolar?.scene).not.toBeNull();
	});

	it('reads no Point source radius', () => {
		const columns = { radius_flame: 3, radius_gspphot: 1, host_radius: 0.65 };
		expect(makeStarBody(record(flameSpec, columns), null).data.radiusKm).toBe(1_391_400);
	});

	it('draws a point where the Metadata row has no radius', () => {
		const body = makeStarBody(
			record(null, { radius_flame: 3, host_radius: 0.65 }, 'binary star'),
			null
		);
		expect(body.data.radiusKm).toBeNaN();
		expect(body.extrasolar?.radiusKm).toBeNull();
		expect(body.extrasolar?.scene).not.toBeNull();
	});
});

describe('the body of a galaxy', () => {
	const body = makeStarBody(galaxyRecord(), null);

	it('is at its adopted distance, and takes its light from its row of a render tree', () => {
		const { scene, tree, rowClass, absMag, radiusKm, teff, colour } = body.extrasolar!;
		expect(Math.hypot(...scene!) / PC_SCENE).toBeCloseTo(8277, 3);
		expect(Math.hypot(...tree!)).toBeCloseTo(8277, 6);
		expect(rowClass).toBe('galaxy');
		expect(body.extrasolar!.rowTree).toBe('gx');
		expect([absMag, radiusKm, teff, colour]).toEqual([null, null, null, null]);
		expect(body.data.id).toBe(`x-${galaxyRecord().id}`);
		expect(body.data.hasLocalized).toBe(true);
	});

	it('opens toward Earth until its disc loads', () => {
		const scene = body.extrasolar!.scene!;
		const view = extrasolarView(body);
		const camera = sphericalToCartesian([0, 0, 0], view.latitude!, view.longitude!, 1);
		for (const k of [0, 1, 2]) expect(camera[k]).toBeCloseTo(-scene[k] / Math.hypot(...scene), 9);
	});

	it('frames a disc from its Earth-facing side', () => {
		const view = extrasolarView(body, [0, 0, 1]);
		const camera = sphericalToCartesian([0, 0, 0], view.latitude!, view.longitude!, 1);
		expect(Math.abs(camera[2])).toBeCloseTo(Math.SQRT1_2);
		expect(camera[2] * body.extrasolar!.scene![2]).toBeLessThan(0);
	});

	it('frames the home galaxy from above the Galactic plane', () => {
		const view = extrasolarView(makeStarBody(galaxyRecord(), galaxyRecord().id));
		expect(view.distance).toBe(GALAXY_VIEW_DISTANCE);
		const camera = sphericalToCartesian([0, 0, 0], view.latitude!, view.longitude!, 1);
		const pole = galacticNorthVector();
		const height = camera[0] * pole.x + camera[1] * pole.y + camera[2] * pole.z;
		expect(Math.abs(height)).toBeCloseTo(Math.sin((FRAME_ELEVATION_DEG * Math.PI) / 180), 9);
		const scene = body.extrasolar!.scene!;
		const toSun = -(camera[0] * scene[0] + camera[1] * scene[1] + camera[2] * scene[2]);
		expect(toSun).toBeGreaterThan(0);
	});

	it('is framed with its whole disc inside the camera range', () => {
		// The disc reaches 26 kpc from the centre.
		expect(GALAXY_VIEW_DISTANCE).toBeGreaterThan(2.6e4 * PC_SCENE);
		expect(GALAXY_VIEW_DISTANCE).toBeLessThan(CAMERA_MAX_DISTANCE);
	});

	it('leaves a star with a distance and no side', () => {
		expect(extrasolarView(makeStarBody(record(null), null))).toEqual({
			distance: STAR_VIEW_DISTANCE
		});
	});
});

describe('the body of a star cluster', () => {
	it('is framed by its size: the half-light radius of 47 Tuc fills a fifteenth of the distance', () => {
		const body = makeStarBody(tucanaeRecord(), null);
		expect(body.extrasolar!.rowClass).toBe('star_cluster');
		expect(extrasolarView(body)).toEqual({ distance: 15 * 4.15 * PC_SCENE });
	});

	it("draws in the stars' tree in the Milky Way or in no galaxy, else in the galaxies'", () => {
		const MILKY_WAY = 42;
		const inside = (parent: number | null) => {
			const record = tucanaeRecord();
			return makeStarBody({ ...record, metadata: { ...record.metadata, parent } }, MILKY_WAY);
		};
		expect(inside(null).extrasolar!.rowTree).toBe('mw');
		expect(inside(MILKY_WAY).extrasolar!.rowTree).toBe('mw');
		// A cluster of the Large Magellanic Cloud.
		expect(inside(7).extrasolar!.rowTree).toBe('gx');
	});

	it('takes a size of 5 pc where its row gives none', () => {
		const sizeless = TUCANAE_COLUMNS.filter(({ name }) => !name.startsWith('radi'));
		expect(extrasolarView(makeStarBody(tucanaeRecord(sizeless), null)).distance).toBeCloseTo(
			75 * PC_SCENE,
			9
		);
	});
});

describe('the body of a group of galaxies', () => {
	const body = makeStarBody(virgoRecord(), null);

	it('is at its adopted distance, with no point, light or size', () => {
		const { scene, tree, rowClass, absMag, radiusKm } = body.extrasolar!;
		expect(Math.hypot(...scene!) / PC_SCENE).toBeCloseTo(16_500_000, 0);
		expect([tree, rowClass, absMag, radiusKm]).toEqual([null, undefined, null, null]);
	});

	it('is framed from the side of the Sun', () => {
		const view = extrasolarView(body);
		const camera = sphericalToCartesian([0, 0, 0], view.latitude!, view.longitude!, 1);
		const scene = body.extrasolar!.scene!;
		const toSun = -(camera[0] * scene[0] + camera[1] * scene[1] + camera[2] * scene[2]);
		expect(toSun / Math.hypot(...scene)).toBeCloseTo(1, 9);
	});

	it('is framed by its R500, else by its farthest member on the sky', () => {
		expect(extrasolarView(body).distance).toBeCloseTo(3 * 774_000 * PC_SCENE, 0);
		// Members on the cells of the centre, of a point 5° north and one 2.3° east.
		const members = [7108082, 7177715, 7146460].map((cell, k) => idOf(10 + k, 4, cell));
		const spread = virgoRecord([
			...VIRGO_COLUMNS.filter(
				({ name }) => !name.startsWith('r500') && !name.startsWith('members')
			),
			{ name: 'members', type: 'list', values: [members.length] },
			{ name: 'members.item', type: 'id', values: members }
		]);
		const radius = extrasolarView(makeStarBody(spread, null)).distance / 3 / PC_SCENE;
		expect(radius / (16_500_000 * Math.tan((5 * Math.PI) / 180))).toBeCloseTo(1, 1);
	});

	it('is framed by its radius where it has no R500, as a supercluster is', () => {
		const radius: ColumnSpec = { name: 'radius', type: 'float32', values: [9_000_000] };
		const frame = (columns: ColumnSpec[]) =>
			extrasolarView(makeStarBody(virgoRecord(columns), null)).distance / 3 / PC_SCENE;
		expect(frame([...VIRGO_COLUMNS, radius])).toBeCloseTo(774_000, 0);
		const noR500 = VIRGO_COLUMNS.filter(({ name }) => !name.startsWith('r500'));
		expect(frame([...noR500, radius])).toBeCloseTo(9_000_000, 0);
		// A blank radius is no size: the members' extent frames it.
		const blank = { ...radius, values: [null] };
		expect(frame([...noR500, blank])).toBeCloseTo(frame(noR500), 0);
	});
});
